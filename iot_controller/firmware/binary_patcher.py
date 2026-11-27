"""
Pure-Python ESP8266 Firmware Binary Patcher (Zero Compiler Dependency).

Implements the exact Arduino ESP8266 `eboot` + application `.bin` image format
(matching `esp8266/hardware/esp8266/3.x/tools/elf2bin.py`):
  - Bytes 0..4095:      eboot bootloader image (magic 0xE9, padded with 0xAA to 4096)
  - Bytes 4096..EOF:    App image (magic 0xE9, N segments, 16-byte padded + 1-byte XOR checksum)
  - Bytes 4112..4115:   eboot CRC total image size (uint32 LE)
  - Bytes 4116..4119:   eboot CRC value (`crc8266` CRC32-MPEG2 over full image with 4112..4119 zeroed)

Locates the embedded 328-byte `TerraNodeConfigBlock` (`TNCFG_MAGIC_V2!`) inside the
prebuilt universal `.bin`, injects validated user WiFi / Static IP / Auth Key / Port /
Watchdog configuration with an IEEE CRC32 integrity checksum, and recalculates both
the app image XOR checksum and the eboot `crc8266`.
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

EBOOT_SIZE = 4096
APP_HEADER_OFFSET = EBOOT_SIZE
CRC_SIZE_OFFSET = EBOOT_SIZE + 16
CRC_VAL_OFFSET = EBOOT_SIZE + 20
ESP_IMAGE_MAGIC = 0xE9

CONFIG_MAGIC = b"TNCFG_MAGIC_V2!\x00"
CONFIG_BLOCK_VERSION = 2
CONFIG_STRUCT_FMT = "<16sIIIIHHI64s64s64s48s16s16s16s"
CONFIG_BLOCK_SIZE = struct.calcsize(CONFIG_STRUCT_FMT)
assert CONFIG_BLOCK_SIZE == 328, f"Expected 328-byte config block, got {CONFIG_BLOCK_SIZE}"

FLAG_STATIC_IP = 1 << 0
FLAG_USE_TLS = 1 << 1

# Precompute 256-entry CRC32-MPEG2 lookup table (poly=0x04C11DB7, non-reflected) matching eboot crc8266
def _build_crc8266_table() -> Tuple[int, ...]:
    table: List[int] = []
    for byte_val in range(256):
        crc = byte_val << 24
        for _ in range(8):
            if crc & 0x80000000:
                crc = ((crc << 1) ^ 0x04C11DB7) & 0xFFFFFFFF
            else:
                crc = (crc << 1) & 0xFFFFFFFF
        table.append(crc)
    return tuple(table)


_CRC8266_TABLE = _build_crc8266_table()


def crc8266(data: bytes | bytearray | memoryview) -> int:
    """Compute Arduino ESP8266 eboot CRC32-MPEG2 (identical to elf2bin.py `crc8266`)."""
    crc = 0xFFFFFFFF
    table = _CRC8266_TABLE
    for b in data:
        crc = ((crc << 8) ^ table[((crc >> 24) ^ b) & 0xFF]) & 0xFFFFFFFF
    return crc


def _encode_fixed_str(value: Any, max_len: int, field_name: str) -> bytes:
    """Encode string as UTF-8 null-terminated fixed buffer of length `max_len`."""
    raw = str(value if value is not None else "").encode("utf-8")
    if len(raw) >= max_len:
        raise ValueError(
            f"El valor de '{field_name}' excede el límite binario de {max_len - 1} bytes UTF-8."
        )
    return raw + b"\x00" * (max_len - len(raw))


@dataclass(frozen=True)
class Esp8266Segment:
    load_addr: int
    size: int
    data_offset: int


@dataclass(frozen=True)
class Esp8266BinaryInfo:
    valid_esp8266: bool
    size_bytes: int
    segment_count: int = 0
    crc_valid: bool = False
    xor_valid: bool = False
    has_config_block: bool = False
    config_offset: Optional[int] = None
    app_checksum_offset: Optional[int] = None
    segments: Tuple[Esp8266Segment, ...] = ()
    error: Optional[str] = None


def _parse_app_segments(raw: bytes | bytearray) -> Tuple[List[Esp8266Segment], int]:
    """Parse ESP8266 app segments starting at offset 4096 and return (segments, checksum_offset)."""
    if len(raw) < APP_HEADER_OFFSET + 32:
        raise ValueError(f"Binario demasiado pequeño ({len(raw)} bytes) para una imagen ESP8266.")
    if raw[0] != ESP_IMAGE_MAGIC:
        raise ValueError(f"Cabecera eboot inválida (byte 0 = 0x{raw[0]:02X}, esperado 0xE9).")
    if raw[APP_HEADER_OFFSET] != ESP_IMAGE_MAGIC:
        raise ValueError(
            f"Cabecera de aplicación inválida en 0x1000 (byte = 0x{raw[APP_HEADER_OFFSET]:02X}, esperado 0xE9)."
        )

    num_segments = raw[APP_HEADER_OFFSET + 1]
    if num_segments < 1 or num_segments > 16:
        raise ValueError(f"Número de segmentos ESP8266 inválido: {num_segments}")

    cursor = APP_HEADER_OFFSET + 8
    segments: List[Esp8266Segment] = []
    for idx in range(num_segments):
        if cursor + 8 > len(raw):
            raise ValueError(f"Cabecera de segmento {idx} truncada.")
        load_addr, seg_size = struct.unpack_from("<II", raw, cursor)
        cursor += 8
        if seg_size > len(raw) - cursor:
            raise ValueError(f"Datos del segmento {idx} ({seg_size} bytes) exceden el tamaño del archivo.")
        segments.append(Esp8266Segment(load_addr=load_addr, size=seg_size, data_offset=cursor))
        cursor += seg_size

    # elf2bin.py pads relative to app image start so (total_size) % 16 == 0, with checksum as last byte
    app_len = cursor - APP_HEADER_OFFSET
    app_len += 1  # checksum byte
    while app_len & 15:
        app_len += 1
    checksum_offset = APP_HEADER_OFFSET + app_len - 1
    if checksum_offset >= len(raw):
        raise ValueError("Binario ESP8266 truncado antes del byte de checksum XOR.")

    return segments, checksum_offset


def _compute_app_xor(raw: bytes | bytearray, segments: List[Esp8266Segment]) -> int:
    """Compute ESP8266 1-byte XOR checksum over app segment payloads with CRC header slots zeroed."""
    xor_val = 0xEF
    for seg in segments:
        start = seg.data_offset
        end = start + seg.size
        # If segment covers CRC_SIZE_OFFSET..CRC_VAL_OFFSET+4 (segment 0 .irom0.text), treat those 8 bytes as 0x00
        # matching elf2bin.py where write_bin() runs before add_crc().
        for pos in range(start, end):
            if CRC_SIZE_OFFSET <= pos < CRC_VAL_OFFSET + 4:
                continue
            xor_val ^= raw[pos]
    return xor_val & 0xFF


def inspect_esp8266_binary(raw: bytes | bytearray) -> Esp8266BinaryInfo:
    """Inspect and validate an ESP8266 eboot+app binary and locate its TerraNodeConfigBlock."""
    if raw.startswith(b"TERRANODE_FIRMWARE_HEADER"):
        return Esp8266BinaryInfo(
            valid_esp8266=False,
            size_bytes=len(raw),
            error="Binario simulado (MockCompilerDriver) detectado — no es ejecutable en ESP8266.",
        )

    try:
        segments, checksum_offset = _parse_app_segments(raw)
    except ValueError as exc:
        return Esp8266BinaryInfo(
            valid_esp8266=False,
            size_bytes=len(raw),
            error=str(exc),
        )

    # Check eboot crc8266
    stored_size, stored_crc = struct.unpack_from("<II", raw, CRC_SIZE_OFFSET)
    zeroed = bytearray(raw)
    struct.pack_into("<II", zeroed, CRC_SIZE_OFFSET, 0, 0)
    calc_crc = crc8266(zeroed)
    crc_valid = (stored_size == len(raw)) and (stored_crc == calc_crc)

    # Check trailing XOR checksum
    expected_xor = _compute_app_xor(raw, segments)
    xor_valid = raw[checksum_offset] == expected_xor

    # Locate embedded TerraNodeConfigBlock inside app image
    app_view = bytes(raw)
    first_idx = app_view.find(CONFIG_MAGIC, APP_HEADER_OFFSET)
    has_cfg = False
    cfg_offset: Optional[int] = None
    cfg_err: Optional[str] = None

    if first_idx != -1:
        second_idx = app_view.find(CONFIG_MAGIC, first_idx + len(CONFIG_MAGIC))
        if second_idx != -1:
            cfg_err = "Se encontraron múltiples bloques TNCFG_MAGIC_V2! en el binario."
        elif first_idx + CONFIG_BLOCK_SIZE > len(raw):
            cfg_err = "Bloque TNCFG_MAGIC_V2! truncado al final del binario."
        else:
            _, version, struct_size = struct.unpack_from("<16sII", raw, first_idx)
            if version != CONFIG_BLOCK_VERSION or struct_size != CONFIG_BLOCK_SIZE:
                cfg_err = (
                    f"Versión o tamaño de bloque de configuración incompatible "
                    f"(v{version}, {struct_size} bytes; esperado v{CONFIG_BLOCK_VERSION}, {CONFIG_BLOCK_SIZE} bytes)."
                )
            else:
                # Confirm it falls strictly inside one of the app segments
                in_segment = any(
                    seg.data_offset <= first_idx and (first_idx + CONFIG_BLOCK_SIZE) <= (seg.data_offset + seg.size)
                    for seg in segments
                )
                if not in_segment:
                    cfg_err = "El bloque de configuración no reside dentro de un segmento válido de la imagen."
                else:
                    has_cfg = True
                    cfg_offset = first_idx

    return Esp8266BinaryInfo(
        valid_esp8266=cfg_err is None,
        size_bytes=len(raw),
        segment_count=len(segments),
        crc_valid=crc_valid,
        xor_valid=xor_valid,
        has_config_block=has_cfg,
        config_offset=cfg_offset,
        app_checksum_offset=checksum_offset,
        segments=tuple(segments),
        error=cfg_err,
    )


def pack_config_block(params: Dict[str, Any]) -> bytes:
    """Pack validated TerraNode firmware parameters into the 328-byte TerraNodeConfigBlock."""
    use_static = str(params.get("USE_STATIC_IP", "0")).strip().lower() in ("1", "true", "yes")
    use_tls = str(params.get("USE_TLS_SECURITY", "0")).strip().lower() in ("1", "true", "yes")
    flags = (FLAG_STATIC_IP if use_static else 0) | (FLAG_USE_TLS if use_tls else 0)

    server_port = int(params.get("SERVER_PORT") or 3030)
    if not (1 <= server_port <= 65535):
        raise ValueError(f"Puerto TCP inválido: {server_port}")

    watchdog_ms = int(params.get("WATCHDOG_TIMEOUT_MS") or 10000)
    if not (1000 <= watchdog_ms <= 60000):
        watchdog_ms = 10000

    ssid_b = _encode_fixed_str(params.get("WIFI_SSID", ""), 64, "WIFI_SSID")
    pass_b = _encode_fixed_str(params.get("WIFI_PASS", ""), 64, "WIFI_PASS")
    auth_b = _encode_fixed_str(params.get("NODE_AUTH_KEY", ""), 64, "NODE_AUTH_KEY")
    host_b = _encode_fixed_str(params.get("NODE_HOSTNAME", "terranode-node"), 48, "NODE_HOSTNAME")
    sip_b = _encode_fixed_str(params.get("STATIC_IP", "") if use_static else "", 16, "STATIC_IP")
    gw_b = _encode_fixed_str(params.get("GATEWAY_IP", "") if use_static else "", 16, "GATEWAY_IP")
    mask_b = _encode_fixed_str(params.get("SUBNET_MASK", "") if use_static else "", 16, "SUBNET_MASK")

    # Pack payload [28..327] first to compute IEEE CRC32
    payload = struct.pack(
        "<IHHI64s64s64s48s16s16s16s",
        flags,
        server_port,
        0,
        watchdog_ms,
        ssid_b,
        pass_b,
        auth_b,
        host_b,
        sip_b,
        gw_b,
        mask_b,
    )
    cfg_crc32 = zlib.crc32(payload) & 0xFFFFFFFF

    header = struct.pack("<16sIII", CONFIG_MAGIC, CONFIG_BLOCK_VERSION, CONFIG_BLOCK_SIZE, cfg_crc32)
    block = header + payload
    assert len(block) == CONFIG_BLOCK_SIZE
    return block


def unpack_config_block(block: bytes | bytearray) -> Dict[str, Any]:
    """Decode and verify a 328-byte TerraNodeConfigBlock (for diagnostics and unit tests)."""
    if len(block) != CONFIG_BLOCK_SIZE:
        raise ValueError(f"Bloque inválido: {len(block)} bytes (esperado {CONFIG_BLOCK_SIZE})")
    (
        magic,
        version,
        struct_size,
        stored_crc,
        flags,
        server_port,
        _reserved,
        watchdog_ms,
        ssid_b,
        pass_b,
        auth_b,
        host_b,
        sip_b,
        gw_b,
        mask_b,
    ) = struct.unpack(CONFIG_STRUCT_FMT, block)

    if magic != CONFIG_MAGIC:
        raise ValueError("Magic de configuración inválido")
    calc_crc = zlib.crc32(bytes(block[28:])) & 0xFFFFFFFF
    return {
        "version": version,
        "struct_size": struct_size,
        "crc32": stored_crc,
        "crc32_valid": stored_crc == 0 or stored_crc == calc_crc,
        "use_static_ip": bool(flags & FLAG_STATIC_IP),
        "use_tls": bool(flags & FLAG_USE_TLS),
        "server_port": server_port,
        "watchdog_timeout_ms": watchdog_ms,
        "wifi_ssid": ssid_b.split(b"\x00", 1)[0].decode("utf-8", errors="replace"),
        "wifi_pass": pass_b.split(b"\x00", 1)[0].decode("utf-8", errors="replace"),
        "node_auth_key": auth_b.split(b"\x00", 1)[0].decode("utf-8", errors="replace"),
        "node_hostname": host_b.split(b"\x00", 1)[0].decode("utf-8", errors="replace"),
        "static_ip": sip_b.split(b"\x00", 1)[0].decode("ascii", errors="replace"),
        "gateway_ip": gw_b.split(b"\x00", 1)[0].decode("ascii", errors="replace"),
        "subnet_mask": mask_b.split(b"\x00", 1)[0].decode("ascii", errors="replace"),
    }


def patch_esp8266_binary(base_raw: bytes, params: Dict[str, Any]) -> bytes:
    """
    Inject user parameters into a prebuilt universal ESP8266 `.bin` image and
    recalculate both app XOR checksum and eboot `crc8266` cleanly.
    """
    info = inspect_esp8266_binary(base_raw)
    if not info.valid_esp8266:
        raise ValueError(f"Binario base ESP8266 inválido: {info.error}")
    if not info.has_config_block or info.config_offset is None or info.app_checksum_offset is None:
        raise ValueError(
            "El binario base precompilado no contiene el bloque embebido TNCFG_MAGIC_V2!. "
            "Actualiza los binarios base con el workflow de GitHub Actions."
        )

    packed_block = pack_config_block(params)

    buf = bytearray(base_raw)
    # 1. Zero eboot CRC slots (idempotent, matching elf2bin.py)
    struct.pack_into("<II", buf, CRC_SIZE_OFFSET, 0, 0)

    # 2. Patch 328-byte config block in-place
    buf[info.config_offset : info.config_offset + CONFIG_BLOCK_SIZE] = packed_block

    # 3. Recompute trailing 1-byte app XOR checksum (with CRC slots zeroed)
    new_xor = _compute_app_xor(buf, list(info.segments))
    buf[info.app_checksum_offset] = new_xor

    # 4. Recompute and store eboot crc8266 over full patched binary
    new_crc = crc8266(buf)
    struct.pack_into("<II", buf, CRC_SIZE_OFFSET, len(buf), new_crc)

    # 5. Final self-verification before returning
    verified = inspect_esp8266_binary(buf)
    if not (verified.valid_esp8266 and verified.crc_valid and verified.xor_valid and verified.has_config_block):
        raise RuntimeError(
            f"Fallo de auto-verificación tras parchear el binario ESP8266: {verified.error}"
        )

    return bytes(buf)


def build_synthetic_esp8266_binary(params: Optional[Dict[str, Any]] = None) -> bytes:
    """
    Construct a structurally valid ESP8266 eboot+app `.bin` in memory containing
    `TerraNodeConfigBlock` (for pure unit tests without requiring external `.bin` fixtures).
    """
    # 1. Minimal valid 4096-byte eboot image
    eboot = bytearray([0xAA] * EBOOT_SIZE)
    eboot[0:8] = struct.pack("<BBBBI", ESP_IMAGE_MAGIC, 1, 2, 0x40, 0x40100000)
    eboot_seg = b"\x00" * 16
    eboot[8:16] = struct.pack("<II", 0x40100000, len(eboot_seg))
    eboot[16:32] = eboot_seg
    eboot[32:47] = b"\x00" * 15
    eboot[47] = 0xEF

    # 2. Minimal valid app image starting at 4096 with 2 segments (.irom0.text + .rodata)
    cfg_block = pack_config_block(params or {"WIFI_SSID": "", "SERVER_PORT": 3030, "WATCHDOG_TIMEOUT_MS": 10000})
    # Segment 0 (.irom0.text): first 8 bytes are reserved for eboot crcsize/crcval, then padding + config block
    seg0_data = (b"\x00" * 8) + (b"\x90" * 64) + cfg_block + (b"\x55" * 4096)
    seg1_data = b"\x11\x22\x33\x44" * 64

    app = bytearray()
    app += struct.pack("<BBBBI", ESP_IMAGE_MAGIC, 2, 2, 0x40, 0x40100004)
    app += struct.pack("<II", 0x40201010, len(seg0_data))
    app += seg0_data
    app += struct.pack("<II", 0x3FFE8000, len(seg1_data))
    app += seg1_data

    # Pad to 16-byte boundary including 1-byte XOR checksum
    app_len = len(app) + 1
    while app_len & 15:
        app.append(0)
        app_len += 1

    xor_val = 0xEF
    for b in seg0_data:
        xor_val ^= b
    for b in seg1_data:
        xor_val ^= b
    app.append(xor_val & 0xFF)

    full = bytearray(eboot + app)
    struct.pack_into("<II", full, CRC_SIZE_OFFSET, 0, 0)
    crc_val = crc8266(full)
    struct.pack_into("<II", full, CRC_SIZE_OFFSET, len(full), crc_val)
    return bytes(full)
