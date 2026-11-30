# TerraNode IoT Controller (`iot_controller`)

Python 3 central distributed controller package for **TerraNode**: manages **NodeMCU ESP8266** Wi-Fi nodes (`SecureStandardFirmataWiFi` / `StandardFirmataWiFi`), read-only **BMS battery banks**, rule and calendar automation, a **FastAPI** REST API, **SQLite WAL + Alembic** persistence, **Firmware Studio**, and an **MCP** server for AI agents.

> For full technical documentation of every subsystem, see [`../docs/README.md`](../docs/README.md).

---

## 1. Requirements & Installation

- **Python 3.10+**

```bash
cd iot_controller
python -m venv .venv
# Linux / macOS: source .venv/bin/activate
# Windows (PowerShell): .venv\Scripts\Activate.ps1

pip install -r requirements.txt
cp .env.example .env          # PowerShell: Copy-Item .env.example .env
```

---

## 2. Running the Controller

### Main Controller (`main.py`)

```bash
# Full simulation mode without physical hardware (mock nodes & batteries)
python main.py --mock

# Production mode with real nodes defined in config/system.yaml
python main.py

# Custom config file or database URL
python main.py --config config/my_site.yaml --db sqlite:///my_site.db
```

With `ENABLE_API=true` (enabled in `.env.example`), the API runs on `http://127.0.0.1:8000` (Swagger UI at `/docs`, ReDoc at `/redoc`, SSE stream at `/api/v1/events/stream`, and MCP SSE at `/mcp` when `ENABLE_MCP=true`).

### Standalone MCP Server (`main_mcp.py`)

```bash
# STDIO transport (for local AI clients)
python main_mcp.py --transport stdio --mock

# Standalone SSE transport on a dedicated port (default 8001)
python main_mcp.py --transport sse --port 8001 --mock
```

### Database Migrations (Alembic)

```bash
alembic upgrade head
```

---

## 3. Package Layout

```text
iot_controller/
├── main.py                # Main controller & FastAPI CLI entrypoint
├── main_mcp.py            # Standalone MCP server entrypoint
├── .env.example           # Environment & secret template
├── requirements.txt       # Python dependencies
├── alembic.ini            # Alembic migration configuration
├── api/                   # FastAPI app, auth/CORS middleware & 12 /api/v1/* routers
├── automation/            # RuleEngine (edge-triggered + hysteresis) & TimeScheduler
├── batteries/             # BatteryManager, registry & providers (ecoworthy_ble, http_json, mock)
├── config/                # system.yaml, system.example.yaml & backups/
├── config_manager/        # ConfigManagerService, ruamel.yaml, EnvSecretManager, validator, diff
├── core/                  # ControllerSystem (14-step startup + reload), EventBus, Managers, Settings
├── devices/               # Drivers: sensors (ldr, bmp180, soil_moisture) & actuators (relay, servo, led)
├── firmware/              # FirmwareService, PrebuiltPatcherDriver, binary_patcher, workspace
├── mcp_server/            # MCP Server (11 tools, 2 resources, 2 prompts + guardrails)
├── monitoring/            # HealthMonitor (probing, reconnect & state restoration)
├── nodes/                 # BaseNode, FirmataNode, SecureFirmataNode, MockNode
├── services/              # live_command/ (overrides) & notifications/ (Telegram, Email, Webhook)
├── storage/               # Database (SQLite WAL), StorageManager & storage/migrations/
├── utils/                 # Contextual logging [node:x device:y]
└── tests/                 # Suite of 145 unit & integration tests
```

---

## 4. Running the Test Suite (145 tests)

Run the suite from the **repository root** so firmware template validation tests resolve `iot_hardware/...` cleanly:

```bash
# From TerraNode root (Linux / macOS):
PYTHONPATH=iot_controller python -m unittest discover -s iot_controller/tests -p "test_*.py"

# From TerraNode root (Windows PowerShell):
$env:PYTHONPATH="iot_controller"; python -m unittest discover -s iot_controller/tests -p "test_*.py"
```

---

## 5. Related Documentation

- [System Architecture & Extending Device Drivers](../docs/ARCHITECTURE.md)
- [Configuration (`.env`, `system.yaml`) & System Manager](../docs/CONFIGURATION.md)
- [Automation, Overrides & Multi-Channel Notifications](../docs/AUTOMATION_AND_NOTIFICATIONS.md)
- [REST API Reference & Web Dashboard](../docs/API_AND_WEB.md)
- [Battery / BMS Monitoring](../docs/BATTERIES.md)
- [Firmware Studio (Zero-Compiler + Web Serial)](../docs/FIRMWARE_STUDIO.md)
- [MCP Server for AI Agents](../docs/MCP_SERVER.md)
- [Security Audit Log](../docs/SECURITY_AUDIT_LOG.md)
