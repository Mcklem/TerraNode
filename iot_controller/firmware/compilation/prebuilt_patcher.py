"""
Compiler-free firmware builder: patches validated user parameters directly into
prebuilt universal ESP8266 `.bin` images (compiled in GitHub Actions CI).

Zero local dependency on `arduino-cli`, Arduino IDE, PlatformIO, or GCC.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from firmware.binary_patcher import (
    CONFIG_BLOCK_VERSION,
    inspect_esp8266_binary,
    patch_esp8266_binary,
    unpack_config_block,
)
from firmware.compilation.base import BaseCompilerDriver, BuildResult
from firmware.manifest import FirmwareManifest
from utils.logging import get_logger


def _redact_secrets(text: str, secrets: Optional[List[str]]) -> str:
    if not secrets or not text:
        return text
    clean = text
    for secret in secrets:
        if secret and len(secret) >= 4:
            clean = clean.replace(secret, "[REDACTED]")
    return clean


class PrebuiltPatcherDriver(BaseCompilerDriver):
    """
    Zero-compiler driver that injects user WiFi/IP/Auth/Port parameters directly
    into an official prebuilt universal `.bin` stored in `iot_hardware/firmware/prebuilt/`.
    """

    def __init__(self, prebuilt_dir: Optional[str] = None):
        self._logger = get_logger("PrebuiltPatcherDriver")
        if prebuilt_dir:
            self.prebuilt_dir = os.path.abspath(prebuilt_dir)
        else:
            base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            parent_dir = os.path.dirname(base_dir)
            self.prebuilt_dir = os.path.join(
                parent_dir, "iot_hardware", "firmware", "prebuilt"
            )
        os.makedirs(self.prebuilt_dir, exist_ok=True)

    def get_prebuilt_path(self, template_id: str) -> str:
        safe_id = os.path.basename(template_id)
        return os.path.join(self.prebuilt_dir, f"{safe_id}.bin")

    def get_index_path(self) -> str:
        return os.path.join(self.prebuilt_dir, "index.json")

    def inspect_prebuilt(self, template_id: str) -> Dict[str, Any]:
        """Inspect local prebuilt base `.bin` status for a given template."""
        bin_path = self.get_prebuilt_path(template_id)
        if not os.path.isfile(bin_path):
            return {
                "template_id": template_id,
                "available": False,
                "filename": f"{template_id}.bin",
                "size_bytes": None,
                "sha256": None,
                "config_offset": None,
                "valid": False,
                "error": "Binario base precompilado aún no descargado en iot_hardware/firmware/prebuilt/.",
            }

        raw = open(bin_path, "rb").read()
        info = inspect_esp8266_binary(raw)
        sha256 = hashlib.sha256(raw).hexdigest()
        ready = bool(info.valid_esp8266 and info.has_config_block and info.crc_valid)
        return {
            "template_id": template_id,
            "available": ready,
            "filename": os.path.basename(bin_path),
            "size_bytes": len(raw),
            "sha256": sha256,
            "config_offset": info.config_offset,
            "crc_valid": info.crc_valid,
            "valid": ready,
            "error": None if ready else (info.error or "Binario base inválido o sin bloque TNCFG_MAGIC_V2!."),
        }

    def save_prebuilt_binary(
        self,
        template_id: str,
        raw_bytes: bytes,
        manifest: Optional[FirmwareManifest] = None,
    ) -> Dict[str, Any]:
        """Validate and atomically install a prebuilt universal ESP8266 `.bin`."""
        info = inspect_esp8266_binary(raw_bytes)
        if not info.valid_esp8266:
            raise ValueError(f"El archivo subido no es un binario ESP8266 válido: {info.error}")
        if not info.has_config_block or info.config_offset is None:
            raise ValueError(
                "El binario ESP8266 no contiene el bloque de configuración inyectable TNCFG_MAGIC_V2!. "
                "Asegúrate de usar el binario generado por el workflow 'Build Prebuilt ESP8266 Firmwares'."
            )
        if not info.crc_valid:
            raise ValueError("El checksum CRC8266 del binario base no es válido (archivo corrupto).")

        dest_path = self.get_prebuilt_path(template_id)
        tmp_path = f"{dest_path}.tmp"
        with open(tmp_path, "wb") as f:
            f.write(raw_bytes)
        os.replace(tmp_path, dest_path)

        # Update index.json metadata
        idx_path = self.get_index_path()
        index_data: Dict[str, Any] = {"schema_version": 2, "templates": {}}
        if os.path.isfile(idx_path):
            try:
                with open(idx_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    index_data = loaded
            except Exception:
                pass
        index_data.setdefault("templates", {})
        sha256 = hashlib.sha256(raw_bytes).hexdigest()
        index_data["updated_at"] = datetime.now(timezone.utc).isoformat()
        index_data["templates"][template_id] = {
            "template_id": template_id,
            "version": manifest.version if manifest else "2.0.0",
            "fqbn": manifest.board.fqbn if manifest else "esp8266:esp8266:nodemcuv2",
            "filename": os.path.basename(dest_path),
            "size_bytes": len(raw_bytes),
            "sha256": sha256,
            "config_offset": info.config_offset,
            "config_version": CONFIG_BLOCK_VERSION,
        }
        with open(idx_path, "w", encoding="utf-8") as f:
            json.dump(index_data, f, indent=2)

        return self.inspect_prebuilt(template_id)

    async def compile(
        self,
        workspace_dir: str,
        sketch_path: str,
        manifest: FirmwareManifest,
        secrets_to_redact: Optional[List[str]] = None,
        parameters: Optional[Dict[str, Any]] = None,
    ) -> BuildResult:
        """Patch user parameters into the prebuilt universal ESP8266 `.bin` (zero local compiler)."""
        base_path = self.get_prebuilt_path(manifest.id)
        if not os.path.isfile(base_path):
            msg = (
                f"No se encontró el binario base precompilado para '{manifest.id}' ({base_path}).\n"
                f"TerraNode no requiere Arduino CLI ni compiladores locales: ejecuta el workflow gratuito "
                f"de GitHub Actions (.github/workflows/build-firmware.yml) y sincroniza o sube el archivo "
                f"'{manifest.id}.bin' desde la sección 'Binarios Base' de Firmware Studio."
            )
            return BuildResult(
                success=False,
                compiler_output=msg,
                error="PREBUILT_BINARY_MISSING",
            )

        if not parameters:
            return BuildResult(
                success=False,
                compiler_output="Los parámetros de configuración ya expiraron de memoria. Genera una nueva configuración desde el formulario.",
                error="PARAMETERS_EXPIRED",
            )

        try:
            with open(base_path, "rb") as f:
                base_raw = f.read()

            base_info = inspect_esp8266_binary(base_raw)
            patched_raw = patch_esp8266_binary(base_raw, parameters)
            patched_info = inspect_esp8266_binary(patched_raw)
            assert patched_info.config_offset is not None
            decoded = unpack_config_block(
                patched_raw[patched_info.config_offset : patched_info.config_offset + 328]
            )

            sketch_name = os.path.splitext(os.path.basename(sketch_path))[0]
            binary_filename = f"{sketch_name}.ino.bin"
            binary_path = os.path.join(workspace_dir, binary_filename)
            with open(binary_path, "wb") as f:
                f.write(patched_raw)

            sha256 = hashlib.sha256(patched_raw).hexdigest()
            net_summary = (
                f"IP estática {decoded['static_ip']} (GW {decoded['gateway_ip']}, MASK {decoded['subnet_mask']})"
                if decoded["use_static_ip"]
                else "DHCP automático"
            )
            output = (
                f"[TerraNode Zero-Compiler Binary Patcher v2]\n"
                f"Base precompilada : {os.path.basename(base_path)} ({len(base_raw):,} bytes)\n"
                f"Placa destino     : {manifest.board.fqbn} (eboot + {base_info.segment_count} segmentos)\n"
                f"Bloque config     : offset 0x{patched_info.config_offset:06X} (328 bytes, CRC32=0x{decoded['crc32']:08X})\n"
                f"Red configurada   : SSID='{decoded['wifi_ssid']}' | {net_summary} | Puerto TCP={decoded['server_port']}\n"
                f"Watchdog fail-safe: {decoded['watchdog_timeout_ms']} ms | Hostname='{decoded['node_hostname']}'\n"
                f"Integridad ESP8266: XOR={'OK' if patched_info.xor_valid else 'ERR'} | eboot CRC8266={'OK' if patched_info.crc_valid else 'ERR'}\n"
                f"Binario generado  : {binary_filename} ({len(patched_raw):,} bytes)\n"
                f"SHA256            : {sha256}\n"
                f"Listo para grabación directa por Web Serial (esptool-js) o descarga."
            )
            output = _redact_secrets(output, secrets_to_redact)

            return BuildResult(
                success=True,
                compiler_output=output,
                binary_path=binary_path,
                binary_filename=binary_filename,
                binary_size_bytes=len(patched_raw),
                checksum_sha256=sha256,
            )
        except Exception as exc:
            self._logger.error(f"Error patching prebuilt binary for '{manifest.id}': {exc}")
            return BuildResult(
                success=False,
                compiler_output=f"Error al inyectar configuración en el binario base: {exc}",
                error=str(exc),
            )
