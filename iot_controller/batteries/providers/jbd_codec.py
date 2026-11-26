"""
Pure JBD / Eco-Worthy BMS protocol codec (100% testable without BLE hardware).

Verified against Eco-Worthy official APK v2.5.7 (libapp.so):
- 16-bit two's complement JBD checksum over [status, length, *payload]
- Byte-by-byte resynchronization on false 0xDD start bytes
- Register 0x03 exact layout (byte 20 fet_status + 10x scale bit, byte 21 cell_count,
  byte 22 ntc_count, bytes 23+ NTC temperatures in 0.1K, optional extended SOH capacity,
  32-bit balancing mask, and full 16-bit protection mask)
- Register 0x04 individual cell voltages in mV
- Register 0x05 ASCII hardware model name
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Dict, List, Literal, Optional, Tuple

from batteries.models import (
    BatteryCellMetrics,
    BatteryMosfetState,
    BatteryProtectionFlag,
    BatteryTelemetry,
    ChargeState,
)
from batteries.providers.base import BatteryConfigurationError, BatteryProtocolError

logger = logging.getLogger("JbdCodec")

JBD_START_BYTE = 0xDD
JBD_STOP_BYTE = 0x77
JBD_DIR_READ = 0xA5
JBD_DIR_WRITE = 0x5A

REG_BASIC_INFO = 0x03
REG_CELL_VOLTAGES = 0x04
REG_HARDWARE_NAME = 0x05

MAX_RX_BUFFER_BYTES = 2048

KNOWN_ECOWORTHY_MAC_PREFIXES: Tuple[str, ...] = ("A5:C2:37", "A4:C1:37", "C0:D1:1F")
KNOWN_NAME_PREFIXES: Tuple[str, ...] = ("ECO-", "ECO_", "JBD-", "BT-", "DP04S", "SP04S", "XIAOXIANG")

MAC_COLON_REGEX = re.compile(r"^([0-9A-Fa-f]{2}[:-]){5}([0-9A-Fa-f]{2})$")
MAC_HEX12_REGEX = re.compile(r"^[0-9A-Fa-f]{12}$")


def normalize_mac_address(raw: str) -> str:
    """
    Normalize a BLE MAC address or 12-hex QR label into standard AA:BB:CC:DD:EE:FF format.
    Raises BatteryConfigurationError if invalid.
    """
    cleaned = str(raw or "").strip().upper()
    if MAC_HEX12_REGEX.match(cleaned):
        return ":".join(cleaned[i : i + 2] for i in range(0, 12, 2))
    if MAC_COLON_REGEX.match(cleaned):
        return cleaned.replace("-", ":")
    raise BatteryConfigurationError(
        f"Dirección MAC BLE inválida: '{raw}'. Usa formato AA:BB:CC:DD:EE:FF o 12 caracteres hexadecimales del QR."
    )


@dataclass(frozen=True, slots=True)
class GattProfile:
    """Priority-ordered BLE GATT service/characteristic profile."""

    service_uuid: str
    notify_uuids: Tuple[str, ...] = ()
    write_uuids: Tuple[str, ...] = ()


GATT_PROFILES: Tuple[GattProfile, ...] = (
    GattProfile(
        service_uuid="0000ff00-0000-1000-8000-00805f9b34fb",
        notify_uuids=("0000ff01-0000-1000-8000-00805f9b34fb",),
        write_uuids=("0000ff02-0000-1000-8000-00805f9b34fb",),
    ),
    GattProfile(
        service_uuid="0000fff0-0000-1000-8000-00805f9b34fb",
        notify_uuids=("0000fff1-0000-1000-8000-00805f9b34fb",),
        write_uuids=(
            "0000fff2-0000-1000-8000-00805f9b34fb",
            "0000fff1-0000-1000-8000-00805f9b34fb",
        ),
    ),
    GattProfile(
        service_uuid="0000ffe0-0000-1000-8000-00805f9b34fb",
        notify_uuids=("0000ffe1-0000-1000-8000-00805f9b34fb",),
        write_uuids=(
            "0000ffe2-0000-1000-8000-00805f9b34fb",
            "0000ffe1-0000-1000-8000-00805f9b34fb",
        ),
    ),
    GattProfile(
        service_uuid="00010203-0405-0607-0809-0a0b0c0dffe0",
        notify_uuids=("00010203-0405-0607-0809-0a0b0c0dffe1",),
        write_uuids=(
            "00010203-0405-0607-0809-0a0b0c0dffe2",
            "00010203-0405-0607-0809-0a0b0c0dffe1",
        ),
    ),
    GattProfile(
        service_uuid="0000fee0-0000-1000-8000-00805f9b34fb",
        notify_uuids=("0000fee1-0000-1000-8000-00805f9b34fb",),
        write_uuids=("0000fee2-0000-1000-8000-00805f9b34fb",),
    ),
    GattProfile(
        service_uuid="0000fa00-0000-1000-8000-00805f9b34fb",
        notify_uuids=("0000fa01-0000-1000-8000-00805f9b34fb",),
        write_uuids=("0000fa02-0000-1000-8000-00805f9b34fb",),
    ),
    GattProfile(service_uuid="ff000000-0000-1000-8000-00805f9b34fb"),
    GattProfile(service_uuid="ff000000-0000-0000-0000-00000000ff00"),
)

KNOWN_SERVICE_UUIDS: Tuple[str, ...] = tuple(p.service_uuid for p in GATT_PROFILES)


@dataclass(frozen=True, slots=True)
class ProtectionDefinition:
    bit: int
    code: str
    description_es: str
    description_en: str
    severity: Literal["info", "warning", "critical"] = "warning"
    is_fault: bool = True


PROTECTION_DEFINITIONS: Tuple[ProtectionDefinition, ...] = (
    ProtectionDefinition(0, "cell_overvoltage", "Sobretensión individual de celda (batería llena)", "Single cell overvoltage protection", "warning"),
    ProtectionDefinition(1, "cell_undervoltage", "Subtensión individual de celda (batería agotada)", "Single cell undervoltage protection", "warning"),
    ProtectionDefinition(2, "pack_overvoltage", "Sobretensión total de batería", "Pack overvoltage protection", "warning"),
    ProtectionDefinition(3, "pack_undervoltage", "Subtensión total de batería", "Pack undervoltage protection", "warning"),
    ProtectionDefinition(4, "charge_over_temperature", "Sobretemperatura en carga", "Charging over-temperature protection", "critical"),
    ProtectionDefinition(5, "charge_under_temperature", "Baja temperatura en carga", "Charging low-temperature protection", "warning"),
    ProtectionDefinition(6, "discharge_over_temperature", "Sobretemperatura en descarga", "Discharge over-temperature protection", "critical"),
    ProtectionDefinition(7, "discharge_under_temperature", "Baja temperatura en descarga", "Discharge low-temperature protection", "warning"),
    ProtectionDefinition(8, "charge_overcurrent", "Sobrecorriente en carga", "Charging overcurrent protection", "critical"),
    ProtectionDefinition(9, "discharge_overcurrent", "Sobrecorriente en descarga", "Discharge overcurrent protection", "critical"),
    ProtectionDefinition(10, "short_circuit", "Protección contra cortocircuitos", "Short-circuit protection", "critical"),
    ProtectionDefinition(11, "afe_ic_error", "Error de circuito integrado frontal (AFE IC)", "Front-end IC detection error", "critical"),
    ProtectionDefinition(12, "software_locked_mos", "MOSFET bloqueado por software", "Software locked MOS", "info", is_fault=False),
    ProtectionDefinition(13, "charge_mos_breakdown", "Fallo / ruptura de MOSFET de carga", "Charging MOS breakdown mark", "critical"),
    ProtectionDefinition(14, "discharge_mos_breakdown", "Fallo / ruptura de MOSFET de descarga", "Discharge MOS breakdown mark", "critical"),
    ProtectionDefinition(15, "reserved_bit_15", "Bit de protección reservado (15)", "Reserved protection bit (15)", "info"),
)


def calculate_jbd_checksum(body: bytes) -> int:
    """Compute 16-bit two's complement JBD checksum."""
    return (0x10000 - sum(body)) & 0xFFFF


def build_jbd_frame(direction: int, register: int, data: bytes = b"") -> bytes:
    """Build a complete JBD command frame with header, checksum, and 0x77 stop byte."""
    if not (0 <= direction <= 0xFF and 0 <= register <= 0xFF):
        raise BatteryConfigurationError("direction y register deben estar en 0..255")
    if len(data) > 0xFF:
        raise BatteryConfigurationError("Los datos de una trama JBD no pueden superar 255 bytes")

    body = bytes((register, len(data))) + data
    checksum = calculate_jbd_checksum(body)
    return bytes((JBD_START_BYTE, direction)) + body + checksum.to_bytes(2, "big") + bytes((JBD_STOP_BYTE,))


def build_read_command(register: int, data: bytes = b"") -> bytes:
    """Build a read-only JBD query frame (0xDD 0xA5 ... 0x77)."""
    return build_jbd_frame(JBD_DIR_READ, register, data)


CMD_BASIC_INFO = build_read_command(REG_BASIC_INFO)        # DD A5 03 00 FF FD 77
CMD_CELL_VOLTAGES = build_read_command(REG_CELL_VOLTAGES)  # DD A5 04 00 FF FC 77
CMD_HARDWARE_NAME = build_read_command(REG_HARDWARE_NAME)  # DD A5 05 00 FF FB 77


@dataclass(frozen=True, slots=True)
class JbdFrame:
    register: int
    status: int
    payload: bytes
    raw: bytes
    checksum_expected: int
    checksum_calculated: int
    checksum_valid: bool


class JbdFrameParser:
    """BLE stream reassembler for MTU-fragmented JBD frames with safe byte-by-byte resync."""

    def __init__(self, *, strict_checksum: bool = True, max_buffer_bytes: int = MAX_RX_BUFFER_BYTES) -> None:
        self.strict_checksum = strict_checksum
        self.max_buffer_bytes = max_buffer_bytes
        self._buffer = bytearray()
        self.frames_parsed: int = 0
        self.checksum_errors: int = 0

    def reset(self) -> None:
        self._buffer.clear()

    def feed(self, chunk: bytes | bytearray) -> List[JbdFrame]:
        if not chunk:
            return []

        self._buffer.extend(chunk)
        if len(self._buffer) > self.max_buffer_bytes:
            del self._buffer[: len(self._buffer) - self.max_buffer_bytes]

        frames: List[JbdFrame] = []

        while len(self._buffer) >= 7:
            start_idx = self._buffer.find(JBD_START_BYTE)
            if start_idx == -1:
                self._buffer.clear()
                break
            if start_idx > 0:
                del self._buffer[:start_idx]

            if len(self._buffer) < 7:
                break

            length = self._buffer[3]
            frame_len = 4 + length + 2 + 1  # DD + reg + status + len + payload + chk(2) + 77

            if len(self._buffer) < frame_len:
                if len(self._buffer) > frame_len or frame_len > self.max_buffer_bytes:
                    del self._buffer[:1]
                    continue
                break

            if self._buffer[frame_len - 1] != JBD_STOP_BYTE:
                del self._buffer[:1]
                continue

            raw = bytes(self._buffer[:frame_len])
            register = raw[1]
            status = raw[2]
            payload = raw[4 : 4 + length]
            chk_expected = int.from_bytes(raw[4 + length : 4 + length + 2], "big")
            chk_calculated = calculate_jbd_checksum(raw[2 : 4 + length])
            chk_valid = chk_expected == chk_calculated

            if not chk_valid:
                self.checksum_errors += 1
                logger.warning(
                    "Invalid JBD checksum on reg=0x%02X (expected=0x%04X, calculated=0x%04X)",
                    register,
                    chk_expected,
                    chk_calculated,
                )
                if self.strict_checksum:
                    del self._buffer[:1]
                    continue

            del self._buffer[:frame_len]
            self.frames_parsed += 1
            frames.append(
                JbdFrame(
                    register=register,
                    status=status,
                    payload=payload,
                    raw=raw,
                    checksum_expected=chk_expected,
                    checksum_calculated=chk_calculated,
                    checksum_valid=chk_valid,
                )
            )

        return frames


def parse_basic_info(
    payload: bytes,
    *,
    cells: Optional[BatteryCellMetrics] = None,
    hardware_name: Optional[str] = None,
) -> BatteryTelemetry:
    """Decode register 0x03 payload into normalized BatteryTelemetry."""
    if len(payload) < 21:
        raise BatteryProtocolError(
            f"Payload 0x03 demasiado corto: {len(payload)} bytes (mínimo 21)"
        )

    fet_status = payload[20]
    charge_mos = bool(fet_status & 0x01)
    discharge_mos = bool(fet_status & 0x02)
    heating_enabled = bool(fet_status & 0x08)
    high_scale_10x = bool(fet_status & 0x80)
    scale = 0.1 if high_scale_10x else 0.01

    voltage_v = round(int.from_bytes(payload[0:2], "big") * 0.01, 2)
    current_raw = int.from_bytes(payload[2:4], "big", signed=True)
    current_a = round(current_raw * scale, 2)
    remaining_ah = round(int.from_bytes(payload[4:6], "big") * scale, 2)
    nominal_ah = round(int.from_bytes(payload[6:8], "big") * scale, 2)
    cycle_count = int.from_bytes(payload[8:10], "big")
    prod_date_raw = int.from_bytes(payload[10:12], "big")

    balance_low = int.from_bytes(payload[12:14], "big")
    balance_high = int.from_bytes(payload[14:16], "big")
    balance_mask = ((balance_high & 0xFFFF) << 16) | (balance_low & 0xFFFF)

    protection_mask = int.from_bytes(payload[16:18], "big")
    sw_raw = payload[18]
    soc_percent = float(min(100, max(0, payload[19])))

    cell_count: Optional[int] = payload[21] if len(payload) > 21 else None
    ntc_count = payload[22] if len(payload) > 22 else 0

    temperatures_c: List[float] = []
    ntc_end_offset = 23
    for i in range(ntc_count):
        offset = 23 + (i * 2)
        if offset + 2 > len(payload):
            break
        t_raw = int.from_bytes(payload[offset : offset + 2], "big")
        temperatures_c.append(round((t_raw - 2731) * 0.1, 1))
        ntc_end_offset = offset + 2

    full_charge_capacity_ah: Optional[float] = None
    soh_percent: Optional[float] = None
    ext_cap_offset = ntc_end_offset + 3
    if len(payload) >= ext_cap_offset + 2:
        ext_raw = int.from_bytes(payload[ext_cap_offset : ext_cap_offset + 2], "big")
        if ext_raw > 0:
            full_charge_capacity_ah = round(ext_raw * 0.01, 2)
            if nominal_ah > 0:
                soh_percent = round(min(100.0, (full_charge_capacity_ah / nominal_ah) * 100.0), 1)

    prod_year = 2000 + (prod_date_raw >> 9)
    prod_month = (prod_date_raw >> 5) & 0x0F
    prod_day = prod_date_raw & 0x1F
    prod_date: Optional[str] = (
        f"{prod_year:04d}-{prod_month:02d}-{prod_day:02d}"
        if (1 <= prod_month <= 12 and 1 <= prod_day <= 31)
        else None
    )

    max_balance_bits = min(32, cell_count) if (cell_count and cell_count > 0) else 32
    balancing_cells = [idx + 1 for idx in range(max_balance_bits) if balance_mask & (1 << idx)]

    active_protections = [
        BatteryProtectionFlag(
            bit=defn.bit,
            code=defn.code,
            description_es=defn.description_es,
            description_en=defn.description_en,
            severity=defn.severity,
            is_fault=defn.is_fault,
        )
        for defn in PROTECTION_DEFINITIONS
        if protection_mask & (1 << defn.bit)
    ]
    faults = [flag for flag in active_protections if flag.is_fault]

    if current_a > 0:
        charge_state = ChargeState.CHARGING
    elif current_a < 0:
        charge_state = ChargeState.DISCHARGING
    else:
        charge_state = ChargeState.IDLE

    estimated_remaining_hours: Optional[float] = None
    if current_a < 0 and remaining_ah > 0:
        estimated_remaining_hours = round(remaining_ah / abs(current_a), 2)
    elif current_a > 0:
        target_cap = full_charge_capacity_ah or nominal_ah
        if target_cap > remaining_ah:
            estimated_remaining_hours = round((target_cap - remaining_ah) / current_a, 2)

    cells_with_balance = (
        cells.model_copy(update={"balancing_cells": balancing_cells})
        if cells is not None
        else None
    )

    return BatteryTelemetry(
        soc_percent=soc_percent,
        voltage_v=voltage_v,
        current_a=current_a,
        power_w=round(voltage_v * current_a, 2),
        charge_state=charge_state,
        remaining_capacity_ah=remaining_ah,
        nominal_capacity_ah=nominal_ah,
        full_charge_capacity_ah=full_charge_capacity_ah,
        soh_percent=soh_percent,
        estimated_remaining_hours=estimated_remaining_hours,
        cycle_count=cycle_count,
        temperatures_c=temperatures_c,
        min_temperature_c=min(temperatures_c) if temperatures_c else None,
        max_temperature_c=max(temperatures_c) if temperatures_c else None,
        mosfet=BatteryMosfetState(
            charge_enabled=charge_mos,
            discharge_enabled=discharge_mos,
            heating_enabled=heating_enabled,
            high_current_scale_10x=high_scale_10x,
            raw_byte=fet_status,
        ),
        cells=cells_with_balance,
        balance_active=bool(balancing_cells) if cell_count else bool(balance_mask),
        balancing_cells=balancing_cells,
        protection_mask=protection_mask,
        active_protections=active_protections,
        has_fault=bool(faults),
        fault_count=len(faults),
        hardware_name=hardware_name,
        software_version=f"v{sw_raw >> 4}.{sw_raw & 0x0F}",
        production_date=prod_date,
    )


def parse_cell_voltages(payload: bytes) -> BatteryCellMetrics:
    """Decode register 0x04 payload into BatteryCellMetrics."""
    if len(payload) < 2 or len(payload) % 2 != 0:
        raise BatteryProtocolError(
            f"Payload 0x04 inválido: {len(payload)} bytes (debe ser par y >= 2)"
        )

    num_cells = len(payload) // 2
    voltages_mv = [int.from_bytes(payload[i * 2 : (i + 1) * 2], "big") for i in range(num_cells)]
    voltages_v = [round(v / 1000.0, 3) for v in voltages_mv]
    min_mv = min(voltages_mv)
    max_mv = max(voltages_mv)
    avg_mv = round(sum(voltages_mv) / num_cells, 1)

    return BatteryCellMetrics(
        voltages_mv=voltages_mv,
        voltages_v=voltages_v,
        cell_count=num_cells,
        min_mv=min_mv,
        max_mv=max_mv,
        avg_mv=avg_mv,
        delta_mv=max_mv - min_mv,
        min_cell_index=voltages_mv.index(min_mv) + 1,
        max_cell_index=voltages_mv.index(max_mv) + 1,
    )


def parse_hardware_name(payload: bytes) -> str:
    """Sanitize and decode ASCII hardware model string from register 0x05."""
    raw_text = payload.replace(b"\x00", b"").decode("ascii", errors="ignore")
    cleaned = "".join(ch for ch in raw_text if 32 <= ord(ch) <= 126).strip()
    return cleaned[:64]
