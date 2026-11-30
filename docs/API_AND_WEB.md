# 🌐 REST API & Web Dashboard (`iot_web`)

TerraNode exposes a versioned FastAPI REST API (`/api/v1/*`) with interactive OpenAPI documentation (`/docs` and `/redoc`) alongside a **Next.js 16 + React 19** web dashboard (`iot_web`).

---

## 1. Authentication, CORS & HTTP Hardening

### API Authentication ([`iot_controller/api/app.py`](../iot_controller/api/app.py))
- Authentication is enforced whenever `API_SECRET_KEY` is configured and `ENVIRONMENT != "development"` (or `ENFORCE_DEV_AUTH=true`).
- Two header formats are supported, compared in constant time via `secrets.compare_digest`:
  - `X-API-Key: <API_SECRET_KEY>`
  - `Authorization: Bearer <API_SECRET_KEY>`
- **Exempt paths**: `/docs`, `/redoc`, `/openapi.json`, `/api/v1/health`, and `/favicon.ico`.
- **Default bind host**: `API_HOST=127.0.0.1`. Binding to `0.0.0.0` with authentication disabled emits a `[TN-BE-01]` security warning on startup.

### CORS
- `ENVIRONMENT=development`: permits local origins (`localhost` and `127.0.0.1`).
- `ENVIRONMENT=production`: restricts origins to the comma-separated list in `CORS_ORIGINS` and limits headers to `Authorization`, `Content-Type`, and `X-API-Key`.

---

## 2. REST API Endpoint Reference (`/api/v1`)

### Health (`Health`)
| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/api/v1/health` | Quick controller health summary (exempt from auth). |
| `GET` | `/api/v1/health/system` | Detailed health diagnostics for nodes, devices, batteries, and persistence. |

### Devices & Overrides (`Devices` & `Overrides`)
| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/api/v1/devices` | Lists all sensors and actuators with current state and `control_mode`. |
| `GET` | `/api/v1/devices/{device_id}` | Detailed status and latest reading for a single device. |
| `POST` | `/api/v1/devices/{device_id}/command` | Executes a *Live Command* (`turn_on`, `turn_off`, `set_position`) and sets a manual override with optional `ttl_seconds`. |
| `POST` | `/api/v1/devices/{device_id}/restore-control` | Restores a device back to automatic control (`AUTO`). |
| `GET` | `/api/v1/overrides` | Lists all devices currently locked in manual override mode. |
| `DELETE` | `/api/v1/overrides` | Restores all overridden devices to `AUTO`. |

### Hardware Nodes (`Nodes`)
| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/api/v1/nodes` | Lists registered physical/mock nodes and connectivity metrics. |
| `GET` | `/api/v1/nodes/{node_id}` | Detailed diagnostics for a specific node. |
| `POST` | `/api/v1/nodes/{node_id}/pin` | Sends a low-level direct pin write (`digital_write` / `analog_write`). |

### Automation (`Rules` & `Schedules`)
| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/api/v1/rules` | Lists configured automation rules, trigger status, and last sensor value. |
| `GET` | `/api/v1/rules/{rule_id}` | Detailed view of a single rule. |
| `POST` | `/api/v1/rules/{rule_id}/toggle` | Dynamically enables or pauses a rule. |
| `GET` | `/api/v1/schedules` | Lists configured `TimeScheduler` jobs and active duration timers. |
| `GET` | `/api/v1/schedules/{schedule_id}` | Detailed view of a single schedule. |
| `POST` | `/api/v1/schedules/{schedule_id}/toggle` | Enables or pauses a schedule. |
| `POST` | `/api/v1/schedules/{schedule_id}/trigger` | Manually triggers a scheduled job on demand. |

### Configuration & System Manager (`Configuration`)
| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/api/v1/config` | Returns active configuration (with masked secrets), raw YAML, and sync status. |
| `GET` | `/api/v1/config/schema` | Dynamic form metadata (drivers, device types, NodeMCU pins, operators, BMS providers). |
| `POST` | `/api/v1/config/validate` | Runs 3-level validation (syntax, schema, physical/referential integrity). |
| `POST` | `/api/v1/config/diff` | Generates structural YAML diff and planned `.env` secret changes. |
| `POST` | `/api/v1/config/yaml-to-model` | Converts raw YAML into a normalized visual model. |
| `POST` | `/api/v1/config/save` | Transactional atomic save with `base_checksum` conflict check, backup, and secret isolation. |
| `POST` | `/api/v1/config/apply` | Hot-reloads `ControllerSystem.reload()` without restarting FastAPI. |
| `GET` | `/api/v1/config/backups` | Lists historical backups in `config/backups/`. |
| `GET` | `/api/v1/config/backups/{backup_id}` | Inspects a specific configuration backup. |
| `POST` | `/api/v1/config/backups/{backup_id}/restore` | Rolls back to a previous backup (after taking a pre-restore safety snapshot). |
| `DELETE` | `/api/v1/config/backups/{backup_id}` | Deletes an obsolete backup. |

### Notifications (`Notifications`)
| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/api/v1/notifications/status` | Operational status of Telegram, SMTP Email, and Webhook channels. |
| `POST` | `/api/v1/notifications/test` | Dispatches a live diagnostic test alert to a target channel. |

### Batteries & BMS (`Batteries`)
| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/api/v1/batteries` | Lists all monitored batteries and their latest read-only telemetry snapshot. |
| `GET` | `/api/v1/batteries/providers` | Lists registered BMS providers and their declarative config schemas. |
| `POST` | `/api/v1/batteries/discover` | Scans nearby devices (e.g., active Bluetooth LE scan). |
| `GET` | `/api/v1/batteries/{battery_id}` | Detailed telemetry for a battery (`?refresh=true` forces an immediate read). |
| `GET` | `/api/v1/batteries/{battery_id}/history` | Historical time series for a specific battery. |
| `POST` | `/api/v1/batteries/{battery_id}/reconnect` | Resets transport and performs an immediate read. |

### History & Audit (`History`)
All `GET` endpoints support pagination (`limit` default 50, max 500; `offset`) and filtering (`device_id`, `node_id`, `battery_id`, `source`, `topic`, `schedule_id`):

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/api/v1/history/measurements` | Sensor telemetry history. |
| `GET` | `/api/v1/history/actuators` | Actuator command execution history. |
| `GET` | `/api/v1/history/nodes` | Node connectivity event history. |
| `GET` | `/api/v1/history/schedules` | `TimeScheduler` run history. |
| `GET` | `/api/v1/history/batteries` | Consolidated battery telemetry history. |
| `GET` | `/api/v1/history/events` | General `EventBus` audit log. |
| `POST` | `/api/v1/history/purge` | Manually purges records older than N days and runs `wal_checkpoint`. |

### Firmware Studio (`Firmware Studio`)
See the complete list in [`docs/FIRMWARE_STUDIO.md`](FIRMWARE_STUDIO.md#5-firmware-studio-rest-endpoints) (`/api/v1/firmware/prebuilt*`, `/templates*`, `/builds*`, `/history`).

### Real-Time Event Stream (`Events Stream`)
| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/api/v1/events/stream` | **Server-Sent Events (SSE)** stream subscribed to all `EventBus` topics, with 15 s keepalives and a strict cap of **10 concurrent connections** (HTTP `429` when exceeded, [TN-BE-04](SECURITY_AUDIT_LOG.md)). |

---

## 3. Web Dashboard (`iot_web`)

Built with **Next.js 16 (App Router) + React 19 + Tailwind CSS 4 + TypeScript**.

### Main Pages

| Route | Purpose |
| :--- | :--- |
| `/` | **TerraNode IoT Control Center**: server health, node cards (with raw pin control modal), sensors and actuators with instant optimistic live controls and overrides, battery summary, rule/schedule cards with toggle/trigger controls, and paginated history tables with charts (`TelemetryChart`). |
| `/batteries` | **Batteries Center (BMS)**: SOC/voltage/current/power cards, per-cell voltage breakdown modal (mV & Δ mV), NTC temperatures, MOSFET status, and active BMS protection flags. |
| `/system-manager` | **System Configuration Manager**: visual and raw YAML editor for `system.yaml` with 3-level validation, diff preview (including `.env` changes), backups, rollback, and live hot-reload. |
| `/firmware-studio` | **Firmware Studio**: template catalog, dynamic config form, Zero-Compiler binary generation, build history, GitHub Release sync, and USB Web Serial flashing (`esptool-js`). |

### Secure API Proxy (`/api/terranode/[...path]/route.ts`)
Browser requests are routed through the Next.js server-side proxy rather than directly to the backend port:
- Forwards `/api/terranode/<path>` → `${TERRANODE_API_URL}/api/v1/<path>`, preserving query strings and binary streams (`.bin` / `.zip`).
- Applies operation-aware timeouts: `120 s` for firmware build/sync/upload, `60 s` for configuration reload, and `30 s` for standard API calls.
- Rejects path traversal (`..`) and unsupported HTTP methods.
- In `NODE_ENV=production`, requires client-supplied `X-API-Key` or `Authorization` headers instead of silently forwarding `TERRANODE_API_KEY` ([SEC-07B](SECURITY_AUDIT_LOG.md)).
- `iot_web/next.config.mjs` attaches HTTP security headers (`X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`, `Permissions-Policy`, and `Content-Security-Policy`).

### Frontend Commands

```bash
cd iot_web
npm install        # Install dependencies
npm run dev        # Development server at http://localhost:3000
npm run build      # Production build
npm run start      # Production server
```
