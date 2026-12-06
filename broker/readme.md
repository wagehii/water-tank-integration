# MQTT Broker & Communication Layer — Team 2 / Pair 4

**Project:** Water Tank Level and Pump Control Digital Twin  
**Spec:** Integration Specification v1.0

## Files
- `docker-compose.yml` & `mosquitto.conf` — Eclipse Mosquitto 2 broker (TCP `1883`, WebSockets `9001`).
- `mqtt_contract.py` — Broker settings, 7 case-sensitive topics, Python MQTT client, and JSON schema validator.
- `test_broker.py` — Standalone verification script (tests publish/subscribe and validation across all 7 topics).
- `monitor.py` — Live traffic monitor and real-time JSON validator on `waterTank/v1/#`.
- `requirements.txt` — Python dependencies (`paho-mqtt>=2.0.0`).

## Setup & Verification

1. **Start the broker:**
   ```bash
   docker compose up -d
   ```

2. **Install Python dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

3. **Run the verification test:**
   ```bash
   python test_broker.py
   ```
   All 7 topics should pass round-trip delivery and schema validation.

4. **Monitor live traffic (optional):**
   Open a second terminal and run:
   ```bash
   python monitor.py
   ```
   Then re-run `python test_broker.py` in the first terminal to watch all 7 messages print live with `[VALID]` badges.

## Connection Info for Integration
- **Host / Port (local):** `localhost:1883` (override with `MQTT_HOST` and `MQTT_PORT`)
- **Topics:** `waterTank/v1/telemetry`, `twin/state`, `control/request`, `control/ack`, `simulation/request`, `simulation/result`, `alarm`
- **QoS:** `0` for `telemetry` only; `1` for `twin/state`, commands, acks, simulations and alarms.
  (This file originally said twin/state was QoS 0; corrected in the integration phase.)

## Known Limitations
- Local non-TLS broker (`allow_anonymous true`) for simulation only—do not expose directly to the public internet without authentication.
- Verified independently; full multi-team integration (Wokwi ESP32, Python Twin, Node-RED) will run during the Integration Phase (using `ngrok tcp 1883` or a shared broker so Wokwi can connect).
