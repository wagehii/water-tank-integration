# ESP32 node — Wokwi project (Pair 1, completed)

Same board, same pins, same sensors as the Pair 1 write-up. What changed: it now publishes
the contract telemetry, listens for commands, and drives a pump and a valve.

## Files

| File | Where it goes in Wokwi |
|---|---|
| `water_tank_esp32.ino` | the sketch (`sketch.ino`) |
| `diagram.json` | the project's `diagram.json` |
| `libraries.txt` | project root (installs `PubSubClient@2.8.0`) |

## Wiring (same as the Pair 1 write-up, plus two outputs)

| Part | Pin | ESP32 |
|---|---|---|
| HC-SR04 | VCC / GND | 5V / GND |
| HC-SR04 | TRIG / ECHO | GPIO 5 / GPIO 18 |
| Potentiometer | VCC / GND / SIG | 3V3 / GND / GPIO 34 |
| Slide switch | 1 / 2 / 3 | GND / GPIO 27 / 3V3 |
| Pump LED + 220 Ω | anode / cathode | GPIO 26 → resistor → LED → GND |
| Valve LED + 220 Ω | anode / cathode | GPIO 25 → resistor → LED → GND |

The slide switch is wired so that the *left* position pulls GPIO 27 to GND (`LOW` = level
high = float tripped) and the right position ties it to 3V3. `INPUT_PULLUP` is still enabled,
so an unplugged switch reads `HIGH` (not tripped).

## Broker setting

Top of the sketch, one line:

```cpp
const char* MQTT_HOST = "test.mosquitto.org";   // free plan: public broker + local bridge
// const char* MQTT_HOST = "host.wokwi.internal"; // paid plan: Wokwi IoT Gateway, fully local
```

* **Free Wokwi plan:** the simulated board can reach the public internet but not your PC.
  Point it at `test.mosquitto.org`, and uncomment the bridge block in
  `broker/mosquitto.conf` so your local Mosquitto pulls those messages in. Twin and
  Node-RED keep using `localhost:1883`.
* **Paid plan (IoT Gateway):** run the gateway, use `host.wokwi.internal`, and everything
  stays on your machine.

## What the sketch does every second

1. Reads HC-SR04 (`pulseIn`, 30 ms timeout), the potentiometer (0..4095 → 0..30 L/min) and
   the float switch.
2. Computes `waterHeightCm = 50 − distance` (clamped), `waterLevelPct`, and
   `volumeLiters = waterHeightCm × 1.2`.
3. Runs the controller: `MANUAL` follows the pump command, `AUTO_ON_OFF` uses
   `setpoint ± 10` with hysteresis, `AUTO_PID` runs the same PID as the Python twin and
   time-proportions the relay over a 10 s window.
4. Applies the safety layer: 90 % interlock, float switch trip, sensor fault, MQTT loss.
5. Publishes `waterTank/v1/telemetry` (QoS 0) and, on a safety transition, `alarm` (QoS 1).
6. Answers `control/request` with `control/ack` (QoS 1), accepting or rejecting with a reason.

## Things that will bite you

* `mqtt.setBufferSize(1024)` is not optional: the default 256-byte PubSubClient buffer is
  smaller than one telemetry frame, and `publish()` then fails silently.
* Wokwi's NTP may be blocked, so `timestamp` can read `1970-01-01T00:00:00Z`. Nothing in the
  pipeline depends on it; the twin times its integration on message arrival.
* On a bad echo the sketch keeps the last good distance and sets `sensorValid: false`,
  because the contract requires numbers, not `null`.
