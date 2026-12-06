/*
 * ============================================================================
 *  Water Tank Level & Pump Control Digital Twin
 *  ESP32 node (Team 1 / Pair 1) - completed for the integration phase
 *  Target: Wokwi ESP32 DevKit-C v4, Arduino ESP32 core, library PubSubClient
 * ============================================================================
 *
 *  What this sketch does
 *  ---------------------
 *  Reads the same three inputs as the Pair 1 sketch (HC-SR04, potentiometer as a
 *  flow sensor, slide switch as a float switch), keeps the same pins, and then:
 *
 *    1. publishes waterTank/v1/telemetry  every second, with all 15 fields of
 *       Integration Specification v1.0 (QoS 0),
 *    2. subscribes to waterTank/v1/control/request and answers on
 *       waterTank/v1/control/ack (QoS 1),
 *    3. drives a pump output and a valve output (the ESP32 is the only authority
 *       over the real actuators - Spec Sec. 3 / 9),
 *    4. raises waterTank/v1/alarm on safety transitions (QoS 1).
 *
 *  Tank geometry is the one from the spec: 40 x 30 x 50 cm, A = 1200 cm2,
 *  1.2 L per cm of height, capacity 60 L. Pair 1's draft used 100 cm, which
 *  made the percentage disagree with the Python twin's model (see README).
 * ============================================================================
 */

#include <WiFi.h>
#include <PubSubClient.h>
#include <time.h>
#include <string.h>
#include <stdlib.h>

/* ======================= 1. CONFIGURATION (edit here) ======================= */

const char* WIFI_SSID = "Wokwi-GUEST";   // Wokwi's virtual access point
const char* WIFI_PASS = "";              // open network

/*
 * Broker address. Two supported setups, pick the one that matches your plan:
 *
 *  A) Free Wokwi plan (no private gateway)
 *     The simulated ESP32 can only reach the public internet, never your PC.
 *     Use a public test broker here AND bridge the local Mosquitto to it
 *     (the commented block in broker/mosquitto.conf). Everything else
 *     (twin, Node-RED) keeps talking to localhost:1883 as usual.
 *        test.mosquitto.org      (anonymous, port 1883)
 *        broker.hivemq.com       (anonymous, port 1883) - alternative
 *
 *  B) Wokwi Private IoT Gateway (paid plan) - fully local, nothing leaves your PC
 *        host.wokwi.internal     (the gateway forwards it to your PC)
 */
const char* MQTT_HOST = "test.mosquitto.org";
const uint16_t MQTT_PORT = 1883;

const char* DEVICE_ID = "esp32-tank-01";

/* ========================= 2. PINS (unchanged) ============================ */

const int PIN_TRIG  = 5;    // HC-SR04 TRIG
const int PIN_ECHO  = 18;   // HC-SR04 ECHO
const int PIN_FLOW  = 34;   // potentiometer SIG (input only pin, analog)
const int PIN_FLOAT = 27;   // slide switch, INPUT_PULLUP, LOW = level HIGH

/* Outputs added for the integration phase */
const int PIN_PUMP  = 26;   // pump relay / LED
const int PIN_VALVE = 25;   // valve relay / LED, HIGH = OPEN

/* ========================= 3. PLANT CONSTANTS ============================ */

const float TANK_HEIGHT_CM   = 50.0;   // spec: 40 x 30 x 50 cm
const float LITERS_PER_CM    = 1.2;    // 1200 cm2 / 1000 = 1.2 L per cm
const float MAX_OPERATING_PCT = 90.0;  // pump stopped at or above (interlock)
const float ONOFF_BAND_PCT   = 10.0;   // +/- around the setpoint (hysteresis)
const float FLOW_MAX_LPM     = 30.0;   // potentiometer -> 0..30 L/min
const int   FLOW_ADC_MAX     = 4095;

/* ========================= 4. TOPICS (spec Sec. 6) ======================= */

const char* TOPIC_TELEMETRY   = "waterTank/v1/telemetry";
const char* TOPIC_CONTROL_REQ = "waterTank/v1/control/request";
const char* TOPIC_CONTROL_ACK = "waterTank/v1/control/ack";
const char* TOPIC_ALARM       = "waterTank/v1/alarm";

/* ========================= 5. CONTROL STATE ============================== */

enum ControlMode { MODE_MANUAL, MODE_ONOFF, MODE_PID };

ControlMode mode        = MODE_ONOFF;   // safe default, same as Pair 3's simulator
float  setpointPct      = 70.0;
bool   manualPumpOn     = false;
bool   valveOpen        = true;         // outlet open by default (model assumption)
bool   pumpOn           = false;

/* PID, gains identical to the Python twin (config.py) so both agree */
const float PID_KP = 0.20, PID_KI = 0.004, PID_KD = 0.50, PID_ALPHA = 0.2;
float pidIntegral = 0.0, pidPrevMeas = 0.0, pidDFilt = 0.0;
bool  pidHasPrev = false;

/* Time proportioning of the relay pump over a fixed window (AUTO_PID) */
const uint32_t PID_WINDOW_MS = 10000;
uint32_t pidWindowStart = 0;
float    pidLatchedDuty = 0.0;

/* ========================= 6. RUNTIME STATE ============================== */

const uint32_t TELEMETRY_PERIOD_MS = 1000;
const uint32_t MQTT_LOSS_MS        = 15000;

float lastGoodDistanceCm = TANK_HEIGHT_CM;   // held when the echo fails
bool  sensorValid        = false;
float flowRateLpm        = 0.0;
bool  floatSwitchActive  = false;
float waterHeightCm      = 0.0;
float levelPct           = 0.0;

const char* safetyState  = "NORMAL";
char lastAlarmCode[20]   = "";

uint32_t lastTelemetryMs = 0;
uint32_t lastMqttOkMs    = 0;
uint32_t lastSerialMs    = 0;
bool     timeSynced      = false;

WiFiClient net;
PubSubClient mqtt(net);

/* ========================= 7. SMALL JSON HELPERS ========================= */
/* The control message is flat, so a 40-line reader is enough and it keeps the
 * sketch free of an extra library (one less thing to break in Wokwi). */

static const char* skipWs(const char* p) {
  while (*p == ' ' || *p == '\t' || *p == '\n' || *p == '\r') p++;
  return p;
}

static const char* findValue(const char* js, const char* key) {
  char pat[32];
  snprintf(pat, sizeof(pat), "\"%s\"", key);
  const char* p = strstr(js, pat);
  if (!p) return NULL;
  p = skipWs(p + strlen(pat));
  if (*p != ':') return NULL;
  return skipWs(p + 1);
}

static bool jsonString(const char* js, const char* key, char* out, size_t n) {
  const char* p = findValue(js, key);
  if (!p || *p != '"') return false;
  p++;
  size_t i = 0;
  while (*p && *p != '"') { if (i + 1 < n) out[i++] = *p; p++; }
  out[i] = '\0';
  return true;
}

static bool jsonNumber(const char* js, const char* key, float* out) {
  const char* p = findValue(js, key);
  if (!p) return false;
  char* end = NULL;
  float v = strtof(p, &end);
  if (end == p) return false;
  *out = v;
  return true;
}

static bool jsonBool(const char* js, const char* key, bool* out) {
  const char* p = findValue(js, key);
  if (!p) return false;
  if (strncmp(p, "true", 4) == 0)  { *out = true;  return true; }
  if (strncmp(p, "false", 5) == 0) { *out = false; return true; }
  return false;
}

/* ========================= 8. TIME ======================================= */

void isoNow(char* out, size_t n) {
  time_t now = time(NULL);
  if (now < 1700000000) {                 // NTP never synced
    strncpy(out, "1970-01-01T00:00:00Z", n - 1);
    out[n - 1] = '\0';
    return;
  }
  struct tm t;
  gmtime_r(&now, &t);
  strftime(out, n, "%Y-%m-%dT%H:%M:%SZ", &t);
}

/* ========================= 9. SENSORS ==================================== */

float readDistanceCm() {
  digitalWrite(PIN_TRIG, LOW);
  delayMicroseconds(2);
  digitalWrite(PIN_TRIG, HIGH);
  delayMicroseconds(10);
  digitalWrite(PIN_TRIG, LOW);

  unsigned long duration = pulseIn(PIN_ECHO, HIGH, 30000UL);   // us, 30 ms timeout
  if (duration == 0) return -1.0;                              // no echo
  return duration * 0.0343 / 2.0;                              // cm
}

void readSensors() {
  float d = readDistanceCm();
  if (d >= 0.0) {
    sensorValid = true;
    lastGoodDistanceCm = d;
  } else {
    sensorValid = false;            // keep the last good distance, flag the fault
  }

  int raw = analogRead(PIN_FLOW);
  flowRateLpm = (raw / (float)FLOW_ADC_MAX) * FLOW_MAX_LPM;

  floatSwitchActive = (digitalRead(PIN_FLOAT) == LOW);   // LOW = level HIGH

  waterHeightCm = TANK_HEIGHT_CM - lastGoodDistanceCm;
  if (waterHeightCm < 0)            waterHeightCm = 0;
  if (waterHeightCm > TANK_HEIGHT_CM) waterHeightCm = TANK_HEIGHT_CM;
  levelPct = waterHeightCm / TANK_HEIGHT_CM * 100.0;
}

/* ========================= 10. CONTROLLERS =============================== */

float pidUpdate(float level, float sp, float dt) {
  float e = sp - level;
  if (!pidHasPrev) { pidPrevMeas = level; pidHasPrev = true; }
  float rawD = (level - pidPrevMeas) / dt;
  pidDFilt += PID_ALPHA * (rawD - pidDFilt);
  pidPrevMeas = level;

  float p = PID_KP * e;
  float d = -PID_KD * pidDFilt;
  float iCand = pidIntegral + PID_KI * e * dt;
  float uUnsat = p + iCand + d;
  float u = uUnsat;
  if (u < 0.0) u = 0.0;
  if (u > 1.0) u = 1.0;

  bool pushing = (uUnsat > 1.0 && e > 0) || (uUnsat < 0.0 && e < 0);
  if (!pushing) pidIntegral = iCand;      // conditional integration = anti-windup
  return u;
}

void runControl(float dtSec) {
  bool linkLost = (millis() - lastMqttOkMs) > MQTT_LOSS_MS;
  ControlMode effective = linkLost ? MODE_ONOFF : mode;   // local fallback

  if (!sensorValid) {
    /* No measurement: do not take a new decision, hold the last pump state.
     * The float switch below is still an independent interlock. */
  } else if (effective == MODE_MANUAL) {
    pumpOn = manualPumpOn;
  } else if (effective == MODE_ONOFF) {
    if (levelPct <= setpointPct - ONOFF_BAND_PCT)      pumpOn = true;
    else if (levelPct >= setpointPct + ONOFF_BAND_PCT) pumpOn = false;
    /* in between: keep the previous state (that is the hysteresis) */
  } else {  /* MODE_PID */
    float duty = pidUpdate(levelPct, setpointPct, dtSec);
    uint32_t nowMs = millis();
    if (nowMs - pidWindowStart >= PID_WINDOW_MS) {
      pidWindowStart = nowMs;
      pidLatchedDuty = duty;            // latch once per window
    }
    float phase = (nowMs - pidWindowStart) / (float)PID_WINDOW_MS;
    pumpOn = (phase < pidLatchedDuty);  // time proportioning of a relay pump
  }

  /* ---- safety, highest priority last ---- */
  const char* next = "NORMAL";
  if (linkLost)          next = "MQTT_LOSS";
  if (!sensorValid)      next = "SENSOR_FAULT";
  if (levelPct >= MAX_OPERATING_PCT) next = "HIGH_LEVEL";
  if (floatSwitchActive) next = "FLOAT_TRIP";

  if (strcmp(next, "FLOAT_TRIP") == 0 || strcmp(next, "HIGH_LEVEL") == 0) {
    pumpOn = false;                     // hard interlock, overrides every mode
  }
  safetyState = next;

  digitalWrite(PIN_PUMP,  pumpOn ? HIGH : LOW);
  digitalWrite(PIN_VALVE, valveOpen ? HIGH : LOW);
}

const char* modeName(ControlMode m) {
  if (m == MODE_MANUAL) return "MANUAL";
  if (m == MODE_PID)    return "AUTO_PID";
  return "AUTO_ON_OFF";
}

/* ========================= 11. MQTT ====================================== */

void publishAlarm(const char* code, const char* severity, bool active, const char* message) {
  char ts[24];
  isoNow(ts, sizeof(ts));
  char buf[320];
  snprintf(buf, sizeof(buf),
           "{\"schemaVersion\":\"1.0\",\"source\":\"%s\",\"timestamp\":\"%s\","
           "\"alarmCode\":\"%s\",\"severity\":\"%s\",\"active\":%s,\"message\":\"%s\"}",
           DEVICE_ID, ts, code, severity, active ? "true" : "false", message);
  mqtt.publish(TOPIC_ALARM, buf);
}

void publishTelemetry() {
  char ts[24];
  isoNow(ts, sizeof(ts));
  char buf[512];
  snprintf(buf, sizeof(buf),
           "{\"schemaVersion\":\"1.0\",\"deviceId\":\"%s\",\"timestamp\":\"%s\","
           "\"waterLevelPct\":%.1f,\"waterHeightCm\":%.1f,\"distanceCm\":%.1f,"
           "\"flowRateLpm\":%.2f,\"volumeLiters\":%.1f,"
           "\"pumpState\":\"%s\",\"valveState\":\"%s\",\"controlMode\":\"%s\","
           "\"setpointPct\":%.1f,\"safetyState\":\"%s\","
           "\"floatSwitchActive\":%s,\"sensorValid\":%s}",
           DEVICE_ID, ts,
           levelPct, waterHeightCm, lastGoodDistanceCm,
           flowRateLpm, waterHeightCm * LITERS_PER_CM,
           pumpOn ? "ON" : "OFF",
           valveOpen ? "OPEN" : "CLOSED",
           modeName(mode), setpointPct, safetyState,
           floatSwitchActive ? "true" : "false",
           sensorValid ? "true" : "false");
  mqtt.publish(TOPIC_TELEMETRY, buf);          // QoS 0 by contract
}

void publishAck(const char* commandId, bool accepted, const char* reason) {
  char ts[24];
  isoNow(ts, sizeof(ts));
  char buf[400];
  snprintf(buf, sizeof(buf),
           "{\"schemaVersion\":\"1.0\",\"commandId\":\"%s\",\"timestamp\":\"%s\","
           "\"accepted\":%s,\"reason\":\"%s\",\"activeControlMode\":\"%s\","
           "\"pumpState\":\"%s\",\"valveState\":\"%s\"}",
           commandId, ts, accepted ? "true" : "false", reason,
           modeName(mode), pumpOn ? "ON" : "OFF", valveOpen ? "OPEN" : "CLOSED");
  mqtt.publish(TOPIC_CONTROL_ACK, buf);
}

bool isOneOf(const char* v, const char* a, const char* b, const char* c) {
  return strcmp(v, a) == 0 || (b && strcmp(v, b) == 0) || (c && strcmp(v, c) == 0);
}

void onControlRequest(char* js) {
  char commandId[48] = "";
  char modeStr[24] = "";
  char pumpCmd[12] = "";
  char valveCmd[12] = "";
  float sp = setpointPct;

  if (!jsonString(js, "commandId", commandId, sizeof(commandId)) || commandId[0] == '\0') {
    publishAck("unknown", false, "commandId is required");
    return;
  }
  if (!jsonString(js, "controlMode", modeStr, sizeof(modeStr)) ||
      !isOneOf(modeStr, "MANUAL", "AUTO_ON_OFF", "AUTO_PID")) {
    publishAck(commandId, false, "controlMode must be MANUAL, AUTO_ON_OFF or AUTO_PID");
    return;
  }
  if (!jsonNumber(js, "setpointPct", &sp) || sp < 0.0 || sp > 100.0) {
    publishAck(commandId, false, "setpointPct must be a number between 0 and 100");
    return;
  }
  if (!jsonString(js, "pumpCommand", pumpCmd, sizeof(pumpCmd)) ||
      (!isOneOf(pumpCmd, "ON", "OFF", "AUTO") && strcmp(pumpCmd, "KEEP") != 0)) {
    publishAck(commandId, false, "pumpCommand must be ON, OFF, AUTO or KEEP");
    return;
  }
  if (!jsonString(js, "valveCommand", valveCmd, sizeof(valveCmd)) ||
      !isOneOf(valveCmd, "OPEN", "CLOSED", "KEEP")) {
    publishAck(commandId, false, "valveCommand must be OPEN, CLOSED or KEEP");
    return;
  }

  /* ---- accepted: apply ---- */
  if (strcmp(modeStr, "MANUAL") == 0)         mode = MODE_MANUAL;
  else if (strcmp(modeStr, "AUTO_PID") == 0)  mode = MODE_PID;
  else                                        mode = MODE_ONOFF;

  setpointPct = sp;

  if (strcmp(pumpCmd, "ON") == 0)       manualPumpOn = true;
  else if (strcmp(pumpCmd, "OFF") == 0) manualPumpOn = false;
  /* AUTO and KEEP leave the pump to the controller */

  if (strcmp(valveCmd, "OPEN") == 0)        valveOpen = true;
  else if (strcmp(valveCmd, "CLOSED") == 0) valveOpen = false;

  /* a new mode starts with a clean controller */
  pidIntegral = 0.0; pidDFilt = 0.0; pidHasPrev = false;
  pidWindowStart = millis();

  Serial.printf("[CTRL] %s mode=%s setpoint=%.1f pump=%s valve=%s\n",
                commandId, modeName(mode), setpointPct,
                pumpCmd, valveCmd);
  publishAck(commandId, true, "Command accepted");
}

void onMqttMessage(char* topic, byte* payload, unsigned int len) {
  if (strcmp(topic, TOPIC_CONTROL_REQ) != 0) return;
  char js[512];
  unsigned int n = len < sizeof(js) - 1 ? len : sizeof(js) - 1;
  memcpy(js, payload, n);
  js[n] = '\0';
  onControlRequest(js);
}

void mqttConnect() {
  static uint32_t nextAttempt = 0;
  if (mqtt.connected() || millis() < nextAttempt) return;
  nextAttempt = millis() + 3000;

  char clientId[48];
  snprintf(clientId, sizeof(clientId), "%s-%08x", DEVICE_ID, (uint32_t)ESP.getEfuseMac());

  char will[256];
  char ts[24];
  isoNow(ts, sizeof(ts));
  snprintf(will, sizeof(will),
           "{\"schemaVersion\":\"1.0\",\"source\":\"%s\",\"timestamp\":\"%s\","
           "\"alarmCode\":\"MQTT_LOSS\",\"severity\":\"CRITICAL\",\"active\":true,"
           "\"message\":\"ESP32 node disconnected\"}", DEVICE_ID, ts);

  Serial.printf("[MQTT] connecting to %s:%u as %s ...\n", MQTT_HOST, MQTT_PORT, clientId);
  if (mqtt.connect(clientId, NULL, NULL, TOPIC_ALARM, 1, false, will)) {
    Serial.println("[MQTT] connected");
    mqtt.subscribe(TOPIC_CONTROL_REQ, 1);
    lastMqttOkMs = millis();
  } else {
    Serial.printf("[MQTT] failed, state=%d, retry in 3 s\n", mqtt.state());
  }
}

/* ========================= 12. SETUP / LOOP ============================== */

void setup() {
  Serial.begin(115200);
  delay(200);

  pinMode(PIN_TRIG, OUTPUT);
  pinMode(PIN_ECHO, INPUT);
  pinMode(PIN_FLOAT, INPUT_PULLUP);
  pinMode(PIN_PUMP, OUTPUT);
  pinMode(PIN_VALVE, OUTPUT);
  digitalWrite(PIN_PUMP, LOW);
  digitalWrite(PIN_VALVE, HIGH);   // valve open

  Serial.println();
  Serial.println("Water Tank Digital Twin - ESP32 node");
  Serial.printf("tank: %.0f cm, %.1f L/cm, capacity %.0f L\n",
                TANK_HEIGHT_CM, LITERS_PER_CM, TANK_HEIGHT_CM * LITERS_PER_CM);

  Serial.print("[WiFi] connecting to ");
  Serial.print(WIFI_SSID);
  WiFi.begin(WIFI_SSID, WIFI_PASS, 6);       // channel 6: skip the scan
  uint32_t t0 = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < 20000) {
    delay(200);
    Serial.print(".");
  }
  Serial.println();
  if (WiFi.status() == WL_CONNECTED) {
    Serial.print("[WiFi] connected, IP ");
    Serial.println(WiFi.localIP());
  } else {
    Serial.println("[WiFi] NOT connected - telemetry will not leave the board");
  }

  configTime(0, 0, "pool.ntp.org", "time.google.com");
  Serial.print("[NTP] waiting for time");
  t0 = millis();
  while (time(NULL) < 1700000000 && millis() - t0 < 20000) {
    delay(200);
    Serial.print(".");
  }
  timeSynced = (time(NULL) >= 1700000000);
  Serial.println(timeSynced ? " ok" : " FAILED (timestamps will read 1970)");

  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setCallback(onMqttMessage);
  mqtt.setBufferSize(1024);        // default 256 B is smaller than one telemetry frame
  mqtt.setKeepAlive(30);

  lastMqttOkMs = millis();
  pidWindowStart = millis();
}

void loop() {
  if (WiFi.status() != WL_CONNECTED) {
    static uint32_t lastWifiTry = 0;
    if (millis() - lastWifiTry > 5000) {
      lastWifiTry = millis();
      WiFi.reconnect();
    }
  }

  mqttConnect();
  mqtt.loop();
  if (mqtt.connected()) lastMqttOkMs = millis();

  uint32_t nowMs = millis();
  if (nowMs - lastTelemetryMs >= TELEMETRY_PERIOD_MS) {
    float dtSec = (nowMs - lastTelemetryMs) / 1000.0f;
    if (lastTelemetryMs == 0) dtSec = 1.0f;
    lastTelemetryMs = nowMs;

    readSensors();
    runControl(dtSec);

    if (mqtt.connected()) {
      publishTelemetry();

      /* alarm on every safety transition (FLOAT_TRIP / HIGH_LEVEL / SENSOR_FAULT) */
      if (strcmp(safetyState, lastAlarmCode) != 0) {
        if (strcmp(lastAlarmCode, "") != 0 &&
            strcmp(lastAlarmCode, "NORMAL") != 0 &&
            strcmp(lastAlarmCode, "MQTT_LOSS") != 0) {
          publishAlarm(lastAlarmCode, "WARNING", false, "Condition cleared");
        }
        if (strcmp(safetyState, "FLOAT_TRIP") == 0) {
          publishAlarm("FLOAT_TRIP", "CRITICAL", true, "Float switch tripped: pump stopped");
        } else if (strcmp(safetyState, "HIGH_LEVEL") == 0) {
          publishAlarm("HIGH_LEVEL", "CRITICAL", true, "Level at or above 90 percent: pump stopped");
        } else if (strcmp(safetyState, "SENSOR_FAULT") == 0) {
          publishAlarm("SENSOR_FAULT", "WARNING", true, "Ultrasonic echo missing: holding last level");
        }
        strncpy(lastAlarmCode, safetyState, sizeof(lastAlarmCode) - 1);
        lastAlarmCode[sizeof(lastAlarmCode) - 1] = '\0';
      }
    }

    if (nowMs - lastSerialMs >= 2000) {
      lastSerialMs = nowMs;
      Serial.printf("level %5.1f %%  h %5.1f cm  flow %5.2f L/min  pump %s  mode %s  safety %s\n",
                    levelPct, waterHeightCm, flowRateLpm,
                    pumpOn ? "ON " : "OFF", modeName(mode), safetyState);
    }
  }
}
