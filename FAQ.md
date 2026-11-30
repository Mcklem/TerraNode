# ❓ Frequently Asked Questions (FAQ) — TerraNode

---

## 1. What happens if an automation rule and a schedule collide?

In TerraNode, both the sensor/battery rule engine (`RuleEngine`) and the calendar/interval scheduler (`TimeScheduler`) route every actuator command through a single mediator: **`CommandDispatcher`**.

### Control Priority & Precedence Hierarchy

```text
┌────────────────────────────────────────────────────────────────────────┐
│ LEVEL 1: OPERATOR / MCP MANUAL OVERRIDE (MANUAL_ON / OFF / VALUE)      │
│ Strictly overrides and blocks both RuleEngine and TimeScheduler.       │
└───────────────────────────────────┬────────────────────────────────────┘
                                    │ (Only when the device is in AUTO)
┌───────────────────────────────────▼────────────────────────────────────┐
│ LEVEL 2: AUTOMATION ENGINE IN AUTO MODE                                │
│ Processes sequentially and asynchronously:                             │
│   • RuleEngine    (Event-driven on sensor and battery telemetry)       │
│   • TimeScheduler (Time-driven on daily times, intervals, or cron)     │
└────────────────────────────────────────────────────────────────────────┘
```

### Collision Scenarios

- **Scenario A — Both send the same action** *(e.g., Rule and Scheduler both issue `turn_on`)*:  
  **Idempotent.** The first command turns the relay/actuator ON; the second re-confirms the state cleanly with no relay chatter.
- **Scenario B — Contradictory commands at the same instant** *(e.g., Rule issues `turn_off` while Scheduler issues `turn_on`)*:  
  **Strict temporal precedence.** The last command processed by `CommandDispatcher` determines the final state, and both events are audited with timestamps in `actuator_history` and `schedule_history` (`/api/v1/history/*`).
- **Scenario C — Rule interrupts an active `duration`** *(e.g., Scheduler runs a pump for 15 minutes and a protection rule turns it OFF at minute 5)*:  
  At minute 5 the rule turns the pump OFF; at minute 15 the scheduled `stop_command: turn_off` runs safely on the already-OFF actuator.
- **Scenario D — Conflict with a Manual Override (`MANUAL_ON` / `MANUAL_OFF` / `MANUAL_VALUE`)**:  
  **Absolute block.** `CommandDispatcher` immediately rejects both rules and schedules and emits a `command.blocked` event.

See [`docs/AUTOMATION_AND_NOTIFICATIONS.md`](docs/AUTOMATION_AND_NOTIFICATIONS.md) for full details.

---

## 2. Why does `python main.py --mock` start without exposing port `8000`?

For safety, `ENABLE_API` defaults to `false` in code. To enable FastAPI on `http://127.0.0.1:8000`:
- Copy `iot_controller/.env.example` to `iot_controller/.env` (which sets `ENABLE_API=true`), **or**
- Pass the variable inline: `ENABLE_API=true python main.py --mock` (Linux/macOS) or `$env:ENABLE_API="true"; python main.py --mock` (PowerShell).

---

## 3. Do I need Arduino IDE or `arduino-cli` installed to use Firmware Studio?

**No.** TerraNode uses a **Zero-Compiler** workflow: GitHub Actions builds and verifies universal ESP8266 `.bin` images into `iot_hardware/firmware/prebuilt/`. When you click *Generate Binary* in `/firmware-studio`, the Python backend patches the `TNCFG_MAGIC_V2!` config block in under 50 ms and flashes directly over USB from Chrome, Edge, or Brave using Web Serial (`esptool-js`).

See [`docs/FIRMWARE_STUDIO.md`](docs/FIRMWARE_STUDIO.md).

---

## 4. Where are passwords, Telegram tokens, and node `auth_key` secrets stored?

When saving through **System Manager** (`/system-manager`), `EnvSecretManager` automatically isolates sensitive values into `iot_controller/.env` and writes only `${VAR_NAME}` placeholders into `iot_controller/config/system.yaml`. The web UI enforces a *Write-Only* model so stored secrets are never sent back to the browser in plaintext.

---

## 5. Can I still use the Eco-Worthy mobile app while TerraNode monitors my battery?

**Yes.** JBD Bluetooth modules accept only one active BLE client at a time. Set `connection_mode: "on_demand"` with `poll_interval >= 30` in your `ecoworthy_ble` battery config: TerraNode connects, reads telemetry, and immediately disconnects so the mobile app remains usable between polls.

See [`docs/BATTERIES.md`](docs/BATTERIES.md).

---

## 6. How can I access TerraNode from another device on my LAN?

By default, the backend binds only to `127.0.0.1` ([TN-BE-01](docs/SECURITY_AUDIT_LOG.md)). To expose it safely on your local network:
1. Set `API_HOST=0.0.0.0`, `ENVIRONMENT=production`, a strong `API_SECRET_KEY`, and allowed origins in `CORS_ORIGINS` inside `iot_controller/.env`.
2. Note that **Web Serial API** in Firmware Studio requires a secure context (`localhost` or HTTPS); accessing over plain HTTP via a LAN IP will disable browser USB flashing.

---

## 7. Why do 2 tests fail if I run `unittest` from inside `iot_controller/`?

Firmware resilience and security tests (`test_secure_firmata_node.py` and `test_security_master_taxonomy.py`) inspect files under `iot_hardware/firmware/templates/...` relative to the **repository root**. Always run the suite from the `TerraNode` root directory:

```bash
# Linux / macOS:
PYTHONPATH=iot_controller python -m unittest discover -s iot_controller/tests -p "test_*.py"

# Windows (PowerShell):
$env:PYTHONPATH="iot_controller"; python -m unittest discover -s iot_controller/tests -p "test_*.py"
```
