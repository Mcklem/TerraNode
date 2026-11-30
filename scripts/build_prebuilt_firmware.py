"""
CI build script (runs inside GitHub Actions on ubuntu-latest — NOT required on TerraNode hosts).

Compiles every ESP8266 firmware template in `iot_hardware/firmware/templates/` with neutral
placeholders into a universal prebuilt `.bin` image in `iot_hardware/firmware/prebuilt/`,
verifies the embedded `TNCFG_MAGIC_V2!` binary configuration block and ESP8266 eboot CRC,
runs an in-memory round-trip patch test, and writes `iot_hardware/firmware/prebuilt/index.json`.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "iot_controller"))

from firmware.binary_patcher import (  # noqa: E402
    CONFIG_BLOCK_VERSION,
    inspect_esp8266_binary,
    patch_esp8266_binary,
)
from firmware.catalog import FirmwareCatalog  # noqa: E402
from firmware.engine import TemplateEngine  # noqa: E402

PREBUILT_DIR = REPO_ROOT / "iot_hardware" / "firmware" / "prebuilt"


def neutral_params_for_manifest(manifest) -> dict:
    """Build neutral placeholder parameters so universal prebuilt .bin files contain zero secrets."""
    params = {}
    for p in manifest.parameters:
        pid = p.id
        if pid in ("WIFI_SSID", "WIFI_PASS", "NODE_AUTH_KEY", "STATIC_IP", "GATEWAY_IP", "SUBNET_MASK"):
            params[pid] = ""
        elif pid == "USE_STATIC_IP":
            params[pid] = "0"
        elif pid == "USE_TLS_SECURITY":
            params[pid] = "0"
        elif pid == "SERVER_PORT":
            params[pid] = 3030
        elif pid == "WATCHDOG_TIMEOUT_MS":
            params[pid] = 10000
        elif pid == "NODE_HOSTNAME":
            params[pid] = "terranode-node"
        elif p.default is not None:
            params[pid] = p.default
        else:
            params[pid] = ""
    return params


def compile_template(cli_bin: str, catalog: FirmwareCatalog, manifest) -> dict:
    tmpl_dir = catalog.get_template_dir(manifest.id)
    if not tmpl_dir:
        raise RuntimeError(f"Template directory not found for {manifest.id}")

    engine = TemplateEngine()
    neutral_params = neutral_params_for_manifest(manifest)

    with tempfile.TemporaryDirectory(prefix=f"tn_build_{manifest.id}_") as tmp:
        tmp_path = Path(tmp)
        # Find primary .ino name to satisfy Arduino sketch folder rule
        ino_files = list(Path(tmpl_dir).glob("*.ino"))
        if not ino_files:
            raise RuntimeError(f"No .ino file found in {tmpl_dir}")
        sketch_name = ino_files[0].stem
        sketch_dir = tmp_path / sketch_name
        out_dir = tmp_path / "out"
        out_dir.mkdir(parents=True, exist_ok=True)

        engine.generate(tmpl_dir, neutral_params, str(sketch_dir))

        cmd = [
            cli_bin,
            "compile",
            "--fqbn",
            manifest.board.fqbn,
            "--output-dir",
            str(out_dir),
            str(sketch_dir),
        ]
        print(f"==> Compiling {manifest.id} v{manifest.version} ({manifest.board.fqbn})...")
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            print(proc.stdout)
            print(proc.stderr, file=sys.stderr)
            raise RuntimeError(f"Compilation failed for {manifest.id} (exit {proc.returncode})")

        bin_candidates = [
            f for f in out_dir.iterdir()
            if f.is_file() and f.name.endswith(".ino.bin")
        ]
        if not bin_candidates:
            bin_candidates = [f for f in out_dir.iterdir() if f.is_file() and f.suffix == ".bin"]
        if not bin_candidates:
            raise RuntimeError(f"No .bin artifact produced in {out_dir}")

        src_bin = bin_candidates[0]
        raw_bytes = src_bin.read_bytes()

        # Verify ESP8266 eboot + app header + CRC + embedded TerraNodeConfigBlock
        info = inspect_esp8266_binary(raw_bytes)
        if not info.valid_esp8266:
            raise RuntimeError(f"Compiled binary for {manifest.id} failed ESP8266 validation: {info.error}")
        if not info.has_config_block or info.config_offset is None:
            raise RuntimeError(f"Compiled binary for {manifest.id} is missing TNCFG_MAGIC_V2! block!")

        # Smoke-test in-memory binary patching & verify resulting image integrity
        patched = patch_esp8266_binary(
            raw_bytes,
            {
                "WIFI_SSID": "CI_SmokeTest_WiFi",
                "WIFI_PASS": "CI_SmokeTest_Pass123",
                "NODE_AUTH_KEY": "ci_smoke_auth_key_3030",
                "NODE_HOSTNAME": "ci-smoke-node",
                "USE_STATIC_IP": "1",
                "STATIC_IP": "192.168.1.107",
                "GATEWAY_IP": "192.168.1.1",
                "SUBNET_MASK": "255.255.255.0",
                "SERVER_PORT": 3030,
                "WATCHDOG_TIMEOUT_MS": 10000,
                "USE_TLS_SECURITY": "0",
            },
        )
        patched_info = inspect_esp8266_binary(patched)
        if not patched_info.valid_esp8266 or not patched_info.crc_valid:
            raise RuntimeError(f"Patched binary smoke-test failed for {manifest.id}: {patched_info.error}")

        PREBUILT_DIR.mkdir(parents=True, exist_ok=True)
        dest_filename = f"{manifest.id}.bin"
        dest_path = PREBUILT_DIR / dest_filename
        dest_path.write_bytes(raw_bytes)

        sha256 = hashlib.sha256(raw_bytes).hexdigest()
        print(
            f"    OK: {dest_filename} ({len(raw_bytes):,} bytes, "
            f"config_offset=0x{info.config_offset:X}, sha256={sha256[:16]}...)"
        )
        return {
            "template_id": manifest.id,
            "version": manifest.version,
            "fqbn": manifest.board.fqbn,
            "filename": dest_filename,
            "size_bytes": len(raw_bytes),
            "sha256": sha256,
            "config_offset": info.config_offset,
            "config_version": CONFIG_BLOCK_VERSION,
        }


def main() -> int:
    cli_bin = os.environ.get("ARDUINO_CLI_PATH") or shutil.which("arduino-cli")
    if not cli_bin:
        print("ERROR: arduino-cli not found in PATH (this script is intended for GitHub Actions CI).", file=sys.stderr)
        return 1

    catalog = FirmwareCatalog(str(REPO_ROOT / "iot_hardware" / "firmware" / "templates"))
    manifests = catalog.list_manifests()
    if not manifests:
        print("ERROR: No firmware templates discovered.", file=sys.stderr)
        return 1

    index_data = {
        "schema_version": 2,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "templates": {},
    }

    for manifest in manifests:
        entry = compile_template(cli_bin, catalog, manifest)
        index_data["templates"][manifest.id] = entry

    index_path = PREBUILT_DIR / "index.json"
    existing_templates = None
    existing_generated_at = None
    if index_path.is_file():
        try:
            prev = json.loads(index_path.read_text(encoding="utf-8"))
            existing_templates = prev.get("templates")
            existing_generated_at = prev.get("generated_at")
        except Exception:
            pass

    if existing_templates == index_data["templates"] and existing_generated_at:
        # Preserve timestamp when compiled binaries are bit-for-bit identical (avoids noisy commits)
        index_data["generated_at"] = existing_generated_at

    index_path.write_text(json.dumps(index_data, indent=2) + "\n", encoding="utf-8")
    print(f"==> Wrote prebuilt index: {index_path}")

    # Publish a human-readable build table in GitHub Actions Job Summary when running in CI
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        lines = [
            "## TerraNode Prebuilt ESP8266 Universal Firmwares",
            "",
            "| Plantilla | Versión | FQBN | Tamaño | Offset `TNCFG_MAGIC_V2!` | SHA-256 |",
            "| :--- | :--- | :--- | ---: | :--- | :--- |",
        ]
        for entry in index_data["templates"].values():
            lines.append(
                f"| `{entry['template_id']}` | `{entry['version']}` | `{entry['fqbn']}` "
                f"| {entry['size_bytes']:,} B | `0x{entry['config_offset']:06X}` | `{entry['sha256'][:16]}…` |"
            )
        lines.append("")
        lines.append("Verificados: cabecera `0xE9`, bloque embebido de 328 bytes, checksum XOR, CRC8266 y prueba de parcheo.")
        with open(summary_path, "a", encoding="utf-8") as sf:
            sf.write("\n".join(lines) + "\n")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
