# Binarios Universales Precompilados de TerraNode (`prebuilt/`)

Este directorio almacena las imágenes `.bin` universales de ESP8266 que utiliza **TerraNode Firmware Studio** para inyectar la configuración del usuario (Wi-Fi, IP estática o DHCP, `auth_key`, hostname, puerto TCP y watchdog) directamente en Python puro — con **cero dependencias de compiladores locales** (no se requiere `arduino-cli`, Arduino IDE ni PlatformIO en los equipos donde corre TerraNode).

## Archivos gestionados automáticamente

- `secure_firmata_wifi.bin` — Firmware universal `SecureStandardFirmataWiFi` v2.0.0 con el bloque embebido `TerraNodeConfigBlock` de 328 bytes (`TNCFG_MAGIC_V2!`).
- `standard_firmata_wifi.bin` — Firmware universal `StandardFirmataWiFi` v2.0.0 con el bloque embebido `TerraNodeConfigBlock` de 328 bytes (`TNCFG_MAGIC_V2!`).
- `index.json` — Metadatos de compilación, versiones, offsets y hashes SHA-256.

## Flujo automático (GitHub Actions gratuito)

Estos archivos se generan y se guardan **automáticamente** mediante el workflow [`.github/workflows/build-firmware.yml`](../../../.github/workflows/build-firmware.yml):

1. Al hacer **`git push`** con cambios en `iot_hardware/firmware/templates/**`, `scripts/build_prebuilt_firmware.py` o el propio workflow:
   - GitHub Actions compila los `.bin` en un runner gratuito `ubuntu-latest`, valida su integridad y **hace commit y push automáticamente** (`commit_to_repo` activo por defecto) de los binarios actualizados en este directorio con `[skip ci]`.
   - En pushes a `main`/`master`, también actualiza automáticamente el GitHub Release `firmware-latest`.
2. Solo tienes que hacer **`git pull`** en tu equipo o Raspberry Pi y Firmware Studio detectará los binarios al instante.
3. Si necesitas forzar una recompilación manual, ve a **GitHub → Actions → `Build Prebuilt ESP8266 Firmwares` → Run workflow** (tanto `commit_to_repo` como `publish_release` vienen activados por defecto).

Consulta la documentación técnica completa en [`docs/FIRMWARE_STUDIO.md`](../../../docs/FIRMWARE_STUDIO.md).
