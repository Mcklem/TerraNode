# 🔋 Battery & BMS Monitoring (`batteries`)

TerraNode includes an extensible, vendor-agnostic subsystem to monitor solar and LiFePO₄ battery banks in strictly **read-only mode**.

> **Cyber-physical safety principle:** The battery subsystem never writes BMS registers or toggles charge/discharge MOSFETs. This ensures neither a software fault nor an AI agent can accidentally cut power to the central controller.

---

## 1. Multi-Provider Architecture

Implemented in [`iot_controller/batteries/`](../iot_controller/batteries/):
- **`BatteryProviderRegistry`** (`registry.py`): Extensible provider registry (`BaseBatteryProvider`), each exposing declarative field metadata rendered automatically by **System Manager**.
- **`BatteryManager`** (`manager.py`): Runs independent, non-blocking polling loops per battery with progressive reconnect backoff (`2 s → 5 s → 10 s → 30 s`).
- **Integration with `EventBus`, `RuleEngine`, and `StorageManager`**:
  - Publishes `device.value_changed` (flattened payload) so any battery ID can be evaluated directly inside **`RuleEngine`**.
  - Publishes `battery.updated` to persist detailed time-series snapshots in the `battery_history` SQLite table.
  - Publishes edge-triggered `battery.fault_detected` events whenever a BMS protection fault activates.
- **Simulation mode (`--mock`)**: When the controller starts with `--mock` or `MOCK_NODES=true`, configured batteries automatically switch to the `mock` provider without requiring Bluetooth hardware or network endpoints.

---

## 2. Built-in Providers

### A. `ecoworthy_ble` — Eco-Worthy / JBD BMS (Bluetooth Low Energy)
- **Transport**: 100% local BLE via `bleak` (lazy-imported so hosts without Bluetooth hardware keep operating normally).
- **Compatibility**: **Eco-Worthy LiFePO₄** packs and any **JBD-protocol BMS** (Xiaoxiang, Overkill Solar, LionTron). Reads frames `0x03` (basic info: SOC, voltage, current, NTC temperatures, protections, MOSFET states), `0x04` (per-cell voltages in mV and Δ mV imbalance), and `0x05` (hardware name).
- **Mobile app coexistence (`connection_mode`)**: JBD BLE modules allow only **one active BLE client at a time**.
  - `persistent`: Keeps a continuous BLE link for lower latency.
  - `on_demand` *(recommended if you also use the official mobile app)*: Connects, reads, and disconnects on each `poll_interval` (recommended ≥ 30 s), freeing the BMS between polls.
- **Active Discovery**: Supports BLE scanning from `/system-manager` or `POST /api/v1/batteries/discover` (serialized with a global lock to avoid adapter contention).

| `config` Parameter | Type | Default | Description |
| :--- | :--- | :---: | :--- |
| `mac_address` | `mac` *(required)* | — | BLE MAC address (e.g., `C0:D1:1F:F0:7A:49` or 12 hex characters from QR code). |
| `connection_mode` | `select` | `persistent` | `persistent` or `on_demand`. |
| `include_cells` | `boolean` | `true` | Queries per-cell voltages (`0x04`). |
| `connect_timeout_s` | `number` | `15` | BLE connection timeout (`3–60 s`). |
| `command_timeout_s` | `number` | `3` | Timeout per JBD frame response (`1–15 s`). |

### B. `http_json` — Generic HTTP / JSON Gateway
Integrates any solar inverter, ESPHome endpoint, Victron Venus OS bridge, Node-RED flow, or Home Assistant REST sensor by mapping dot-separated JSON paths (e.g., `battery.soc` or `cells.0`):
- **Anti-SSRF Safeguards**: Allows only `http://` or `https://`, blocks cloud metadata endpoints (`169.254.169.254`, `metadata.google.internal`), link-local/multicast IPs, and enforces a **256 KB** response size cap.
- **Secret Isolation**: `auth_token` (sent as `Authorization: Bearer ...`) is automatically isolated into `.env` when saved via System Manager.

| `config` Parameter | Default | Description |
| :--- | :---: | :--- |
| `url` *(required)* | — | HTTP GET endpoint returning JSON telemetry. |
| `auth_token` | *(empty)* | Optional Bearer Token. |
| `timeout_s` | `5` | HTTP timeout (`1–30 s`). |
| `soc_path`, `voltage_path`, `current_path`, `power_path`, `temperature_path` | `soc`, `voltage`, `current`, `power`, `temperature` | Dot-paths for primary metrics. |
| `remaining_ah_path`, `nominal_ah_path`, `soh_path`, `cycles_path`, `cells_mv_path` | `remaining_ah`, `nominal_ah`, `soh`, `cycles`, `cells_mv` | Optional dot-paths for capacity, health, and cell mV array. |

### C. `mock` — LiFePO₄ Simulator
Simulates a **4S (12.8 V)**, **8S (25.6 V)**, or **16S (51.2 V)** LiFePO₄ pack with `cycle`, `charging`, `discharging`, or `static` profiles, realistic per-cell mV readings, NTC temperatures, and optional `simulate_fault: true` to test rules and alerts.

---

## 3. `system.yaml` Configuration & Rule Properties

```yaml
batteries:
  solar_bank_01:
    name: "Eco-Worthy Solar Bank 12V 100Ah"
    provider: ecoworthy_ble
    enabled: true
    poll_interval: 30
    config:
      mac_address: "C0:D1:1F:F0:7A:49"
      connection_mode: "on_demand"
      include_cells: true
```

> Each battery ID must be unique and must not collide with any ID under `devices`.

### RuleEngine Evaluatable Properties (`BATTERY_PROPERTIES`)
Use the battery ID in `condition.device` with any of these properties:

- **Energy & Charge**: `soc` (or `value`), `voltage`, `current` (+ charging / - discharging), `power`, `charge_state` (`charging` / `discharging` / `idle`), `remaining_ah`, `nominal_ah`, `soh`, `estimated_hours`, `cycle_count`.
- **Thermal & Cells**: `temperature` (max NTC), `max_temperature`, `min_temperature`, `cell_min_mv`, `cell_max_mv`, `cell_delta_mv`.
- **Protections & MOSFETs**: `has_fault` (`0` or `1`), `fault_count`, `charge_mos` (`0`/`1`), `discharge_mos` (`0`/`1`).

---

## 4. Web UI, REST API & MCP

- **Web Dashboard**: Dedicated studio at **`http://localhost:3000/batteries`** plus live header badge, dashboard cards (`BatteryGrid`), and history table (`BatteriesHistoryTable`).
- **REST API**: `/api/v1/batteries`, `/api/v1/batteries/providers`, `/api/v1/batteries/discover`, `/api/v1/batteries/{id}`, `/api/v1/batteries/{id}/history`, `/api/v1/batteries/{id}/reconnect`, and `/api/v1/history/batteries`.
- **AI Agents (MCP)**: Read-only tools `list_batteries` and `get_battery_telemetry`, explicitly tagged as `PASSIVE_EXTERNAL_TELEMETRY`.
