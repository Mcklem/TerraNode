# ⚡ Automation, Live Control & Notifications

TerraNode coordinates four core components to drive physical actuators safely and deterministically: **`RuleEngine`**, **`TimeScheduler`**, **`CommandDispatcher` / `OverrideRegistry`**, and **`NotificationService`**.

---

## 1. Control Precedence & Collision Resolution

Every actuator command — whether from rules, schedules, web operators, or MCP AI agents — flows through a single central mediator: **`CommandDispatcher`** ([`iot_controller/services/live_command/command_dispatcher.py`](../iot_controller/services/live_command/command_dispatcher.py)).

```text
┌──────────────────────────────────────────────────────────────────────┐
│ LEVEL 1 · MANUAL OVERRIDE (LIVE_OPERATOR / MCP_AGENT)                │
│ Modes: MANUAL_ON · MANUAL_OFF · MANUAL_VALUE                         │
│ Strictly blocks all commands from RuleEngine and TimeScheduler.      │
│ Persisted in SQLite (`active_overrides` table) with optional TTL.    │
└──────────────────────────────────┬───────────────────────────────────┘
                                   │ Only when device is in AUTO mode
┌──────────────────────────────────▼───────────────────────────────────┐
│ LEVEL 2 · AUTOMATION ENGINE IN AUTO MODE                             │
│ • RuleEngine    (Event-driven on sensor and battery telemetry)       │
│ • TimeScheduler (Time-driven on daily time, intervals, or cron)      │
│ Processed sequentially on the asyncio loop (last command wins).      │
└──────────────────────────────────────────────────────────────────────┘
```

### Control Modes (`ControlMode`)
- **`AUTO`**: Device responds to `RuleEngine` and `TimeScheduler`.
- **`MANUAL_ON` / `MANUAL_OFF` / `MANUAL_VALUE`**: Set when issuing a *Live Command* (`POST /api/v1/devices/{id}/command`). All automated commands are rejected with a `command.blocked` event until cleared.
- **TTL (Automatic Expiration)**: Overrides accept an optional `ttl_seconds` (e.g., 300 s from the web dashboard, or strictly capped at 900 s for MCP agents). On expiration, `override.expired` is emitted and the device returns to `AUTO`.
- **Immediate Restore**: `POST /api/v1/devices/{id}/restore-control` (or global `DELETE /api/v1/overrides`) restores `AUTO` and emits `device.control_restored`, triggering immediate rule re-evaluation using cached sensor payloads.

### Common Collision Scenarios
- **Rule and Scheduler issue the same action**: Idempotent — the actuator re-confirms its state without relay chatter.
- **Rule and Scheduler issue opposite actions at the same instant**: Strict temporal precedence (the last processed command sets the final physical state), with both recorded in `actuator_history` and `schedule_history`.
- **Rule stops irrigation during an active Scheduler `duration`**: The rule turns the pump OFF immediately; when `duration` expires later, `stop_command: turn_off` runs safely on the already-OFF actuator.

---

## 2. Rule Engine (`RuleEngine`)

Implemented in [`iot_controller/automation/rule_engine.py`](../iot_controller/automation/rule_engine.py) and [`iot_controller/automation/conditions.py`](../iot_controller/automation/conditions.py).

### Key Capabilities
- **Edge-Triggered Evaluation**: Executes actions when a condition transitions from false to true. Sustained matches do not re-fire unless `retrigger: true`.
- **Hysteresis / Deadband (`hysteresis`)**: Prevents destructive relay chattering when sensor readings fluctuate near a threshold.
  - For `>` / `>=`: once triggered, remains active until dropping to `threshold - hysteresis`.
  - For `<` / `<=`: once triggered, remains active until rising to `threshold + hysteresis`.
- **Supported Operators**: `<`, `>`, `<=`, `>=`, `==`, `!=`.
- **Anti-Spam Cooldown (`cooldown`)**: Minimum seconds between alert dispatches for the same rule.
- **Recovery Notification (`recovery_message`)**: Automatically dispatched when a triggered rule resets (`[RESET]`).
- **Safety-Critical Guard (`safety_critical: true`)**: Prevents AI agents via MCP from pausing or disabling critical protection rules ([TN-AI-02](SECURITY_AUDIT_LOG.md)).
- **Sensors & Batteries**: `condition.device` works seamlessly with both physical sensors (`soil_01`, `environment_01`, `light_01`) and monitored batteries (`solar_bank_01`).

### Full Rule Example (Actuator + Notification + Hysteresis)

```yaml
rules:
  low_battery_protection:
    enabled: true
    safety_critical: true
    cooldown: 1800
    recovery_message: "Battery {device} recovered: {soc}% ({voltage}V) at {timestamp}."
    condition:
      device: solar_bank_01
      property: soc
      operator: "<"
      value: 20
      hysteresis: 5
    actions:
      - device: irrigation_pump
        command: turn_off
      - type: notification
        channel: telegram          # telegram | email | webhook | all
        title: "⚠️ Low Battery ({soc}%)"
        message: "Rule {rule_id}: {device} at {value}% ({voltage}V, {power}W)."
```

### Supported Alert Template Placeholders
- Generic: `{rule_id}`, `{device}`, `{property}`, `{value}`, `{operator}`, `{threshold}`, `{timestamp}`, `{unit}`.
- Additional battery telemetry placeholders: `{soc}`, `{voltage}`, `{current}`, `{power}`, `{temperature}`, `{max_temperature}`, `{min_temperature}`, `{remaining_ah}`, `{nominal_ah}`, `{soh}`, `{estimated_hours}`, `{cell_min_mv}`, `{cell_max_mv}`, `{cell_delta_mv}`, `{charge_state}`, `{has_fault}`, `{fault_count}`.

---

## 3. Time Scheduler (`TimeScheduler`)

Implemented in [`iot_controller/automation/time_scheduler.py`](../iot_controller/automation/time_scheduler.py). Evaluates enabled schedules every second across three modes (each combinable with `duration` and `stop_command`):

| Mode | YAML Fields | Example |
| :--- | :--- | :--- |
| **Fixed Daily Time** | `time: "HH:MM"` + optional `days` | `time: "08:00"`, `days: ["mon", "wed", "fri"]` |
| **Periodic Interval** | `interval` (seconds) + `run_on_start` (bool) | `interval: 7200`, `run_on_start: true` |
| **5-Field Cron** | `cron: "min hour dom month dow"` | `cron: "0 22 * * 1,3,5"` |

### Active Duration Timers (`duration`)
When `duration` (seconds) is configured with `stop_command` (and optional `stop_args`), the scheduler spawns a cancellable async stop timer:
- Re-triggering an active schedule cleanly cancels the prior duration task ([CON-01](../Backlog.md)) to avoid premature shutoff.
- Any schedule can be toggled (`POST /api/v1/schedules/{id}/toggle`) or triggered on demand (`POST /api/v1/schedules/{id}/trigger`) via API or dashboard.

---

## 4. Multi-Channel Notifications (`NotificationService`)

Implemented in [`iot_controller/services/notifications/`](../iot_controller/services/notifications/).

| Channel | Configuration in `system.yaml` | Features & Security |
| :--- | :--- | :--- |
| **Telegram Bot** | `notifications.telegram` (`enabled`, `bot_token`, `chat_id`) | Async delivery via Telegram Bot API for rule alerts and recovery messages. |
| **SMTP Email** | `notifications.email` (`smtp_host`, `smtp_port`, `use_tls`, `username`, `password`, `from_address`, `to_addresses`) | TLS/STARTTLS email dispatch to multiple recipients. |
| **Webhooks** | `notifications.webhooks.<id>` (`name`, `enabled`, `url`, `method`, `headers`, `payload_template`) | Supports `GET`, `POST`, `PUT` and templated JSON payloads. Protected by **anti-SSRF** validation (`is_safe_webhook_url`, [SEC-05](SECURITY_AUDIT_LOG.md)) blocking RFC 1918 private networks, loopback, link-local, and cloud metadata (`169.254.169.254`). |

### Live Diagnostic Testing
Test credentials and connectivity directly from `/system-manager` (*Notifications* tab) or via REST:

```bash
curl -X POST http://127.0.0.1:8000/api/v1/notifications/test \
  -H "Content-Type: application/json" \
  -d '{"channel": "telegram", "custom_message": "Test alert from TerraNode"}'
```
