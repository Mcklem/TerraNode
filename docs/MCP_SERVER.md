# 🤖 MCP Server (Model Context Protocol) for AI Agents

TerraNode ships with a native **Model Context Protocol (MCP)** server ([`iot_controller/mcp_server/`](../iot_controller/mcp_server/)) that lets AI clients and agents (Claude Desktop, Cursor, Antigravity, or custom MCP clients) inspect hardware health, query historical telemetry, and operate actuators under **strict cyber-physical safety guardrails**.

---

## 1. Execution Modes

### Mode A: Embedded in FastAPI (SSE Transport — Recommended)
When running `python main.py` (or `python main.py --mock`) with `ENABLE_API=true`, `ENABLE_MCP=true`, and `MCP_TRANSPORT=sse` in `iot_controller/.env`, the MCP server mounts automatically at:

```text
http://127.0.0.1:8000/mcp
```

It shares the exact same `ControllerSystem`, `EventBus`, hardware sockets, and SQLite database as the REST API and web dashboard.

### Mode B: Standalone Process (`main_mcp.py` — `stdio` or `sse`)
Useful for local MCP clients that spawn the server as a child process over standard I/O (`stdio`) or on a dedicated HTTP port:

```bash
cd iot_controller

# STDIO transport (for local AI clients such as Claude Desktop)
python main_mcp.py --transport stdio --mock

# Dedicated standalone SSE server on port 8001
python main_mcp.py --transport sse --port 8001 --mock
```

> **Important:** Do not run `main.py` and `main_mcp.py` simultaneously against the **same physical ESP8266 nodes**, as each Firmata Wi-Fi board accepts only one active TCP session at a time. To use the web dashboard and AI agents concurrently with real hardware, use **Mode A (embedded in FastAPI)**.

### Example MCP Client Configuration (`stdio`)

```json
{
  "mcpServers": {
    "terranode": {
      "command": "python",
      "args": ["main_mcp.py", "--transport", "stdio"],
      "cwd": "/path/to/TerraNode/iot_controller"
    }
  }
}
```

---

## 2. MCP Capabilities Catalog

### Tools (11 available)

#### Devices & Batteries ([`device_tools.py`](../iot_controller/mcp_server/tools/device_tools.py))
| Tool | Parameters | Description |
| :--- | :--- | :--- |
| `list_devices` | *(none)* | Live status of all sensors and actuators, active control modes, and latest readings. |
| `get_device_telemetry` | `device_id`, `limit=20` | Historical sensor readings from SQLite (tagged as `PASSIVE_EXTERNAL_TELEMETRY`). |
| `execute_device_command` | `device_id`, `command`, `params`, `ttl_seconds` | Sends an allowlisted command (`turn_on`, `turn_off`, `set_position`, `toggle`) under a bounded temporary manual override. |
| `restore_device_control` | `device_id` | Clears manual override and restores `AUTO` mode. |
| `list_batteries` | *(none)* | Read-only live telemetry of all configured BMS battery packs. |
| `get_battery_telemetry` | `battery_id`, `limit=20` | Read-only historical battery telemetry (max 200 records). |

#### System, Health & Rules ([`system_tools.py`](../iot_controller/mcp_server/tools/system_tools.py))
| Tool | Parameters | Description |
| :--- | :--- | :--- |
| `list_nodes` | *(none)* | Physical and mock nodes registered in `NodeManager`, including driver, host, port, and connection state. |
| `get_system_health` | *(none)* | Global operational health metrics from `HealthMonitor`. |
| `list_overrides` | *(none)* | All devices currently locked in manual override mode. |
| `list_rules` | *(none)* | Configured automation rules, thresholds, enabled states, and trigger statuses. |
| `toggle_rule` | `rule_id`, `enabled` *(optional)* | Enables or pauses non-critical rules. **Blocked on `safety_critical` rules.** |

### Resources (2 available)
- `terranode://system/summary` (`application/json`) — Dynamic overview containing system health, node/device counts, and active overrides.
- `terranode://devices/state` (`application/json`) — Real-time map of all devices, control modes, and latest sensor values.

### Prompts (2 available)
- `diagnose_system` — Structured diagnostic workflow checking health, offline nodes, active overrides, and abnormal sensor thresholds.
- `optimize_rules` — Structured workflow inspecting historical telemetry to recommend rule threshold refinements.

---

## 3. Cyber-Physical Safety Guardrails

Because TerraNode drives real physical equipment (pumps, valves, relays, servos), the MCP server enforces defense-in-depth audited against **OWASP LLM Top 10** and Master Security Taxonomy v1.1 ([`docs/SECURITY_AUDIT_LOG.md`](SECURITY_AUDIT_LOG.md)):

1. **Indirect Prompt Injection Defense ([TN-AI-01](SECURITY_AUDIT_LOG.md))**: Server instructions and payloads returned by `get_device_telemetry`, `list_batteries`, and `get_battery_telemetry` explicitly mark external readings as non-executable `PASSIVE_EXTERNAL_TELEMETRY`.
2. **Action Envelope & 15-Minute Max TTL ([SEC-09](SECURITY_AUDIT_LOG.md))**:
   - Only allowlisted actions (`turn_on`, `turn_off`, `set_position`, `toggle`) are permitted.
   - Servo angles are strictly clamped to `[0°, 180°]`.
   - Commands issued by `MCP_AGENT` are capped at **`ttl_seconds <= 900` (15 minutes)** to prevent permanent lockouts, backed up independently by the 15-minute hardware *Hard Stop* inside the ESP8266 firmware.
3. **Safety-Critical Rule Protection ([TN-AI-02](SECURITY_AUDIT_LOG.md))**: `toggle_rule` rejects attempts to disable any rule marked `safety_critical: true` or matching critical protection keywords (`safety`, `protect`, `helada`, `frost`, `inundacion`, `flood`, `emergency`), returning `action_blocked: true`.
4. **Optional Human-in-the-Loop Gate (`MCP_REQUIRE_HITL=true`)**: When enabled, `execute_device_command` holds physical commands in escrow and returns `PENDING_HUMAN_CONFIRMATION`.
5. **Full Audit Trail**: All AI-originated commands are logged with `user_id="MCP_AGENT"` in `actuator_history` and `events`.
