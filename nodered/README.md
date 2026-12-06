# Node-RED dashboard

One file: `flows.json`. It contains the dashboard tab, five groups, every widget, and the
MQTT config node, so a single import is enough.

## Import

1. `node-red` (open <http://localhost:1880>)
2. Menu → Import → select a file → `flows.json` → Import → Deploy
3. Double-click **"Water Tank Broker (EDIT HOST + PORT HERE)"** and set the host/port of
   Mosquitto (default `localhost` / `1883`). Every MQTT node in the flow points at that one
   config node, so it is the only place to edit.
4. Open <http://localhost:1880/ui>

Requires `node-red-dashboard` 3.x:

```bat
cd %USERPROFILE%\.node-red
npm install node-red-dashboard
```

## What is on the page

| Group | Widgets | Source |
|---|---|---|
| Levels | gauge measured, gauge predicted, chart of both, model error, model status | `telemetry`, `twin/state` |
| Status | pump, valve, control mode, safety, sensor valid, telemetry link age, alarms | `telemetry`, `alarm` |
| Control | setpoint, control mode, pump command, valve command, Send command, last ack | publishes `control/request` |
| What-if | initial level, pump inflow, outlet k, setpoint, duration, time step, controller, Run what-if, result | publishes `simulation/request` |
| Alarms | active and cleared alarms with time and message | `alarm` |

## Notes

* The control panel keeps its values in flow context and sends **everything** when you press
  *Send command*, so one press is one `control/request` with a fresh `commandId`.
* The what-if form sends only the fields the contract defines for `simulation/request`. It
  offers `AUTO_ON_OFF` and `AUTO_PID`; `MANUAL` is available on the API but would need the
  optional `pumpCommand` field, which the contract does not define for this topic.
* A metric the twin could not compute is shown as `not computable (omitted)` — never a
  made-up number.
* The alarm list keeps its state in the browser, so a page reload clears the history (the
  alarms themselves keep arriving).
