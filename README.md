# 🌿 TerraNode

**TerraNode** is a modular distributed IoT control, telemetry, and hardware automation platform built to run on a **Raspberry Pi or PC**, managing **NodeMCU ESP8266** Wi-Fi nodes, read-only **BMS battery banks**, and AI agents via **MCP**.

---

## Overview

- **Distributed IoT Controller (`iot_controller`)**: Asynchronous Python 3 + FastAPI backend orchestrating hardware nodes (`SecureStandardFirmataWiFi` / `StandardFirmataWiFi`), sensors (`LDR`, `BMP180`, `SoilMoisture`), and actuators (`Relay`, `Servo`, `LED`) with automatic reconnection, SQLite WAL + Alembic persistence, and simulation mode (`--mock`).
- **Automation & Tri-State Control**: Edge-triggered rule engine with hysteresis (`RuleEngine`), calendar/interval/cron scheduler (`TimeScheduler`), multi-channel alerts (Telegram, SMTP Email, Webhooks), and *Live Commands* with manual overrides (`AUTO` / `MANUAL_ON` / `MANUAL_OFF` / `MANUAL_VALUE`) persisted in SQLite.
- **Web Dashboard & System Manager (`iot_web`)**: Modern Next.js interface for live device control, historical telemetry, and visual `system.yaml` editing with multi-level validation, diffs, automatic secret isolation into `.env`, backups/rollback, and hot-reload.
- **Firmware Studio (Zero-Compiler)**: Configure and flash ESP8266 boards directly from the browser (Web Serial + `esptool-js`) by patching universal binaries precompiled in GitHub Actions — no local `arduino-cli` or Arduino IDE required.
- **Battery / BMS Monitoring (Read-Only)**: Multi-provider architecture (`ecoworthy_ble` over Bluetooth LE, generic `http_json`, and `mock`) integrated with automation rules and cell-level history.
- **MCP Server for AI Agents**: Native Model Context Protocol integration (embedded SSE at `/mcp` or standalone `stdio`) protected by cyber-physical safety guardrails.

---

## Prerequisites

- **Python 3.10+**
- **Node.js 18+** (`npm` or `pnpm`) for the web dashboard
- **Git**
- *(Optional)* **NodeMCU ESP8266** — not required to run or test the platform thanks to `--mock` mode
- *(Optional)* **Google Chrome, Microsoft Edge, or Brave** for flashing boards via Web Serial in Firmware Studio

---

## Download & Quick Start

### 1. Clone the repository

```bash
git clone https://github.com/Mcklem/TerraNode.git
cd TerraNode
```

### 2. Install and start the Backend (`iot_controller`)

```bash
cd iot_controller

# Create and activate a virtual environment (recommended)
python -m venv .venv
# Linux / macOS:
source .venv/bin/activate
# Windows (PowerShell):
# .venv\Scripts\Activate.ps1

# Install Python dependencies
pip install -r requirements.txt
```

Create your environment configuration from the template (enables the REST API on `127.0.0.1:8000` and MCP SSE by default):

```bash
# Linux / macOS:
cp .env.example .env
# Windows (PowerShell):
# Copy-Item .env.example .env
```

Start the controller:

```bash
# Simulation mode (no physical hardware required)
python main.py --mock

# Production mode (connects to real NodeMCU boards configured in config/system.yaml)
python main.py
```

> **Note:** Without a `.env` file, the embedded API server defaults to disabled (`ENABLE_API=false`). You can enable it inline with `ENABLE_API=true python main.py --mock` (Linux/macOS) or `$env:ENABLE_API="true"; python main.py --mock` (PowerShell).

### 3. Install and start the Web Dashboard (`iot_web`)

In a second terminal from the repository root:

```bash
cd iot_web
npm install
npm run dev
```

*(You can also use `pnpm install && pnpm dev`.)*

If your backend runs on another host/port or uses `API_SECRET_KEY`, set `TERRANODE_API_URL` and `TERRANODE_API_KEY` in `iot_web/.env.local`.

### 4. Main Access Points

| Service / View | URL |
| :--- | :--- |
| **Main Dashboard** | `http://localhost:3000` |
| **Readings & Data Studio (Search, Analytics & Lifecycle)** | `http://localhost:3000/readings` |
| **System Manager (Visual & YAML Config)** | `http://localhost:3000/system-manager` |
| **Firmware Studio (Web Serial Flasher)** | `http://localhost:3000/firmware-studio` |
| **Batteries Center (BMS)** | `http://localhost:3000/batteries` |
| **REST API — Swagger UI / ReDoc** | `http://localhost:8000/docs` · `http://localhost:8000/redoc` |
| **MCP Server (SSE)** | `http://localhost:8000/mcp` |

### 5. Run the Test Suite (145 tests)

Run the automated test suite from the **repository root** (no hardware required):

```bash
# Linux / macOS:
PYTHONPATH=iot_controller python -m unittest discover -s iot_controller/tests -p "test_*.py"

# Windows (PowerShell):
$env:PYTHONPATH="iot_controller"; python -m unittest discover -s iot_controller/tests -p "test_*.py"
```

---

## Detailed Documentation

All technical guides live in [`docs/`](docs/README.md):

| Document | Contents |
| :--- | :--- |
| [**Documentation Index**](docs/README.md) | Overview map of all technical guides |
| [**System Architecture**](docs/ARCHITECTURE.md) | Subsystems, 14-step startup, hot-reload, hardware drivers, NodeMCU pinout, and database schema |
| [**Configuration & System Manager**](docs/CONFIGURATION.md) | `.env` variables, `system.yaml` reference, secret isolation, validation, backups, and visual editor |
| [**Automation, Overrides & Notifications**](docs/AUTOMATION_AND_NOTIFICATIONS.md) | Hysteresis rules, `TimeScheduler`, `AUTO`/`MANUAL` precedence, and Telegram/Email/Webhook alerts |
| [**REST API & Web Dashboard**](docs/API_AND_WEB.md) | Full `/api/v1/*` endpoint reference, authentication, SSE stream, and Next.js frontend |
| [**Battery / BMS Monitoring**](docs/BATTERIES.md) | `ecoworthy_ble`, `http_json`, and `mock` providers, BLE discovery, and rule integration |
| [**Firmware Studio**](docs/FIRMWARE_STUDIO.md) | Zero-Compiler architecture, GitHub Actions CI, `TNCFG_MAGIC_V2!` binary patching, and Web Serial flashing |
| [**MCP Server (AI Agents)**](docs/MCP_SERVER.md) | SSE/`stdio` transports, tools/resources/prompts catalog, and cyber-physical guardrails |
| [**Security Audit Log**](docs/SECURITY_AUDIT_LOG.md) | Consolidated vulnerability audits (`SEC-01..15`, Master Taxonomy v1.1 `TN-*`) and security tests |

### Additional Repository Resources

- [`iot_controller/README.md`](iot_controller/README.md) — Backend package quick reference, CLI entrypoints, and testing.
- [`FAQ.md`](FAQ.md) — Frequently asked questions (rule/scheduler collisions, Web Serial, secrets, BLE, and tests).
- [`Basic Examples/readme.md`](Basic%20Examples/readme.md) — Wiring diagrams and standalone hardware test scripts for NodeMCU.
- [`Backlog.md`](Backlog.md) & [`professional_roadmap.md`](professional_roadmap.md) — Engineering backlog and hardware roadmap.
