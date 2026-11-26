# 🛡️ TerraNode — Registro Consolidado de Auditorías de Seguridad y Remediaciones

**Fecha de Actualización:** 23 de Noviembre de 2026  
**Proyecto:** TerraNode Distributed IoT Architecture (Frontend Next.js, Backend FastAPI, Firmware ESP8266/ESP32, Protocolo MCP)  
**Alcance:** Capa Ciberfísica, Hardware/Firmware, Red IoT, API REST, WebSocket/SSE, Agentes IA Autónomos (MCP) y Frontend.

---

## Índice General
1. [Resumen Ejecutivo de Seguridad Multicapa](#1-resumen-ejecutivo-de-seguridad-multicapa)
2. [Auditoría 1: Evaluación Inicial de Vulnerabilidades (Ciclo SEC-01 a SEC-15)](#2-auditoría-1-evaluación-inicial-de-vulnerabilidades-ciclo-sec-01-a-sec-15)
3. [Auditoría 2: Taxonomía Maestra de Seguridad (Ciclo TN-HW, TN-BE, TN-AI, TN-FE)](#3-auditoría-2-taxonomía-maestra-de-seguridad-ciclo-tn-hw-tn-be-tn-ai-tn-fe)
4. [Trazabilidad de Comentarios en Código Fuente](#4-trazabilidad-de-comentarios-en-código-fuente)
5. [Batería de Pruebas de Seguridad y Verificación](#5-batería-de-pruebas-de-seguridad-y-verificación)

---

## 1. Resumen Ejecutivo de Seguridad Multicapa

El ecosistema TerraNode opera en la intersección crítica entre software de orquestación, agentes de inteligencia artificial autónomos y actuadores de potencia física (bombas de agua de 220V, electroválvulas, servomotores). Para garantizar la integridad física y lógica del sistema, se han ejecutado dos ciclos integrales de auditoría de seguridad:

1. **Auditoría Inicial (SEC):** Focalizada en configuración de secretos en disco, validación de endpoints HTTP, seguridad de red y blindaje básico de firmware y herramientas MCP. Consolidada y resuelta en commit `de0ba46`.
2. **Auditoría Avanzada bajo Taxonomía Maestra v1.1 (TN):** Evaluación exhaustiva aplicando `Master Security Vulnerability Taxonomy.md` (v1.1), incorporando análisis de cadenas de ataque (*Attack Chains*), directivas de aislamiento de telemetría de sensores, seguridad de memoria en microcontroladores (OOB write/read), invariantes ciberfísicos autónomos de hardware (Hard Stop 15m), protección contra agotamiento de recursos (DoS por SSE), contención de inyección indirecta de prompts en agentes MCP y aislamiento de credenciales en memoria del navegador (*Write-Only*).

---

## 2. Auditoría 1: Evaluación Inicial de Vulnerabilidades (Ciclo SEC-01 a SEC-15)
*Estado: Solventado en commit `de0ba46`*.

| Código | Componente | Vulnerabilidad / Hallazgo | Severidad | Solución Implementada | Estado |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **SEC-01** | `iot_controller/api/app.py` | CORS Wildcard permisivo (`*`) con `allow_credentials=True` | ALTA | Orígenes estrictos desde `CORS_ORIGINS` o localhost en desarrollo. | ✅ Solventado |
| **SEC-02** | `iot_controller/config_manager/` | Secretos en claro en `system.yaml` | CRÍTICA | Gestor `EnvSecretManager` (`env_manager.py`) con interpolación `${VAR}` y persistencia a `.env`. | ✅ Solventado |
| **SEC-03** | `SecureStandardFirmataWiFi.ino` | Bypass de autenticación al cambiar modos de pin | CRÍTICA | Verificación estricta de `isNodeAuthenticated` en `setPinModeCallback` y `enableI2CPins`. | ✅ Solventado |
| **SEC-05** | `webhook.py` | SSRF en canales de notificación webhook | ALTA | Validador `is_safe_webhook_url` que bloquea IPs privadas (RFC 1918), loopback, link-local y metadata de cloud (169.254.169.254). | ✅ Solventado |
| **SEC-07B**| `route.ts` (Next.js) | Confused Deputy en proxy de Frontend | MEDIA | Desactivado reenvío ciego de cabeceras sensibles (`Authorization`, `Cookie`) hacia el backend. | ✅ Solventado |
| **SEC-08** | `SecureStandardFirmataWiFi.ino` | Watchdog reseteado por paquetes no autenticados | MEDIA | `lastTrafficMillis` condicionado a `isNodeAuthenticated == true`. | ✅ Solventado |
| **SEC-09** | `device_tools.py` (MCP) | Capacidad destructiva ilimitada por agentes IA | ALTA | Límite forzado de TTL (máx 15 min), acotación de ángulos de servo y soporte para aprobación humana (HITL). | ✅ Solventado |
| **SEC-10** | `next.config.mjs` | Ausencia de cabeceras de seguridad HTTP | BAJA | Inyección de `X-Frame-Options`, `X-Content-Type-Options`, `Referrer-Policy` y `Permissions-Policy`. | ✅ Solventado |
| **SEC-11** | `SecureStandardFirmataWiFi.ino` | Ataque de temporización (Timing Attack) en clave | MEDIA | Comparador en tiempo constante `constantTimeEquals` para tokens de autenticación de nodos. | ✅ Solventado |
| **SEC-12** | `workspace.py` | Path Traversal vía identificador de compilación | ALTA | Validación estricta con regex UUIDv4 en `build_id`. | ✅ Solventado |
| **SEC-13** | `SecureStandardFirmataWiFi.ino` | Relés activos accidentalmente al resetear | ALTA | Modo predeterminado `PIN_MODE_PULLUP` en reinicios para mantener relés active-low en estado apagado. | ✅ Solventado |
| **SEC-15** | `app.py` | Comparación insegura de API Key | MEDIA | Comparación criptográfica en tiempo constante con `secrets.compare_digest`. | ✅ Solventado |

---

## 3. Auditoría 2: Taxonomía Maestra de Seguridad (Ciclo TN-HW, TN-BE, TN-AI, TN-FE)
*Estado: Implementado y verificado en ciclo actual*.

| Código | Taxonomía CWE / OWASP | Componente Afectado | Descripción del Hallazgo | Solución Implementada | Estado |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **TN-HW-01** | CWE-120, CWE-787 | `SecureStandardFirmataWiFi.ino` (template y original) | Buffer Overflow (OOB Write) en buffer I2C de firmware al recibir >61 bytes. | Acotación estricta de `numBytes` a `sizeof(i2cRxData) - 2` (62 bytes) antes del bucle de lectura. | ✅ Solventado |
| **TN-HW-02** | CWE-125 | `SecureStandardFirmataWiFi.ino` (template y original) | Out-of-bounds Read en desplazamiento de la cola de consultas I2C cuando `i == 7`. | Corrección del límite del bucle a `if (i + 1 < I2C_MAX_QUERIES)`. | ✅ Solventado |
| **TN-HW-05** | CWE-1188, SIL Fail-Safe | `SecureStandardFirmataWiFi.ino` (template y original) | Ausencia de interlock físico autónomo en microcontrolador si el backend/IA falla con bomba encendida. | Invariante de hardware autónomo: temporizador en firmware que corta automáticamente cualquier pin activo a los 15 min (`HARD_STOP_MAX_RUNTIME_MS`) e impone 30s de enfriamiento. | ✅ Solventado |
| **TN-BE-01** | CWE-1188, CWE-276 | `settings.py`, `app.py`, `.env.example`, `.env` | Vinculación predeterminada a `0.0.0.0` exponiendo endpoints sin autenticación en desarrollo. | Host binding por defecto restringido a `127.0.0.1` (loopback seguro). Alerta de seguridad si se enlaza a `0.0.0.0` sin clave. | ✅ Solventado |
| **TN-BE-04** | CWE-400, CWE-770 | `iot_controller/api/routes/events.py` | DoS por agotamiento de recursos ante conexiones concurrentes masivas a `/events/stream`. | Semáforo de concurrencia máxima (`MAX_CONCURRENT_SSE_CONNECTIONS = 10`) retornando HTTP 429 Too Many Requests al excederlo. | ✅ Solventado |
| **TN-AI-01** | LLM01:2025, CWE-863 | `iot_controller/mcp_server/server.py` | Instrucciones de agente MCP carentes de directivas defensivas contra inyección indirecta de prompts. | Inyección de directivas maestras: tratar lecturas de sensores y telemetría estrictamente como datos pasivos no ejecutables y prohibir anulación de límites ciberfísicos. | ✅ Solventado |
| **TN-AI-02** | LLM06:2025, CWE-250 | `iot_controller/mcp_server/tools/system_tools.py` | Agentes IA podían desactivar reglas críticas de seguridad (`toggle_rule`) sin supervisión. | Guardrail de seguridad: bloqueo autónomo con `action_blocked: True` si un agente intenta pausar o apagar reglas marcadas como `safety_critical` o de protección física. | ✅ Solventado |
| **TN-FE-01** | CWE-200, CWE-312 | `NotificationsTab.tsx`, `NodesTab.tsx` | Exfiltración de credenciales reales guardadas hacia la memoria del navegador vía botón "ojo". | Principio Write-Only: las credenciales guardadas permanecen enmascaradas y nunca se descargan descifradas al navegador. El botón de visibilidad solo opera sobre texto nuevo que el usuario esté escribiendo activamente. | ✅ Solventado |

---

## 4. Trazabilidad de Comentarios en Código Fuente

Para garantizar la auditabilidad y el cumplimiento del principio de trazabilidad defensiva, cada remediación cuenta con comentarios explícitos en el código fuente referenciando su código de auditoría:

- `// [TN-HW-01]`: Presente en `readAndReportData()` en ambos ficheros `SecureStandardFirmataWiFi.ino` (template y original).
- `// [TN-HW-02]`: Presente en el caso `I2C_STOP_READING` de `sysexCallback()`.
- `// [TN-HW-05]`: Presente en definiciones globales (`HARD_STOP_MAX_RUNTIME_MS`), `setPinValueCallback()`, `digitalWriteCallback()`, `systemResetCallback()` y el bucle principal `loop()`.
- `# [TN-BE-01]`: Presente en `settings.py`, `app.py`, `.env.example` y `.env`.
- `# [TN-BE-04]`: Presente en `iot_controller/api/routes/events.py` en el control de concurrencia de `/stream`.
- `# [TN-AI-01]`: Presente en `iot_controller/mcp_server/server.py` en las instrucciones maestras del servidor MCP.
- `# [TN-AI-02]`: Presente en `iot_controller/mcp_server/tools/system_tools.py` en la herramienta `toggle_rule`.
- `// [TN-FE-01]`: Presente en `NotificationsTab.tsx` y `NodesTab.tsx` en las funciones `toggleShowSecret` y `toggleSecretReveal`.

---

## 5. Batería de Pruebas de Seguridad y Verificación

Se implementó una suite de pruebas automatizada dedicada:
- **Fichero de Test:** `iot_controller/tests/test_security_master_taxonomy.py`
  - `test_tn_be_01_safe_localhost_binding_default`: Valida el host binding por defecto a `127.0.0.1`.
  - `test_tn_ai_01_mcp_defensive_instructions`: Valida directivas anti-inyección de prompts e invariantes en MCP.
  - `test_tn_ai_02_toggle_rule_safety_guardrail`: Valida bloqueo de desactivación de reglas de seguridad por IA.
  - `test_tn_be_04_sse_concurrency_limiting`: Valida respuesta HTTP 429 ante saturación de conexiones SSE.
  - `test_tn_hw_firmware_defense_comments_and_clamps`: Valida la presencia de acotaciones de memoria e invariantes de parada de emergencia en firmware.
- **Resultado Global:** 123 pruebas unitarias y de integración superadas con éxito (`123 passed in 17.35s`), con 0 regresiones.
