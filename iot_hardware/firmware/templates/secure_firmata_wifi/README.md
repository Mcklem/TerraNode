# Secure StandardFirmata WiFi Template

Plantilla oficial de firmware para nodos TerraNode basada en ESP8266 (NodeMCU v2 / ESP-12E).

## Características
- **Autenticación Sysex (0x7E):** Requiere que el controlador TerraNode envíe un token secreto antes de admitir cualquier operación sobre pines o buses.
- **Watchdog Fail-Safe con expulsión de sockets zombi:** Si transcurren más de `WATCHDOG_TIMEOUT_MS` sin tráfico (o 10 s sin autenticar), revoca la sesión, coloca los pines en estado seguro (`INPUT_PULLUP`) y cierra el socket TCP (`stream.stop()`) para aceptar reconexiones inmediatas.
- **Heartbeat bidireccional (0x7A / 0x7B):** Permite al controlador detectar al instante caídas silenciosas o sesiones revocadas.
- **Resiliencia WiFi y Auto-Healing Remoto:** Desactiva `WIFI_MODEM_SLEEP`, activa `WiFi.setAutoReconnect(true)`, reintenta asociación WiFi en segundo plano y ejecuta `ESP.restart()` seguro si el nodo queda aislado más de 3 minutos.
- **Soporte I2C y Servos:** Habilita el control transparente de periféricos mediante Firmata 2.5 con protección de clock-stretch I2C en ESP8266.
