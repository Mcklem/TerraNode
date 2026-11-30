# TerraNode Prebuilt Universal Firmware Binaries (`prebuilt/`)

This directory stores the universal ESP8266 `.bin` images used by **TerraNode Firmware Studio** to inject user settings (Wi-Fi, static IP or DHCP, `auth_key`, hostname, TCP port, and watchdog) directly in pure Python — with **zero local compiler dependencies** (no `arduino-cli`, Arduino IDE, or PlatformIO required on TerraNode hosts).

## Automatically Managed Files

- `secure_firmata_wifi.bin` — Universal `SecureStandardFirmataWiFi` v2.0.0 binary with the embedded 328-byte `TerraNodeConfigBlock` (`TNCFG_MAGIC_V2!`).
- `standard_firmata_wifi.bin` — Universal `StandardFirmataWiFi` v2.0.0 binary with the embedded 328-byte `TerraNodeConfigBlock` (`TNCFG_MAGIC_V2!`).
- `index.json` — Build metadata, versions, binary offsets, and SHA-256 checksums.

## Automated Workflow (Free GitHub Actions)

These artifacts are built and committed **automatically** by [`.github/workflows/build-firmware.yml`](../../../.github/workflows/build-firmware.yml):

1. Whenever a **`git push`** modifies `iot_hardware/firmware/templates/**`, `scripts/build_prebuilt_firmware.py`, or the workflow itself:
   - GitHub Actions compiles the `.bin` images on a free `ubuntu-latest` runner, verifies integrity (`0xE9`, `TNCFG_MAGIC_V2!`, XOR, CRC8266, and test patch), and **automatically commits and pushes** (`commit_to_repo: true` by default) updated binaries into this directory with `[skip ci]`.
   - On pushes to `main` / `master`, it also updates the `firmware-latest` GitHub Release.
2. Simply run **`git pull`** on your PC or Raspberry Pi and Firmware Studio detects the ready binaries immediately.
3. To trigger a manual rebuild, go to **GitHub → Actions → `Build Prebuilt ESP8266 Firmwares` → Run workflow** (both `commit_to_repo` and `publish_release` are enabled by default).

See [`docs/FIRMWARE_STUDIO.md`](../../../docs/FIRMWARE_STUDIO.md) for the complete technical specification.
