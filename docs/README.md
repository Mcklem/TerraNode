# 📚 TerraNode Technical Documentation

This directory holds the detailed technical documentation for all **TerraNode** subsystems: controller architecture, configuration and secret isolation, automation and alerts, REST API and web dashboard, BMS battery monitoring, Firmware Studio, MCP server for AI agents, and security audit records.

---

## Documentation Map

| Guide | Description |
| :--- | :--- |
| [**System Architecture (`ARCHITECTURE.md`)**](ARCHITECTURE.md) | Ecosystem layers, repository layout, 14-step deterministic startup, hot-reload, `EventBus`, node/sensor/actuator drivers, NodeMCU pinout, and SQLite/Alembic schema. |
| [**Configuration & System Manager (`CONFIGURATION.md`)**](CONFIGURATION.md) | Environment variables (`.env` in backend and `.env.local` in web), complete `system.yaml` reference, `${VAR:-default}` interpolation, automatic secret isolation (`EnvSecretManager`), 3-level validation, backups, rollback, and visual editor. |
| [**Automation, Overrides & Notifications (`AUTOMATION_AND_NOTIFICATIONS.md`)**](AUTOMATION_AND_NOTIFICATIONS.md) | Edge-triggered rule engine with hysteresis (`RuleEngine`), calendar/interval/cron scheduler (`TimeScheduler`), live commands (`LiveCommandService`), `AUTO` vs `MANUAL` precedence, and Telegram, SMTP Email, and Webhook notifications. |
| [**REST API & Web Dashboard (`API_AND_WEB.md`)**](API_AND_WEB.md) | Full `/api/v1/*` endpoint catalog, authentication (`X-API-Key` / `Bearer`), real-time SSE stream, and Next.js 16 frontend (`iot_web`) architecture. |
| [**Battery / BMS Monitoring (`BATTERIES.md`)**](BATTERIES.md) | Multi-provider read-only monitoring subsystem (`ecoworthy_ble`, `http_json`, `mock`), BLE discovery, rule properties, `battery_history` persistence, and `/batteries` studio. |
| [**Firmware Studio (`FIRMWARE_STUDIO.md`)**](FIRMWARE_STUDIO.md) | Free GitHub Actions CI compilation, Zero-Compiler `TNCFG_MAGIC_V2!` binary patching, Web Serial flashing with ESP8266 hardware reset, and `/api/v1/firmware/*` endpoints. |
| [**MCP Server for AI Agents (`MCP_SERVER.md`)**](MCP_SERVER.md) | Embedded (`/mcp` SSE) and standalone (`main_mcp.py` via `stdio`/`sse`) modes, catalog of 11 tools, 2 resources, and 2 prompts, plus cyber-physical guardrails. |
| [**Security Audit Log (`SECURITY_AUDIT_LOG.md`)**](SECURITY_AUDIT_LOG.md) | Consolidated findings and remediations (`SEC-01..15` and Master Taxonomy v1.1 `TN-*`), source code traceability, and security test suite. |

---

## Complementary Repository Documents

- [**`README.md`**](../README.md) — High-level overview and quick start guide.
- [**`iot_controller/README.md`**](../iot_controller/README.md) — Python backend quick reference for CLI and tests.
- [**`FAQ.md`**](../FAQ.md) — Frequently asked operational questions (collisions, Web Serial, BLE, secrets, tests).
- [**`Basic Examples/readme.md`**](../Basic%20Examples/readme.md) — Physical wiring diagrams for NodeMCU ESP8266 and standalone scripts.
- [**`iot_hardware/firmware/prebuilt/README.md`**](../iot_hardware/firmware/prebuilt/README.md) — Prebuilt universal ESP8266 firmware binaries guide.
- [**`Backlog.md`**](../Backlog.md) & [**`professional_roadmap.md`**](../professional_roadmap.md) — Engineering status, pending backlog, and hardware roadmap.
