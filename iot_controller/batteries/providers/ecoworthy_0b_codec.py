"""
Pure ECO-WORTHY / DCHOUSE '0B' / '02' (BW 02/0B) BLE protocol codec.

100% testable without BLE hardware. Verified against real captured frames from
an ECO-WORTHY 0B_7808 (12V 314Ah) battery and aligned with the open-source
aiobmsble / ha-ecoworthy-battery specifications:
- Service UUID: 0000fff0-0000-1000-8000-00805f9b34fb
- Notify UUID:  0000fff1-0000-1000-8000-00805f9b34fb
- Write UUID:   0000fff2-0000-1000-8000-00805f9b34fb
- V1 frames (no 6-byte MAC prefix): 0xA1 / 0xA2 header, current in 0.01 A units
- V2 frames (6-byte MAC prefix):    <mac6> 0xA1 / 0xA2 header, current in 0.1 A units
- Trailing 2-byte little-endian CRC-16-MODBUS (poly 0xA001, init 0xFFFF)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Literal, Optional, Tuple

from batteries.models import (
    BatteryCellMetrics,
    BatteryProtectionFlag,
    BatteryTelemetry,
    ChargeState,
)
from batteries.providers.base import BatteryProtocolError

logger = logging.getLogger("EcoWorthy0BCodec")

ECOWORTHY_0B_SERVICE_UUID = "0000fff0-0000-1000-8000-00805f9b34fb"
ECOWORTHY_0B_NOTIFY_UUID = "0000fff1-0000-1000-8000-00805f9b34fb"
ECOWORTHY_0B_WRITE_UUID = "0000fff2-0000-1000-8000-00805f9b34fb"

CMD_MAIN = 0xA1
CMD_CELLS = 0xA2
VALID_COMMANDS = (CMD_MAIN, CMD_CELLS)

V2_PREFIX_LEN = 6
MIN_MAIN_ALIGNED_LEN = 55   # s[51:53] problem_code + 2-byte CRC
MIN_CELLS_ALIGNED_LEN = 84  # s[80:82] temp_count + 2-byte CRC
MAX_CELL_COUNT = 32
MAX_TEMP_COUNT = 16
MAX_RX_BUFFER_BYTES = 2048
INVALID_TEMP_SENTINEL_RAW = -1000  # 0xFC18 = -100.0 C padding

# Sending either init command triggers 0xA1 / 0xA2 streaming on 0xfff1
INIT_COMMANDS: Tuple[bytes, ...] = (
    bytes.fromhex("ff0802000b01006401ffffffffffffff002d"),
    bytes.fromhex("ff0802000b01001401ffffffffffffff65ef"),
)

KNOWN_0B_NAME_PREFIXES: Tuple[str, ...] = (
    "ECO-WORTHY 0B",
    "ECO-WORTHY 02",
    "DCHOUSE",
)


def is_ecoworthy_0b_name(name: Optional[str]) -> bool:
    """Return True if an advertised BLE name matches the ECO-WORTHY 0B/02 or DCHOUSE family."""
    if not name:
        return False
    upper = name.strip().upper()
    return any(upper.startswith(prefix) for prefix in KNOWN_0B_NAME_PREFIXES)


def crc16_modbus(data: bytes | bytearray) -> int:
    """Compute CRC-16-MODBUS (polynomial 0xA001, initial value 0xFFFF)."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if (crc & 1) else (crc >> 1)
    return crc & 0xFFFF


def mac_to_bytes(mac_address: str) -> Optional[bytes]:
    """Convert a normalized AA:BB:CC:DD:EE:FF string to 6 raw bytes, or None if not a MAC."""
    cleaned = str(mac_address or "").strip().replace(":", "").replace("-", "")
    if len(cleaned) != 12:
        return None
    try:
        return bytes.fromhex(cleaned)
    except ValueError:
        return None


@dataclass(frozen=True, slots=True)
class EcoWorthy0BFrame:
    """Decoded ECO-WORTHY 0B/02 frame wrapper with aligned offset buffer."""

    command: int
    version: Literal["v1", "v2"]
    prefix: bytes
    aligned: bytes
    raw: bytes
    crc_expected: int
    crc_calculated: int
    crc_valid: bool


class EcoWorthy0BParser:
    """
    Parser for ECO-WORTHY 0B/02 notification payloads.

    Handles both single-packet notifications (MTU >= 103, e.g. MTU 247) and
    MTU-fragmented notifications (e.g. MTU 23) for both V1 (no MAC prefix) and
    V2 (6-byte MAC prefix) frame layouts.
    """

    def __init__(
        self,
        *,
        expected_mac: Optional[str] = None,
        strict_checksum: bool = True,
        max_buffer_bytes: int = MAX_RX_BUFFER_BYTES,
    ) -> None:
        self._mac_bytes: Optional[bytes] = mac_to_bytes(expected_mac) if expected_mac else None
        self.strict_checksum = strict_checksum
        self.max_buffer_bytes = max_buffer_bytes
        self._buffer = bytearray()
        self.frames_parsed: int = 0
        self.checksum_errors: int = 0

    def reset(self) -> None:
        self._buffer.clear()

    def feed(self, chunk: bytes | bytearray) -> List[EcoWorthy0BFrame]:
        if not chunk:
            return []

        raw_chunk = bytes(chunk)

        # Fast path: complete single-notification frame (standard with negotiated MTU >= 103)
        direct = self._try_parse_complete(raw_chunk)
        if direct is not None:
            self._buffer.clear()
            self.frames_parsed += 1
            return [direct]

        # Fragmented path: accumulate until a valid complete frame is formed
        self._buffer.extend(raw_chunk)
        if len(self._buffer) > self.max_buffer_bytes:
            del self._buffer[: len(self._buffer) - self.max_buffer_bytes]

        buf_bytes = bytes(self._buffer)
        assembled = self._try_parse_complete(buf_bytes)
        if assembled is not None:
            self._buffer.clear()
            self.frames_parsed += 1
            return [assembled]

        # If buffer already holds a full-sized frame that failed CRC, record error and discard
        if self._looks_oversized_or_corrupt(buf_bytes):
            self.checksum_errors += 1
            logger.warning("Invalid ECO-WORTHY 0B/02 frame CRC (len=%d)", len(buf_bytes))
            self._buffer.clear()

        return []

    def _candidate_headers(self, data: bytes) -> List[Tuple[int, Literal["v1", "v2"], bytes, bytes]]:
        """Return candidate (cmd, version, prefix, aligned) interpretations in priority order."""
        candidates: List[Tuple[int, Literal["v1", "v2"], bytes, bytes]] = []
        v2_ok = len(data) >= V2_PREFIX_LEN + 3 and data[V2_PREFIX_LEN] in VALID_COMMANDS
        v1_ok = len(data) >= 3 and data[0] in VALID_COMMANDS

        # 1. Exact MAC-matched V2 takes highest priority (handles MACs starting with 0xA1/0xA2)
        if v2_ok and self._mac_bytes is not None and data[:V2_PREFIX_LEN] == self._mac_bytes:
            candidates.append((data[V2_PREFIX_LEN], "v2", data[:V2_PREFIX_LEN], b"\x00\x00" + data))

        # 2. V1 (no 6-byte prefix)
        if v1_ok:
            candidates.append((data[0], "v1", b"", data))

        # 3. Fallback V2 without MAC match (supports non-MAC hosts like CoreBluetooth UUIDs)
        if v2_ok and (self._mac_bytes is None or data[:V2_PREFIX_LEN] != self._mac_bytes):
            candidates.append((data[V2_PREFIX_LEN], "v2", data[:V2_PREFIX_LEN], b"\x00\x00" + data))

        return candidates

    def _min_len_for_command(self, cmd: int, version: Literal["v1", "v2"]) -> int:
        # V2 prepends 2 zero bytes onto a frame with a 6-byte prefix -> aligned is len(raw) + 2
        offset = 2 if version == "v2" else 0
        base = MIN_MAIN_ALIGNED_LEN if cmd == CMD_MAIN else MIN_CELLS_ALIGNED_LEN
        return base - offset

    def _try_parse_complete(self, data: bytes) -> Optional[EcoWorthy0BFrame]:
        candidates = self._candidate_headers(data)
        if not candidates:
            return None

        crc_expected = int.from_bytes(data[-2:], "little")
        crc_calculated = crc16_modbus(data[:-2])
        crc_valid = crc_expected == crc_calculated

        for cmd, version, prefix, aligned in candidates:
            if len(data) < self._min_len_for_command(cmd, version):
                continue
            if not crc_valid and self.strict_checksum:
                continue
            return EcoWorthy0BFrame(
                command=cmd,
                version=version,
                prefix=prefix,
                aligned=aligned,
                raw=data,
                crc_expected=crc_expected,
                crc_calculated=crc_calculated,
                crc_valid=crc_valid,
            )
        return None

    def _looks_oversized_or_corrupt(self, data: bytes) -> bool:
        candidates = self._candidate_headers(data)
        if not candidates:
            return len(data) >= 120
        cmd, version, _prefix, _aligned = candidates[0]
        expected_max = 82 if (cmd == CMD_MAIN and version == "v2") else 100
        if cmd == CMD_MAIN and version == "v1":
            expected_max = 80
        return len(data) >= expected_max


def parse_main_frame(frame: EcoWorthy0BFrame) -> Dict[str, Any]:
    """Decode an ECO-WORTHY 0B/02 0xA1 frame into pack-level telemetry fields."""
    if frame.command != CMD_MAIN:
        raise BatteryProtocolError(f"Se esperaba trama 0xA1, recibido 0x{frame.command:02X}")

    s = frame.aligned
    if len(s) < MIN_MAIN_ALIGNED_LEN:
        raise BatteryProtocolError(
            f"Trama 0xA1 demasiado corta: {len(s)} bytes (mínimo {MIN_MAIN_ALIGNED_LEN})"
        )

    # V2 (6-byte prefix) encodes current in 0.1 A units; V1 encodes current in 0.01 A units
    current_divisor = 10.0 if frame.version == "v2" else 100.0

    soc_percent = float(min(100, max(0, int.from_bytes(s[16:18], "big"))))
    soh_percent = float(min(100, max(0, int.from_bytes(s[18:20], "big"))))
    voltage_v = round(int.from_bytes(s[20:22], "big") / 100.0, 2)
    current_a = round(int.from_bytes(s[22:24], "big", signed=True) / current_divisor, 2)
    nominal_ah = round(int.from_bytes(s[26:28], "big") / 100.0, 2)
    problem_code = int.from_bytes(s[51:53], "big")

    return {
        "soc_percent": soc_percent,
        "soh_percent": soh_percent,
        "voltage_v": voltage_v,
        "current_a": current_a,
        "nominal_capacity_ah": nominal_ah if nominal_ah > 0 else None,
        "problem_code": problem_code,
    }


def parse_cells_frame(frame: EcoWorthy0BFrame) -> Tuple[Optional[BatteryCellMetrics], List[float]]:
    """Decode an ECO-WORTHY 0B/02 0xA2 frame into cell voltages and NTC temperatures."""
    if frame.command != CMD_CELLS:
        raise BatteryProtocolError(f"Se esperaba trama 0xA2, recibido 0x{frame.command:02X}")

    s = frame.aligned
    if len(s) < MIN_CELLS_ALIGNED_LEN:
        raise BatteryProtocolError(
            f"Trama 0xA2 demasiado corta: {len(s)} bytes (mínimo {MIN_CELLS_ALIGNED_LEN})"
        )

    raw_cell_count = int.from_bytes(s[14:16], "big")
    voltages_mv: List[int] = []
    if 1 <= raw_cell_count <= MAX_CELL_COUNT:
        for idx in range(raw_cell_count):
            offset = 16 + (idx * 2)
            if offset + 2 > 80:
                break
            mv = int.from_bytes(s[offset : offset + 2], "big")
            if 0 < mv < 0xFFFF:
                voltages_mv.append(mv)

    cells: Optional[BatteryCellMetrics] = None
    if voltages_mv:
        voltages_v = [round(v / 1000.0, 3) for v in voltages_mv]
        min_mv = min(voltages_mv)
        max_mv = max(voltages_mv)
        avg_mv = round(sum(voltages_mv) / len(voltages_mv), 1)
        cells = BatteryCellMetrics(
            voltages_mv=voltages_mv,
            voltages_v=voltages_v,
            cell_count=len(voltages_mv),
            min_mv=min_mv,
            max_mv=max_mv,
            avg_mv=avg_mv,
            delta_mv=max_mv - min_mv,
            min_cell_index=voltages_mv.index(min_mv) + 1,
            max_cell_index=voltages_mv.index(max_mv) + 1,
        )

    raw_temp_count = int.from_bytes(s[80:82], "big")
    temperatures_c: List[float] = []
    if 0 <= raw_temp_count <= MAX_TEMP_COUNT:
        payload_limit = len(s) - 2  # exclude trailing CRC16
        for idx in range(raw_temp_count):
            offset = 82 + (idx * 2)
            if offset + 2 > payload_limit:
                break
            t_raw = int.from_bytes(s[offset : offset + 2], "big", signed=True)
            if t_raw == INVALID_TEMP_SENTINEL_RAW:
                continue
            temperatures_c.append(round(t_raw / 10.0, 1))

    return cells, temperatures_c


def decode_problem_flags(problem_code: int) -> List[BatteryProtectionFlag]:
    """Convert the 16-bit ECO-WORTHY 0B/02 problem_code mask into normalized fault flags."""
    if problem_code <= 0:
        return []
    flags: List[BatteryProtectionFlag] = []
    for bit in range(16):
        if problem_code & (1 << bit):
            flags.append(
                BatteryProtectionFlag(
                    bit=bit,
                    code=f"ecoworthy_0b_fault_bit_{bit}",
                    description_es=f"Código de fallo BMS 0B/02 activo (bit {bit}, máscara 0x{problem_code:04X})",
                    description_en=f"ECO-WORTHY 0B/02 BMS problem bit {bit} active (mask 0x{problem_code:04X})",
                    severity="warning",
                    is_fault=True,
                )
            )
    return flags


def build_telemetry(
    main_frame: EcoWorthy0BFrame,
    cells_frame: Optional[EcoWorthy0BFrame] = None,
    *,
    hardware_name: Optional[str] = None,
) -> BatteryTelemetry:
    """Build normalized BatteryTelemetry from ECO-WORTHY 0B/02 0xA1 (+ optional 0xA2) frames."""
    main = parse_main_frame(main_frame)
    cells: Optional[BatteryCellMetrics] = None
    temperatures_c: List[float] = []
    if cells_frame is not None:
        cells, temperatures_c = parse_cells_frame(cells_frame)

    soc_percent = main["soc_percent"]
    soh_percent = main["soh_percent"]
    voltage_v = main["voltage_v"]
    current_a = main["current_a"]
    nominal_ah = main["nominal_capacity_ah"]
    problem_code = main["problem_code"]

    remaining_ah: Optional[float] = (
        round(nominal_ah * soc_percent / 100.0, 2) if nominal_ah else None
    )

    if current_a > 0:
        charge_state = ChargeState.CHARGING
    elif current_a < 0:
        charge_state = ChargeState.DISCHARGING
    else:
        charge_state = ChargeState.IDLE

    estimated_remaining_hours: Optional[float] = None
    if current_a < 0 and remaining_ah is not None and remaining_ah > 0:
        estimated_remaining_hours = round(remaining_ah / abs(current_a), 2)
    elif current_a > 0 and nominal_ah is not None and remaining_ah is not None:
        if nominal_ah > remaining_ah:
            estimated_remaining_hours = round((nominal_ah - remaining_ah) / current_a, 2)

    active_protections = decode_problem_flags(problem_code)

    return BatteryTelemetry(
        soc_percent=soc_percent,
        voltage_v=voltage_v,
        current_a=current_a,
        power_w=round(voltage_v * current_a, 2),
        charge_state=charge_state,
        remaining_capacity_ah=remaining_ah,
        nominal_capacity_ah=nominal_ah,
        soh_percent=soh_percent,
        estimated_remaining_hours=estimated_remaining_hours,
        temperatures_c=temperatures_c,
        min_temperature_c=min(temperatures_c) if temperatures_c else None,
        max_temperature_c=max(temperatures_c) if temperatures_c else None,
        cells=cells,
        protection_mask=problem_code,
        active_protections=active_protections,
        has_fault=bool(active_protections),
        fault_count=len(active_protections),
        hardware_name=hardware_name or f"ECO-WORTHY BW 02/0B ({main_frame.version.upper()})",
    )
