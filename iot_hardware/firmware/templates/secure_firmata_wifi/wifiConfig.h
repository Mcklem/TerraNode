/*==============================================================================
 * SECURE WIFI CONFIGURATION
 *
 * Configured for SecureStandardFirmataWiFi with optional TLS encryption 
 * and Mandatory Node Key Authentication.
 * Parameterized for TerraNode Firmware Studio.
 *============================================================================*/

#ifndef WIFI_CONFIG_H
#define WIFI_CONFIG_H

// Network Configuration Parameters
#define SECRET_WIFI_SSID "{{WIFI_SSID}}"
#define SECRET_WIFI_PASS "{{WIFI_PASS}}"
#define SECRET_NODE_AUTH_KEY "{{NODE_AUTH_KEY}}"
#define SECRET_NODE_HOSTNAME "{{NODE_HOSTNAME}}"
#define USE_TLS_SECURITY {{USE_TLS_SECURITY}}

// IP Addressing Mode (0 = Automatic DHCP, 1 = Static IP)
#define USE_STATIC_IP {{USE_STATIC_IP}}
#define STATIC_IP_STR "{{STATIC_IP}}"
#define GATEWAY_IP_STR "{{GATEWAY_IP}}"
#define SUBNET_MASK_STR "{{SUBNET_MASK}}"

#if USE_TLS_SECURITY == 1
  #define IS_TLS_ENABLED 1
#else
  #define IS_TLS_ENABLED 0
#endif

// Node Unique Authentication Key & Hostname
const char node_auth_key[] = SECRET_NODE_AUTH_KEY;
const char node_hostname[] = SECRET_NODE_HOSTNAME;

// STEP 1: Hardware Selection
#if defined(ESP8266)
  #define ESP8266_WIFI
  #include <ESP8266WiFi.h>
  #include "utility/WiFiClientStream.h"
  #include "utility/WiFiServerStream.h"
  #define WIFI_LIB_INCLUDED
#elif defined(ARDUINO_SAMD_MKRWIFI1010) || defined(WIFI_NINA)
  #define WIFI_NINA
  #include <WiFiNINA.h>
  #include "utility/WiFiClientStream.h"
  #include "utility/WiFiServerStream.h"
  #define WIFI_LIB_INCLUDED
#else
  // Default to standard WiFi library
  #include <WiFi.h>
  #include "utility/WiFiClientStream.h"
  #include "utility/WiFiServerStream.h"
  #define WIFI_LIB_INCLUDED
#endif

// STEP 2: Wireless SSID & Passphrase
char ssid[] = SECRET_WIFI_SSID;
#define WIFI_WPA_SECURITY
char wpa_passphrase[] = SECRET_WIFI_PASS;

// STEP 3: Server Port
#define SERVER_PORT {{SERVER_PORT}}

// STEP 4: Server Stream Pointer (initialized in setup() from TerraNodeConfigBlock)
extern WiFiServerStream* g_stream;
#define stream (*g_stream)

// STEP 5: Pin Ignore Macros
#if defined(ESP8266_WIFI) && defined(SERIAL_DEBUG)
  #define IS_IGNORE_PIN(p)  ((p) == 1)
#endif

#endif // WIFI_CONFIG_H
