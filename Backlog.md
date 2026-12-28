# 🌿 TerraNode — Technical Audit & Engineering Backlog (`Backlog.md`)

> **Last Updated:** November 30, 2026  
> **Version:** 2.0 (Consolidated after security hardening, persistence upgrades, Zero-Compiler Firmware Studio, and BMS battery monitoring)  
> **Scope:** `iot_controller`, `iot_hardware`, `iot_web`, `Basic Examples`, and configuration files.  
> **Purpose:** Living record of completed engineering milestones and pending backlog items for scaling TerraNode to observable, containerized production deployments.

---

## 📌 Table of Contents
1. [Current Engineering Status](#-current-engineering-status)
2. [Completed Milestones](#-completed-milestones)
3. [Pending Engineering Backlog](#-pending-engineering-backlog)
4. [Known Technical Debt & Architectural Improvements](#-known-technical-debt--architectural-improvements)

---

## 📊 Current Engineering Status

Since the initial audit (September 2026, when the test suite had 55 tests and several critical production gaps), **TerraNode** has resolved all critical physical safety, authentication, secret isolation, and persistence issues:

- **Audited multi-layer security**: Constant-time `X-API-Key` / `Bearer` authentication, strict production CORS, safe `127.0.0.1` default binding, `${VAR}` interpolation and automatic `.env` secret isolation (`EnvSecretManager`), anti-SSRF protection on Webhooks and `http_json` batteries, MCP safety guardrails (`TTL <= 15 min`, `safety_critical` rule protection, indirect prompt-injection defense), and SSE concurrency caps (`MAX_CONCURRENT_SSE_CONNECTIONS = 10`). See [`docs/SECURITY_AUDIT_LOG.md`](docs/SECURITY_AUDIT_LOG.md).
- **Cyber-physical ESP8266 safety**: `INPUT_PULLUP` fail-safe state on resets for *active-low* relays, glitch-free startup in `relay.py` / `led.py`, autonomous 15-minute hardware *Hard Stop* + 30 s cooldown, zombie TCP socket eviction, and bidirectional heartbeat (`0x7A`/`0x7B`).
- **Persistence & resilience**: Overrides persisted in `active_overrides`, `read_only=True` sessions for historical queries, daily auto-purge with `PRAGMA wal_checkpoint(TRUNCATE)`, and formal **Alembic** migrations.
- **Firmware CI/CD**: Free GitHub Actions pipeline (`.github/workflows/build-firmware.yml`) + Zero-Compiler binary patching and Web Serial flashing with atomic ESP8266 hardware reset.
- **Verified test suite**: **145 unit and integration tests passing (`OK`)**.

---

## ✅ Completed Milestones

### Phase 1: Critical Security & Physical Hardware Protection — COMPLETED
- [x] **[SEC-01]** API Key authentication (`X-API-Key` / `Authorization: Bearer`) in [`iot_controller/api/app.py`](iot_controller/api/app.py) with constant-time comparison (`secrets.compare_digest`) and anti *Confused Deputy* enforcement in [`iot_web/app/api/terranode/[...path]/route.ts`](iot_web/app/api/terranode/%5B...path%5D/route.ts).
- [x] **[IOT-01]** Safe `PIN_MODE_PULLUP` reset behavior in `SecureStandardFirmataWiFi.ino` and glitch-free initialization in [`iot_controller/devices/actuators/relay.py`](iot_controller/devices/actuators/relay.py) and [`led.py`](iot_controller/devices/actuators/led.py).
- [x] **[IOT-02]** Desired actuator state restoration from `OverrideRegistry` upon node reconnection in [`iot_controller/monitoring/health.py`](iot_controller/monitoring/health.py).
- [x] **[TN-HW-01/02/05]** I2C buffer bounds clamps and autonomous 15-minute hardware Hard Stop in ESP8266 firmware.

### Phase 2: Persistence, Resilience & Configuration — COMPLETED
- [x] **[SEC-02]** `${VAR_NAME:-default}` interpolation in [`iot_controller/core/config.py`](iot_controller/core/config.py) and automatic secret isolation into `.env` via [`iot_controller/config_manager/env_manager.py`](iot_controller/config_manager/env_manager.py).
- [x] **[REL-01]** Manual override persistence in `active_overrides` ([`iot_controller/storage/database.py`](iot_controller/storage/database.py)) with `override.expired` event emission.
- [x] **[CON-01]** Clean cancellation of previous duration timers in [`iot_controller/automation/time_scheduler.py`](iot_controller/automation/time_scheduler.py).
- [x] **[IOT-03]** `None` reading guards in [`soil_moisture.py`](iot_controller/devices/sensors/soil_moisture.py) and [`ldr.py`](iot_controller/devices/sensors/ldr.py).
- [x] **[AUT-01]** Hysteresis (deadband) support in [`iot_controller/automation/conditions.py`](iot_controller/automation/conditions.py) and [`rule_engine.py`](iot_controller/automation/rule_engine.py).
- [x] **[PERF-02]** 128-byte buffered TCP reads in [`iot_controller/nodes/firmata_node.py`](iot_controller/nodes/firmata_node.py).
- [x] **[DAT-01 / DAT-02]** Daily automatic retention cleanup with `PRAGMA wal_checkpoint(TRUNCATE)` and `read_only=True` sessions for `SELECT` queries.
- [x] **[OPS-01]** **Alembic** migration framework under `iot_controller/storage/migrations/`.
- [x] **[PERF-01 Backend]** Real-time SSE endpoint `GET /api/v1/events/stream` with concurrency limiting (`MAX_CONCURRENT_SSE_CONNECTIONS = 10`).

---

## 🚀 Pending Engineering Backlog

### Performance & Reactive Frontend
- [ ] **[PERF-01 Frontend]** Subscribe to **SSE** (`/api/v1/events/stream`) in [`iot_web/hooks/use-terranode.ts`](iot_web/hooks/use-terranode.ts) to replace 2-second HTTP polling with push updates (retaining automatic fallback).
- [ ] **[REL-02]** Persist active `TimeScheduler` duration timers (`active_schedules`) so in-progress irrigation timers resume or shut off safely after a host power outage.

### Networking, Protocols & Advanced Security
- [ ] **[SEC-03]** Node TLS architecture decision: deprecate `use_tls` in `SecureFirmataNode` for ESP8266 (which relies on Sysex auth + LAN isolation) and implement verified **mTLS** when adding native ESP32 / Pico W support.
- [ ] **[NET-01]** Evaluate optional **MQTT** transport to scale beyond 50–100 nodes without `pymata4`'s per-socket threading overhead.
- [ ] **[API-01]** Add rate limiting and `Idempotency-Key` support on critical actions such as `POST /api/v1/schedules/{id}/trigger`.

### Observability, DevOps & Quality
- [ ] **[DEV-01]** Containerization and reproducible deployments:
  - [ ] Create multi-stage `Dockerfile`s for `iot_controller` and `iot_web`.
  - [ ] Create a unified `docker-compose.yml` with persistent volumes and an Nginx/Caddy reverse proxy (enabling HTTPS for LAN Web Serial access).
  - [ ] Pin exact dependency versions (`requirements.lock` / `uv.lock`).
  - [ ] Add a GitHub Actions CI workflow running the 145 Python tests and `iot_web` build on every push/PR.
- [ ] **[OBS-01]** Enhanced observability:
  - [ ] Expose Prometheus metrics at `/metrics`.
  - [ ] Add `X-Correlation-ID` request tracing propagated to `EventBus` and optional JSON structured logging.
- [ ] **[TEST-01]** Add concurrency stress and load tests covering `CommandDispatcher` and SQLite WAL contention.

### Batteries & BMS Ecosystem
- [ ] **[BAT-01]** Expand battery monitoring capabilities:
  - [ ] Add native providers to `BatteryProviderRegistry`: **Victron VE.Direct / MQTT**, **JK-BMS BLE**, **Daly BMS Serial/BLE**, and cloud REST/WebSocket bridges.
  - [ ] Evaluate optional BMS MOSFET control (JBD `0xFB` / `0xE1`) only if required, strictly gated by an explicit `allow_mosfet_control` flag, double UI confirmation, mandatory auditing, and **total exclusion from MCP/AI agents**.

---

## 🧩 Known Technical Debt & Architectural Improvements

Non-blocking refactors tracked for incremental cleanup:
- **Dependency injection**: Gradually migrate the module-level `system_container` in [`iot_controller/api/dependencies.py`](iot_controller/api/dependencies.py) to `app.state`-scoped dependencies.
- ~~**History repository layer**~~ *(Completed)*: Consolidated pagination, SQL stats, time-bucketed series, streaming exports, and lifecycle operations into `HistoryRepository` inside [`iot_controller/storage/repositories.py`](iot_controller/storage/repositories.py), powering [`iot_controller/api/routes/history.py`](iot_controller/api/routes/history.py) and `/readings`.
- **C++ firmware modularization**: Extract shared code between `secure_firmata_wifi` and `standard_firmata_wifi` (`TerraNodeConfigBlock`, heartbeat, watchdog) into reusable headers to reduce duplication.
- **Non-blocking `EventBus` dispatch**: Evaluate per-subscriber timeouts or task isolation in [`iot_controller/core/event_bus.py`](iot_controller/core/event_bus.py) so slow listeners cannot delay event delivery.
- **External RDBMS portability**: Decouple SQLite-specific `PRAGMA` calls if PostgreSQL / TimescaleDB support is introduced later.
