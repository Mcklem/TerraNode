# ⚙️ Configuration & System Manager

TerraNode follows a **configuration-driven** architecture: all hardware nodes, devices, batteries, rules, schedules, and notification channels are declared in `iot_controller/config/system.yaml`, while secrets and runtime parameters are isolated in `.env`.

---

## 1. Backend Environment Variables (`iot_controller/.env`)

Copy [`iot_controller/.env.example`](../iot_controller/.env.example) to `iot_controller/.env`. Settings are loaded via `Settings` ([`iot_controller/core/settings.py`](../iot_controller/core/settings.py)):

### General & Persistence

| Variable | Code Default | `.env.example` Default | Description |
| :--- | :---: | :---: | :--- |
| `LOG_LEVEL` | `INFO` | `INFO` | Logging verbosity (`DEBUG`, `INFO`, `WARNING`, `ERROR`). |
| `CONFIG_PATH` | `config/system.yaml` | `config/system.yaml` | Active YAML configuration path (overridable via `--config`). |
| `DATABASE_URL` | `sqlite:///controller.db` | `sqlite:///controller.db` | SQLAlchemy URI or local SQLite path (overridable via `--db`). |
| `MOCK_NODES` | `false` | `false` | When `true`, runs nodes and batteries in simulation mode (same as `--mock`). |
| `LOG_READINGS` | `true` | `true` | Logs periodic sensor and battery readings to console. |
| `LOG_RULE_EVALUATIONS` | `true` | `true` | Logs rule evaluations and triggers to console. |
| `DATA_RETENTION_DAYS` | `30` | `30` | Retention window in days before historical rows are purged. |
| `DB_AUTO_PURGE` | `true` | `true` | Enables daily retention cleanup and `wal_checkpoint(TRUNCATE)`. |

### Node Connection Tuning

| Variable | Default | Description |
| :--- | :---: | :--- |
| `NODE_ARDUINO_WAIT` | `5` | Seconds to wait after socket open for Firmata handshake. |
| `NODE_MAX_RETRIES` | `3` | Initial startup connection retry count per node. |
| `NODE_TIMEOUT` | `12.0` | Timeout (seconds) per connection attempt. |

### REST API & Security

| Variable | Code Default | `.env.example` Default | Description |
| :--- | :---: | :---: | :--- |
| `ENABLE_API` | `false` | `true` | Enables the embedded FastAPI web server. |
| `API_HOST` | `127.0.0.1` | `127.0.0.1` | Bind address. Defaults to loopback for safety ([TN-BE-01](SECURITY_AUDIT_LOG.md)). Set `0.0.0.0` only together with `API_SECRET_KEY`. |
| `API_PORT` | `8000` | `8000` | HTTP port for FastAPI. |
| `API_SECRET_KEY` | *(empty)* | *(empty)* | Secret checked via `X-API-Key` or `Authorization: Bearer <key>`. |
| `ENVIRONMENT` | `development` | `development` | `production` enforces strict `CORS_ORIGINS` and requires `API_SECRET_KEY` when set. |
| `ENFORCE_DEV_AUTH` | `false` | *(optional)* | When `true`, enforces `API_SECRET_KEY` even in `development` mode. |
| `CORS_ORIGINS` | *(empty)* | `http://localhost:3000` | Comma-separated allowed origins in production. |

### MCP Server (AI Agents)

| Variable | Code Default | `.env.example` Default | Description |
| :--- | :---: | :---: | :--- |
| `ENABLE_MCP` | `false` | `true` | Mounts the MCP server on FastAPI when `MCP_TRANSPORT=sse`. |
| `MCP_TRANSPORT` | `sse` | `sse` | MCP transport protocol (`sse` or `stdio`). |
| `MCP_PATH` | `/mcp` | `/mcp` | Mount path for the SSE MCP router. |
| `MCP_REQUIRE_HITL` | `false` | *(optional)* | When `true`, holds AI physical commands in escrow (`PENDING_HUMAN_CONFIRMATION`). |

### Interpolated Secrets in `system.yaml`

Credentials should never be stored in plaintext inside `system.yaml`. Supported `.env` entries include:
- Node auth keys: `NODE_<ID>_AUTH_KEY` (e.g., `NODE_ONE_AUTH_KEY`, `NODE_WEATHER_01_AUTH_KEY`)
- Telegram: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`
- SMTP Email: `EMAIL_SMTP_HOST`, `EMAIL_SMTP_PORT`, `EMAIL_USE_TLS`, `EMAIL_USERNAME`, `EMAIL_PASSWORD`, `EMAIL_FROM_ADDRESS`
- HTTP battery tokens & Webhook auth headers: `BATTERY_<ID>_AUTH_TOKEN`, `WEBHOOK_<ID>_HEADER_<NAME>`

---

## 2. Frontend Environment Variables (`iot_web/.env.local`)

The Next.js server-side proxy [`iot_web/app/api/terranode/[...path]/route.ts`](../iot_web/app/api/terranode/%5B...path%5D/route.ts) reads:

| Variable | Default | Description |
| :--- | :---: | :--- |
| `TERRANODE_API_URL` | `http://localhost:8000` | Base URL of the FastAPI backend. |
| `TERRANODE_API_KEY` | *(empty)* | Key injected as `X-API-Key` during development. In `NODE_ENV=production`, clients must send their own `X-API-Key` or `Authorization` header to prevent *Confused Deputy* attacks. |

---

## 3. `system.yaml` Reference

Use [`iot_controller/config/system.example.yaml`](../iot_controller/config/system.example.yaml) as the canonical starting template. Supported top-level sections:

```yaml
system:
  name: parcela_controller
  version: "1.0"
  database: "controller.db"
  log_readings: true
  log_rule_evaluations: true

nodes:
  weather_01:
    driver: secure_standard_firmata_wifi
    host: 192.168.1.37
    port: 3030
    auth_key: "${NODE_WEATHER_01_AUTH_KEY}"
    use_tls: false
    enabled: true
    arduino_wait: 5
    max_retries: 3
    timeout: 12
    devices:
      light_01:
        type: ldr
        pin: A0
        poll_interval: 10
      environment_01:
        type: bmp180
        bus: i2c
        address: 0x77
        poll_interval: 60

  irrigation_01:
    driver: secure_standard_firmata_wifi
    host: 192.168.1.38
    port: 3030
    auth_key: "${NODE_IRRIGATION_01_AUTH_KEY}"
    enabled: true
    devices:
      soil_01:
        type: soil_moisture
        pin: A0
        poll_interval: 300
        calibration:
          dry: 900
          wet: 350
      irrigation_pump:
        type: relay
        pin: D5
        active_low: true
      vent_servo:
        type: servo
        pin: D7
        min_angle: 0
        max_angle: 180

batteries:
  solar_bank_01:
    name: "Solar Bank 12V 100Ah"
    provider: ecoworthy_ble
    enabled: true
    poll_interval: 30
    config:
      mac_address: "C0:D1:1F:F0:7A:49"
      connection_mode: "on_demand"
      include_cells: true

rules:
  irrigation_start_on_dry_soil:
    enabled: true
    condition:
      device: soil_01
      property: value
      operator: "<"
      value: 30
      hysteresis: 5
    actions:
      - device: irrigation_pump
        command: turn_on

schedules:
  morning_irrigation:
    enabled: true
    device: irrigation_pump
    command: turn_on
    stop_command: turn_off
    time: "08:00"
    duration: 900
    days: ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

notifications:
  telegram:
    enabled: true
    bot_token: "${TELEGRAM_BOT_TOKEN}"
    chat_id: "${TELEGRAM_CHAT_ID}"
```

### Variable Interpolation (`${VAR}` and `${VAR:-default}`)
`ConfigLoader` ([`iot_controller/core/config.py`](../iot_controller/core/config.py)) expands `${VAR_NAME}` and `${VAR_NAME:-default_value}` expressions before YAML parsing, keeping real secrets out of `system.yaml`.

---

## 4. System Manager & Transactional Editing (`config_manager`)

The visual manager at **`http://localhost:3000/system-manager`**, backed by `ConfigManagerService` ([`iot_controller/config_manager/service.py`](../iot_controller/config_manager/service.py)), provides safe end-to-end configuration management:

### Tabs in `/system-manager`
- **Overview**: Runtime sync state (`saved_checksum` vs `runtime_checksum`), resource counts, and validation summary.
- **System Settings**: System name, version, database path, and logging toggles.
- **Nodes & Devices**: Visual node and device editor with NodeMCU pin validation.
- **Batteries**: Dynamic provider forms driven by backend metadata + integrated BLE scanner.
- **Rules & Schedules**: Declarative automation rules (including notifications) and time schedules.
- **Notifications**: Telegram, SMTP Email, and Webhooks configuration with live test pings (`/api/v1/notifications/test`).
- **Raw YAML**: Direct YAML editor powered by `ruamel.yaml` that preserves comments and hex literals (e.g., `0x77`).
- **History / Backups**: Timestamped snapshots with diff previews and one-click rollback.

### Integrity & Security Guarantees
1. **Automatic Secret Isolation (`EnvSecretManager`)**: Saving from the visual editor extracts new secrets (`auth_key`, `bot_token`, `password`, `Authorization` headers, battery `auth_token`) directly into `iot_controller/.env`, refreshes `os.environ`, and writes clean `${VAR_NAME}` references into `system.yaml`.
2. **Browser *Write-Only* Secrets ([TN-FE-01](SECURITY_AUDIT_LOG.md))**: Stored credentials are always masked before leaving the backend; the reveal eye button only toggles text actively being typed by the user.
3. **3-Level Validation (`ConfigValidator`)**:
   - *Level 1*: YAML syntax.
   - *Level 2*: Schema and field types (drivers, operators, 5-field cron syntax, pin ranges, battery provider schemas).
   - *Level 3*: Referential and physical integrity (GPIO/I2C collisions, missing device IDs in rules/schedules, valid commands per actuator type).
4. **Conflict Detection & Atomic Writes**: Checks `base_checksum` (HTTP `409` if externally modified), saves a backup into `iot_controller/config/backups/`, writes to a temp file with `fsync`, re-validates, and swaps atomically via `os.replace()`.
5. **Diff Preview & Hot-Reload**: Preview both YAML and `.env` diffs (`POST /api/v1/config/diff`) before saving, then apply live without process restart via **Apply to Runtime** (`POST /api/v1/config/apply`).
