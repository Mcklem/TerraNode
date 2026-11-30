/*
  SecureStandardFirmataWiFi.ino
  Extension of StandardFirmataWiFi with Mandatory Node Unique Key Authentication
  and Fail-Safe Watchdog protection.

  Copyright (C) TerraNode IoT Architecture.
*/

#include <Servo.h>
#include <Wire.h>
#include <Firmata.h>
#if defined(ESP8266)
  #include <pgmspace.h>
#endif

#include "utility/firmataDebug.h"
#include "wifiConfig.h"

#define I2C_WRITE                   B00000000
#define I2C_READ                    B00001000
#define I2C_READ_CONTINUOUSLY       B00010000
#define I2C_STOP_READING            B00011000
#define I2C_READ_WRITE_MODE_MASK    B00011000
#define I2C_10BIT_ADDRESS_MODE_MASK B00100000
#define I2C_END_TX_MASK             B01000000
#define I2C_STOP_TX                 1
#define I2C_RESTART_TX              0
#define I2C_MAX_QUERIES             8
#define I2C_REGISTER_NOT_SPECIFIED  -1

#define MINIMUM_SAMPLING_INTERVAL   1
#define MAX_CONN_ATTEMPTS           20

// Custom Security & Watchdog Sysex Command Definitions
#define SYSEX_HEARTBEAT_PING        0x7A
#define SYSEX_HEARTBEAT_PONG        0x7B
#define SYSEX_AUTH_REQUEST          0x7E
#define SYSEX_AUTH_RESPONSE         0x7F

#define WATCHDOG_TIMEOUT_MS         {{WATCHDOG_TIMEOUT_MS}}
// Evict unauthenticated TCP clients that stall without authenticating (prevents port-3030 squatting)
#define UNAUTH_CLIENT_TIMEOUT_MS    10000UL
// Periodic non-blocking WiFi re-association cadence if AP/router drops
#define WIFI_RETRY_INTERVAL_MS      15000UL
// Autonomous self-healing reboot if isolated (no WiFi or no valid host traffic) for 3 minutes
#define ISOLATION_REBOOT_TIMEOUT_MS 180000UL

// =============================================================================
// EMBEDDED BINARY CONFIGURATION BLOCK (ZERO-COMPILER BINARY PATCHING)
// =============================================================================
#define TN_CFG_MAGIC_STR      "TNCFG_MAGIC_V2!"
#define TN_CFG_VERSION        2UL
#define TN_CFG_FLAG_STATIC_IP (1UL << 0)
#define TN_CFG_FLAG_USE_TLS   (1UL << 1)

struct __attribute__((packed, aligned(4))) TerraNodeConfigBlock {
  char     magic[16];            // "TNCFG_MAGIC_V2!" + '\0'
  uint32_t version;              // 2
  uint32_t struct_size;          // 328
  uint32_t crc32;                // IEEE CRC32 over bytes [28..327] (0 = unpatched compile-time default)
  uint32_t flags;                // bit 0 = use_static_ip, bit 1 = use_tls
  uint16_t server_port;          // e.g. 3030
  uint16_t reserved;             // 0
  uint32_t watchdog_timeout_ms;  // e.g. 10000
  char     wifi_ssid[64];
  char     wifi_pass[64];
  char     node_auth_key[64];
  char     node_hostname[48];
  char     static_ip[16];
  char     gateway_ip[16];
  char     subnet_mask[16];
};
static_assert(sizeof(TerraNodeConfigBlock) == 328, "TerraNodeConfigBlock must be 328 bytes");

static const TerraNodeConfigBlock TN_EMBEDDED_CONFIG PROGMEM __attribute__((used, aligned(4))) = {
  TN_CFG_MAGIC_STR,
  TN_CFG_VERSION,
  sizeof(TerraNodeConfigBlock),
  0UL,
  ((USE_STATIC_IP == 1) ? TN_CFG_FLAG_STATIC_IP : 0UL) | ((IS_TLS_ENABLED == 1) ? TN_CFG_FLAG_USE_TLS : 0UL),
  (uint16_t)SERVER_PORT,
  0,
  (uint32_t)WATCHDOG_TIMEOUT_MS,
  SECRET_WIFI_SSID,
  SECRET_WIFI_PASS,
  SECRET_NODE_AUTH_KEY,
  SECRET_NODE_HOSTNAME,
  STATIC_IP_STR,
  GATEWAY_IP_STR,
  SUBNET_MASK_STR
};

/*==============================================================================
 * GLOBAL VARIABLES
 *============================================================================*/

WiFiServerStream* g_stream = nullptr;
TerraNodeConfigBlock activeConfig;

bool isNodeAuthenticated = false;
bool isClientConnected = false;
unsigned long lastTrafficMillis = 0;
unsigned long clientConnectedMillis = 0;
unsigned long lastValidSessionMillis = 0;
unsigned long lastWifiRetryMillis = 0;

int connectionAttempts = 0;
bool streamConnected = false;

int analogInputsToReport = 0;
byte reportPINs[TOTAL_PORTS];
byte previousPINs[TOTAL_PORTS];
byte portConfigInputs[TOTAL_PORTS];

unsigned long currentMillis;
unsigned long previousMillis;
unsigned int samplingInterval = 19;

struct i2c_device_info {
  byte addr;
  int reg;
  byte bytes;
  byte stopTX;
};

i2c_device_info query[I2C_MAX_QUERIES];
byte i2cRxData[64];
boolean isI2CEnabled = false;
signed char queryIndex = -1;
unsigned int i2cReadDelayTime = 0;

Servo servos[MAX_SERVOS];
byte servoPinMap[TOTAL_PINS];
byte detachedServos[MAX_SERVOS];
byte detachedServoCount = 0;
byte servoCount = 0;

// [TN-HW-05] Cyber-Physical Autonomous Hard Stop Invariant
// Microcontroller fail-safe: Force shutdown if any output pin is energized continuously > 15 minutes (900,000 ms)
#define HARD_STOP_MAX_RUNTIME_MS 900000UL
#define HARD_STOP_COOLDOWN_MS    30000UL
unsigned long pinTurnedOnMillis[TOTAL_PINS] = {0};
unsigned long pinCooldownUntilMillis[TOTAL_PINS] = {0};

boolean isResetting = false;

void setPinModeCallback(byte, int);
void reportAnalogCallback(byte analogPin, int value);
void sysexCallback(byte, byte, byte*);

/* utility functions */
bool constantTimeEquals(const char* a, const char* b, size_t maxLen) {
  unsigned char result = 0;
  for (size_t i = 0; i < maxLen; i++) {
    result |= (a[i] ^ b[i]);
    if (a[i] == '\0' || b[i] == '\0') {
      if (a[i] != b[i]) result |= 0xFF;
      break;
    }
  }
  return result == 0;
}
byte failedAuthAttempts = 0;

void wireWrite(byte data) {
  Wire.write((byte)data);
}

byte wireRead(void) {
  return Wire.read();
}

void attachServo(byte pin, int minPulse, int maxPulse) {
  if (!isNodeAuthenticated) return;
  if (servoCount < MAX_SERVOS) {
    if (detachedServoCount > 0) {
      servoPinMap[pin] = detachedServos[detachedServoCount - 1];
      detachedServoCount--;
    } else {
      servoPinMap[pin] = servoCount;
      servoCount++;
    }
    if (minPulse > 0 && maxPulse > 0) {
      servos[servoPinMap[pin]].attach(PIN_TO_DIGITAL(pin), minPulse, maxPulse);
    } else {
      servos[servoPinMap[pin]].attach(PIN_TO_DIGITAL(pin));
    }
  } else {
    Firmata.sendString("Max servos attached");
  }
}

void detachServo(byte pin) {
  servos[servoPinMap[pin]].detach();
  if (servoPinMap[pin] == servoCount && servoCount > 0) {
    servoCount--;
  } else if (servoCount > 0) {
    detachedServoCount++;
    detachedServos[detachedServoCount - 1] = servoPinMap[pin];
  }
  servoPinMap[pin] = 255;
}

void enableI2CPins() {
  if (!isNodeAuthenticated) return;
  for (byte i = 0; i < TOTAL_PINS; i++) {
    if (IS_PIN_I2C(i)) {
      setPinModeCallback(i, PIN_MODE_I2C);
    }
  }
  isI2CEnabled = true;
  Wire.begin();
#if defined(ESP8266)
  // Prevent a faulty or disconnected I2C sensor (e.g. BMP180) from stalling the MCU indefinitely
  Wire.setClockStretchLimit(15000);
#endif
}

void disableI2CPins() {
  isI2CEnabled = false;
  queryIndex = -1;
}

void readAndReportData(byte address, int theRegister, byte numBytes, byte stopTX) {
  if (!isNodeAuthenticated) return;

  // [TN-HW-01] Clamp numBytes to prevent buffer overflow (OOB write) in i2cRxData[64]
  const byte maxAllowed = sizeof(i2cRxData) - 2;
  if (numBytes > maxAllowed) {
    numBytes = maxAllowed;
  }

  if (theRegister != I2C_REGISTER_NOT_SPECIFIED) {
    Wire.beginTransmission(address);
    wireWrite((byte)theRegister);
    Wire.endTransmission(stopTX);
    if (i2cReadDelayTime > 0) delayMicroseconds(i2cReadDelayTime);
  } else {
    theRegister = 0;
  }

  Wire.requestFrom(address, numBytes);
  if (numBytes < Wire.available()) {
    Firmata.sendString("I2C: Too many bytes received");
  } else if (numBytes > Wire.available()) {
    Firmata.sendString("I2C: Too few bytes received");
    numBytes = Wire.available();
  }
  // [TN-HW-01] Ensure numBytes does not exceed buffer capacity after checking Wire.available()
  if (numBytes > maxAllowed) {
    numBytes = maxAllowed;
  }

  i2cRxData[0] = address;
  i2cRxData[1] = theRegister;
  for (int i = 0; i < numBytes && Wire.available(); i++) {
    i2cRxData[2 + i] = wireRead();
  }
  Firmata.sendSysex(SYSEX_I2C_REPLY, numBytes + 2, i2cRxData);
}

void outputPort(byte portNumber, byte portValue, byte forceSend) {
  portValue = portValue & portConfigInputs[portNumber];
  if (forceSend || previousPINs[portNumber] != portValue) {
    Firmata.sendDigitalPort(portNumber, portValue);
    previousPINs[portNumber] = portValue;
  }
}

void checkDigitalInputs(void) {
  if (!isNodeAuthenticated) return;
  if (TOTAL_PORTS > 0 && reportPINs[0]) outputPort(0, readPort(0, portConfigInputs[0]), false);
  if (TOTAL_PORTS > 1 && reportPINs[1]) outputPort(1, readPort(1, portConfigInputs[1]), false);
  if (TOTAL_PORTS > 2 && reportPINs[2]) outputPort(2, readPort(2, portConfigInputs[2]), false);
  if (TOTAL_PORTS > 3 && reportPINs[3]) outputPort(3, readPort(3, portConfigInputs[3]), false);
}

void setPinModeCallback(byte pin, int mode) {
  if (Firmata.getPinMode(pin) == PIN_MODE_IGNORE) return;
  if (!isNodeAuthenticated && !isResetting) return;

  if (Firmata.getPinMode(pin) == PIN_MODE_I2C && isI2CEnabled && mode != PIN_MODE_I2C) {
    disableI2CPins();
  }
  if (IS_PIN_DIGITAL(pin) && mode != PIN_MODE_SERVO) {
    if (servoPinMap[pin] < MAX_SERVOS && servos[servoPinMap[pin]].attached()) {
      detachServo(pin);
    }
  }
  if (IS_PIN_ANALOG(pin)) {
    reportAnalogCallback(PIN_TO_ANALOG(pin), mode == PIN_MODE_ANALOG ? 1 : 0);
  }
  if (IS_PIN_DIGITAL(pin)) {
    if (mode == INPUT || mode == PIN_MODE_PULLUP) {
      portConfigInputs[pin / 8] |= (1 << (pin & 7));
    } else {
      portConfigInputs[pin / 8] &= ~(1 << (pin & 7));
    }
  }
  Firmata.setPinState(pin, 0);
  switch (mode) {
    case PIN_MODE_ANALOG:
      if (IS_PIN_ANALOG(pin)) {
        if (IS_PIN_DIGITAL(pin)) pinMode(PIN_TO_DIGITAL(pin), INPUT);
        Firmata.setPinMode(pin, PIN_MODE_ANALOG);
      }
      break;
    case INPUT:
      if (IS_PIN_DIGITAL(pin)) {
        pinMode(PIN_TO_DIGITAL(pin), INPUT);
        Firmata.setPinMode(pin, INPUT);
      }
      break;
    case PIN_MODE_PULLUP:
      if (IS_PIN_DIGITAL(pin)) {
        pinMode(PIN_TO_DIGITAL(pin), INPUT_PULLUP);
        Firmata.setPinMode(pin, PIN_MODE_PULLUP);
        Firmata.setPinState(pin, 1);
      }
      break;
    case OUTPUT:
      if (IS_PIN_DIGITAL(pin)) {
        pinMode(PIN_TO_DIGITAL(pin), OUTPUT);
        digitalWrite(PIN_TO_DIGITAL(pin), LOW);
        Firmata.setPinMode(pin, OUTPUT);
      }
      break;
    case PIN_MODE_PWM:
      if (IS_PIN_PWM(pin)) {
        pinMode(PIN_TO_PWM(pin), OUTPUT);
        analogWrite(PIN_TO_PWM(pin), 0);
        Firmata.setPinMode(pin, PIN_MODE_PWM);
      }
      break;
    case PIN_MODE_SERVO:
      if (IS_PIN_DIGITAL(pin)) {
        Firmata.setPinMode(pin, PIN_MODE_SERVO);
        if (servoPinMap[pin] == 255 || !servos[servoPinMap[pin]].attached()) {
          attachServo(pin, -1, -1);
        }
      }
      break;
    case PIN_MODE_I2C:
      if (IS_PIN_I2C(pin)) Firmata.setPinMode(pin, PIN_MODE_I2C);
      break;
  }
}

void setPinValueCallback(byte pin, int value) {
  if (!isNodeAuthenticated) return;
  if (pin < TOTAL_PINS && IS_PIN_DIGITAL(pin)) {
    if (Firmata.getPinMode(pin) == OUTPUT) {
      // [TN-HW-05] Cyber-Physical Autonomous Hard Stop & Cooldown check
      unsigned long now = millis();
      if (value != 0) {
        if (now < pinCooldownUntilMillis[pin]) {
          Firmata.sendString("HARD_STOP: Pin is in cooldown period");
          return;
        }
        if (pinTurnedOnMillis[pin] == 0) {
          pinTurnedOnMillis[pin] = now;
        }
      } else {
        pinTurnedOnMillis[pin] = 0;
      }
      Firmata.setPinState(pin, value);
      digitalWrite(PIN_TO_DIGITAL(pin), value);
    }
  }
}

void analogWriteCallback(byte pin, int value) {
  if (!isNodeAuthenticated) return;
  if (pin < TOTAL_PINS) {
    switch (Firmata.getPinMode(pin)) {
      case PIN_MODE_SERVO:
        if (IS_PIN_DIGITAL(pin)) servos[servoPinMap[pin]].write(value);
        Firmata.setPinState(pin, value);
        break;
      case PIN_MODE_PWM:
        if (IS_PIN_PWM(pin)) analogWrite(PIN_TO_PWM(pin), value);
        Firmata.setPinState(pin, value);
        break;
    }
  }
}

void digitalWriteCallback(byte port, int value) {
  if (!isNodeAuthenticated) return;
  byte pin, lastPin, pinValue, mask = 1, pinWriteMask = 0;
  unsigned long now = millis();
  if (port < TOTAL_PORTS) {
    lastPin = port * 8 + 8;
    if (lastPin > TOTAL_PINS) lastPin = TOTAL_PINS;
    for (pin = port * 8; pin < lastPin; pin++) {
      if (IS_PIN_DIGITAL(pin)) {
        if (Firmata.getPinMode(pin) == OUTPUT || Firmata.getPinMode(pin) == INPUT) {
          pinValue = ((byte)value & mask) ? 1 : 0;
          if (Firmata.getPinMode(pin) == OUTPUT) {
            // [TN-HW-05] Cyber-Physical Autonomous Hard Stop & Cooldown check
            if (pinValue == 1) {
              if (now < pinCooldownUntilMillis[pin]) {
                pinValue = 0;
                value &= ~mask;
              } else if (pinTurnedOnMillis[pin] == 0) {
                pinTurnedOnMillis[pin] = now;
              }
            } else {
              pinTurnedOnMillis[pin] = 0;
            }
            pinWriteMask |= mask;
          }
          Firmata.setPinState(pin, pinValue);
        }
      }
      mask = mask << 1;
    }
    writePort(port, (byte)value, pinWriteMask);
  }
}

void reportAnalogCallback(byte analogPin, int value) {
  if (!isNodeAuthenticated) return;
  if (analogPin < TOTAL_ANALOG_PINS) {
    if (value == 0) {
      analogInputsToReport = analogInputsToReport & ~(1 << analogPin);
    } else {
      analogInputsToReport = analogInputsToReport | (1 << analogPin);
      if (!isResetting) Firmata.sendAnalog(analogPin, analogRead(analogPin));
    }
  }
}

void reportDigitalCallback(byte port, int value) {
  if (!isNodeAuthenticated) return;
  if (port < TOTAL_PORTS) {
    reportPINs[port] = (byte)value;
    if (value) outputPort(port, readPort(port, portConfigInputs[port]), true);
  }
}

void sysexCallback(byte command, byte argc, byte *argv) {
  if (command == SYSEX_HEARTBEAT_PING) {
    // 0x7A (SAMPLING_INTERVAL) also serves as TerraNode's backwards-compatible heartbeat PING
    if (argc > 1) {
      samplingInterval = argv[0] + (argv[1] << 7);
      if (samplingInterval < MINIMUM_SAMPLING_INTERVAL) {
        samplingInterval = MINIMUM_SAMPLING_INTERVAL;
      }
    }
    unsigned long now = millis();
    if (isNodeAuthenticated) {
      lastTrafficMillis = now;
      lastValidSessionMillis = now;
    }
    // Reply with PONG carrying current auth state (1 = authenticated, 0 = unauthenticated)
    // so the host immediately detects session revocations or silent TCP stalls.
    byte pong[1] = { isNodeAuthenticated ? (byte)1 : (byte)0 };
    Firmata.sendSysex(SYSEX_HEARTBEAT_PONG, 1, pong);
    stream.flush();
    return;
  }

  if (command == SYSEX_AUTH_REQUEST) {
    // Reconstruct key string from Firmata 7-bit encoded bytes
    char keyBuffer[64];
    byte keyLen = 0;
    for (byte i = 0; i + 1 < argc && keyLen < 63; i += 2) {
      byte charByte = argv[i] | (argv[i + 1] << 7);
      keyBuffer[keyLen++] = (char)charByte;
    }
    keyBuffer[keyLen] = '\0';

    byte authStatus = 0;
    if (activeConfig.node_auth_key[0] != '\0' && constantTimeEquals(keyBuffer, activeConfig.node_auth_key, 64)) {
      isNodeAuthenticated = true;
      lastTrafficMillis = millis();
      lastValidSessionMillis = lastTrafficMillis;
      previousMillis = lastTrafficMillis;
      failedAuthAttempts = 0;
      authStatus = 1;
    } else {
      isNodeAuthenticated = false;
      failedAuthAttempts++;
      if (failedAuthAttempts >= 3) {
        delay(1000); // Throttling brute-force attempts
      }
      authStatus = 0;
    }

    byte reply[1] = { authStatus };
    Firmata.sendSysex(SYSEX_AUTH_RESPONSE, 1, reply);
    stream.flush();
    return;
  }

  // System discovery queries (read-only capability & pin structure queries)
  switch (command) {
    case CAPABILITY_QUERY:
      Firmata.write(START_SYSEX);
      Firmata.write(CAPABILITY_RESPONSE);
      for (byte pin = 0; pin < TOTAL_PINS; pin++) {
        if (IS_PIN_DIGITAL(pin)) {
          Firmata.write((byte)INPUT);
          Firmata.write(1);
          Firmata.write((byte)PIN_MODE_PULLUP);
          Firmata.write(1);
          Firmata.write((byte)OUTPUT);
          Firmata.write(1);
        }
        if (IS_PIN_ANALOG(pin)) {
          Firmata.write(PIN_MODE_ANALOG);
          Firmata.write(10);
        }
        if (IS_PIN_PWM(pin)) {
          Firmata.write(PIN_MODE_PWM);
          Firmata.write(DEFAULT_PWM_RESOLUTION);
        }
        if (IS_PIN_DIGITAL(pin)) {
          Firmata.write(PIN_MODE_SERVO);
          Firmata.write(14);
        }
        if (IS_PIN_I2C(pin)) {
          Firmata.write(PIN_MODE_I2C);
          Firmata.write(1);
        }
        Firmata.write(127);
      }
      Firmata.write(END_SYSEX);
      stream.flush();
      return;
    case PIN_STATE_QUERY:
      if (argc > 0) {
        byte pin = argv[0];
        Firmata.write(START_SYSEX);
        Firmata.write(PIN_STATE_RESPONSE);
        Firmata.write(pin);
        if (pin < TOTAL_PINS) {
          Firmata.write(Firmata.getPinMode(pin));
          Firmata.write((byte)Firmata.getPinState(pin) & 0x7F);
          if (Firmata.getPinState(pin) & 0xFF80) Firmata.write((byte)(Firmata.getPinState(pin) >> 7) & 0x7F);
          if (Firmata.getPinState(pin) & 0xC000) Firmata.write((byte)(Firmata.getPinState(pin) >> 14) & 0x7F);
        }
        Firmata.write(END_SYSEX);
        stream.flush();
      }
      return;
    case ANALOG_MAPPING_QUERY:
      Firmata.write(START_SYSEX);
      Firmata.write(ANALOG_MAPPING_RESPONSE);
      for (byte pin = 0; pin < TOTAL_PINS; pin++) {
        Firmata.write(IS_PIN_ANALOG(pin) ? PIN_TO_ANALOG(pin) : 127);
      }
      Firmata.write(END_SYSEX);
      stream.flush();
      return;
  }

  // ALL HARDWARE MUTATION COMMANDS (I2C, SERVO, PIN WRITES) ARE STRICTLY BLOCKED UNTIL AUTHENTICATED:
  if (!isNodeAuthenticated) return;

  byte mode, slaveAddress, data, stopTX;
  int slaveRegister;
  unsigned int delayTime;

  switch (command) {
    case I2C_REQUEST:
      mode = argv[1] & I2C_READ_WRITE_MODE_MASK;
      if (argv[1] & I2C_10BIT_ADDRESS_MODE_MASK) {
        Firmata.sendString("10-bit addressing not supported");
        return;
      } else {
        slaveAddress = argv[0];
      }

      if (argv[1] & I2C_END_TX_MASK) {
        stopTX = I2C_RESTART_TX;
      } else {
        stopTX = I2C_STOP_TX;
      }

      switch (mode) {
        case I2C_WRITE:
          Wire.beginTransmission(slaveAddress);
          for (byte i = 2; i < argc; i += 2) {
            data = argv[i] + (argv[i + 1] << 7);
            wireWrite(data);
          }
          Wire.endTransmission();
          delayMicroseconds(70);
          break;
        case I2C_READ:
          if (argc == 6) {
            slaveRegister = argv[2] + (argv[3] << 7);
            data = argv[4] + (argv[5] << 7);
          } else {
            slaveRegister = I2C_REGISTER_NOT_SPECIFIED;
            data = argv[2] + (argv[3] << 7);
          }
          readAndReportData(slaveAddress, (int)slaveRegister, data, stopTX);
          break;
        case I2C_READ_CONTINUOUSLY:
          if ((queryIndex + 1) >= I2C_MAX_QUERIES) {
            Firmata.sendString("too many queries");
            break;
          }
          if (argc == 6) {
            slaveRegister = argv[2] + (argv[3] << 7);
            data = argv[4] + (argv[5] << 7);
          } else {
            slaveRegister = (int)I2C_REGISTER_NOT_SPECIFIED;
            data = argv[2] + (argv[3] << 7);
          }
          queryIndex++;
          query[queryIndex].addr = slaveAddress;
          query[queryIndex].reg = slaveRegister;
          query[queryIndex].bytes = data;
          query[queryIndex].stopTX = stopTX;
          break;
        case I2C_STOP_READING:
          byte queryIndexToSkip;
          if (queryIndex <= 0) {
            queryIndex = -1;
          } else {
            queryIndexToSkip = 0;
            for (byte i = 0; i < queryIndex + 1; i++) {
              if (query[i].addr == slaveAddress) {
                queryIndexToSkip = i;
                break;
              }
            }
            // [TN-HW-02] Prevent OOB read by ensuring i + 1 < I2C_MAX_QUERIES
            for (byte i = queryIndexToSkip; i < queryIndex + 1; i++) {
              if (i + 1 < I2C_MAX_QUERIES) {
                query[i].addr = query[i + 1].addr;
                query[i].reg = query[i + 1].reg;
                query[i].bytes = query[i + 1].bytes;
                query[i].stopTX = query[i + 1].stopTX;
              }
            }
            queryIndex--;
          }
          break;
        default:
          break;
      }
      break;
    case I2C_CONFIG:
      delayTime = (argv[0] + (argv[1] << 7));
      if (argc > 1 && delayTime > 0) i2cReadDelayTime = delayTime;
      if (!isI2CEnabled) enableI2CPins();
      break;
    case SERVO_CONFIG:
      if (argc > 4) {
        byte pin = argv[0];
        int minPulse = argv[1] + (argv[2] << 7);
        int maxPulse = argv[3] + (argv[4] << 7);
        if (IS_PIN_DIGITAL(pin)) {
          if (servoPinMap[pin] < MAX_SERVOS && servos[servoPinMap[pin]].attached()) detachServo(pin);
          attachServo(pin, minPulse, maxPulse);
          setPinModeCallback(pin, PIN_MODE_SERVO);
        }
      }
      break;
  }
}

void systemResetCallback() {
  isResetting = true;
  isNodeAuthenticated = false;
  if (isI2CEnabled) disableI2CPins();

  for (byte i = 0; i < TOTAL_PORTS; i++) {
    reportPINs[i] = false;
    portConfigInputs[i] = 0;
    previousPINs[i] = 0;
  }

  for (byte i = 0; i < TOTAL_PINS; i++) {
    // [TN-HW-05] Reset continuous runtime and cooldown tracking on system reset
    pinTurnedOnMillis[i] = 0;
    pinCooldownUntilMillis[i] = 0;
    if (IS_PIN_ANALOG(i)) {
      setPinModeCallback(i, PIN_MODE_ANALOG);
    } else if (IS_PIN_DIGITAL(i)) {
      // Safe fail-safe default: Set to PIN_MODE_PULLUP (INPUT_PULLUP) so GPIOs remain HIGH/high-impedance.
      // This prevents active-low relays from unintentionally triggering during reset, watchdog timeout or network drops.
      setPinModeCallback(i, PIN_MODE_PULLUP);
    }
    servoPinMap[i] = 255;
  }
  analogInputsToReport = 0;
  detachedServoCount = 0;
  servoCount = 0;
  isResetting = false;
}

void hostConnectionCallback(byte state) {
  if (state == HOST_CONNECTION_CONNECTED) {
    unsigned long now = millis();
    isClientConnected = true;
    isNodeAuthenticated = false;
    clientConnectedMillis = now;
    lastTrafficMillis = now;
  } else if (state == HOST_CONNECTION_DISCONNECTED) {
    isClientConnected = false;
    isNodeAuthenticated = false;
    systemResetCallback();
  }
}

void forceCloseClientSession() {
  isNodeAuthenticated = false;
  systemResetCallback();
  // Explicitly close underlying WiFiClient so WiFiServerStream::connect_client()
  // immediately stops holding half-open/zombie sockets and accepts new connections.
  stream.stop();
  isClientConnected = false;
}

uint32_t computeConfigCrc32(const uint8_t* data, size_t len) {
  uint32_t crc = 0xFFFFFFFFUL;
  for (size_t i = 0; i < len; i++) {
    crc ^= data[i];
    for (byte b = 0; b < 8; b++) {
      if (crc & 1UL) {
        crc = (crc >> 1) ^ 0xEDB88320UL;
      } else {
        crc >>= 1;
      }
    }
  }
  return ~crc;
}

void loadRuntimeConfig() {
  const void* volatile flashPtr = (const void*)&TN_EMBEDDED_CONFIG;
  memcpy_P(&activeConfig, flashPtr, sizeof(TerraNodeConfigBlock));
  activeConfig.magic[15] = '\0';
  activeConfig.wifi_ssid[63] = '\0';
  activeConfig.wifi_pass[63] = '\0';
  activeConfig.node_auth_key[63] = '\0';
  activeConfig.node_hostname[47] = '\0';
  activeConfig.static_ip[15] = '\0';
  activeConfig.gateway_ip[15] = '\0';
  activeConfig.subnet_mask[15] = '\0';

  if (activeConfig.crc32 != 0UL) {
    const uint8_t* payload = ((const uint8_t*)&activeConfig) + 28;
    uint32_t calc = computeConfigCrc32(payload, sizeof(TerraNodeConfigBlock) - 28);
    if (calc != activeConfig.crc32) {
      DEBUG_PRINTLN("ERROR: Embedded config CRC32 mismatch!");
      activeConfig.wifi_ssid[0] = '\0';
      activeConfig.node_auth_key[0] = '\0';
    }
  }

  if (activeConfig.server_port == 0) {
    activeConfig.server_port = 3030;
  }
  if (activeConfig.watchdog_timeout_ms < 1000UL || activeConfig.watchdog_timeout_ms > 60000UL) {
    activeConfig.watchdog_timeout_ms = 10000UL;
  }
}

void applyStaticIpIfConfigured() {
  if (activeConfig.flags & TN_CFG_FLAG_STATIC_IP) {
    IPAddress local_ip, gateway_ip, subnet_mask;
    if (local_ip.fromString(activeConfig.static_ip) &&
        gateway_ip.fromString(activeConfig.gateway_ip) &&
        subnet_mask.fromString(activeConfig.subnet_mask)) {
      stream.config(local_ip, gateway_ip, subnet_mask);
    }
  }
}

void ignorePins() {
#ifdef IS_IGNORE_PIN
  for (byte i = 0; i < TOTAL_PINS; i++) {
    if (IS_IGNORE_PIN(i)) Firmata.setPinMode(i, PIN_MODE_IGNORE);
  }
#endif
}

void initTransport() {
  stream.attach(hostConnectionCallback);
#if defined(ESP8266)
  WiFi.persistent(false);
  WiFi.mode(WIFI_STA);
  // Disable modem sleep so TCP keepalives and Firmata heartbeats do not drop between DTIM beacons
  WiFi.setSleepMode(WIFI_NONE_SLEEP);
  WiFi.setAutoReconnect(true);
  if (activeConfig.node_hostname[0] != '\0') {
    WiFi.hostname(activeConfig.node_hostname);
  }
#elif defined(ESP32)
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);
  WiFi.setAutoReconnect(true);
  if (activeConfig.node_hostname[0] != '\0') {
    WiFi.setHostname(activeConfig.node_hostname);
  }
#endif
  applyStaticIpIfConfigured();
  if (activeConfig.wifi_ssid[0] == '\0') {
    DEBUG_PRINTLN("WARNING: Empty WiFi SSID in embedded config.");
    return;
  }
  stream.begin(activeConfig.wifi_ssid, activeConfig.wifi_pass);
  while (WiFi.status() != WL_CONNECTED && ++connectionAttempts <= MAX_CONN_ATTEMPTS) {
    delay(500);
#if defined(ESP8266)
    ESP.wdtFeed();
#endif
  }
}

void maintainNetworkResilience(unsigned long now) {
  if (activeConfig.wifi_ssid[0] == '\0') {
    return;
  }

  // 1. Detect WiFi link loss and recover without blocking loop()
  if (WiFi.status() != WL_CONNECTED) {
    if (isClientConnected || isNodeAuthenticated) {
      forceCloseClientSession();
    }
    if (now - lastWifiRetryMillis >= WIFI_RETRY_INTERVAL_MS) {
      lastWifiRetryMillis = now;
#if defined(ESP8266) || defined(ESP32)
      WiFi.disconnect(false);
      applyStaticIpIfConfigured();
      WiFi.begin(activeConfig.wifi_ssid, activeConfig.wifi_pass);
#endif
    }
  } else if (isClientConnected) {
    // 2. On ESP8266, evict sockets stuck in CLOSE_WAIT / FIN_WAIT / non-ESTABLISHED states immediately
#if defined(ESP8266)
    uint8_t tcpState = stream.status();
    if (tcpState != 4 /* lwIP ESTABLISHED */) {
      forceCloseClientSession();
    }
#endif
    // 3. Evict unauthenticated TCP clients that stall without completing SYSEX_AUTH_REQUEST
    if (isClientConnected && !isNodeAuthenticated && (now - clientConnectedMillis > UNAUTH_CLIENT_TIMEOUT_MS)) {
      forceCloseClientSession();
    }
  }

  // 4. Autonomous remote self-healing: if isolated (no WiFi or no valid authenticated traffic)
  // for ISOLATION_REBOOT_TIMEOUT_MS (3 min), fail-safe all outputs and reboot MCU cleanly.
  if (now - lastValidSessionMillis > ISOLATION_REBOOT_TIMEOUT_MS) {
    forceCloseClientSession();
    delay(100);
#if defined(ESP8266) || defined(ESP32)
    ESP.restart();
#endif
  }
}

void initFirmata() {
  Firmata.setFirmwareVersion(2, 5);
  Firmata.attach(ANALOG_MESSAGE, analogWriteCallback);
  Firmata.attach(DIGITAL_MESSAGE, digitalWriteCallback);
  Firmata.attach(REPORT_ANALOG, reportAnalogCallback);
  Firmata.attach(REPORT_DIGITAL, reportDigitalCallback);
  Firmata.attach(SET_PIN_MODE, setPinModeCallback);
  Firmata.attach(SET_DIGITAL_PIN_VALUE, setPinValueCallback);
  Firmata.attach(START_SYSEX, sysexCallback);
  Firmata.attach(SYSTEM_RESET, systemResetCallback);

  ignorePins();
  Firmata.begin(stream);
  systemResetCallback();
}

void setup() {
  DEBUG_BEGIN(9600);
#if defined(ESP8266)
  ESP.wdtEnable(8000);
#endif
  loadRuntimeConfig();
  g_stream = new WiFiServerStream(activeConfig.server_port);
  initTransport();
  initFirmata();
  unsigned long bootNow = millis();
  lastTrafficMillis = bootNow;
  lastValidSessionMillis = bootNow;
  lastWifiRetryMillis = bootNow;
}

void loop() {
  byte pin, analogPin;
#if defined(ESP8266)
  ESP.wdtFeed();
#endif
  checkDigitalInputs();

  bool hadTraffic = false;
  while (Firmata.available()) {
    hadTraffic = true;
    Firmata.processInput();
  }

  unsigned long loopNow = millis();
  if (hadTraffic) {
    lastTrafficMillis = loopNow;
    if (isNodeAuthenticated) {
      lastValidSessionMillis = loopNow;
    }
  }

  // Fail-Safe Watchdog: If authenticated but no traffic received for watchdog_timeout_ms,
  // revoke auth, put all outputs in fail-safe state, AND forcibly close the zombie TCP socket.
  if (isNodeAuthenticated && (loopNow - lastTrafficMillis > activeConfig.watchdog_timeout_ms)) {
    forceCloseClientSession();
  }

  // [TN-HW-05] Cyber-Physical Autonomous Hard Stop Invariant
  // If any output pin has been continuously energized for > HARD_STOP_MAX_RUNTIME_MS (15 min),
  // autonomous safety logic cuts power immediately and starts a 30s cooldown.
  unsigned long hardStopNow = millis();
  for (byte p = 0; p < TOTAL_PINS; p++) {
    if (IS_PIN_DIGITAL(p) && Firmata.getPinMode(p) == OUTPUT) {
      if (pinTurnedOnMillis[p] != 0 && (hardStopNow - pinTurnedOnMillis[p] > HARD_STOP_MAX_RUNTIME_MS)) {
        digitalWrite(PIN_TO_DIGITAL(p), LOW);
        Firmata.setPinState(p, 0);
        pinTurnedOnMillis[p] = 0;
        pinCooldownUntilMillis[p] = hardStopNow + HARD_STOP_COOLDOWN_MS;
        Firmata.sendString("HARD_STOP: Invariant violated (output pin active > 15m). Forced LOW.");
      }
    } else {
      pinTurnedOnMillis[p] = 0;
    }
  }

  currentMillis = millis();
  if (isNodeAuthenticated && (currentMillis - previousMillis > samplingInterval)) {
    previousMillis = currentMillis;
    for (pin = 0; pin < TOTAL_PINS; pin++) {
      if (IS_PIN_ANALOG(pin) && Firmata.getPinMode(pin) == PIN_MODE_ANALOG) {
        analogPin = PIN_TO_ANALOG(pin);
        if (analogInputsToReport & (1 << analogPin)) {
          Firmata.sendAnalog(analogPin, analogRead(analogPin));
        }
      }
    }
    if (queryIndex > -1) {
      for (byte i = 0; i < queryIndex + 1; i++) {
        readAndReportData(query[i].addr, query[i].reg, query[i].bytes, query[i].stopTX);
      }
    }
  }

  stream.maintain();
  maintainNetworkResilience(millis());
  yield();
}
