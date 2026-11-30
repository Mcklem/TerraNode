# TerraNode Firmware Studio — Arquitectura Zero-Compiler y Flasheo Web Serial

TerraNode **Firmware Studio** permite configurar, personalizar y grabar firmwares en placas **NodeMCU ESP8266** directamente desde el navegador web (Chrome / Edge) **sin instalar `arduino-cli`, Arduino IDE ni PlatformIO** en el equipo o Raspberry Pi donde se ejecuta TerraNode.

---

## 1. Arquitectura General (Flujo Automático de Extremo a Extremo)

```text
[Cambio en plantillas .ino/.h]
        │  git push
        ▼
[GitHub Actions gratuito (ubuntu-latest)]
  1. Instala arduino-cli + esp8266@3.1.2 + Firmata@2.5.9 (con caché)
  2. Compila firmwares universales (sin credenciales) -> .bin
  3. Valida 0xE9, bloque TNCFG_MAGIC_V2!, XOR, CRC8266 y parcheo de prueba
  4. Auto-commit & push (commit_to_repo=true) -> iot_hardware/firmware/prebuilt/
  5. En main/master o manual -> actualiza Release 'firmware-latest' y Artifact
        │
        │  git pull (o sincronización 1-clic desde GitHub Release)
        ▼
[TerraNode Backend (Python puro — CERO compilador local)]
  PrebuiltPatcherDriver lee iot_hardware/firmware/prebuilt/<template>.bin
  Inyecta Wi-Fi, IP estática/DHCP, auth_key, hostname, puerto y watchdog (< 50 ms)
  Recalcula CRC32 IEEE + XOR app + eboot CRC8266
        │
        │  GET /api/v1/firmware/builds/{id}/binary
        ▼
[Navegador Web (Web Serial + esptool-js)]
  Valida cabecera ESP8266 (0xE9) y rechaza binarios simulados/corruptos
  Sincroniza ROM bootloader -> escribe flash comprimido en 0x00000 -> hard_reset
        │
        ▼
[NodeMCU ESP8266 listo en red con tu configuración]
```

---

## 2. Automatización en GitHub Actions (Cuenta Gratuita)

El workflow [`.github/workflows/build-firmware.yml`](../.github/workflows/build-firmware.yml) está diseñado para funcionar al 100 % en una **cuenta gratuita de GitHub** (repositorios públicos o privados, usando runners estándar `ubuntu-latest`, caché `actions/cache@v4` y el token integrado `GITHUB_TOKEN`).

### Cuándo se ejecuta automáticamente

| Evento | Compila y valida `.bin` | Commit automático a `iot_hardware/firmware/prebuilt/` | Actualiza Release `firmware-latest` | Sube Artifact (90 días) |
| :--- | :---: | :---: | :---: | :---: |
| **`git push`** con cambios en `iot_hardware/firmware/templates/**`, `scripts/build_prebuilt_firmware.py` o el workflow (cualquier rama) | Sí | **Sí (automático)** | Solo en `main` / `master` | Sí |
| **Manual (`workflow_dispatch`)** desde la pestaña *Actions* | Sí | **Sí (`commit_to_repo: true` por defecto)** | **Sí (`publish_release: true` por defecto)** | Sí |

### Protecciones incorporadas en el pipeline

- **Triple protección anti-bucles infinitos:**
  1. Los commits realizados con `secrets.GITHUB_TOKEN` no disparan nuevos workflows en GitHub Actions.
  2. El mensaje de commit incluye `[skip ci]`.
  3. El disparador `on.push.paths` observa `iot_hardware/firmware/templates/**`, nunca `iot_hardware/firmware/prebuilt/**`.
- **Sin commits vacíos ni ruido:** `scripts/build_prebuilt_firmware.py` compara el hash SHA-256 y los metadatos contra el `index.json` previo; si los binarios son idénticos, conserva la fecha original y no genera ningún commit innecesario.
- **Concurrencia segura:** usa `concurrency` por rama y `git pull --rebase` antes de hacer `git push`, evitando conflictos si haces dos `push` seguidos.
- **Resumen visible en cada ejecución:** publica una tabla en el *Job Summary* de GitHub Actions con el tamaño, offset hexadecimal de `TNCFG_MAGIC_V2!` y SHA-256 de cada firmware.

### Requisitos de permisos en GitHub (solo si tienes protección de rama)

- El workflow ya declara `permissions: contents: write`, suficiente en la mayoría de repositorios nuevos/estándar (tanto públicos como privados gratuitos).
- Si alguna vez ves un error `403` al hacer `git push` desde Actions:
  1. Ve a **Settings → Actions → General → Workflow permissions** y selecciona **Read and write permissions**.
  2. Si activaste **Branch Protection Rules** sobre `main`, asegúrate de permitir pushes del actor `github-actions[bot]` (o trabaja en rama feature y haz merge).

---

## 3. Especificación Técnica del Parcheo Binario

Para evitar recompilar C++ en el servidor TerraNode, ambos firmwares v2.0.0 (`SecureStandardFirmataWiFi` y `StandardFirmataWiFi`) definen una estructura empaquetada de **328 bytes** en Flash (`PROGMEM` / `.irom0.text`):

```cpp
struct __attribute__((packed, aligned(4))) TerraNodeConfigBlock {
  char     magic[16];            // "TNCFG_MAGIC_V2!\0"
  uint32_t version;              // 2
  uint32_t struct_size;          // 328
  uint32_t crc32;                // IEEE CRC32 sobre bytes [28..327]
  uint32_t flags;                // bit 0 = USE_STATIC_IP, bit 1 = USE_TLS
  uint16_t server_port;          // ej. 3030
  uint16_t reserved;             // 0
  uint32_t watchdog_timeout_ms;  // ej. 10000
  char     wifi_ssid[64];
  char     wifi_pass[64];
  char     node_auth_key[64];
  char     node_hostname[48];
  char     static_ip[16];
  char     gateway_ip[16];
  char     subnet_mask[16];
};
```

Al pulsar **Generar Binario (.bin)** en Firmware Studio:
1. [`iot_controller/firmware/binary_patcher.py`](../iot_controller/firmware/binary_patcher.py) verifica que el binario base en `iot_hardware/firmware/prebuilt/` tenga cabeceras ESP8266 válidas (`0xE9` en `0x0000` y `0x1000`) y un único bloque `TNCFG_MAGIC_V2!`.
2. Empaqueta los parámetros validados del formulario (las credenciales nunca se guardan en SQLite ni aparecen en los logs) y calcula el **CRC32 IEEE** del bloque.
3. Escribe el bloque en su offset exacto dentro de `.irom0.text`, recalcula el **checksum XOR** de los segmentos de aplicación y actualiza el **CRC8266** (`CRC32-MPEG2`) de `eboot` en los bytes `4112..4119` (idéntico al algoritmo oficial `elf2bin.py` del core ESP8266).
4. En el arranque del NodeMCU, `loadRuntimeConfig()` lee la estructura desde Flash con `memcpy_P` a través de un puntero `volatile` (evitando *constant-folding* de GCC), verifica el CRC32 y levanta `new WiFiServerStream(activeConfig.server_port)`.

> **Garantía anti-falsos positivos:** el backend nunca cae silenciosamente en `MockCompilerDriver`. Si falta el binario base, el build falla explícitamente con `PREBUILT_BINARY_MISSING`, y el grabador web bloquea cualquier archivo que no tenga cabecera ESP8266 real (`0xE9`) o tamaño mínimo válido.

---

## 4. Cómo Grabar un NodeMCU desde la Web

### Flujo habitual (con auto-commit activo)
1. Asegúrate de tener el repositorio actualizado (`git pull`) para contar con los `.bin` generados por GitHub Actions en `iot_hardware/firmware/prebuilt/`.
2. Abre **Firmware Studio** en la interfaz web (`http://localhost:3000/firmware-studio`) desde **Google Chrome** o **Microsoft Edge** (Web Serial API requiere navegador Chromium y contexto seguro `localhost` o HTTPS).
3. Verifica que la plantilla muestre la insignia verde **`Binario Base Listo`**.
4. Configura Wi-Fi, IP estática o DHCP, `NODE_AUTH_KEY`, hostname y puerto, y pulsa **Generar Binario (.bin)**.
5. Conecta el NodeMCU por USB (asegúrate de tener el driver CP2102 o CH340 instalado en tu sistema operativo y ningún Monitor Serie abierto en ese puerto).
6. En la pestaña **Grabación Directa en Placa (Web Serial)**, pulsa **Conectar y Grabar Firmware Real** y selecciona el puerto COM/ttyUSB.
   - `esptool-js` sincronizará automáticamente el bootloader ROM mediante DTR/RTS, borrará los sectores necesarios, escribirá la imagen comprimida en `0x00000` mostrando el progreso real y enviará un pulso atómico de reinicio hardware (`DTR=0, RTS=1→0` vía Web Serial `port.setSignals`) para arrancar directamente el nuevo firmware sin necesidad de pulsar el botón físico `RST`.
   - *(Opcional)* Activa **Borrado completo de flash (`eraseAll`)** si quieres limpiar configuraciones Wi-Fi antiguas guardadas por sketches anteriores.

### Métodos alternativos para obtener binarios base (sin `git pull`)
Desde el panel **Gestionar Binarios Base** en el catálogo de Firmware Studio puedes:
- **Sincronizar desde GitHub Releases (1 clic):** introduce `propietario/repositorio` y la etiqueta `firmware-latest` (requiere repositorio público).
- **Subir `.bin` manualmente:** descarga el artifact `terranode-prebuilt-firmwares` desde GitHub Actions y súbelo desde la web (`POST /api/v1/firmware/prebuilt/{template_id}/upload`).

---

## 5. Endpoints REST de Gestión de Binarios Base

- `GET /api/v1/firmware/prebuilt` — Devuelve estado de cada plantilla, validez de CRC8266, tamaño, offset y confirmación `requires_local_compiler: false`.
- `POST /api/v1/firmware/prebuilt/{template_id}/upload` — Sube y valida un `.bin` universal (`Content-Type: application/octet-stream`, máximo 2 MB).
- `POST /api/v1/firmware/prebuilt/sync` — Descarga y verifica binarios desde un GitHub Release (`github.com` / `*.githubusercontent.com`).
