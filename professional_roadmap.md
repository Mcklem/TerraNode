# TerraNode — Hardware & Module Roadmap

> Roadmap for building a hardware-agnostic IoT ecosystem focused on land, agriculture, environmental monitoring and automation.  
> *Status synced with current codebase: November 2026 (`[x]` = implemented and operational in TerraNode). See technical documentation in [`docs/README.md`](docs/README.md).*

---

## 🟢 Phase 1 — Core Sensors & Actuators

**Goal:** Establish the initial hardware abstraction layer and support the most common modules.

### Environmental

* [ ] DS18B20 — Temperature
* [ ] DHT22 / AM2302 — Temperature & Humidity
* [ ] BME280 — Temperature, Humidity & Pressure *(BMP180 Temperature & Pressure currently implemented)*
* [ ] SHT31 / SHT35 — High-accuracy Temperature & Humidity
* [x] LDR — Light level
* [ ] BH1750 — Digital Light Sensor

### Soil

* [x] Capacitive Soil Moisture Sensor
* [ ] Resistive Soil Moisture Sensor
* [ ] DS18B20 — Soil Temperature

### Actuators

* [x] Relay
* [ ] MOSFET
* [x] PWM outputs *(Servo)*
* [x] Digital outputs *(Relay / LED)*
* [ ] Analog outputs

### Basic Utility Sensors

* [ ] HC-SR04 — Distance
* [ ] PIR — Motion
* [ ] Float Switch — Water Level

---

# 🟡 Phase 2 — Irrigation & Water Management

**Goal:** Enable TerraNode to monitor and automate irrigation systems.

### Water Monitoring

* [ ] YF-S201 — Water Flow
* [ ] Industrial Flow Sensors
* [ ] Water Pressure Sensors
* [ ] Ultrasonic Water Level
* [ ] Float Level Sensors

### Irrigation

* [ ] Solenoid Valves
* [ ] DC Pumps
* [ ] Pump Controllers
* [x] Relay-based irrigation
* [ ] MOSFET-based irrigation

### Automation

* [x] Soil moisture based irrigation
* [x] Scheduled irrigation
* [ ] Flow-based irrigation verification
* [ ] Tank level protection
* [ ] Dry-run pump protection
* [x] Automatic irrigation rules

Example:

```text
Soil Moisture < 25%
        ↓
Open irrigation valve
        ↓
Start pump
        ↓
Monitor water flow
        ↓
Soil Moisture > 40%
        ↓
Stop pump
        ↓
Close valve
```

---

# 🟠 Phase 3 — Weather & Environmental Monitoring

**Goal:** Build complete TerraNode weather stations.

### Weather Sensors

* [ ] BME280
* [ ] BME680
* [ ] SHT31 / SHT35
* [ ] UV Sensor
* [ ] Solar Radiation Sensor
* [ ] Rain Gauge
* [ ] Anemometer
* [ ] Wind Vane

### Weather Station

* [x] Temperature monitoring *(BMP180)*
* [ ] Humidity monitoring
* [x] Atmospheric pressure *(BMP180)*
* [ ] Rainfall accumulation
* [ ] Wind speed
* [ ] Wind direction
* [ ] UV monitoring
* [ ] Solar radiation

### Derived Data

* [ ] Dew Point
* [ ] Heat Index
* [ ] Evapotranspiration estimation
* [ ] Irrigation recommendations
* [ ] Frost detection
* [ ] Extreme weather alerts

---

# 🔵 Phase 4 — Advanced Soil Analysis

**Goal:** Extend TerraNode from basic soil monitoring to agricultural analysis.

### Soil Sensors

* [ ] Soil pH
* [ ] Electrical Conductivity (EC)
* [ ] NPK
* [ ] ORP
* [ ] Soil Temperature
* [ ] Soil Moisture

### Soil Analysis

* [ ] Soil moisture trends
* [ ] Soil temperature trends
* [ ] EC monitoring
* [ ] pH monitoring
* [ ] Nutrient monitoring
* [ ] Sensor calibration support

> Professional pH, EC and NPK sensors should be supported through standardized interfaces where possible rather than assuming a specific sensor implementation.

---

# 🟣 Phase 5 — Wireless Communication

**Goal:** Allow TerraNode nodes to operate over large areas with minimal infrastructure.

### Short Range

* [x] Wi-Fi
* [ ] Bluetooth
* [x] BLE *(Read-only BMS monitoring: Eco-Worthy / JBD)*
* [ ] ESP-NOW

### Long Range

* [ ] LoRa
* [ ] LoRaWAN

### Cellular

* [ ] GSM
* [ ] 4G/LTE
* [ ] LTE-M
* [ ] NB-IoT

### Positioning

* [ ] GPS
* [ ] GNSS

### Network Features

* [ ] Node discovery
* [ ] Node registration
* [ ] Node identification
* [x] Connection monitoring *(HealthMonitor + Heartbeat)*
* [ ] Signal strength monitoring
* [ ] Offline operation
* [x] Automatic reconnection
* [ ] Message acknowledgements

---

# 🔴 Phase 6 — Energy & Power Monitoring

**Goal:** Enable autonomous nodes powered by batteries or solar energy.

### Power Monitoring

* [ ] INA219
* [ ] INA226
* [x] Voltage monitoring *(BMS Telemetry)*
* [x] Current monitoring *(BMS Telemetry)*
* [x] Power consumption *(BMS Telemetry)*
* [x] Battery voltage *(Pack & per-cell mV)*
* [x] Battery state estimation *(SOC / SOH / estimated remaining hours)*

### Autonomous Power

* [ ] Solar panels
* [x] Battery systems *(Multi-provider read-only BMS: BLE, HTTP/JSON, Mock)*
* [x] LiFePO₄ support *(Eco-Worthy / JBD 4S–16S)*
* [ ] DC/DC converters
* [ ] Solar charge controllers

### Low Power

* [ ] Deep Sleep
* [ ] Wake-on-event
* [ ] Scheduled wake-up
* [ ] Battery-aware sampling
* [ ] Adaptive transmission intervals

Example:

```text
Battery: 82%
     ↓
Normal sampling

Battery: 35%
     ↓
Reduce sampling frequency

Battery: 15%
     ↓
Low-power mode

Battery: 5%
     ↓
Critical mode
```

---

# ⚫ Phase 7 — Security & Land Monitoring

**Goal:** Monitor physical infrastructure and detect unexpected events.

### Security Sensors

* [ ] PIR
* [ ] Magnetic Door/Window Sensor
* [ ] Vibration Sensor
* [ ] IR Beam
* [ ] Smoke Sensor
* [ ] Temperature/Fire Detection
* [ ] GPS Tracking

### Infrastructure

* [ ] Gate monitoring
* [ ] Door monitoring
* [ ] Fence monitoring
* [ ] Equipment monitoring
* [ ] Water tank monitoring
* [ ] Pump monitoring

### Events

* [ ] Motion detected
* [ ] Gate opened
* [ ] Equipment moved
* [ ] Node relocated
* [ ] Unexpected vibration
* [ ] Temperature anomaly
* [ ] Communication lost

---

# 🟤 Phase 8 — Industrial Connectivity

**Goal:** Connect TerraNode with professional agricultural and industrial equipment.

### Interfaces

* [ ] UART
* [x] I²C
* [ ] SPI
* [x] GPIO
* [x] ADC
* [x] PWM
* [ ] RS-232
* [ ] RS-485

### Industrial Protocols

* [ ] Modbus RTU
* [ ] Modbus TCP
* [ ] MQTT
* [x] HTTP/REST
* [ ] WebSocket *(SSE `/api/v1/events/stream` implemented)*

### Industrial Signals

* [ ] 4–20 mA
* [ ] 0–10 V
* [ ] Digital industrial inputs
* [ ] Digital industrial outputs

### Professional Sensors

* [ ] Industrial temperature
* [ ] Industrial humidity
* [ ] Industrial soil sensors
* [ ] Industrial flow meters
* [ ] Industrial pressure sensors
* [ ] Industrial EC/pH sensors

---

# 🟦 Phase 9 — Supported Hardware Platforms

**Goal:** Keep TerraNode hardware-agnostic.

### Microcontrollers

* [ ] Arduino
* [x] ESP8266
* [ ] ESP32
* [x] NodeMCU
* [ ] ESP32 variants
* [ ] Future MCU platforms

### Edge Computing

* [x] Raspberry Pi
* [x] Linux-based gateways
* [ ] Industrial gateways

### Hardware Abstraction

TerraNode should expose a unified API regardless of the underlying hardware.

```python
node.sensor("temperature").read()

node.sensor("soil_moisture").read()

node.sensor("water_level").read()

node.actuator("irrigation").set(True)

node.actuator("pump").set(False)
```

The application layer should not need to know whether the sensor is connected through:

```text
GPIO
I²C
SPI
UART
RS-485
Modbus
LoRa
Wi-Fi
```

---

# 🚀 Phase 10 — TerraNode Intelligence

**Goal:** Move from monitoring to autonomous decision-making.

### Automation Engine

* [x] Threshold rules *(with hysteresis deadband)*
* [x] Time-based rules *(daily time, interval, cron)*
* [ ] Sensor combinations
* [x] Conditional actions *(actuators + multi-channel alerts)*
* [x] Event triggers *(async EventBus)*
* [x] Scheduled actions *(TimeScheduler with duration timers)*

Example:

```text
IF
    soil_moisture < 25%
AND
    rain_probability < threshold
AND
    water_tank > minimum_level

THEN
    start irrigation
```

### Advanced Features

* [x] Historical analysis *(SQLite WAL time-series, charts & paginated API)*
* [ ] Anomaly detection
* [ ] Predictive irrigation
* [ ] Weather-aware irrigation
* [ ] Water consumption optimization
* [ ] Battery optimization
* [ ] Predictive maintenance

---

# 🏗️ TerraNode Architecture

The long-term architecture should separate hardware from application logic:

```text
┌─────────────────────────────────────┐
│           Applications              │
│     Mobile / Web / Services         │
└──────────────────┬──────────────────┘
                   │
┌──────────────────▼──────────────────┐
│            TerraNode API             │
│              HLAPI                  │
└──────────────────┬──────────────────┘
                   │
┌──────────────────▼──────────────────┐
│         TerraNode Core              │
│ Nodes / Sensors / Actuators / Events│
└──────────────────┬──────────────────┘
                   │
┌──────────────────▼──────────────────┐
│      Hardware Abstraction Layer     │
└──────────────────┬──────────────────┘
                   │
       ┌───────────┼───────────┐
       │           │           │
     ESP32      ESP8266      Arduino
       │           │           │
    Sensors     Sensors    Actuators
```

## Guiding Principle

> **TerraNode should abstract the hardware, not expose it.**

A TerraNode application should work with **capabilities and concepts** rather than specific hardware models.

```text
"temperature"
"humidity"
"soil_moisture"
"water_flow"
"water_level"
"irrigation"
"pump"
"light"
"wind"
"rain"
```

This allows the same high-level software to operate with hobbyist hardware, agricultural sensors, industrial equipment, and future TerraNode-compatible devices.
