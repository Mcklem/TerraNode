# 🏗️ TerraNode System Architecture

**TerraNode** cleanly separates the web UI layer, the Python orchestration and automation core, historical persistence, and the physical hardware abstraction layer over Wi-Fi microcontrollers and battery/BMS buses.

---

## 1. Ecosystem Overview

```text
┌────────────────────────────────────────────────────────────────────────────┐
│                         UI & AI AGENT LAYER                                │
│   Next.js 16 Dashboard (iot_web :3000)   │   AI Agents (MCP SSE / stdio)   │
│   / · /batteries · /system-manager       │   11 Tools · 2 Resources        │
│   /firmware-studio (Web Serial)          │   2 Prompts · HITL Guardrails   │
└───────────────────┬──────────────────────┴────────────────┬────────────────┘
                    │ Proxy /api/terranode/*                │ /mcp or STDIO
                    ▼                                       ▼
┌────────────────────────────────────────────────────────────────────────────┐
│                  CENTRAL CONTROLLER (iot_controller :8000)                 │
│                                                                            │
│  main.py / main_mcp.py ──► ControllerSystem (14-step startup + hot reload) │
│  ┌─────────────────────────┬──────────────────────┬──────────────────────┐ │
│  │ FastAPI REST (/api/v1)  │ LiveCommandService   │ ConfigManagerService │ │
│  │ SSE (/events/stream)    │ CommandDispatcher    │ EnvSecretManager     │ │
│  │ FirmwareService         │ OverrideRegistry     │ BackupManager / Diff │ │
│  ├─────────────────────────┼──────────────────────┼──────────────────────┤ │
│  │ EventBus (Async PubSub) │ RuleEngine           │ NotificationService  │ │
│  │ Sensor Scheduler        │ TimeScheduler        │ HealthMonitor        │ │
│  ├─────────────────────────┼──────────────────────┼──────────────────────┤ │
│  │ NodeManager / PinManager / DeviceManager       │ BatteryManager       │ │
│  │ StorageManager (Async Queue + SQLite WAL + Alembic)                   │ │
│  └─────────────────────────┴──────────────────────┴──────────────────────┘ │
└───────────────────┬───────────────────────────────────────┬────────────────┘
                    │ Wi-Fi TCP :3030 (Firmata / Sysex)     │ BLE / HTTP JSON
                    ▼                                       ▼
┌───────────────────────────────────────┐   ┌────────────────────────────────┐
│   Hardware Nodes (iot_hardware)       │   │   Batteries / BMS (Read-Only)  │
│   NodeMCU ESP8266 (Firmata WiFi v2.0) │   │   Eco-Worthy / JBD BLE         │
│   Sensors: LDR, BMP180, SoilMoisture  │   │   HTTP/JSON Gateways · Mock    │
│   Actuators: Relay, Servo, LED        │   └────────────────────────────────┘
└───────────────────────────────────────┘
```

---

## 2. Repository Structure

```text
TerraNode/
├── README.md                      # General overview and quick start
├── docs/                          # Detailed technical documentation
├── FAQ.md                         # Operational FAQ
├── Backlog.md                     # Engineering status & pending backlog
├── professional_roadmap.md        # Hardware & module roadmap
├── scripts/
│   └── build_prebuilt_firmware.py # ESP8266 universal binary build & validation script
├── .github/workflows/
│   └── build-firmware.yml         # Free GitHub Actions firmware build workflow
├── Basic Examples/                # Standalone test scripts & wiring diagrams
├── iot_hardware/
│   └── firmware/
│       ├── templates/             # v2.0.0 templates with manifest.json (secure & standard)
│       ├── prebuilt/              # Universal .bin images + index.json
│       └── originals/             # Original reference sketches
├── iot_web/                       # Next.js 16 + React 19 + Tailwind CSS 4 frontend
│   ├── app/                       # Routes: /, /batteries, /system-manager, /firmware-studio
│   │   └── api/terranode/[...path]/route.ts  # Secure server-side proxy to FastAPI
│   ├── components/                # Dashboard, Batteries, System Manager, Firmware Studio
│   ├── hooks/                     # use-terranode.ts, use-history.ts
│   └── lib/                       # REST clients, Zod schemas, utilities
└── iot_controller/                # Python 3 + FastAPI + SQLAlchemy 2.0 backend
    ├── main.py                    # Main controller CLI entrypoint
    ├── main_mcp.py                # Standalone MCP server entrypoint
    ├── api/                       # FastAPI app, auth/CORS middleware & 12 routers
    ├── automation/                # RuleEngine, conditions (hysteresis) & TimeScheduler
    ├── batteries/                 # BatteryManager, registry & providers (BLE, HTTP, Mock)
    ├── config/                    # system.yaml, system.example.yaml & backups/
    ├── config_manager/            # ruamel.yaml parser, EnvSecretManager, validator, diff
    ├── core/                      # ControllerSystem, Settings, EventBus, Managers, Scheduler
    ├── devices/                   # Drivers: sensors (ldr, bmp180, soil_moisture) & actuators (relay, servo, led)
    ├── firmware/                  # FirmwareService, PrebuiltPatcherDriver, binary_patcher
    ├── mcp_server/                # MCP Server, tools, resources & prompts
    ├── monitoring/                # HealthMonitor (probing, reconnect & state restoration)
    ├── nodes/                     # BaseNode, FirmataNode, SecureFirmataNode, MockNode
    ├── services/                  # live_command/ (overrides) & notifications/ (Telegram, Email, Webhook)
    ├── storage/                   # Database (SQLite WAL), StorageManager & Alembic migrations
    └── tests/                     # Automated test suite (145 unit & integration tests)
```

---

## 3. Lifecycle: 14-Step Deterministic Startup & Hot-Reload

`ControllerSystem` ([`iot_controller/core/system.py`](../iot_controller/core/system.py)) boots subsystems in a strict deterministic sequence to guarantee valid dependencies and fail-safe hardware state:

1. **Configuration Loading (`ConfigLoader`)**: Reads `system.yaml` and interpolates `${VAR:-default}` placeholders from `.env`/environment.
2. **Structural Validation**: Validates nodes, devices, rules, schedules, and batteries.
3. **Contextual Logging**: Initializes formatted logs with `[node:<id> device:<id>]` context using `LOG_LEVEL`.
4. **Persistence (`Database` + `StorageManager`)**: Opens SQLite in **WAL** mode (`PRAGMA journal_mode=WAL`, `synchronous=NORMAL`, `busy_timeout=10000`), initializes tables if needed, and starts the async batch-write queue and auto-purge task.
5. **Node Creation (`NodeManager`)**: Instantiates each node with its driver (`secure_standard_firmata_wifi`, `standard_firmata_wifi`, or `mock` when `--mock` / `MOCK_NODES=true`).
6. **Driver Resolution (`DEVICE_REGISTRY` & `BATTERY_PROVIDER_REGISTRY`)**: Maps declarative types to Python driver implementations.
7. **Pin & I2C Bus Validation (`PinManager`)**: Prevents GPIO collisions and validates shared I2C bus usage (`D1`/`D2`) with unique hex addresses.
8. **Device Initialization (`DeviceManager`)**: Creates semantic sensors and actuators attached to their parent nodes.
9. **Battery Initialization (`BatteryManager`)**: Sets up read-only battery monitors (automatically swapped for `mock` when `--mock` is enabled).
10. **Live Command & Notification Layer**: Starts `OverrideRegistry` (loading persisted overrides from `active_overrides`), `CommandDispatcher`, `LiveCommandService`, and `NotificationService`.
11. **Automation (`RuleEngine` & `TimeScheduler`)**: Initializes declarative sensor/battery rules and time-based schedules wired to `CommandDispatcher` and `EventBus`.
12. **Health Monitor & Early API**: Creates `HealthMonitor`, registers all subsystems in `system_container`, and starts **FastAPI** (plus **MCP SSE** when `ENABLE_MCP=true`) before waiting on slow network nodes.
13. **Hardware Connect & Loop Startup**: Connects physical nodes, calls `device_manager.start_all()` (putting actuators into fail-safe state), and starts `Scheduler`, `RuleEngine`, `TimeScheduler`, `HealthMonitor`, and `BatteryManager`.
14. **System READY**: Runs until `SIGINT`/`SIGTERM`, then performs graceful shutdown across actuators, sockets, and database queues.

### Hot-Reload (`reload()`)
`POST /api/v1/config/apply` executes `ControllerSystem.reload()` **without restarting FastAPI or the web server**: it stops hardware and automation subsystems, resets `PinManager`, reloads `system.yaml`, rebuilds nodes/devices/batteries/rules/notifications, attempts fast node reconnection (4 s timeout, handing slower reconnects to `HealthMonitor`), and updates `runtime_checksum`.

---

## 4. Asynchronous EventBus

[`iot_controller/core/event_bus.py`](../iot_controller/core/event_bus.py) decouples producers and consumers via an in-memory async pub-sub bus (supporting specific topics or wildcard `"*"`). Key topics:

- `device.value_changed` — New sensor reading or flattened battery telemetry (consumed by `RuleEngine`, `StorageManager`, and SSE).
- `device.control_restored` — Device returned to `AUTO` mode (triggers immediate rule re-evaluation in `RuleEngine`).
- `node.status_changed` — Connectivity transitions (`CONNECTED`, `DISCONNECTED`, `RECONNECTING`).
- `command.executed` / `command.blocked` — Audit trail for dispatched or override-blocked actuator commands.
- `override.set` / `override.cleared` / `override.expired` — Manual override lifecycle events.
- `rule.triggered` / `rule.notification_sent` — Rule matches and dispatched notifications.
- `schedule.triggered` / `schedule.completed` / `schedule.blocked` — `TimeScheduler` lifecycle events.
- `battery.updated` / `battery.status_changed` / `battery.fault_detected` — Rich BMS telemetry and edge-triggered fault alerts.

---

## 5. Hardware Layer: Nodes, Pins & Drivers

### Node Drivers (`iot_controller/nodes/`)

| Driver in `system.yaml` | Python Class | Purpose & Security |
| :--- | :--- | :--- |
| `secure_standard_firmata_wifi` (alias `secure_firmata`) | `SecureFirmataNode` | **Recommended.** Wi-Fi TCP (`3030`) with Sysex authentication (`0x7E`/`0x7F`) via per-node `auth_key`, bidirectional heartbeat (`0x7A`/`0x7B`), fail-safe watchdog, and zombie TCP socket eviction in firmware. |
| `standard_firmata_wifi` (alias `firmata`, `standard_firmata`) | `FirmataNode` | Standard unauthenticated Firmata Wi-Fi (suitable only for isolated lab networks). |
| `mock` | `MockNode` | In-memory hardware simulation for offline development and testing. |

> **Note on `use_tls` for ESP8266:** Due to ESP8266 RAM constraints, `SecureStandardFirmataWiFi` runs over plain TCP with unique Sysex token authentication and VLAN/LAN isolation. Keep `use_tls: false` on NodeMCU ESP8266 boards.

### NodeMCU ESP8266 Pin Map (`NODEMCU_PIN_MAP`)

| NodeMCU Label | GPIO | Notes |
| :---: | :---: | :--- |
| `D0` | GPIO16 | Digital (no hardware PWM/interrupts) |
| `D1` | GPIO5 | **I2C SCL** (reserved when `bus: i2c` is used) |
| `D2` | GPIO4 | **I2C SDA** (reserved when `bus: i2c` is used) |
| `D3` | GPIO0 | Boot strap pin (avoid loads pulling LOW at boot) |
| `D4` | GPIO2 | Built-in LED on many NodeMCU boards (active-low) |
| `D5` | GPIO14 | Digital / Relays / PWM |
| `D6` | GPIO12 | Digital / Relays / Servo |
| `D7` | GPIO13 | Digital / Servo |
| `D8` | GPIO15 | Boot strap pin (internal pull-down) |
| `A0` | ADC0 (0) | Single analog input (0–1023) |

### Built-in Device Drivers (`DEVICE_REGISTRY`)

| Type (`type`) | Category | Wiring | Properties / Commands | Key YAML Parameters |
| :--- | :--- | :--- | :--- | :--- |
| `ldr` | Sensor | `pin: A0` | Properties: `value`, `raw_value` | `poll_interval`, `calibration: {dark, light}`, `unit` |
| `bmp180` | Sensor | `bus: i2c` | Properties: `temperature`, `pressure`, `altitude`, `value` | `address: 0x77`, `oss` (`0..3`), `poll_interval` |
| `soil_moisture` | Sensor | `pin: A0` | Properties: `value` (`0..100 %`) | `poll_interval`, `calibration: {dry: 900, wet: 350}` |
| `relay` | Actuator | Digital (`D5`..) | Commands: `turn_on`, `turn_off` | `pin`, `active_low` (`true` for inverted relay modules) |
| `led` | Actuator | Digital (`D0`..) | Commands: `turn_on`, `turn_off` | `pin`, `active_low` |
| `servo` | Actuator | PWM (`D6`/`D7`) | Commands: `set_position` (`angle` / `target_angle`), `turn_on` (`max_angle`), `turn_off` (`min_angle`) | `pin`, `min_angle` (`0`), `max_angle` (`180`), `min_pulse` (`544`), `max_pulse` (`2400`) |

### Resilience & Recovery (`HealthMonitor`)
- Periodically probes node connectivity (`probe_connection`).
- Automatically reconnects dropped nodes and **restores desired actuator states** from `OverrideRegistry` instead of blindly turning off running relays.
- In ESP8266 firmware, network loss or watchdog timeout switches pins to `INPUT_PULLUP` (fail-safe OFF for *active-low* relays), backed by an autonomous **15-minute hardware Hard Stop** (`HARD_STOP_MAX_RUNTIME_MS`) with a 30-second cooldown.

### Adding a New Sensor or Actuator Driver
1. Subclass `Sensor` (`iot_controller/devices/sensor.py`) or `Actuator` (`iot_controller/devices/actuator.py`) under `devices/sensors/` or `devices/actuators/`.
2. Register it in `DEVICE_REGISTRY` in [`iot_controller/core/registry.py`](../iot_controller/core/registry.py) and declare its supported commands/properties in `ACTUATOR_COMMANDS` / `SENSOR_PROPERTIES` inside [`iot_controller/config_manager/validator.py`](../iot_controller/config_manager/validator.py).
3. Reference the new type in `system.yaml`; the core, REST API, System Manager, and RuleEngine will pick it up automatically.

---

## 6. Persistence: SQLite (WAL) & Alembic Migrations

[`iot_controller/storage/database.py`](../iot_controller/storage/database.py) uses **SQLAlchemy 2.0** with split read/write sessions (`read_only=True` skips commits on `SELECT` queries) and async batch ingestion (`StorageManager`) to minimize microSD wear on Raspberry Pi deployments.

### Database Schema (`controller.db`)

| Table | Purpose |
| :--- | :--- |
| `measurements` | Sensor telemetry time series (`device_id`, `value`, `unit`, `status`). |
| `actuator_history` | Audit log of actuator commands and state changes (`source`, `user_id`). |
| `node_history` | Node connectivity event log (`host`, `port`, `driver`). |
| `schedule_history` | `TimeScheduler` trigger, duration completion, and block records. |
| `events` | General `EventBus` event audit log. |
| `active_overrides` | Persistent manual override state (`mode`, `override_source`, `expires_at`) across restarts. |
| `firmware_builds` | Firmware Studio build history (secrets are never stored). |
| `battery_history` | Detailed BMS telemetry time series (`soc_percent`, `voltage_v`, `current_a`, `power_w`, `cell_delta_mv`, `has_fault`, `protection_mask`). |

### Data Retention & Migrations
- **Automatic retention**: When `DB_AUTO_PURGE=true` (default), `StorageManager` purges records older than `DATA_RETENTION_DAYS` (default 30 days) every 24 hours and runs `PRAGMA wal_checkpoint(TRUNCATE)`. Manual purging is also available via `POST /api/v1/history/purge`.
- **Alembic**: Schema migrations live in `iot_controller/storage/migrations/` (`iot_controller/alembic.ini`):
  ```bash
  cd iot_controller
  alembic upgrade head
  ```
