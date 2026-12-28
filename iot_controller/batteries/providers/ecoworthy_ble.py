"""
Eco-Worthy / JBD / DCHOUSE Bluetooth Low Energy (BLE) read-only battery monitoring provider.

Uses lazy-imported `bleak` so hosts without Bluetooth hardware/libraries continue
operating gracefully. Supports:
- Standard JBD / Xiaoxiang BMS protocol (0xDD 0xA5 ... 0x77)
- ECO-WORTHY / DCHOUSE '0B' / '02' (BW 02/0B) protocol (0xA1 / 0xA2 + Modbus CRC16, V1 & V2)
- Automatic protocol detection (`protocol: "auto"`)
- Both persistent connections and on-demand polling (connect -> read -> disconnect)
- Serialized BLE discovery (`_BLE_SCAN_LOCK`) and optional Linux adapter selection (`hci0`/`hci1`)
"""

from __future__ import annotations

import asyncio
import re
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
from batteries.providers.ecoworthy_0b_codec import (
    CMD_CELLS as OW0B_CMD_CELLS,
    CMD_MAIN as OW0B_CMD_MAIN,
    INIT_COMMANDS as OW0B_INIT_COMMANDS,
    EcoWorthy0BFrame,
    EcoWorthy0BParser,
    build_telemetry as build_ow0b_telemetry,
    is_ecoworthy_0b_name,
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

VALID_PROTOCOLS = ("auto", "jbd", "ecoworthy_0b")
ADAPTER_NAME_REGEX = re.compile(r"^[A-Za-z0-9:_-]{1,32}$")

# Global lock to avoid concurrent BLE discovery/connect scans contending for the host adapter
_BLE_SCAN_LOCK = asyncio.Lock()


def _format_ble_exc(exc: Exception) -> str:
    """Return a readable error message even for exceptions with empty str() (e.g. TimeoutError)."""
    text = str(exc).strip()
    return text if text else type(exc).__name__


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
    """BLE transport backed by `bleak` with Eco-Worthy APK v2.5.7 GATT discovery order and BlueZ hardening."""

    def __init__(
        self,
        mac_address: str,
        *,
        connect_timeout_s: float = 15.0,
        scan_timeout_s: float = 8.0,
        adapter: Optional[str] = None,
        prefer_write_without_response: bool = True,
        post_connect_delay_s: float = 0.2,
    ) -> None:
        self.mac_address = mac_address
        self.connect_timeout_s = connect_timeout_s
        self.scan_timeout_s = scan_timeout_s
        self.adapter = adapter.strip() if adapter and adapter.strip() else None
        self.prefer_write_without_response = prefer_write_without_response
        self.post_connect_delay_s = post_connect_delay_s

        self._client: Any = None
        self._notify_char: Any = None
        self._write_char: Any = None
        self._use_without_response: Optional[bool] = None
        self._device_name: Optional[str] = None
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

    @property
    def device_name(self) -> Optional[str]:
        return self._device_name

    async def connect(
        self,
        *,
        on_notification: NotificationCallback,
        on_disconnect: DisconnectCallback,
    ) -> None:
        if self.is_connected:
            return

        try:
            from bleak import BleakClient, BleakScanner
        except ImportError as exc:
            raise BatteryConnectionError(
                "La librería 'bleak' no está instalada en el entorno Python. Instálala con: pip install bleak"
            ) from exc

        def _handle_disconnect(_client: Any) -> None:
            self._logger.warning(f"BLE disconnection detected for {self.mac_address}")
            on_disconnect()

        # Fast path (Linux/BlueZ): if the device is already connected in BlueZ D-Bus
        # (e.g. via `mgmt add-device -a 2 -t 2`), it stops advertising ADV_IND so
        # `BleakScanner.find_device_by_address()` returns None and Bleak fails with
        # "Device with address ... was not found.". Attach directly via its D-Bus path.
        target: Any = self.mac_address
        backend_kwargs: Dict[str, Any] = {}
        if self.adapter:
            backend_kwargs["adapter"] = self.adapter

        async with _BLE_SCAN_LOCK:
            bluez_connected = await self._lookup_bluez_device(require_connected=True)
            if bluez_connected is not None:
                target = bluez_connected
                self._device_name = getattr(bluez_connected, "name", None) or self._device_name
                self._logger.info(
                    f"Attaching to already-connected BlueZ device {self.mac_address} "
                    f"({bluez_connected.details.get('path')})"
                )
            else:
                scan_timeout = max(1.0, min(self.scan_timeout_s, self.connect_timeout_s))
                try:
                    found = await BleakScanner.find_device_by_address(
                        self.mac_address,
                        timeout=scan_timeout,
                        **backend_kwargs,
                    )
                    if found is not None:
                        target = found
                        self._device_name = getattr(found, "name", None) or self._device_name
                except Exception as exc:
                    self._logger.debug(
                        f"Pre-connect BLE lookup failed for {self.mac_address}: {exc}"
                    )

                if target == self.mac_address:
                    # Check BlueZ cache again in case the device connected mid-scan or stopped advertising
                    bluez_cached = await self._lookup_bluez_device(require_connected=False)
                    if bluez_cached is not None:
                        target = bluez_cached
                        self._device_name = getattr(bluez_cached, "name", None) or self._device_name
                        self._logger.info(
                            f"Using cached BlueZ D-Bus device {self.mac_address} "
                            f"({bluez_cached.details.get('path')})"
                        )

            client = BleakClient(
                target,
                timeout=self.connect_timeout_s,
                disconnected_callback=_handle_disconnect,
                **backend_kwargs,
            )

            try:
                await client.connect()
            except Exception as exc:
                with suppress(Exception):
                    if client.is_connected:
                        await client.disconnect()
                raise BatteryConnectionError(
                    f"No se pudo conectar vía BLE a {self.mac_address}: {_format_ble_exc(exc)}"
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
                f"Error configurando características GATT en {self.mac_address}: {_format_ble_exc(exc)}"
            ) from exc

    async def _lookup_bluez_device(self, *, require_connected: bool) -> Optional[Any]:
        """Look up a matching BlueZ D-Bus Device1 object without starting a BLE scan."""
        try:
            from bleak.backends.bluezdbus.manager import get_global_bluez_manager
            from bleak.backends.device import BLEDevice
        except Exception:
            return None

        try:
            manager = await get_global_bluez_manager()
        except Exception as exc:
            self._logger.debug(f"BlueZ manager lookup unavailable: {exc}")
            return None

        props_map = getattr(manager, "_properties", None)
        if not isinstance(props_map, dict):
            return None

        target_mac = self.mac_address.upper()
        adapter_prefix = f"/org/bluez/{self.adapter}/" if self.adapter else None
        best_match: Optional[Tuple[str, Dict[str, Any]]] = None

        for path, ifaces in props_map.items():
            if not isinstance(path, str) or not isinstance(ifaces, dict):
                continue
            if adapter_prefix and not path.startswith(adapter_prefix):
                continue
            dev_props = ifaces.get("org.bluez.Device1")
            if not isinstance(dev_props, dict):
                continue
            if str(dev_props.get("Address", "")).upper() != target_mac:
                continue
            is_conn = bool(dev_props.get("Connected", False))
            if require_connected and not is_conn:
                continue
            if is_conn:
                best_match = (path, dict(dev_props))
                break
            if best_match is None:
                best_match = (path, dict(dev_props))

        if best_match is None:
            return None

        path, props = best_match
        name = props.get("Name") or props.get("Alias") or None
        details = {"path": path, "props": props}
        try:
            return BLEDevice(target_mac, name, details)
        except TypeError:
            # bleak 0.22.x requires positional/keyword `rssi`
            return BLEDevice(target_mac, name, details, rssi=int(props.get("RSSI", 0) or 0))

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
        use_response = not bool(self._use_without_response)
        await self.write_with_mode(data, response=use_response)

    async def write_with_mode(self, data: bytes, *, response: bool) -> None:
        if not self.is_connected or self._client is None or self._write_char is None:
            raise BatteryConnectionError(f"La batería {self.mac_address} no está conectada")

        try:
            await self._client.write_gatt_char(self._write_char, data, response=response)
        except Exception as exc:
            raise BatteryConnectionError(
                f"Error enviando consulta BLE a {self.mac_address}: {_format_ble_exc(exc)}"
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
    """Read-only Eco-Worthy / DCHOUSE / JBD BLE battery provider."""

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
        self.protocol: str = str(self.config.get("protocol", "auto")).lower().strip() or "auto"
        self.connection_mode: str = str(self.config.get("connection_mode", "persistent")).lower().strip()
        self.adapter: Optional[str] = str(self.config.get("adapter") or "").strip() or None
        self.include_cells: bool = bool(self.config.get("include_cells", True))
        self.connect_timeout_s: float = float(self.config.get("connect_timeout_s", 15.0))
        self.command_timeout_s: float = float(self.config.get("command_timeout_s", 3.0))
        self.stream_timeout_s: float = float(self.config.get("stream_timeout_s", 8.0))
        self.init_wait_s: float = float(self.config.get("init_wait_s", 1.0))
        self.max_retries: int = int(self.config.get("max_retries", 1))
        self.command_spacing_s: float = float(self.config.get("command_spacing_s", 0.05))
        self.strict_checksum: bool = bool(self.config.get("strict_checksum", True))

        self._transport: BleTransport = transport or BleakBleTransport(
            self.mac_address,
            connect_timeout_s=self.connect_timeout_s,
            adapter=self.adapter,
            prefer_write_without_response=True,
            post_connect_delay_s=0.2,
        )

        # JBD parser state
        self._parser = JbdFrameParser(strict_checksum=self.strict_checksum)
        # ECO-WORTHY 0B/02 (BW 02/0B) parser state
        self._ow_parser = EcoWorthy0BParser(
            expected_mac=self.mac_address or None,
            strict_checksum=self.strict_checksum,
        )
        self._ow_main_frame: Optional[EcoWorthy0BFrame] = None
        self._ow_cells_frame: Optional[EcoWorthy0BFrame] = None
        self._ow_event: Optional[asyncio.Event] = None

        self._active_protocol: Optional[str] = None if self.protocol == "auto" else self.protocol
        self._rx_protocol: Optional[str] = self._active_protocol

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
            name="Eco-Worthy / DCHOUSE / JBD BMS (Bluetooth LE)",
            description=(
                "Monitorización 100 % local por Bluetooth Low Energy compatible con baterías Eco-Worthy "
                "LiFePO4 (tanto protocolo JBD como serie 0B/02 BW02/0B), DCHOUSE y cualquier BMS JBD "
                "(Xiaoxiang / Overkill Solar / LionTron)."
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
                    id="protocol",
                    label="Protocolo BMS",
                    type="select",
                    required=False,
                    default="auto",
                    options=[
                        ProviderFieldOption(
                            value="auto",
                            label="Automático (detecta JBD o Eco-Worthy 0B/02)",
                        ),
                        ProviderFieldOption(
                            value="jbd",
                            label="JBD / Xiaoxiang (tramas DD A5 ... 77)",
                        ),
                        ProviderFieldOption(
                            value="ecoworthy_0b",
                            label="Eco-Worthy / DCHOUSE 0B/02 (tramas A1/A2 Modbus CRC16)",
                        ),
                    ],
                    description=(
                        "Usa 'Automático' si no sabes qué familia de BMS lleva tu batería. "
                        "Puedes fijarlo manualmente para acelerar la primera lectura."
                    ),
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
                        "Los BMS BLE solo admiten 1 conexión simultánea. Usa 'Bajo demanda' si también "
                        "quieres consultar la batería desde la app móvil oficial."
                    ),
                ),
                ProviderConfigField(
                    id="adapter",
                    label="Adaptador Bluetooth (opcional)",
                    type="string",
                    required=False,
                    placeholder="hci0",
                    description="Opcional en Linux (ej. hci1 si usas un dongle USB Bluetooth externo).",
                ),
                ProviderConfigField(
                    id="include_cells",
                    label="Leer voltajes individuales por celda",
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

        protocol = str(cfg.get("protocol", "auto")).lower().strip() or "auto"
        if protocol not in VALID_PROTOCOLS:
            issues.append(
                (
                    "protocol",
                    f"Protocolo '{protocol}' inválido. Usa 'auto', 'jbd' o 'ecoworthy_0b'.",
                    "error",
                )
            )

        mode = str(cfg.get("connection_mode", "persistent")).lower().strip()
        if mode not in ("persistent", "on_demand"):
            issues.append(
                ("connection_mode", f"Modo '{mode}' inválido. Usa 'persistent' o 'on_demand'.", "error")
            )

        adapter = cfg.get("adapter")
        if adapter is not None and str(adapter).strip():
            cleaned = str(adapter).strip()
            if not ADAPTER_NAME_REGEX.match(cleaned):
                issues.append(
                    ("adapter", f"Nombre de adaptador inválido: '{cleaned}'. Ejemplo: hci0 o hci1.", "error")
                )
        return issues

    @classmethod
    async def discover(
        cls,
        timeout_s: float = 5.0,
        name_filter: Optional[str] = None,
        adapter: Optional[str] = None,
    ) -> List[DiscoveredBatteryDevice]:
        """Scan nearby BLE devices, prioritizing known Eco-Worthy/DCHOUSE/JBD OUIs, names, and UUIDs."""
        try:
            from bleak import BleakScanner
        except ImportError as exc:
            raise BatteryConnectionError(
                "No se puede escanear Bluetooth porque la librería 'bleak' no está instalada."
            ) from exc

        bounded_timeout = max(1.0, min(float(timeout_s), 15.0))
        scan_kwargs: Dict[str, Any] = {"timeout": bounded_timeout, "return_adv": True}
        if adapter and adapter.strip():
            scan_kwargs["adapter"] = adapter.strip()

        async with _BLE_SCAN_LOCK:
            try:
                discovered = await BleakScanner.discover(**scan_kwargs)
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
            if is_ecoworthy_0b_name(name):
                is_known = True
                vendor_hint = "Eco-Worthy 0B/02 / DCHOUSE"
            elif any(addr.startswith(prefix) for prefix in KNOWN_ECOWORTHY_MAC_PREFIXES):
                is_known = True
                vendor_hint = "Eco-Worthy / JBD OUI"
            elif name and any(name.upper().startswith(p) for p in KNOWN_NAME_PREFIXES):
                is_known = True
                vendor_hint = "Eco-Worthy / JBD Name"
            elif any(u in known_uuids_lower for u in uuids):
                is_known = True
                vendor_hint = "JBD / Eco-Worthy GATT Service"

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

    def _detected_device_name(self) -> Optional[str]:
        return getattr(self._transport, "device_name", None)

    def _should_prefer_0b(self) -> bool:
        if self._active_protocol == "ecoworthy_0b":
            return True
        if self._active_protocol == "jbd":
            return False
        return is_ecoworthy_0b_name(self._detected_device_name())

    async def connect(self) -> None:
        if not self.mac_address:
            raise BatteryConfigurationError("mac_address es obligatorio para ecoworthy_ble")

        async with self._connect_lock:
            if self._transport.is_connected:
                return
            self._parser.reset()
            self._ow_parser.reset()
            self._ow_main_frame = None
            self._ow_cells_frame = None
            await self._transport.connect(
                on_notification=self._on_notification,
                on_disconnect=self._on_disconnect,
            )
            self._last_error = None
            self._consecutive_errors = 0

        dev_name = self._detected_device_name()
        if dev_name and self._hardware_name is None and is_ecoworthy_0b_name(dev_name):
            self._hardware_name = dev_name

        # Only query JBD 0x05 during connect when JBD is explicitly selected or already detected;
        # avoid sending JBD frames to ECO-WORTHY 0B/02 batteries that don't speak JBD.
        if self._hardware_name is None and not self._should_prefer_0b():
            prev_rx = self._rx_protocol
            self._rx_protocol = "jbd"
            try:
                frame = await self._execute_command(CMD_HARDWARE_NAME, expected_register=REG_HARDWARE_NAME)
                if frame.status == 0x00:
                    self._hardware_name = parse_hardware_name(frame.payload) or None
                    if self._active_protocol is None:
                        self._active_protocol = "jbd"
            except BatteryProviderError:
                # Some JBD firmwares omit 0x05, or this device may be an ECO-WORTHY 0B/02 pack.
                pass
            finally:
                if self._active_protocol is not None:
                    self._rx_protocol = self._active_protocol
                else:
                    self._rx_protocol = prev_rx

    async def disconnect(self) -> None:
        async with self._connect_lock:
            self._fail_pending(BatteryConnectionError("Conexión BLE cerrada"))
            self._parser.reset()
            self._ow_parser.reset()
            self._ow_main_frame = None
            self._ow_cells_frame = None
            await self._transport.disconnect()

    async def read_telemetry(self) -> BatteryTelemetry:
        on_demand = self.connection_mode == "on_demand"
        try:
            if not self._transport.is_connected:
                await self.connect()

            if self._active_protocol == "ecoworthy_0b":
                telemetry = await self._read_ow0b_telemetry(timeout_s=self.stream_timeout_s)
            elif self._active_protocol == "jbd":
                telemetry = await self._read_jbd_telemetry()
            else:
                telemetry = await self._read_auto_telemetry()

            self._last_read_at = time.time()
            self._last_error = None
            self._consecutive_errors = 0
            return telemetry
        except Exception as exc:
            self._last_error = _format_ble_exc(exc)
            self._consecutive_errors += 1
            # In persistent mode, tear down the BLE client on connection/timeout failures
            # so the next poll builds a fresh client + notification subscription instead of
            # staying stuck on a zombie BlueZ handle (matching manual Reconnect behavior).
            if not on_demand and isinstance(exc, (BatteryConnectionError, BatteryTimeoutError)):
                with suppress(Exception):
                    await self.disconnect()
            raise
        finally:
            if on_demand:
                with suppress(Exception):
                    await self.disconnect()

    async def _read_auto_telemetry(self) -> BatteryTelemetry:
        order = ("ecoworthy_0b", "jbd") if self._should_prefer_0b() else ("jbd", "ecoworthy_0b")
        last_timeout: Optional[BatteryTimeoutError] = None

        for proto in order:
            try:
                if proto == "ecoworthy_0b":
                    # Bound auto-probe timeout relative to command_timeout_s so JBD drop tests fail fast
                    # while real 0B/02 packs still have ample time (default 3s * 2 = 6s).
                    probe_timeout = min(self.stream_timeout_s, max(self.command_timeout_s * 2.0, 0.2))
                    telemetry = await self._read_ow0b_telemetry(timeout_s=probe_timeout)
                else:
                    telemetry = await self._read_jbd_telemetry()
                self._active_protocol = proto
                self._rx_protocol = proto
                self._logger.info(f"Detected BLE BMS protocol '{proto}' for {self.mac_address}")
                return telemetry
            except BatteryTimeoutError as exc:
                last_timeout = exc
                if not self._transport.is_connected:
                    raise
                self._logger.debug(
                    f"Protocol probe '{proto}' timed out for {self.mac_address}; trying fallback if available."
                )

        assert last_timeout is not None
        raise last_timeout

    async def _read_jbd_telemetry(self) -> BatteryTelemetry:
        self._rx_protocol = "jbd"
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

        return parse_basic_info(
            basic_frame.payload,
            cells=cells,
            hardware_name=self._hardware_name,
        )

    def _ow0b_has_required_frames(self) -> bool:
        if self._ow_main_frame is None:
            return False
        if self.include_cells and self._ow_cells_frame is None:
            return False
        return True

    async def _write_init_command(self, cmd: bytes) -> None:
        write_with_mode = getattr(self._transport, "write_with_mode", None)
        if callable(write_with_mode):
            try:
                await write_with_mode(cmd, response=True)
                return
            except BatteryConnectionError:
                if not self._transport.is_connected:
                    raise
                await write_with_mode(cmd, response=False)
                return
        await self._transport.write(cmd)

    async def _read_ow0b_telemetry(self, *, timeout_s: float) -> BatteryTelemetry:
        async with self._io_lock:
            if not self._transport.is_connected:
                raise BatteryConnectionError(f"La batería {self.mac_address} no está conectada")

            self._rx_protocol = "ecoworthy_0b"
            self._ow_parser.reset()
            self._ow_main_frame = None
            self._ow_cells_frame = None
            event = asyncio.Event()
            self._ow_event = event

            loop = asyncio.get_running_loop()
            deadline = loop.time() + max(0.1, timeout_s)
            per_cmd_wait = min(self.init_wait_s, max(0.05, timeout_s / max(1, len(OW0B_INIT_COMMANDS))))

            try:
                # Try init commands sequentially; break early as soon as required frames arrive
                last_write_exc: Optional[Exception] = None
                wrote_any = False
                for cmd in OW0B_INIT_COMMANDS:
                    if not self._transport.is_connected:
                        raise BatteryConnectionError(f"La batería {self.mac_address} no está conectada")
                    try:
                        await self._write_init_command(cmd)
                        wrote_any = True
                    except BatteryConnectionError as exc:
                        last_write_exc = exc
                        if not self._transport.is_connected:
                            raise
                        continue

                    wait_left = min(per_cmd_wait, max(0.0, deadline - loop.time()))
                    if wait_left > 0:
                        with suppress(asyncio.TimeoutError):
                            await asyncio.wait_for(event.wait(), timeout=wait_left)
                    if self._ow0b_has_required_frames():
                        break

                if not wrote_any and last_write_exc is not None:
                    raise last_write_exc

                remaining = deadline - loop.time()
                if not self._ow0b_has_required_frames() and remaining > 0:
                    with suppress(asyncio.TimeoutError):
                        await asyncio.wait_for(event.wait(), timeout=remaining)

                if not self._transport.is_connected:
                    raise BatteryConnectionError(f"Se perdió la conexión BLE con {self.mac_address}")

                if self._ow_main_frame is None:
                    raise BatteryTimeoutError(
                        f"Timeout ({timeout_s:.1f}s) esperando trama 0xA1 (ECO-WORTHY 0B/02) "
                        f"en {self.mac_address}"
                    )

                return build_ow0b_telemetry(
                    self._ow_main_frame,
                    self._ow_cells_frame if self.include_cells else None,
                    hardware_name=self._hardware_name or self._detected_device_name(),
                )
            finally:
                self._ow_event = None

    def health(self) -> BatteryHealth:
        return BatteryHealth(
            connected=self._transport.is_connected,
            last_read_at=self._last_read_at,
            last_error=self._last_error,
            consecutive_errors=self._consecutive_errors,
            frames_received=self._parser.frames_parsed + self._ow_parser.frames_parsed,
            checksum_errors=self._parser.checksum_errors + self._ow_parser.checksum_errors,
            details={
                "mac_address": self.mac_address,
                "protocol": self.protocol,
                "active_protocol": self._active_protocol,
                "adapter": self.adapter,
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
        if self._rx_protocol == "ecoworthy_0b":
            frames = self._ow_parser.feed(data)
            for frame in frames:
                if frame.command == OW0B_CMD_MAIN:
                    self._ow_main_frame = frame
                elif frame.command == OW0B_CMD_CELLS:
                    self._ow_cells_frame = frame
            if self._ow_event is not None and self._ow0b_has_required_frames():
                self._ow_event.set()
            return

        frames_jbd = self._parser.feed(data)
        for frame in frames_jbd:
            fut = self._pending_future
            if (
                fut is not None
                and not fut.done()
                and (self._pending_register is None or frame.register == self._pending_register)
            ):
                fut.set_result(frame)

    def _on_disconnect(self) -> None:
        exc = BatteryConnectionError(f"Se perdió la conexión BLE con {self.mac_address}")
        self._fail_pending(exc)
        if self._ow_event is not None:
            self._ow_event.set()

    def _fail_pending(self, exc: Exception) -> None:
        fut = self._pending_future
        if fut is not None and not fut.done():
            fut.set_exception(exc)
