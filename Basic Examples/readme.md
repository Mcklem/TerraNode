# NodeMCU + Firmata WiFi — Standalone Hardware Examples & Wiring Guide

> **Note:** This folder contains **standalone Python scripts** using `pymata4` directly to test individual electronic components before integrating them into the full TerraNode platform. For the complete system (REST API, web dashboard, automation rules, schedules, BMS batteries, and Firmware Studio), see [`../README.md`](../README.md) and [`../docs/README.md`](../docs/README.md).

### Included Scripts

| Script | Component / Purpose |
| :--- | :--- |
| [`hello_world.py`](hello_world.py) | Minimal TCP connection smoke test against Firmata Wi-Fi |
| [`heartbeat.py`](heartbeat.py) | Blinks the onboard LED (GPIO2 / `D4`) to verify connectivity and round-trip latency |
| [`relay.py`](relay.py) | Toggles a digital relay module ON/OFF |
| [`ldr.py`](ldr.py) | Reads an analog LDR light sensor on `A0` |
| [`capacitive_moisture_sensor.py`](capacitive_moisture_sensor.py) | Reads an analog capacitive soil moisture sensor on `A0` |
| [`servo.py`](servo.py) | Sweeps a PWM servo motor (`0°–180°`) |
| [`bmp180_gy-68.py`](bmp180_gy-68.py) | Reads I²C temperature, atmospheric pressure, and estimated altitude (`0x77`) |

Quick dependency installation for these standalone scripts:

```bash
pip install -r requirements.txt
```

---

These examples use a **NodeMCU (ESP8266)** running **StandardFirmataWiFi** so Python can read sensors and drive actuators over Wi-Fi TCP.

```text
┌─────────────────┐       WiFi / Firmata        ┌─────────────────┐
│                 │ ◄─────────────────────────► │                 │
│     Python      │                             │     NodeMCU     │
│                 │      TCP/IP port 3030       │    ESP8266      │
└─────────────────┘                             └────────┬────────┘
                                                         │
                         ┌───────────────────────────────┼───────────────────────────────┐
                         │                               │                               │
                       RELAY                            LDR                            SERVO
                                                                                         │
                                                                                      BMP180
                                                                                       (I²C)
```

Default test parameters used in the scripts:

```text
NodeMCU IP:       192.168.1.37
Firmata Port:     3030
Firmware:         StandardFirmataWiFi
Transport:        Wi-Fi / TCP-IP
Python Client:    Pymata4
```

---

## 1. Relay Module

Allows Python to switch external high-power loads safely through an isolated relay module.

### Wiring

```text
NodeMCU                 Relay Module
────────                ────────────
Digital GPIO ─────────► IN
GND          ─────────► GND
VIN / 5V*    ─────────► VCC
```

> *Supply voltage depends on your relay board; many modules require 5 V.*

Typical applications: water pumps, lighting, solenoid valves, fans, or external contactors.

---

## 2. LDR Light Sensor

Measures relative ambient light levels via a voltage divider wired to `A0`:

```text
                 3.3V
                  │
                 LDR
                  │
                  ├──────────► A0 (NodeMCU)
                  │
              Resistor
               (≈10 kΩ)
                  │
                 GND
```

> Lower resistance = brighter light. Whether higher analog readings represent light or darkness depends on whether the LDR is placed on the upper or lower leg of the divider.

---

## 3. Capacitive Soil Moisture Sensor

Analog output wired directly to `A0` (powered from `3.3V` and `GND`). In the full TerraNode controller (`soil_moisture` driver), raw readings are calibrated using `dry` and `wet` reference values into `0–100%`.

---

## 4. Servo Motor (PWM)

### Wiring

```text
Servo                    NodeMCU / External PSU
─────                    ──────────────────────
Red         ───────────► +5V power
Brown/Black ───────────► GND (shared with NodeMCU GND)
Orange/Yel  ───────────► Digital PWM GPIO (e.g. D6 / D7)
```

> **Important:** Share ground (`GND`) between the external 5 V supply and the NodeMCU. Do not power medium or large servos directly from the NodeMCU regulator. Control range: `0°–180°`.

---

## 5. BMP180 / GY-68 (I²C Temperature, Pressure & Altitude)

- **I²C Address:** `0x77`
- **Chip ID Check:** Register `0xD0` returns `0x55`

### Wiring (NodeMCU ESP8266)

```text
BMP180 / GY-68          NodeMCU
──────────────          ───────
VCC          ─────────► 3.3V
GND          ─────────► GND
SDA          ─────────► D2 / GPIO4
SCL          ─────────► D1 / GPIO5
```

```text
                 NodeMCU
              ┌─────────────┐
3.3V ─────────┤ 3.3V     D2 ├──────── SDA
GND  ─────────┤ GND      D1 ├──────── SCL
              └─────────────┘
                     │ I²C
                     ▼
              ┌─────────────┐
              │ BMP180/GY68 │
              └─────────────┘
```

Python fetches the 11 internal EEPROM calibration coefficients (`AC1`–`AC6`, `B1`, `B2`, `MB`, `MC`, `MD`) and compensates raw temperature (`UT`) and pressure (`UP`) into °C, hPa, and estimated altitude (m).

---

## Tested Components Summary

| Component                  | Type           | Interface      | Status  |
| -------------------------- | -------------- | -------------- | ------- |
| NodeMCU ESP8266            | Controller     | Wi-Fi / Firmata| Working |
| Relay                      | Digital Output | GPIO           | Working |
| LDR                        | Analog Input   | A0             | Working |
| Capacitive Soil Moisture   | Analog Input   | A0             | Working |
| Servo                      | PWM Output     | GPIO           | Working |
| BMP180 / GY-68             | Environmental  | I²C (`0x77`)   | Working |
