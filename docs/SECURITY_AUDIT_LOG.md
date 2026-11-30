# 🛡️ TerraNode — Consolidated Security Audit & Remediation Log

**Audit Date:** November 23, 2026 *(re-verified November 30, 2026)*  
**Project:** TerraNode Distributed IoT Architecture (Next.js Frontend, FastAPI Backend, ESP8266 Firmware, BMS Subsystem, and MCP Protocol)  
**Scope:** Cyber-Physical Layer, Hardware/Firmware, IoT Network, BMS Batteries, REST API, SSE, Autonomous AI Agents (MCP), and Frontend.

---

## Table of Contents
1. [Executive Summary of Multi-Layer Security](#1-executive-summary-of-multi-layer-security)
2. [Audit 1: Initial Vulnerability Assessment (Cycle SEC-01 to SEC-15)](#2-audit-1-initial-vulnerability-assessment-cycle-sec-01-to-sec-15)
3. [Audit 2: Master Security Taxonomy (Cycle TN-HW, TN-BE, TN-AI, TN-FE)](#3-audit-2-master-security-taxonomy-cycle-tn-hw-tn-be-tn-ai-tn-fe)
4. [Source Code Traceability Markers](#4-source-code-traceability-markers)
5. [Additional Security Controls in Newer Modules](#5-additional-security-controls-in-newer-modules-bms-batteries--firmware-resilience)
6. [Security Test Suite & Verification](#6-security-test-suite--verification)

---

## 1. Executive Summary of Multi-Layer Security

The TerraNode ecosystem operates at the critical intersection of orchestration software, autonomous AI agents, and physical power actuators (220 V water pumps, solenoid valves, servomotors). To protect both logical and physical safety, two comprehensive security audit cycles have been completed:

1. **Initial Audit (`SEC`):** Focused on secrets on disk, HTTP endpoint validation, network security, firmware authentication hardening, and MCP tool limits. Consolidated and resolved in commit `de0ba46`.
2. **Advanced Audit under Master Security Taxonomy v1.1 (`TN`):** Full evaluation applying the Master Security Vulnerability Taxonomy v1.1, covering *Attack Chains*, sensor telemetry isolation, microcontroller memory safety (OOB read/write), autonomous cyber-physical hardware invariants (15-minute Hard Stop), SSE DoS concurrency caps, indirect prompt-injection containment in MCP agents, and browser *Write-Only* credential isolation.

---

## 2. Audit 1: Initial Vulnerability Assessment (Cycle SEC-01 to SEC-15)
*Status: Resolved in commit `de0ba46`.*

| Code | Component | Vulnerability / Finding | Severity | Remediation Implemented | Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **SEC-01** | `iot_controller/api/app.py` | Permissive wildcard CORS (`*`) with `allow_credentials=True` | HIGH | Strict origins from `CORS_ORIGINS` in production and localhost-only in development. | ✅ Resolved |
| **SEC-02** | `iot_controller/config_manager/` | Plaintext secrets inside `system.yaml` | CRITICAL | `EnvSecretManager` (`env_manager.py`) with `${VAR}` interpolation and automatic isolation to `.env`. | ✅ Resolved |
| **SEC-03** | `SecureStandardFirmataWiFi.ino` | Auth bypass when changing pin modes | CRITICAL | Strict `isNodeAuthenticated` check enforced in `setPinModeCallback` and `enableI2CPins`. | ✅ Resolved |
| **SEC-05** | `webhook.py` | SSRF in webhook notification channels | HIGH | `is_safe_webhook_url` validator blocking RFC 1918 private IPs, loopback, link-local, and cloud metadata (`169.254.169.254`). | ✅ Resolved |
| **SEC-07B**| `route.ts` (Next.js) | Confused Deputy in frontend API proxy | MEDIUM | Disabled blind forwarding of server-side credentials in production; requires client-supplied `X-API-Key` or `Authorization`. | ✅ Resolved |
| **SEC-08** | `SecureStandardFirmataWiFi.ino` | Watchdog reset by unauthenticated traffic | MEDIUM | `lastTrafficMillis` update gated on `isNodeAuthenticated == true`. | ✅ Resolved |
| **SEC-09** | `device_tools.py` (MCP) | Unbounded destructive actuator control by AI agents | HIGH | Strict action allowlist, 15-minute max TTL cap, servo angle bounds `[0°, 180°]`, and optional HITL gate. | ✅ Resolved |
| **SEC-10** | `next.config.mjs` | Missing HTTP security headers | LOW | Added `X-Frame-Options`, `X-Content-Type-Options`, `Referrer-Policy`, `Permissions-Policy`, and `Content-Security-Policy`. | ✅ Resolved |
| **SEC-11** | `SecureStandardFirmataWiFi.ino` | Timing attack on node authentication key | MEDIUM | Constant-time comparator `constantTimeEquals` for node auth tokens. | ✅ Resolved |
| **SEC-12** | `workspace.py` | Path traversal via firmware build ID | HIGH | Strict UUIDv4 regex validation on `build_id`. | ✅ Resolved |
| **SEC-13** | `SecureStandardFirmataWiFi.ino` | Active-low relays energizing accidentally on reset | HIGH | Default `PIN_MODE_PULLUP` on reset to keep active-low relays safely OFF. | ✅ Resolved |
| **SEC-15** | `app.py` | Non-constant-time API key comparison | MEDIUM | Constant-time cryptographic comparison via `secrets.compare_digest`. | ✅ Resolved |

---

## 3. Audit 2: Master Security Taxonomy (Cycle TN-HW, TN-BE, TN-AI, TN-FE)
*Status: Implemented and verified.*

| Code | CWE / OWASP | Affected Component | Finding Description | Remediation Implemented | Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **TN-HW-01** | CWE-120, CWE-787 | `SecureStandardFirmataWiFi.ino` (template & original) | I2C receive buffer overflow (OOB write) when receiving >61 bytes. | Clamped `numBytes` to `sizeof(i2cRxData) - 2` (62 bytes) before the read loop. | ✅ Resolved |
| **TN-HW-02** | CWE-125 | `SecureStandardFirmataWiFi.ino` (template & original) | Out-of-bounds read when shifting I2C query queue at `i == 7`. | Bounded shift condition to `if (i + 1 < I2C_MAX_QUERIES)`. | ✅ Resolved |
| **TN-HW-05** | CWE-1188, SIL Fail-Safe | `SecureStandardFirmataWiFi.ino` (template & original) | No autonomous hardware interlock if backend/AI hangs while a pump is running. | Autonomous hardware timer automatically cutting any active pin after 15 minutes (`HARD_STOP_MAX_RUNTIME_MS`) with a 30 s cooldown. | ✅ Resolved |
| **TN-BE-01** | CWE-1188, CWE-276 | `settings.py`, `app.py`, `.env.example`, `.env` | Default `0.0.0.0` binding exposing unauthenticated dev endpoints on LAN. | Default bind restricted to `127.0.0.1` (loopback). Emits security warning if bound to `0.0.0.0` without auth. | ✅ Resolved |
| **TN-BE-04** | CWE-400, CWE-770 | `iot_controller/api/routes/events.py` | Resource exhaustion DoS via unbounded concurrent `/events/stream` SSE connections. | Concurrency cap (`MAX_CONCURRENT_SSE_CONNECTIONS = 10`) returning HTTP `429 Too Many Requests`. | ✅ Resolved |
| **TN-AI-01** | LLM01:2025, CWE-863 | `iot_controller/mcp_server/server.py` | MCP server instructions lacked indirect prompt-injection directives. | Master defensive instructions classifying sensor telemetry as untrusted passive data and prohibiting invariant overrides. | ✅ Resolved |
| **TN-AI-02** | LLM06:2025, CWE-250 | `iot_controller/mcp_server/tools/system_tools.py` | AI agents could disable safety-critical automation rules (`toggle_rule`) autonomously. | Guardrail returning `action_blocked: True` whenever an agent attempts to disable `safety_critical` or physical-protection rules. | ✅ Resolved |
| **TN-FE-01** | CWE-200, CWE-312 | `NotificationsTab.tsx`, `NodesTab.tsx` | Exfiltration of stored plaintext secrets into browser memory via visibility toggle. | *Write-Only* principle: stored credentials stay masked server-side; the eye icon only reveals newly typed input. | ✅ Resolved |

---

## 4. Source Code Traceability Markers

Each remediation carries explicit code markers referencing its audit identifier:

- `// [TN-HW-01]`: In `readAndReportData()` in both `SecureStandardFirmataWiFi.ino` files (template and original).
- `// [TN-HW-02]`: In the `I2C_STOP_READING` branch of `sysexCallback()`.
- `// [TN-HW-05]`: In global definitions (`HARD_STOP_MAX_RUNTIME_MS`), `setPinValueCallback()`, `digitalWriteCallback()`, `systemResetCallback()`, and `loop()`.
- `# [TN-BE-01]`: In `settings.py`, `app.py`, `.env.example`, and `.env`.
- `# [TN-BE-04]`: In `iot_controller/api/routes/events.py` on `/stream` concurrency control.
- `# [TN-AI-01]`: In `iot_controller/mcp_server/server.py` master MCP instructions.
- `# [TN-AI-02]`: In `iot_controller/mcp_server/tools/system_tools.py` inside `toggle_rule`.
- `// [TN-FE-01]`: In `NotificationsTab.tsx` and `NodesTab.tsx` inside `toggleShowSecret` and `toggleSecretReveal`.

---

## 5. Additional Security Controls in Newer Modules (BMS Batteries & Firmware Resilience)

Modules introduced after the `SEC` and `TN` cycles incorporate preventative controls by design:

| Module | Security Control Implemented | Source Reference |
| :--- | :--- | :--- |
| **`http_json` Battery Provider** | Anti-SSRF URL validation (only `http://`/`https://`, blocks `169.254.169.254`, `metadata.google.internal`, link-local, multicast) and strict **256 KB** response size cap. | `iot_controller/batteries/providers/http_json.py` |
| **BMS Batteries (Cyber-Physical)** | Strictly **read-only** monitoring (no MOSFET write registers) plus `PASSIVE_EXTERNAL_TELEMETRY` tagging in MCP `list_batteries` and `get_battery_telemetry`. | `iot_controller/batteries/manager.py`, `iot_controller/mcp_server/tools/device_tools.py` |
| **ESP8266 Firmware (TCP/Watchdog)** | Active eviction of zombie TCP sockets (`stream.stop()`), 10 s unauthenticated client timeout, and bidirectional heartbeat (`0x7A`/`0x7B`). | `iot_hardware/firmware/templates/secure_firmata_wifi/SecureStandardFirmataWiFi.ino` |
| **Firmware Studio (Binaries)** | Strict ESP8266 header checks (`0xE9` at `0x0000` and `0x1000`), unique `TNCFG_MAGIC_V2!` verification, CRC32/XOR/CRC8266 recomputation, and rejection of mock/corrupted binaries on both backend and `WebSerialFlasher`. | `iot_controller/firmware/binary_patcher.py`, `iot_web/components/firmware-studio/WebSerialFlasher.tsx` |

---

## 6. Security Test Suite & Verification

Dedicated automated verification suite:
- **Security Test File:** `iot_controller/tests/test_security_master_taxonomy.py`
  - `test_tn_be_01_safe_localhost_binding_default`: Verifies safe `127.0.0.1` default host binding.
  - `test_tn_ai_01_mcp_defensive_instructions`: Verifies MCP anti-prompt-injection directives and physical invariants.
  - `test_tn_ai_02_toggle_rule_safety_guardrail`: Verifies blocking of AI attempts to disable safety-critical rules.
  - `test_tn_be_04_sse_concurrency_limiting`: Verifies HTTP `429` enforcement under SSE saturation.
  - `test_tn_hw_firmware_defense_comments_and_clamps`: Verifies firmware memory clamps and emergency Hard Stop invariants.
- **Complementary resilience, battery, config, and firmware tests:** `test_secure_firmata_node.py`, `test_env_manager.py`, `test_batteries.py`, `test_firmware.py`, `test_api.py`.
- **Execution command (from repository root):**
  ```bash
  PYTHONPATH=iot_controller python -m unittest discover -s iot_controller/tests -p "test_*.py"
  ```
- **Verified Global Result (2026-11-30):** **145 unit and integration tests passing** (`Ran 145 tests`, `OK`), with 0 regressions.
