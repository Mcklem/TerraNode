# TerraNode Firmware Studio — Zero-Compiler Architecture & Web Serial Flashing

TerraNode **Firmware Studio** lets you configure, customize, and flash firmware onto **NodeMCU ESP8266** boards directly from a web browser (Chrome / Edge / Brave) **without installing `arduino-cli`, Arduino IDE, or PlatformIO** on the PC or Raspberry Pi running TerraNode.

---

## 1. End-to-End Architecture

```text
[Change in .ino / .h templates]
        │  git push
        ▼
[Free GitHub Actions (ubuntu-latest)]
  1. Installs arduino-cli + esp8266@3.1.2 + Firmata@2.5.9 (cached)
  2. Compiles universal credential-free firmwares -> .bin
  3. Validates 0xE9 headers, TNCFG_MAGIC_V2! block, XOR, CRC8266 & patch test
  4. Auto-commit & push (commit_to_repo=true) -> iot_hardware/firmware/prebuilt/
  5. On main/master or manual run -> updates 'firmware-latest' Release & Artifact
        │
        │  git pull (or 1-click sync from GitHub Release)
        ▼
[TerraNode Backend (Pure Python — ZERO local compiler)]
  PrebuiltPatcherDriver reads iot_hardware/firmware/prebuilt/<template>.bin
  Injects Wi-Fi, static IP/DHCP, auth_key, hostname, port & watchdog (< 50 ms)
  Recomputes IEEE CRC32 + app XOR checksum + eboot CRC8266
        │
        │  GET /api/v1/firmware/builds/{id}/binary
        ▼
[Web Browser (Web Serial + esptool-js)]
  Validates real ESP8266 header (0xE9) and rejects mock/corrupted files
  Syncs ROM bootloader -> flashes compressed image at 0x00000 -> hardResetEsp8266
        │
        ▼
[NodeMCU ESP8266 online with your configuration]
```

---

## 2. GitHub Actions Automation (Free Tier)

The workflow [`.github/workflows/build-firmware.yml`](../.github/workflows/build-firmware.yml) is built to run 100% on a **free GitHub account** (public or private repos, standard `ubuntu-latest` runners, `actions/cache@v4`, and the built-in `GITHUB_TOKEN`).

### Automatic Triggers

| Event | Compiles & validates `.bin` | Auto-commits to `iot_hardware/firmware/prebuilt/` | Updates `firmware-latest` Release | Uploads Artifact (90 days) |
| :--- | :---: | :---: | :---: | :---: |
| **`git push`** modifying `iot_hardware/firmware/templates/**`, `scripts/build_prebuilt_firmware.py`, or the workflow (any branch) | Yes | **Yes (automatic)** | Only on `main` / `master` | Yes |
| **Manual (`workflow_dispatch`)** from the *Actions* tab | Yes | **Yes (`commit_to_repo: true` default)** | **Yes (`publish_release: true` default)** | Yes |

### Built-in Pipeline Safeguards

- **Triple infinite-loop protection:**
  1. Commits authored with `secrets.GITHUB_TOKEN` do not trigger subsequent GitHub Actions workflows.
  2. Commit messages include `[skip ci]`.
  3. `on.push.paths` watches `iot_hardware/firmware/templates/**`, never `iot_hardware/firmware/prebuilt/**`.
- **No noisy empty commits:** `scripts/build_prebuilt_firmware.py` compares SHA-256 hashes and metadata against the prior `index.json`; identical binaries preserve the original timestamp and skip committing.
- **Concurrency safety:** Uses per-branch `concurrency` and `git pull --rebase` before pushing.
- **Job Summary visibility:** Publishes a summary table showing binary size, hexadecimal offset of `TNCFG_MAGIC_V2!`, and SHA-256 for each firmware.

### GitHub Permissions (Only Needed for Protected Branches)

- The workflow declares `permissions: contents: write`, which works out of the box on standard repositories.
- If you encounter a `403` error during `git push` from Actions:
  1. Go to **Settings → Actions → General → Workflow permissions** and enable **Read and write permissions**.
  2. If **Branch Protection Rules** are enabled on `main`, allow pushes from `github-actions[bot]` (or work in a feature branch and merge).

---

## 3. Binary Patching Specification

To avoid C++ compilation on the TerraNode host, both v2.0.0 firmwares (`SecureStandardFirmataWiFi` and `StandardFirmataWiFi`) embed a packed **328-byte** struct in Flash (`PROGMEM` / `.irom0.text`):

```cpp
struct __attribute__((packed, aligned(4))) TerraNodeConfigBlock {
  char     magic[16];            // "TNCFG_MAGIC_V2!\0"
  uint32_t version;              // 2
  uint32_t struct_size;          // 328
  uint32_t crc32;                // IEEE CRC32 over bytes [28..327]
  uint32_t flags;                // bit 0 = USE_STATIC_IP, bit 1 = USE_TLS
  uint16_t server_port;          // e.g. 3030
  uint16_t reserved;             // 0
  uint32_t watchdog_timeout_ms;  // e.g. 10000
  char     wifi_ssid[64];
  char     wifi_pass[64];
  char     node_auth_key[64];
  char     node_hostname[48];
  char     static_ip[16];
  char     gateway_ip[16];
  char     subnet_mask[16];
};
```

When clicking **Generate Binary (.bin)** in Firmware Studio:
1. [`iot_controller/firmware/binary_patcher.py`](../iot_controller/firmware/binary_patcher.py) verifies that the base binary under `iot_hardware/firmware/prebuilt/` has valid ESP8266 headers (`0xE9` at `0x0000` and `0x1000`) and a single `TNCFG_MAGIC_V2!` block.
2. Packs validated form parameters (credentials are never stored in SQLite or emitted in logs) and computes the **IEEE CRC32** of the config block.
3. Writes the block at its exact `.irom0.text` offset, recalculates the application segment **XOR checksum**, and updates the `eboot` **CRC8266** (`CRC32-MPEG2`) at bytes `4112..4119` (matching ESP8266 Arduino core's `elf2bin.py`).
4. On boot, `loadRuntimeConfig()` reads the block from Flash using `memcpy_P` via a `volatile` pointer (preventing GCC constant-folding), verifies the CRC32, and starts `new WiFiServerStream(activeConfig.server_port)`.

> **Anti-false-positive guarantee:** The backend never silently falls back to `MockCompilerDriver`. Missing base binaries fail explicitly with `PREBUILT_BINARY_MISSING`, and the web flasher blocks any file lacking a real ESP8266 header (`0xE9`) or valid minimum size.

### Official Templates (`v2.0.0`, `esp8266:esp8266:nodemcuv2`)

| Template (`template_id`) | Security & Features | Configurable Parameters |
| :--- | :--- | :--- |
| **`secure_firmata_wifi`** *(Recommended)* | Sysex authentication (`0x7E`/`0x7F`), fail-safe watchdog with zombie socket eviction, bidirectional heartbeat (`0x7A`/`0x7B`), Wi-Fi auto-healing, and 15-minute physical Hard Stop (`INPUT_PULLUP` on reset). | `WIFI_SSID`, `WIFI_PASS`, `NODE_AUTH_KEY`, `NODE_HOSTNAME`, `USE_STATIC_IP` (`STATIC_IP`, `GATEWAY_IP`, `SUBNET_MASK`), `SERVER_PORT` (`3030`), `WATCHDOG_TIMEOUT_MS` (`10000`), `USE_TLS_SECURITY` (`0` recommended for ESP8266). |
| **`standard_firmata_wifi`** *(Legacy)* | Standard Firmata over Wi-Fi TCP without Sysex authentication, with automatic Wi-Fi/TCP recovery. | `WIFI_SSID`, `WIFI_PASS`, `SERVER_PORT` (`3030`), `USE_STATIC_IP` (`STATIC_IP`, `GATEWAY_IP`, `SUBNET_MASK`). |

---

## 4. Flashing a NodeMCU from the Browser

### Standard Workflow (with Auto-Commit Enabled)
1. Ensure your local repository is up to date (`git pull`) so `iot_hardware/firmware/prebuilt/` contains the latest `.bin` files built by GitHub Actions.
2. Open **Firmware Studio** (`http://localhost:3000/firmware-studio`) in **Google Chrome**, **Microsoft Edge**, or **Brave** (Web Serial API requires Chromium plus a secure context: `localhost` or HTTPS).
3. Confirm the template shows the green **Base Binary Ready** badge.
4. Configure 2.4 GHz Wi-Fi, static IP or DHCP, `NODE_AUTH_KEY`, hostname, and port, then click **Generate Binary (.bin)**.
5. Connect the NodeMCU via USB (make sure the **CP2102** or **CH340** driver is installed and no Serial Monitor is holding the port).
6. In the **Web Serial Direct Flashing** tab, click **Connect & Flash** and pick the COM/`ttyUSB` port.
   - `esptool-js` syncs the ROM bootloader via DTR/RTS, erases required sectors, and flashes the compressed image at `0x00000` with live progress.
   - Upon completion, [`WebSerialFlasher.tsx`](../iot_web/components/firmware-studio/WebSerialFlasher.tsx) runs `hardResetEsp8266(port)` with atomic Web Serial signal transitions (`port.setSignals`) to exit the RAM bootloader stub and boot the new firmware cleanly without pressing the physical `RST` button:
     1. Stable initial state: `DTR=LOW, RTS=LOW` (50 ms)
     2. Reset pulse (keeping `GPIO0=HIGH`): `DTR=LOW, RTS=HIGH` (150 ms)
     3. Reset release: `DTR=LOW, RTS=LOW` (100 ms)
   - *(Optional)* Enable **Erase full flash (`eraseAll`)** to clear stale Wi-Fi credentials left by previous sketches.

### Alternative Ways to Fetch Base Binaries (Without `git pull`)
From the **Manage Prebuilt Binaries** panel in Firmware Studio you can:
- **Sync from GitHub Releases (1 click):** Enter `owner/repo` and tag `firmware-latest` (public repositories).
- **Upload `.bin` manually:** Download the `terranode-prebuilt-firmwares` artifact from GitHub Actions and upload it via the UI (`POST /api/v1/firmware/prebuilt/{template_id}/upload`).

---

## 5. Firmware Studio REST Endpoints

### Prebuilt Base Binary Management
- `GET /api/v1/firmware/prebuilt` — Status of each template's prebuilt binary, CRC8266 validity, size, config offset, and `requires_local_compiler: false`.
- `POST /api/v1/firmware/prebuilt/{template_id}/upload` — Uploads and validates a universal `.bin` (`Content-Type: application/octet-stream`, max 2 MB).
- `POST /api/v1/firmware/prebuilt/sync` — Downloads and verifies binaries from a GitHub Release (`github.com` / `*.githubusercontent.com`).

### Catalog, Generation, Patching & Downloads
- `GET /api/v1/firmware/templates` — Lists available firmware templates with their prebuilt status.
- `GET /api/v1/firmware/templates/{template_id}` — Full manifest (`manifest.json`), template docs, and prebuilt metadata.
- `POST /api/v1/firmware/templates/{template_id}/validate` — Validates form parameters against the template manifest.
- `POST /api/v1/firmware/templates/{template_id}/generate` — Generates configured sources inside an isolated UUIDv4 workspace and records the build.
- `POST /api/v1/firmware/builds/{build_id}/compile` — Patches the universal base binary (credentials are never saved to SQLite or logs).
- `GET /api/v1/firmware/builds/{build_id}` — Returns build status and redacted compiler/patcher output.
- `GET /api/v1/firmware/builds/{build_id}/binary` — Downloads the personalized `.bin` image ready for flashing.
- `GET /api/v1/firmware/builds/{build_id}/source` — Downloads the configured C++ sources as a `.zip` archive.
- `GET /api/v1/firmware/history` — Paginated build history (`limit`, `offset`) from `controller.db`.

---

## 6. Troubleshooting

| Symptom | Likely Cause | Fix |
| :--- | :--- | :--- |
| Browser reports Web Serial unsupported | Using Firefox/Safari or accessing via plain HTTP over a non-localhost IP. | Use Chrome, Edge, or Brave on `http://localhost:3000` or over HTTPS. |
| No COM / `ttyUSB` port appears | Missing USB-UART driver or charge-only USB cable. | Install **CH340** or **CP2102** drivers and use a data-capable USB cable. |
| Failed to open serial port | Another app (Arduino IDE, PuTTY, PlatformIO) holds the port open. | Close any active serial monitor and retry. |
| `PREBUILT_BINARY_MISSING` error | `.bin` files missing under `iot_hardware/firmware/prebuilt/`. | Run `git pull`, sync from GitHub Releases, or upload the artifact manually. |
| Board does not join Wi-Fi after flashing | 5 GHz SSID or stale flash Wi-Fi data. | Confirm you entered a **2.4 GHz** SSID and re-flash with **Erase full flash (`eraseAll`)** checked. |
