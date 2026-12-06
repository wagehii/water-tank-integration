"""
Central configuration for the Python Digital Twin (Team 2 - Pair 3).

Every value comes from the Integration Specification v1.0 (Section 2 / Appendix A).
Anything that can differ between machines (broker host, ids) is overridable via
environment variables, so nothing is hard-coded in the other files (Spec rule, Sec. 13).
"""
import math
import os


def _env(name, default, cast=str):
    raw = os.getenv(name)
    return default if raw is None else cast(raw)


# ------------------------------------------------------------------ MQTT
MQTT_HOST = _env("MQTT_HOST", "localhost")          # ask Pair 4 for the real address
MQTT_PORT = _env("MQTT_PORT", 1883, int)
MQTT_USER = _env("MQTT_USER", "")
MQTT_PASSWORD = _env("MQTT_PASSWORD", "")
MODEL_ID = _env("MODEL_ID", "python-twin-01")

TOPIC_PREFIX = "waterTank/v1"
TOPIC_TELEMETRY = f"{TOPIC_PREFIX}/telemetry"
TOPIC_TWIN_STATE = f"{TOPIC_PREFIX}/twin/state"
TOPIC_CONTROL_REQ = f"{TOPIC_PREFIX}/control/request"
TOPIC_CONTROL_ACK = f"{TOPIC_PREFIX}/control/ack"
TOPIC_SIM_REQUEST = f"{TOPIC_PREFIX}/simulation/request"
TOPIC_SIM_RESULT = f"{TOPIC_PREFIX}/simulation/result"
TOPIC_ALARM = f"{TOPIC_PREFIX}/alarm"
SCHEMA_VERSION = "1.0"

# ------------------------------------------------------------------ Tank (Spec Sec. 2)
TANK_LENGTH_CM = 40.0
TANK_WIDTH_CM = 30.0
TANK_HEIGHT_CM = 50.0
TANK_AREA_CM2 = TANK_LENGTH_CM * TANK_WIDTH_CM            # 1200 cm2
LITERS_PER_CM = TANK_AREA_CM2 / 1000.0                    # 1.2 L per cm of height
TANK_CAPACITY_L = LITERS_PER_CM * TANK_HEIGHT_CM          # 60 L

QIN_NOMINAL_LPM = _env("QIN_NOMINAL_LPM", 6.0, float)     # pump at 100 %
QOUT_FULL_LPM = 1.5                                       # outlet flow at h = 50 cm
OUTLET_K = _env("OUTLET_K", QOUT_FULL_LPM / math.sqrt(TANK_HEIGHT_CM), float)  # 0.2121

# ------------------------------------------------------------------ Levels / control (Spec Sec. 2, 9)
INITIAL_LEVEL_PCT = 30.0
DEFAULT_SETPOINT_PCT = 70.0
ONOFF_LOW_PCT = 30.0        # pump ON  at or below
ONOFF_HIGH_PCT = 80.0       # pump OFF at or above
MAX_OPERATING_PCT = 90.0    # pump stopped at/above (safety)
CRITICAL_PCT = 95.0

# PID (output = pump duty 0..1, error in % level, time in seconds).
# Tuned on the model: see MODEL_NOTES.md. Integrator-like plant -> PI(+small D).
PID_KP = _env("PID_KP", 0.20, float)
PID_KI = _env("PID_KI", 0.004, float)
PID_KD = _env("PID_KD", 0.50, float)
PID_D_FILTER_ALPHA = 0.2        # 0..1, low-pass on the derivative of the measurement
CONTROL_PERIOD_S = 1.0          # controller update period (ESP32-like)

# ------------------------------------------------------------------ Twin (shadow) behaviour
MODEL_DT_S = 0.1                       # max internal integration step (Spec: 0.1 s)
TWIN_CORRECTION_GAIN = _env("TWIN_CORRECTION_GAIN", 0.1, float)
# 0 < g <= 1 pulls the prediction toward the measurement at every update (observer).
# Integration phase: 0.1 keeps the twin following the real tank, so a step in the
# measurement (moving the Wokwi HC-SR04 slider, or a real disturbance) is absorbed in a
# few seconds instead of leaving the prediction wrong forever.
# Set TWIN_CORRECTION_GAIN=0 to get the PURE open-loop prediction used for the
# model-accuracy experiment (T08): the model then runs on its own and any error is the
# model's error, which is what that test is meant to measure.
VALVE_GATES_OUTLET = _env("VALVE_GATES_OUTLET", "0") == "1"
# 0 (default): outlet k*sqrt(h) is always open (matches "outflow" in the assignment).
# 1: outlet flows only when valveState == OPEN. Confirm with Team 1 - Pair 2!
STALE_TELEMETRY_S = 10.0               # same value the dashboard uses for OFFLINE
MAX_STEP_GAP_S = 30.0                  # bigger gap -> re-sync instead of integrating
MIN_PUBLISH_INTERVAL_S = 0.2
DIVERGE_PCT = 10.0                     # |predicted - measured| (percentage points)
DIVERGE_CLEAR_PCT = 5.0
DIVERGE_HOLD_S = 5.0

# ------------------------------------------------------------------ What-if limits
SIM_MAX_DURATION_S = 3600.0
SIM_MIN_STEP_S = 0.01
SIM_MAX_STEP_S = 1.0
SETTLING_BAND_PCT = 2.0                # +-2 percentage points around the setpoint
SIM_MAX_SERIES_POINTS = 2000
