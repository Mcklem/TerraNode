"""
Eco-Worthy / JBD Bluetooth Low Energy (BLE) read-only battery monitoring provider.

Uses lazy-imported `bleak` so hosts without Bluetooth hardware/libraries continue
operating gracefully. Supports both persistent connections and on-demand polling
(connect -> read -> disconnect) to coexist cleanly with mobile apps given JBD BLE's
single-client exclusivity.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from contextlib import suppress
from typing import Any, Dict, List, Optional, Protocol, Tuple

from batteries.models import (
    BatteryCellMetrics,
    BatteryHealth,
    BatteryProviderCapabilities,
    BatteryProviderMeta,
    BatteryTelemetry,
    DiscoveredBatteryDevice,
    ProviderConfigField,
    ProviderFieldOption,
)
from batteries.providers.base import (
    BaseBatteryProvider,
    BatteryConfigurationError,
    BatteryConnectionError,
    BatteryProtocolError,
    BatteryProviderError,
    BatteryTimeoutError,
)
from batteries.providers.jbd_codec import (
    CMD_BASIC_INFO,
    CMD_CELL_VOLTAGES,
    CMD_HARDWARE_NAME,
    GATT_PROFILES,
    KNOWN_ECOWORTHY_MAC_PREFIXES,
    KNOWN_NAME_PREFIXES,
    KNOWN_SERVICE_UUIDS,
    REG_BASIC_INFO,
    REG_CELL_VOLTAGES,
    REG_HARDWARE_NAME,
    JbdFrame,
    JbdFrameParser,
    normalize_mac_address,
    parse_basic_info,
    parse_cell_voltages,
    parse_hardware_name,
)
from utils.logging import get_logger

NotificationCallback = Callable[[bytes], None]
DisconnectCallback = Callable[[], None]

# Global lock to avoid concurrent BLE discovery calls contending for the host adapter
_BLE_SCAN_LOCK = asyncio.Lock()


class BleTransport(Protocol):
    """Minimal injectable BLE transport interface (real Bleak or fake for unit tests)."""

    @property
    def is_connected(self) -> bool: ...

    @property
    def notify_char_uuid(self) -> Optional[str]: ...

    @property
    def write_char_uuid(self) -> Optional[str]: ...

    @property
    def write_without_response(self) -> Optional[bool]: ...

    async def connect(
        self,
        *,
        on_notification: NotificationCallback,
        on_disconnect: DisconnectCallback,
    ) -> None: ...

    async def disconnect(self) -> None: ...

    async def write(self, data: bytes) -> None: ...


class BleakBleTransport:
    """BLE transport backed by `bleak` with Eco-Worthy APK v2.5.7 GATT discovery order."""

    def __init__(
        self,
        mac_address: str,
        *,
        connect_timeout_s: float = 15.0,
        prefer_write_without_response: bool = True,
        post_connect_delay_s: float = 0.2,
    ) -> None:
        self.mac_address = mac_address
        self.connect_timeout_s = connect_timeout_s
        self.prefer_write_without_response = prefer_write_without_response
        self.post_connect_delay_s = post_connect_delay_s

        self._client: Any = None
        self._notify_char: Any = None
        self._write_char: Any = None
        self._use_without_response: Optional[bool] = None
        self._logger = get_logger("BleakBleTransport")

    @property
    def is_connected(self) -> bool:
        return bool(self._client and self._client.is_connected)

    @property
    def notify_char_uuid(self) -> Optional[str]:
        return str(self._notify_char.uuid) if self._notify_char else None

    @property
    def write_char_uuid(self) -> Optional[str]:
        return str(self._write_char.uuid) if self._write_char else None

    @property
    def write_without_response(self) -> Optional[bool]:
        return self._use_without_response

    async def connect(
        self,
        *,
        on_notification: NotificationCallback,
        on_disconnect: DisconnectCallback,
    ) -> None:
        if self.is_connected:
            return

        try:
            from bleak import BleakClient
        except ImportError as exc:
            raise BatteryConnectionError(
                "La librería 'bleak' no está instalada en el entorno Python. Instálala con: pip install bleak"
            ) from exc

        def _handle_disconnect(_client: Any) -> None:
            self._logger.warning(f"BLE disconnection detected for {self.mac_address}")
            on_disconnect()

        client = BleakClient(
            self.mac_address,
            timeout=self.connect_timeout_s,
            disconnected_callback=_handle_disconnect,
        )

        try:
            await client.connect()
        except Exception as exc:
            raise BatteryConnectionError(
                f"No se pudo conectar vía BLE a {self.mac_address}: {exc}"
            ) from exc

        if not client.is_connected:
            raise BatteryConnectionError(f"Conexión BLE fallida con {self.mac_address}")

        self._client = client
        try:
            notify_char, write_char = self._select_characteristics(client)
            self._notify_char = notify_char
            self._write_char = write_char
            self._use_without_response = self._resolve_write_mode(write_char)

            def _bleak_notify(_sender: Any, data: bytearray) -> None:
                on_notification(bytes(data))

            await client.start_notify(notify_char, _bleak_notify)
            if self.post_connect_delay_s > 0:
                await asyncio.sleep(self.post_connect_delay_s)
        except BatteryProviderError:
            await self.disconnect()
            raise
        except Exception as exc:
            await self.disconnect()
            raise BatteryConnectionError(
                f"Error configurando características GATT en {self.mac_address}: {exc}"
            ) from exc

    async def disconnect(self) -> None:
        client = self._client
        notify_char = self._notify_char
        self._client = None
        self._notify_char = None
        self._write_char = None
        self._use_without_response = None

        if client is None:
            return
        if client.is_connected:
            if notify_char is not None:
                with suppress(Exception):
                    await client.stop_notify(notify_char)
            with suppress(Exception):
                await client.disconnect()

    async def write(self, data: bytes) -> None:
        if not self.is_connected or self._client is None or self._write_char is None:
            raise BatteryConnectionError(f"La batería {self.mac_address} no está conectada")

        use_response = not bool(self._use_without_response)
        try:
            await self._client.write_gatt_char(self._write_char, data, response=use_response)
        except Exception as exc:
            raise BatteryConnectionError(
                f"Error enviando consulta BLE a {self.mac_address}: {exc}"
            ) from exc

    @staticmethod
    def _has_notify(char: Any) -> bool:
        props = set(char.properties)
        return "notify" in props or "indicate" in props

    @staticmethod
    def _has_write(char: Any) -> bool:
        props = set(char.properties)
        return "write-without-response" in props or "write" in props

    def _resolve_write_mode(self, write_char: Any) -> bool:
        props = set(write_char.properties)
        can_no_resp = "write-without-response" in props
        can_resp = "write" in props
        if self.prefer_write_without_response:
            return can_no_resp or not can_resp
        return not can_resp

    def _select_characteristics(self, client: Any) -> Tuple[Any, Any]:
        services = client.services

        for profile in GATT_PROFILES:
            service = services.get_service(profile.service_uuid)
            if service is None:
                continue

            chars_by_uuid = {str(c.uuid).lower(): c for c in service.characteristics}

            notify_char = None
            for u in profile.notify_uuids:
                cand = chars_by_uuid.get(u.lower())
                if cand is not None and self._has_notify(cand):
                    notify_char = cand
                    break

            write_char = None
            for u in profile.write_uuids:
                cand = chars_by_uuid.get(u.lower())
                if cand is not None and self._has_write(cand):
                    write_char = cand
                    break

            for char in service.characteristics:
                if notify_char is None and self._has_notify(char):
                    notify_char = char
                if write_char is None and self._has_write(char):
                    write_char = char

            if notify_char is not None and write_char is not None:
                return notify_char, write_char

        # Generic fallback avoiding standard GAP/GATT services (0x1800 / 0x1801)
        generic_notify = None
        generic_write = None
        for service in services:
            s_uuid = str(service.uuid).lower()
            if s_uuid.startswith(("00001800-", "00001801-")):
                continue
            s_notify = None
            s_write = None
            for char in service.characteristics:
                if s_notify is None and self._has_notify(char):
                    s_notify = char
                if s_write is None and self._has_write(char):
                    s_write = char
            if s_notify is not None and s_write is not None:
                return s_notify, s_write
            if generic_notify is None and s_notify is not None:
                generic_notify = s_notify
            if generic_write is None and s_write is not None:
                generic_write = s_write

        if generic_notify is not None and generic_write is not None:
            return generic_notify, generic_write

        raise BatteryConnectionError(
            f"No se encontraron características GATT de notificación y escritura en {self.mac_address}"
        )


class EcoWorthyBleProvider(BaseBatteryProvider):
    """Read-only Eco-Worthy / JBD BLE battery provider."""

    def __init__(
        self,
        battery_id: str,
        config: Dict[str, Any],
        *,
        transport: Optional[BleTransport] = None,
    ) -> None:
        super().__init__(battery_id, config)
        raw_mac = str(self.config.get("mac_address", "")).strip()
        self.mac_address = normalize_mac_address(raw_mac) if raw_mac else ""
        self.connection_mode: str = str(self.config.get("connection_mode", "persistent")).lower().strip()
        self.include_cells: bool = bool(self.config.get("include_cells", True))
        self.connect_timeout_s: float = float(self.config.get("connect_timeout_s", 15.0))
        self.command_timeout_s: float = float(self.config.get("command_timeout_s", 3.0))
        self.max_retries: int = int(self.config.get("max_retries", 1))
        self.command_spacing_s: float = float(self.config.get("command_spacing_s", 0.05))
        self.strict_checksum: bool = bool(self.config.get("strict_checksum", True))

        self._transport: BleTransport = transport or BleakBleTransport(
            self.mac_address,
            connect_timeout_s=self.connect_timeout_s,
            prefer_write_without_response=True,
            post_connect_delay_s=0.2,
        )
        self._parser = JbdFrameParser(strict_checksum=self.strict_checksum)
        self._io_lock = asyncio.Lock()
        self._connect_lock = asyncio.Lock()

        self._pending_register: Optional[int] = None
        self._pending_future: Optional[asyncio.Future[JbdFrame]] = None
        self._last_tx_monotonic: float = 0.0
        self._hardware_name: Optional[str] = None
        self._last_read_at: Optional[float] = None
        self._last_error: Optional[str] = None
        self._consecutive_errors: int = 0
        self._logger = get_logger("EcoWorthyBleProvider", device_id=battery_id)

    @classmethod
    def metadata(cls) -> BatteryProviderMeta:
        return BatteryProviderMeta(
            id="ecoworthy_ble",
            name="Eco-Worthy / JBD BMS (Bluetooth LE)",
            description=(
                "Monitorización 100 % local por Bluetooth Low Energy compatible con baterías Eco-Worthy "
                "LiFePO4 y cualquier BMS basado en protocolo JBD (Xiaoxiang / Overkill Solar / LionTron)."
            ),
            transport="ble",
            capabilities=BatteryProviderCapabilities(
                supports_cells=True,
                supports_temperatures=True,
                supports_protections=True,
                supports_mosfet_status=True,
                supports_scan=True,
                read_only=True,
            ),
            config_fields=[
                ProviderConfigField(
                    id="mac_address",
                    label="Dirección MAC Bluetooth (o código QR)",
                    type="mac",
                    required=True,
                    placeholder="C0:D1:1F:F0:7A:49",
                    description="MAC BLE de la batería (ej. C0:D1:1F:F0:7A:49 o 12 hexadecimales del QR).",
                ),
                ProviderConfigField(
                    id="connection_mode",
                    label="Modo de conexión BLE",
                    type="select",
                    required=True,
                    default="persistent",
                    options=[
                        ProviderFieldOption(
                            value="persistent",
                            label="Persistente (rápido, enlace continuo)",
                        ),
                        ProviderFieldOption(
                            value="on_demand",
                            label="Bajo demanda (libera BLE entre lecturas para usar la app móvil)",
                        ),
                    ],
                    description=(
                        "Los BMS JBD solo admiten 1 conexión BLE simultánea. Usa 'Bajo demanda' si también "
                        "quieres consultar la batería desde la app móvil oficial."
                    ),
                ),
                ProviderConfigField(
                    id="include_cells",
                    label="Leer voltajes individuales por celda (0x04)",
                    type="boolean",
                    required=False,
                    default=True,
                    description="Consulta el voltaje en mV de cada celda y calcula el desbalanceo Δ mV.",
                ),
                ProviderConfigField(
                    id="connect_timeout_s",
                    label="Timeout de conexión BLE (s)",
                    type="number",
                    required=False,
                    default=15,
                    min=3,
                    max=60,
                    description="Tiempo máximo de espera al establecer enlace Bluetooth.",
                ),
                ProviderConfigField(
                    id="command_timeout_s",
                    label="Timeout por consulta BMS (s)",
                    type="number",
                    required=False,
                    default=3,
                    min=1,
                    max=15,
                    description="Tiempo máximo esperando respuesta de trama JBD.",
                ),
            ],
        )

    @classmethod
    def validate_config(cls, config: Dict[str, Any]) -> List[Tuple[str, str, str]]:
        issues = super().validate_config(config)
        cfg = config if isinstance(config, dict) else {}
        mac = cfg.get("mac_address")
        if mac and str(mac).strip():
            try:
                normalize_mac_address(str(mac))
            except BatteryConfigurationError as exc:
                issues.append(("mac_address", str(exc), "error"))

        mode = str(cfg.get("connection_mode", "persistent")).lower().strip()
        if mode not in ("persistent", "on_demand"):
            issues.append(
                ("connection_mode", f"Modo '{mode}' inválido. Usa 'persistent' o 'on_demand'.", "error")
            )
        return issues

    @classmethod
    async def discover(
        cls,
        timeout_s: float = 5.0,
        name_filter: Optional[str] = None,
    ) -> List[DiscoveredBatteryDevice]:
        """Scan nearby BLE devices, prioritizing known Eco-Worthy/JBD OUIs and service UUIDs."""
        try:
            from bleak import BleakScanner
        except ImportError as exc:
            raise BatteryConnectionError(
                "No se puede escanear Bluetooth porque la librería 'bleak' no está instalada."
            ) from exc

        bounded_timeout = max(1.0, min(float(timeout_s), 15.0))
        async with _BLE_SCAN_LOCK:
            try:
                discovered = await BleakScanner.discover(timeout=bounded_timeout, return_adv=True)
            except Exception as exc:
                raise BatteryConnectionError(
                    f"Error ejecutando escaneo Bluetooth BLE (verifica que el adaptador esté activo): {exc}"
                ) from exc

        needle = name_filter.lower().strip() if name_filter else None
        results: List[DiscoveredBatteryDevice] = []
        known_uuids_lower = {u.lower() for u in KNOWN_SERVICE_UUIDS}

        for device, adv in discovered.values():
            name = device.name or getattr(adv, "local_name", None)
            if needle and (not name or needle not in name.lower()):
                continue

            addr = str(device.address).upper()
            uuids = [str(u).lower() for u in (getattr(adv, "service_uuids", None) or [])]

            vendor_hint: Optional[str] = None
            is_known = False
            if any(addr.startswith(prefix) for prefix in KNOWN_ECOWORTHY_MAC_PREFIXES):
                is_known = True
                vendor_hint = "Eco-Worthy / JBD OUI"
            elif name and any(name.upper().startswith(p) for p in KNOWN_NAME_PREFIXES):
                is_known = True
                vendor_hint = "Eco-Worthy / JBD Name"
            elif any(u in known_uuids_lower for u in uuids):
                is_known = True
                vendor_hint = "JBD GATT Service"

            results.append(
                DiscoveredBatteryDevice(
                    address=addr,
                    name=name,
                    rssi=getattr(adv, "rssi", None),
                    service_uuids=uuids,
                    is_known_vendor=is_known,
                    vendor_hint=vendor_hint,
                )
            )

        results.sort(
            key=lambda d: (1 if d.is_known_vendor else 0, d.rssi if d.rssi is not None else -999),
            reverse=True,
        )
        return results

    @property
    def is_connected(self) -> bool:
        return self._transport.is_connected

    async def connect(self) -> None:
        if not self.mac_address:
            raise BatteryConfigurationError("mac_address es obligatorio para ecoworthy_ble")

        async with self._connect_lock:
            if self._transport.is_connected:
                return
            self._parser.reset()
            await self._transport.connect(
                on_notification=self._on_notification,
                on_disconnect=self._on_disconnect,
            )
            self._last_error = None
            self._consecutive_errors = 0

        if self._hardware_name is None:
            try:
                frame = await self._execute_command(CMD_HARDWARE_NAME, expected_register=REG_HARDWARE_NAME)
                if frame.status == 0x00:
                    self._hardware_name = parse_hardware_name(frame.payload) or None
            except BatteryProviderError:
                # Some JBD firmwares omit 0x05; non-fatal
                pass

    async def disconnect(self) -> None:
        async with self._connect_lock:
            self._fail_pending(BatteryConnectionError("Conexión BLE cerrada"))
            self._parser.reset()
            await self._transport.disconnect()

    async def read_telemetry(self) -> BatteryTelemetry:
        on_demand = self.connection_mode == "on_demand"
        try:
            if not self._transport.is_connected:
                await self.connect()

            basic_frame = await self._execute_command(CMD_BASIC_INFO, expected_register=REG_BASIC_INFO)
            if basic_frame.status != 0x00:
                raise BatteryProtocolError(
                    f"El BMS rechazó la lectura 0x03 (status=0x{basic_frame.status:02X})"
                )

            cells: Optional[BatteryCellMetrics] = None
            if self.include_cells:
                try:
                    cell_frame = await self._execute_command(
                        CMD_CELL_VOLTAGES, expected_register=REG_CELL_VOLTAGES
                    )
                    if cell_frame.status == 0x00:
                        cells = parse_cell_voltages(cell_frame.payload)
                except BatteryProviderError as exc:
                    self._logger.debug(f"Lectura de celdas 0x04 omitida temporalmente: {exc}")

            telemetry = parse_basic_info(
                basic_frame.payload,
                cells=cells,
                hardware_name=self._hardware_name,
            )
            self._last_read_at = time.time()
            self._last_error = None
            self._consecutive_errors = 0
            return telemetry
        except Exception as exc:
            self._last_error = str(exc)
            self._consecutive_errors += 1
            raise
        finally:
            if on_demand:
                with suppress(Exception):
                    await self.disconnect()

    def health(self) -> BatteryHealth:
        return BatteryHealth(
            connected=self._transport.is_connected,
            last_read_at=self._last_read_at,
            last_error=self._last_error,
            consecutive_errors=self._consecutive_errors,
            frames_received=self._parser.frames_parsed,
            checksum_errors=self._parser.checksum_errors,
            details={
                "mac_address": self.mac_address,
                "connection_mode": self.connection_mode,
                "notify_char_uuid": self._transport.notify_char_uuid,
                "write_char_uuid": self._transport.write_char_uuid,
                "write_without_response": self._transport.write_without_response,
            },
        )

    async def _execute_command(self, cmd_bytes: bytes, *, expected_register: int) -> JbdFrame:
        attempts = self.max_retries + 1
        last_exc: Optional[BatteryProviderError] = None

        for attempt in range(1, attempts + 1):
            try:
                if not self._transport.is_connected:
                    await self.connect()
                return await self._transact_once(cmd_bytes, expected_register=expected_register)
            except (BatteryTimeoutError, BatteryConnectionError) as exc:
                last_exc = exc
                if attempt < attempts:
                    if not self._transport.is_connected:
                        with suppress(Exception):
                            await self.disconnect()
                    await asyncio.sleep(0.15)
        assert last_exc is not None
        raise last_exc

    async def _transact_once(self, cmd_bytes: bytes, *, expected_register: int) -> JbdFrame:
        async with self._io_lock:
            if not self._transport.is_connected:
                raise BatteryConnectionError(f"La batería {self.mac_address} no está conectada")

            if self.command_spacing_s > 0 and self._last_tx_monotonic > 0:
                elapsed = time.monotonic() - self._last_tx_monotonic
                if elapsed < self.command_spacing_s:
                    await asyncio.sleep(self.command_spacing_s - elapsed)

            loop = asyncio.get_running_loop()
            future: asyncio.Future[JbdFrame] = loop.create_future()
            self._parser.reset()
            self._pending_register = expected_register
            self._pending_future = future

            try:
                await self._transport.write(cmd_bytes)
                self._last_tx_monotonic = time.monotonic()
                return await asyncio.wait_for(future, timeout=self.command_timeout_s)
            except asyncio.TimeoutError as exc:
                raise BatteryTimeoutError(
                    f"Timeout ({self.command_timeout_s:.1f}s) esperando respuesta "
                    f"del registro 0x{expected_register:02X} en {self.mac_address}"
                ) from exc
            finally:
                self._pending_register = None
                self._pending_future = None

    def _on_notification(self, data: bytes) -> None:
        frames = self._parser.feed(data)
        for frame in frames:
            fut = self._pending_future
            if (
                fut is not None
                and not fut.done()
                and (self._pending_register is None or frame.register == self._pending_register)
            ):
                fut.set_result(frame)

    def _on_disconnect(self) -> None:
        self._fail_pending(BatteryConnectionError(f"Se perdió la conexión BLE con {self.mac_address}"))

    def _fail_pending(self, exc: Exception) -> None:
        fut = self._pending_future
        if fut is not None and not fut.done():
            fut.set_exception(exc)
