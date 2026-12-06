# What was changed, and why

Everything below either fixes a contract violation, fixes something that stopped the chain
from running, or makes the demo work. Nothing was rewritten for taste.

## Pair 1 — ESP32 sketch (new file, built on the write-up)

| Change | Why |
|---|---|
| Added MQTT publish of `telemetry` with the 15 contract fields | The sketch only printed JSON to Serial; the contract needs the topic |
| `TANK_HEIGHT` 100 cm → 50 cm | The spec tank is 40×30×50 cm, capacity 60 L, and `k = 1.5/√50`. With 100 cm the ESP32 percentage and the twin percentage disagree by a factor of two, so the two gauges could never match |
| `volumeLiters = waterHeightCm × 1.2` | 1200 cm² = 1.2 L per cm, straight from the spec |
| Added pump output (GPIO 26) and valve output (GPIO 25) | The ESP32 must be the only authority over the actuators; there was nothing to drive |
| Added `control/request` handling + `control/ack` | Required by the contract, and the dashboard needs an answer |
| Added MANUAL / AUTO_ON_OFF / AUTO_PID | The three values of the `controlMode` enum |
| Added safety layer (90 % interlock, float trip, sensor fault, MQTT loss) | These are the five `safetyState` values; a state enum with no logic behind it is decoration |
| `sensorValid: false` + last good distance instead of `null` | The contract requires numbers; `null` would be rejected |
| `mqtt.setBufferSize(1024)` | PubSubClient's default 256-byte buffer is smaller than one telemetry frame and `publish()` fails silently |
| `timestamp` in ISO 8601 Z from NTP, with a `1970-...` fallback | Contract requires a string timestamp; Wokwi may block NTP |
| Alarms on safety transitions | Gives the dashboard's alarm list something real to show from the device side |

## Pair 3 — Python twin

| File | Change | Why |
|---|---|---|
| `twin_service.py` | `twin/state` published at QoS 1 (was 0) | Spec: only telemetry is QoS 0 |
| `mqtt_contract.py` (Pair 4) | `TOPIC_QOS[twin_state]` 0 → 1, and the readme line corrected | Same reason; the two files now agree |
| `twin_engine.py` | Alarm payload trimmed to the 7 contract fields | It was adding `predictedLevelPct` / `measuredLevelPct`, which the contract does not define; the numbers stay in `message` |
| `twin_engine.py` | Removed the `pumpDutyPct` branch from `_interval_inputs` | That field is not in the telemetry contract; reading an invented field invites drift |
| `config.py` | `TWIN_CORRECTION_GAIN` 0.0 → 0.1 | With 0 the twin is pure open loop: one bad frame or one sensor step leaves the prediction wrong forever, and the divergence alarm never clears. 0.1 makes it a small observer. `TWIN_CORRECTION_GAIN=0` restores the pure open-loop run for the model-accuracy experiment |
| `config.py` | Added `TOPIC_CONTROL_REQ` / `TOPIC_CONTROL_ACK` | `fake_esp32.py` needs them and they belong with the other topic constants |
| `fake_esp32.py` | Rewritten as `FakeDevice` + CLI: publishes telemetry, honours `control/request`, acks, runs the same control rules as the sketch | The old script could only publish; the local demo could not exercise the control loop at all |
| `fake_esp32.py` | `valveState` `CLOSED` → `OPEN` | The model assumes the outlet always flows; reporting a closed valve contradicted the physics on screen |
| `test_twin.py` | `test_matches_scipy` skips when SciPy is missing | SciPy is an optional dependency; the test suite should not fail on a fresh `pip install -r requirements.txt` |
| `integration_check.py` | Subscribes `twin/state` at QoS 1 | Matches the corrected QoS table |

## Pair 4 — broker / contract

| Change | Why |
|---|---|
| `mosquitto.conf`: added a commented bridge block to a public broker | The free Wokwi plan cannot reach `localhost`; the bridge is the free way to connect the simulated ESP32 without changing anything downstream |
| `readme.md`: QoS line corrected | It said twin/state was QoS 0 |

## New files

| File | Why |
|---|---|
| `esp32/water_tank_esp32/{water_tank_esp32.ino, diagram.json, libraries.txt, README.md}` | The device node, wired and compiling |
| `nodered/flows.json` | The dashboard (5 groups, 25 widgets, one MQTT config node) |
| `tools/e2e_check.py` | One command that proves telemetry, twin, what-if, control and alarm end to end |
| `tools/start_all.bat` | Windows launcher: broker, twin, device in the right order |
| `README.md`, `docs/arabic-explainer.md`, `docs/CHANGES.md` | Run order, the Arabic write-up, this file |

## Verified on the way (not assumed)

* `arduino-cli compile` for `esp32:esp32:esp32` with PubSubClient 2.8.0: compiles, no warnings.
* `python -m unittest test_twin`: 19 tests pass.
* `python test_broker.py`: 7/7 topics, negative check passes.
* `python tools/e2e_check.py`: 22 checks pass (telemetry, twin tracking, both what-if paths,
  control/ack, stale alarm).
* `nodered/flows.json`: imported into a live Node-RED 5.0.10 + node-red-dashboard 3.6.6,
  rendered with live data, both buttons clicked, results and alarms checked in the browser.
