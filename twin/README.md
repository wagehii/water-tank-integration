# Python Digital Twin — Team 2 / Pair 3

Water Tank Level and Pump Control Digital Twin. This is the **model layer**: mass-balance
tank model, ON/OFF + PID controllers, a what-if simulator, and a shadow twin that runs
next to the real (ESP32) tank over MQTT.  Follows *Integration Specification v1.0*
(topics Sec. 6, JSON Sec. 7, model Sec. 8, control Sec. 9).

## Files
| File | What it does |
|---|---|
| `config.py` | All constants from the spec + env-var overrides (broker host, k, PID gains...) |
| `tank_model.py` | `A·dh/dt = Qin − k·√h` (RK4, clamped 0..capacity) |
| `controllers.py` | ON/OFF hysteresis (30/80), PID (anti-windup, filtered D), safety (90 %) |
| `simulator.py` | What-if run + metrics (settling, overshoot, MAE, duty cycle) |
| `twin_engine.py` | Shadow twin logic (predicted vs measured, alarms) — no MQTT inside |
| `twin_service.py` | **The program to run**: MQTT glue |
| `compare_controllers.py` | ON/OFF vs PID table + CSV + plot (T09 / expected results) |
| `fake_esp32.py` | TEST TOOL: fake telemetry so you can test before Team 1 is ready |
| `integration_check.py` | End-to-end smoke test against a real broker |
| `test_twin.py` | 19 unit tests |
| `MODEL_NOTES.md` | Equations, units, tuning, definitions — material for the report |

## Setup & run
```bash
pip install -r requirements.txt
export MQTT_HOST=<broker address from Pair 4>   # default localhost, port 1883
python twin_service.py
```
Test without the real ESP32:  `python fake_esp32.py` (second terminal), then
`python integration_check.py` (third terminal).   Unit tests: `python -m unittest -v`.
Model results for the report: `python compare_controllers.py`.

## MQTT interface
| Topic | Dir | QoS | Payload |
|---|---|---|---|
| `waterTank/v1/telemetry` | in | 0 | Spec 7.1 (uses `waterLevelPct`, `pumpState`, `valveState`, `floatSwitchActive`, `sensorValid`; optional `pumpDutyPct`) |
| `waterTank/v1/simulation/request` | in | 1 | Spec 7.5 |
| `waterTank/v1/twin/state` | out | 0 | Spec 7.2 (≤ 5 msg/s) |
| `waterTank/v1/simulation/result` | out | 1 | Spec 7.6 (`status` COMPLETED / FAILED + `reason`) |
| `waterTank/v1/alarm` | out | 1 | `MODEL_DIVERGENCE`, `TELEMETRY_STALE`, `TWIN_OFFLINE` (Last Will) |

Sample twin/state:
```json
{"schemaVersion":"1.0","modelId":"python-twin-01","timestamp":"2026-12-05T11:42:12Z","predictedLevelPct":31.72,"predictedHeightCm":15.86,"predictedVolumeL":19.03,"qinLpm":6.0,"qoutLpm":0.845,"modelStatus":"RUNNING","modelErrorPct":-0.08}
```
Sample what-if result (real run of the sample request from `DASHBOARD_HANDOFF`):
```json
{"schemaVersion":"1.0","simulationId":"sim-0001","timestamp":"2026-12-05T11:42:02Z","status":"COMPLETED","finalLevelPct":69.52,"settlingTimeSec":280.1,"overshootPct":0.0,"meanAbsoluteErrorPct":19.21,"pumpDutyCyclePct":96.7}
```
`modelErrorPct = predicted − measured` in percentage points (Spec 7.2).
Metrics that can't be computed (e.g. never settled) are **omitted**, never faked (Spec 7.6).

## How the twin works
Every telemetry message advances the model over the time since the previous one, using the
pump/valve state that was in force in that interval, then compares with the measured level.
Prediction and measurement stay separate. By default it is pure open-loop prediction
(`TWIN_CORRECTION_GAIN=0`), the honest model-accuracy test (T08). If telemetry stops for 10 s
the twin pauses (no extrapolation), raises `TELEMETRY_STALE`, and re-syncs on resume.

## Verified
19 unit tests pass (incl. RK4 vs SciPy `solve_ivp`, equilibrium, clamping, anti-windup,
alarms). End-to-end run on a real Mosquitto broker: twin/state published, valid what-if →
COMPLETED, invalid → FAILED. **Not yet tested** with the real ESP32 sim, Pair 4's broker, or
the real Node-RED flow.

## Decisions needed from other pairs (confirm, then update the Spec change log)
1. **Valve (Pair 2):** does `valveState` gate the outlet `k√h`? Default here: outlet always
   open (`VALVE_GATES_OUTLET=0`).
2. **Inflow source (Pair 1/2):** twin uses `pumpState` (ON = 6 L/min), not `flowRateLpm`
   (the dashboard fake generator puts the *outlet* flow there when the pump is OFF).
3. **PID pump output (Pair 2):** the spec has no duty field. An optional `pumpDutyPct`
   (0–100) is read if present; otherwise ON/OFF. Needs agreement before use.
4. **Alarm schema (Pair 4/5):** spec defines the topic but not the JSON. Proposed:
   `{schemaVersion, source, timestamp, alarmCode, severity, active, message}`.
5. **Extra result field:** `pumpDutyCyclePct` added to simulation/result (for T09).
   Pair 5: the dashboard prints `settling`/`overshoot` raw, so omitted metrics show `undefined`.
6. **ON/OFF in what-if** uses the fixed 30/80 thresholds from the spec (not the setpoint),
   so it never "settles" on a 70 % setpoint — the expected ON/OFF-vs-PID result.
7. **Metric definitions** (MODEL_NOTES.md): overshoot relative to step size; settling = ±2 pp.

## Limitations
Simulation only — results are model-vs-model, not a real tank/pump experiment (Spec Sec. 12).
PID output is a continuous duty (PWM / time-proportioning); a plain relay pump can't do this (Spec Sec. 9).
The twin is a shadow: the ESP32 remains the only authority over the pump.
