# Water Tank Level & Pump Control Digital Twin — integration package

Everything needed to run the whole project on one Windows laptop, from the sensor to the
dashboard, with nothing in the cloud and nothing paid.

```
esp32/    Wokwi project: the ESP32 node (sketch, diagram.json, libraries.txt)
twin/     Pair 3: the Python digital twin (tank model, controllers, what-if, MQTT service)
broker/   Pair 4: Mosquitto in Docker + the MQTT contract + the validator/monitor tools
nodered/  The Node-RED dashboard (one flows.json you import)
tools/    e2e_check.py - the end-to-end proof - and a Windows launcher
docs/     arabic-explainer.md (the presentation), CHANGES.md (what changed and why),
          dashboard-screenshot.png (what the dashboard should look like)
```

The contract is Integration Specification v1.0, as encoded in `broker/mqtt_contract.py`.
That file is the source of truth for topic names, field names, types and enums.

---

## 1. Prerequisites (once)

| What | Version | Check |
|---|---|---|
| Python | 3.10 or newer | `python --version` |
| Docker Desktop | any recent | `docker --version` |
| Node.js | 20 LTS or newer | `node --version` |
| Node-RED | 3.x or 4.x | `node-red --version` |
| node-red-dashboard | 3.x | see below |

```bat
:: Python packages (both folders have their own requirements.txt)
pip install -r twin\requirements.txt
pip install -r broker\requirements.txt

:: Node-RED + the dashboard nodes (one time)
npm install -g --unsafe-perm node-red
cd %USERPROFILE%\.node-red
npm install node-red-dashboard
```

If you already have Node-RED, only the last two lines are needed.

---

## 2. Run order (do it in this order, every time)

Open **four** terminal windows in the project folder. Start them in this order and leave
each one running.

### Step 1 — broker (terminal 1)

```bat
cd broker
docker compose up -d
```

Check it: `docker ps` shows `water-tank-mqtt-broker`, and
`docker compose logs` ends with `mosquitto version 2.x running`.

> Mosquitto listens on 1883 (TCP, for the ESP32 and Python) and 9001 (WebSockets).

### Step 2 — prove the contract (terminal 1, same window)

```bat
cd broker
python test_broker.py
```

Expected: `Topics verified : 7/7` and `RESULT: ALL CHECKS PASSED`.
This publishes one valid message on each of the seven topics and checks the validator
rejects a bad one. Nothing else needs to be running for this step.

### Step 3 — the digital twin (terminal 2)

```bat
cd twin
python twin_service.py
```

Expected: `Connected to localhost:1883`. It now waits for telemetry. Nothing is published
until a device sends something — that is on purpose (see docs/arabic-explainer.md).

### Step 4 — the device: pick ONE

**A. Wokwi (the real sketch)**

1. Open <https://wokwi.com> and create an ESP32 project.
2. Copy `esp32/water_tank_esp32/water_tank_esp32.ino` into `sketch.ino`.
3. Copy `esp32/water_tank_esp32/diagram.json` into the project's `diagram.json`
   (or wire it by hand — the table is in `esp32/water_tank_esp32/README.md`).
4. Add the library `PubSubClient` (Library Manager tab, or `libraries.txt` is already there).
5. Check `MQTT_HOST` at the top of the sketch — see "Which broker does Wokwi use?" below.
6. Press the green play button.

**B. No Wokwi? Use the stand-in device**

```bat
cd twin
python fake_esp32.py
```

It publishes the same 15 telemetry fields at 1 Hz, honours `control/request`, and simulates
a tank whose outlet is 5 % off the model, so the twin has a real (small) error to show.
Use one device at a time — two publishers on the same topic fight over the twin's state.

**Which broker does Wokwi use?**

| Wokwi plan | `MQTT_HOST` in the sketch | What else |
|---|---|---|
| Free | `test.mosquitto.org` | uncomment the bridge block in `broker/mosquitto.conf`, then `docker compose up -d --force-recreate`. The twin and Node-RED still talk to `localhost:1883`; the bridge carries the ESP32 traffic in and out. |
| Paid (IoT Gateway) | `host.wokwi.internal` | nothing else: the ESP32 reaches your own PC directly, everything stays local. |

The free plan can reach the public internet but not your laptop, which is why the bridge
exists. Both routes are documented in `broker/mosquitto.conf` and in the sketch comments.

### Step 5 — the dashboard (terminal 3)

```bat
node-red
```

1. Open <http://localhost:1880>.
2. Menu (top right) → **Import** → **select a file** → `nodered/flows.json` → **Import** →
   **Deploy**.
3. **Set the broker once:** double-click the config node
   **"Water Tank Broker (EDIT HOST + PORT HERE)"** (it sits in the flow, top-left) and set
   host `localhost`, port `1883`. Every MQTT node in the flow uses that one node, so this is
   the only place to edit.
4. Open <http://localhost:1880/ui>.

You should see: two gauges (measured / predicted), the chart, the model error, pump / valve /
control-mode / safety badges, the telemetry link age, the control panel, the what-if form,
and the alarms list.

### Step 6 — prove it end to end (terminal 4)

With the broker + twin running and the device from step 4 running:

```bat
python tools\e2e_check.py --device external
```

Expected: `RESULT: ALL CHECKS PASSED` (about 22 checks). It verifies telemetry, twin/state,
the what-if round trip, the control/ack round trip, and the alarm path.

To run it with nothing else publishing (it acts as the device itself), stop the device and:

```bat
python tools\e2e_check.py
```

That version also proves the stale-telemetry alarm, because the script owns the publisher
and can stop it.

---

## 3. Demo script for the TA (5 minutes)

1. **Sensor → dashboard.** In Wokwi, drag the HC-SR04 distance slider. `waterLevelPct` in the
   telemetry changes, the measured gauge follows, the predicted gauge follows a moment later
   (the twin is one observer step behind by design).
2. **Control.** In the dashboard set Setpoint to 60, Control mode `AUTO_ON_OFF`, press
   **Send command**. The `Last command` line shows `accepted: Command accepted [...]`, and the
   pump badge flips according to the hysteresis band (60 ± 10 %).
3. **Safety.** Flip the slide switch (float switch). The pump stops, Safety shows
   `FLOAT_TRIP`, and the alarm appears in the Alarms panel.
4. **What-if.** Set Duration to 900 s, Controller `AUTO_PID`, press **Run what-if**. The
   result panel shows final level 70.00 %, settling 280.1 s, overshoot 2.24 %, MAE 6.50 pp,
   duty 46.5 %.
5. **Honest omission.** Set Duration to 60 s and run again: settling time disappears from the
   result instead of showing a made-up number. That is the point of that design decision.

---

## 4. What is where (quick map)

| File | What it does |
|---|---|
| `esp32/water_tank_esp32/water_tank_esp32.ino` | reads HC-SR04 + pot + slide switch, publishes telemetry, subscribes to control, drives pump/valve, raises alarms |
| `esp32/water_tank_esp32/diagram.json` | Wokwi wiring, same pins as Pair 1 |
| `twin/tank_model.py` | mass balance `A·dh/dt = Qin − k√h`, RK4, 1.2 L/cm, 60 L |
| `twin/controllers.py` | ON/OFF with hysteresis, PID with anti-windup, 90 % interlock |
| `twin/twin_engine.py` | shadow prediction + divergence and stale alarms |
| `twin/simulator.py` | what-if run + metrics (omitted when not computable) |
| `twin/twin_service.py` | MQTT glue |
| `twin/fake_esp32.py` | device stand-in for when Wokwi is not running |
| `broker/mqtt_contract.py` | topics, QoS, required fields, enums, validator |
| `broker/test_broker.py` | 7-topic contract check |
| `broker/monitor.py` | live traffic with `[VALID]` / `[INVALID]` per message |
| `nodered/flows.json` | the dashboard |
| `tools/e2e_check.py` | the end-to-end proof |
| `docs/arabic-explainer.md` | the Arabic write-up for the TA |

---

## 5. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| Dashboard says `OFFLINE (n s)` and the gauges sit at 0 | No telemetry. Check step 4, and `python broker\monitor.py` to see whether anything is on the broker at all. |
| `[INVALID]` lines in `monitor.py` | A field is missing or has the wrong type. The monitor prints exactly which one. |
| Twin prints `Invalid telemetry ignored` | `waterLevelPct` is not a finite number (a JSON string or NaN). |
| Pump never starts in AUTO_PID | Duty is time-proportioned over 10 s windows, so a 20 % duty means 2 s ON per 10 s. Watch the pump LED over a full window. |
| Wokwi cannot connect | Free plan: the ESP32 cannot see `localhost`. Use `test.mosquitto.org` + the bridge, or the paid IoT Gateway with `host.wokwi.internal`. |
| Timestamps show `1970-01-01T00:00:00Z` | Wokwi's NTP is blocked. Nothing else breaks: the twin times its integration on arrival, and the dashboard uses its own clock. |
| `docker: command not found` | Docker Desktop is not running. Start it, wait for the whale icon, then `docker compose up -d` again. |
| Node-RED: "Please add some UI nodes" | The dashboard nodes are missing: `cd %USERPROFILE%\.node-red && npm install node-red-dashboard`, then restart Node-RED. |
| Node-RED 5 shows a `ui_base` circular-dependency warning at startup | Harmless on Node-RED 5 with dashboard 3.6.x; the dashboard works. If anything looks wrong, use Node-RED 4.x, which dashboard 3.x targets. |

---

## 6. What is still weak (say this before the TA asks)

* The tank model is a model: no real-tank data exists yet, so the model error you see is
  model-vs-model, not model-vs-plant.
* The flow sensor is a potentiometer, so `flowRateLpm` is a manual stand-in. The twin uses
  `pumpState × 6 L/min` as its inflow input rather than the potentiometer.
* The valve does not gate the outlet in the model (`VALVE_GATES_OUTLET = 0`), matching the
  spec's `A·dh/dt = Qin − k√h`. Set it to 1 in `twin/config.py` if the team decides the valve
  closes the outlet.
* On a free Wokwi plan the demo depends on a public test broker, which is shared with the
  world. Use the paid IoT Gateway or `fake_esp32.py` for a clean, private run.

  
Full run guide: [RUNNING.md](RUNNING.md)
