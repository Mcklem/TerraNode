"""
Generic HTTP / JSON read-only battery monitoring provider.

Allows integrating any inverter, ESPHome REST endpoint, Victron Venus OS bridge,
Home Assistant sensor, or custom gateway by mapping dot-separated JSON paths to
normalized TerraNode battery telemetry fields. Includes SSRF safeguards.
"""

from __future__ import annotations

import ipaddress
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import httpx

from batteries.models import (
    BatteryCellMetrics,
    BatteryHealth,
    BatteryProviderCapabilities,
    BatteryProviderMeta,
    BatteryTelemetry,
    ChargeState,
    ProviderConfigField,
)
from batteries.providers.base import (
    BaseBatteryProvider,
    BatteryConfigurationError,
    BatteryConnectionError,
    BatteryProtocolError,
    BatteryTimeoutError,
)
from utils.logging import get_logger

MAX_RESPONSE_BYTES = 262_144  # 256 KB cap


def _validate_http_url(raw_url: str) -> str:
    """Validate URL scheme and reject cloud metadata / link-local SSRF targets."""
    url = str(raw_url or "").strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise BatteryConfigurationError(
            f"Esquema de URL no permitido ('{parsed.scheme}'). Solo se admite http:// o https://."
        )
    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise BatteryConfigurationError("La URL debe incluir un host o dirección IP válida.")

    # Block cloud metadata endpoints & link-local 169.254.0.0/16 (SSRF protection)
    if hostname in ("metadata.google.internal", "169.254.169.254"):
        raise BatteryConfigurationError(
            f"Host '{hostname}' bloqueado por política de seguridad anti-SSRF."
        )
    try:
        ip_obj = ipaddress.ip_address(hostname)
        if ip_obj.is_link_local or ip_obj.is_multicast or ip_obj.is_unspecified:
            raise BatteryConfigurationError(
                f"Dirección IP '{hostname}' no permitida por política de seguridad anti-SSRF."
            )
    except ValueError:
        pass

    return url


def _extract_json_path(data: Any, path: Optional[str]) -> Any:
    """Resolve a dot-separated key path (e.g. 'battery.soc' or 'cells.0') in a JSON object."""
    if not path or not str(path).strip():
        return None
    curr = data
    for segment in str(path).strip().split("."):
        if isinstance(curr, dict) and segment in curr:
            curr = curr[segment]
        elif isinstance(curr, list) and segment.isdigit():
            idx = int(segment)
            if 0 <= idx < len(curr):
                curr = curr[idx]
            else:
                return None
        else:
            return None
    return curr


def _to_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


class HttpJsonBatteryProvider(BaseBatteryProvider):
    """Read-only HTTP/JSON battery monitoring provider with configurable JSON key mapping."""

    def __init__(
        self,
        battery_id: str,
        config: Dict[str, Any],
        *,
        http_client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        super().__init__(battery_id, config)
        raw_url = str(self.config.get("url", "")).strip()
        self.url = _validate_http_url(raw_url) if raw_url else ""
        self.auth_token: str = str(self.config.get("auth_token") or "").strip()
        self.timeout_s: float = max(1.0, min(float(self.config.get("timeout_s", 5.0)), 30.0))

        self.soc_path: str = str(self.config.get("soc_path") or "soc")
        self.voltage_path: str = str(self.config.get("voltage_path") or "voltage")
        self.current_path: str = str(self.config.get("current_path") or "current")
        self.power_path: str = str(self.config.get("power_path") or "power")
        self.temperature_path: str = str(self.config.get("temperature_path") or "temperature")
        self.remaining_ah_path: str = str(self.config.get("remaining_ah_path") or "remaining_ah")
        self.nominal_ah_path: str = str(self.config.get("nominal_ah_path") or "nominal_ah")
        self.soh_path: str = str(self.config.get("soh_path") or "soh")
        self.cycles_path: str = str(self.config.get("cycles_path") or "cycles")
        self.cells_mv_path: str = str(self.config.get("cells_mv_path") or "cells_mv")

        self._external_client = http_client is not None
        self._client: Optional[httpx.AsyncClient] = http_client
        self._connected: bool = False
        self._last_read_at: Optional[float] = None
        self._last_error: Optional[str] = None
        self._consecutive_errors: int = 0
        self._reads_ok: int = 0
        self._logger = get_logger("HttpJsonBatteryProvider", device_id=battery_id)

    @classmethod
    def metadata(cls) -> BatteryProviderMeta:
        return BatteryProviderMeta(
            id="http_json",
            name="HTTP / JSON Genérico (ESPHome / Victron / REST)",
            description=(
                "Monitoriza cualquier BMS, inversor solar o pasarela (ESPHome, Node-RED, Victron Venus OS, "
                "Home Assistant) que exponga un endpoint HTTP GET en formato JSON."
            ),
            transport="http",
            capabilities=BatteryProviderCapabilities(
                supports_cells=True,
                supports_temperatures=True,
                supports_protections=False,
                supports_mosfet_status=False,
                supports_scan=False,
                read_only=True,
            ),
            config_fields=[
                ProviderConfigField(
                    id="url",
                    label="URL del endpoint JSON",
                    type="url",
                    required=True,
                    placeholder="http://192.168.1.90/battery/status",
                    description="Endpoint HTTP/HTTPS local o remoto que responde con telemetría JSON.",
                ),
                ProviderConfigField(
                    id="auth_token",
                    label="Bearer Token (opcional)",
                    type="secret",
                    required=False,
                    sensitive=True,
                    placeholder="Opcional: se envía como Authorization: Bearer ...",
                    description="Token opcional de autenticación; se externaliza automáticamente a .env.",
                ),
                ProviderConfigField(
                    id="soc_path",
                    label="Ruta JSON para SOC (%)",
                    type="string",
                    required=True,
                    default="soc",
                    placeholder="soc",
                    description="Clave JSON (soporta notación con punto, ej. 'battery.soc_percent').",
                ),
                ProviderConfigField(
                    id="voltage_path",
                    label="Ruta JSON para Voltaje (V)",
                    type="string",
                    required=True,
                    default="voltage",
                    placeholder="voltage",
                ),
                ProviderConfigField(
                    id="current_path",
                    label="Ruta JSON para Corriente (A)",
                    type="string",
                    required=False,
                    default="current",
                    placeholder="current",
                ),
                ProviderConfigField(
                    id="temperature_path",
                    label="Ruta JSON para Temperatura (°C)",
                    type="string",
                    required=False,
                    default="temperature",
                    placeholder="temperature",
                ),
                ProviderConfigField(
                    id="cells_mv_path",
                    label="Ruta JSON para lista de celdas (mV, opcional)",
                    type="string",
                    required=False,
                    default="cells_mv",
                    placeholder="cells_mv",
                ),
                ProviderConfigField(
                    id="timeout_s",
                    label="Timeout HTTP (s)",
                    type="number",
                    required=False,
                    default=5,
                    min=1,
                    max=30,
                ),
            ],
        )

    @classmethod
    def validate_config(cls, config: Dict[str, Any]) -> List[Tuple[str, str, str]]:
        issues = super().validate_config(config)
        cfg = config if isinstance(config, dict) else {}
        url = cfg.get("url")
        if url and str(url).strip():
            try:
                _validate_http_url(str(url))
            except BatteryConfigurationError as exc:
                issues.append(("url", str(exc), "error"))
        return issues

    @property
    def is_connected(self) -> bool:
        return self._connected

    async def connect(self) -> None:
        if not self.url:
            raise BatteryConfigurationError("url es obligatorio para el proveedor http_json")
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self.timeout_s, follow_redirects=False)
        self._connected = True

    async def disconnect(self) -> None:
        self._connected = False
        if self._client is not None and not self._external_client:
            await self._client.aclose()
            self._client = None

    async def read_telemetry(self) -> BatteryTelemetry:
        if self._client is None:
            await self.connect()
        assert self._client is not None

        headers = {"Accept": "application/json"}
        if self.auth_token:
            headers["Authorization"] = f"Bearer {self.auth_token}"

        try:
            resp = await self._client.get(self.url, headers=headers, timeout=self.timeout_s)
            if len(resp.content) > MAX_RESPONSE_BYTES:
                raise BatteryProtocolError("Respuesta HTTP excede el límite seguro de 256 KB")
            resp.raise_for_status()
            payload = resp.json()
        except httpx.TimeoutException as exc:
            self._connected = False
            self._last_error = f"Timeout HTTP consultando {self.url}"
            self._consecutive_errors += 1
            raise BatteryTimeoutError(self._last_error) from exc
        except httpx.HTTPError as exc:
            self._connected = False
            self._last_error = f"Error HTTP consultando {self.url}: {exc}"
            self._consecutive_errors += 1
            raise BatteryConnectionError(self._last_error) from exc
        except ValueError as exc:
            self._last_error = f"Respuesta JSON inválida desde {self.url}: {exc}"
            self._consecutive_errors += 1
            raise BatteryProtocolError(self._last_error) from exc

        soc = _to_float(_extract_json_path(payload, self.soc_path))
        voltage = _to_float(_extract_json_path(payload, self.voltage_path))
        if soc is None or voltage is None:
            self._last_error = (
                f"Campos obligatorios '{self.soc_path}' o '{self.voltage_path}' ausentes en respuesta JSON"
            )
            self._consecutive_errors += 1
            raise BatteryProtocolError(self._last_error)

        current = _to_float(_extract_json_path(payload, self.current_path)) or 0.0
        power = _to_float(_extract_json_path(payload, self.power_path))
        if power is None:
            power = round(voltage * current, 2)

        temp_raw = _extract_json_path(payload, self.temperature_path)
        temperatures: List[float] = []
        if isinstance(temp_raw, list):
            temperatures = [round(t, 1) for t in (_to_float(x) for x in temp_raw) if t is not None]
        else:
            single_temp = _to_float(temp_raw)
            if single_temp is not None:
                temperatures = [round(single_temp, 1)]

        rem_ah = _to_float(_extract_json_path(payload, self.remaining_ah_path))
        nom_ah = _to_float(_extract_json_path(payload, self.nominal_ah_path))
        soh = _to_float(_extract_json_path(payload, self.soh_path))
        cycles_f = _to_float(_extract_json_path(payload, self.cycles_path))
        cycles = int(cycles_f) if cycles_f is not None and cycles_f >= 0 else None

        cells_obj: Optional[BatteryCellMetrics] = None
        cells_raw = _extract_json_path(payload, self.cells_mv_path)
        if isinstance(cells_raw, list) and cells_raw:
            mv_list = [int(round(v)) for v in (_to_float(x) for x in cells_raw) if v is not None]
            if mv_list:
                # If caller sent Volts (< 10), convert to mV automatically
                if max(mv_list) <= 10:
                    mv_list = [int(round(float(x) * 1000)) for x in cells_raw if _to_float(x) is not None]
                min_mv = min(mv_list)
                max_mv = max(mv_list)
                cells_obj = BatteryCellMetrics(
                    voltages_mv=mv_list,
                    voltages_v=[round(v / 1000.0, 3) for v in mv_list],
                    cell_count=len(mv_list),
                    min_mv=min_mv,
                    max_mv=max_mv,
                    avg_mv=round(sum(mv_list) / len(mv_list), 1),
                    delta_mv=max_mv - min_mv,
                    min_cell_index=mv_list.index(min_mv) + 1,
                    max_cell_index=mv_list.index(max_mv) + 1,
                )

        if current > 0.05:
            charge_state = ChargeState.CHARGING
        elif current < -0.05:
            charge_state = ChargeState.DISCHARGING
        else:
            charge_state = ChargeState.IDLE

        est_hours: Optional[float] = None
        if current < -0.05 and rem_ah is not None and rem_ah > 0:
            est_hours = round(rem_ah / abs(current), 2)
        elif current > 0.05 and rem_ah is not None and nom_ah is not None and nom_ah > rem_ah:
            est_hours = round((nom_ah - rem_ah) / current, 2)

        self._connected = True
        self._last_read_at = time.time()
        self._last_error = None
        self._consecutive_errors = 0
        self._reads_ok += 1

        return BatteryTelemetry(
            soc_percent=round(max(0.0, min(100.0, soc)), 1),
            voltage_v=round(voltage, 2),
            current_a=round(current, 2),
            power_w=round(power, 2),
            charge_state=charge_state,
            remaining_capacity_ah=round(rem_ah, 2) if rem_ah is not None else None,
            nominal_capacity_ah=round(nom_ah, 2) if nom_ah is not None else None,
            soh_percent=round(max(0.0, min(100.0, soh)), 1) if soh is not None else None,
            estimated_remaining_hours=est_hours,
            cycle_count=cycles,
            temperatures_c=temperatures,
            min_temperature_c=min(temperatures) if temperatures else None,
            max_temperature_c=max(temperatures) if temperatures else None,
            cells=cells_obj,
        )

    def health(self) -> BatteryHealth:
        return BatteryHealth(
            connected=self._connected,
            last_read_at=self._last_read_at,
            last_error=self._last_error,
            consecutive_errors=self._consecutive_errors,
            frames_received=self._reads_ok,
            checksum_errors=0,
            details={"url": self.url, "timeout_s": self.timeout_s},
        )
