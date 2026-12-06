#!/usr/bin/env python3
"""
Python Digital Twin service (Team 2 - Pair 3).

Subscribes : waterTank/v1/telemetry           (QoS 0)
             waterTank/v1/simulation/request  (QoS 1)
Publishes  : waterTank/v1/twin/state          (QoS 1)
             waterTank/v1/simulation/result   (QoS 1)
             waterTank/v1/alarm               (QoS 1)

Run:  MQTT_HOST=<broker address from Pair 4>  python twin_service.py
"""
import json
import logging
import signal
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import paho.mqtt.client as mqtt

import config
import simulator
from twin_engine import TwinEngine, make_alarm

log = logging.getLogger("twin")


def utc_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class TwinService:
    def __init__(self):
        self.engine = TwinEngine()
        self._lock = threading.Lock()
        self._last_pub = 0.0
        self._seen_sims = deque(maxlen=200)       # ignore QoS-1 duplicates
        self._pool = ThreadPoolExecutor(max_workers=2)
        self._stop = threading.Event()

        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=config.MODEL_ID)
        if config.MQTT_USER:
            self.client.username_pw_set(config.MQTT_USER, config.MQTT_PASSWORD)
        # Last Will: tell the dashboard if the twin disappears unexpectedly
        will = make_alarm("TWIN_OFFLINE", "WARNING", True, "Python twin disconnected", utc_iso())
        self.client.will_set(config.TOPIC_ALARM, json.dumps(will), qos=1, retain=False)
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message
        self.client.reconnect_delay_set(min_delay=1, max_delay=30)

    # ------------------------------------------------------------------ MQTT callbacks
    def _on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code != 0:
            log.error("MQTT connect refused: %s", reason_code)
            return
        log.info("Connected to %s:%s", config.MQTT_HOST, config.MQTT_PORT)
        client.subscribe([(config.TOPIC_TELEMETRY, 0), (config.TOPIC_SIM_REQUEST, 1)])

    def _on_disconnect(self, client, userdata, flags, reason_code, properties):
        log.warning("MQTT disconnected (%s) - paho will retry", reason_code)

    def _on_message(self, client, userdata, msg):
        try:
            payload = json.loads(msg.payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            log.warning("Non-JSON payload on %s ignored", msg.topic)
            return
        if msg.topic == config.TOPIC_TELEMETRY:
            self._handle_telemetry(payload)
        elif msg.topic == config.TOPIC_SIM_REQUEST:
            self._pool.submit(self._handle_sim_request, payload)   # keep MQTT loop free

    # ------------------------------------------------------------------ handlers
    def _handle_telemetry(self, payload):
        now = time.monotonic()
        with self._lock:
            state, alarms = self.engine.on_telemetry(payload, now, utc_iso())
        if state is None:
            log.warning("Invalid telemetry ignored: %.120s", payload)
            return
        for a in alarms:
            self.client.publish(config.TOPIC_ALARM, json.dumps(a), qos=1)
        if now - self._last_pub >= config.MIN_PUBLISH_INTERVAL_S:
            self._last_pub = now
            self.client.publish(config.TOPIC_TWIN_STATE, json.dumps(state), qos=1)

    def _handle_sim_request(self, payload):
        sim_id = payload.get("simulationId") if isinstance(payload, dict) else None
        if sim_id in self._seen_sims:
            log.info("Duplicate simulation request %s ignored", sim_id)
            return
        try:
            req = simulator.parse_request(payload)
            self._seen_sims.append(req.simulation_id)
            log.info("Running %s: %s, %.0fs, dt=%.3f", req.simulation_id, req.control_mode,
                     req.duration_s, req.time_step_s)
            res = simulator.run_simulation(req)
            out = simulator.build_result_message(req, res, utc_iso())
        except simulator.SimRequestError as e:
            out = simulator.build_failed_message(sim_id, str(e), utc_iso())
        except Exception as e:                                     # never die on a bad request
            log.exception("Simulation crashed")
            out = simulator.build_failed_message(sim_id, f"internal error: {e}", utc_iso())
        self.client.publish(config.TOPIC_SIM_RESULT, json.dumps(out), qos=1)

    def _watchdog(self):
        while not self._stop.wait(2.0):
            with self._lock:
                alarms = self.engine.check_stale(time.monotonic(), utc_iso())
            for a in alarms:
                self.client.publish(config.TOPIC_ALARM, json.dumps(a), qos=1)

    # ------------------------------------------------------------------ lifecycle
    def run(self):
        self.client.connect_async(config.MQTT_HOST, config.MQTT_PORT, keepalive=30)
        self.client.loop_start()
        threading.Thread(target=self._watchdog, daemon=True).start()
        signal.signal(signal.SIGINT, lambda *_: self._stop.set())
        signal.signal(signal.SIGTERM, lambda *_: self._stop.set())
        self._stop.wait()
        log.info("Shutting down")
        self.client.disconnect()
        self.client.loop_stop()
        self._pool.shutdown(wait=False)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    TwinService().run()
