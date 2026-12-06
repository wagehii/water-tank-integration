#!/usr/bin/env python3
"""
End-to-end smoke test against a REAL broker (run twin_service.py and fake_esp32.py first).
Listens to the twin's outputs, sends one valid and one invalid what-if request, and checks
the replies.   python integration_check.py --host localhost
"""
import argparse
import json
import sys
import time

import paho.mqtt.client as mqtt

import config

ap = argparse.ArgumentParser()
ap.add_argument("--host", default=config.MQTT_HOST)
ap.add_argument("--port", type=int, default=config.MQTT_PORT)
ap.add_argument("--listen", type=float, default=12.0)
a = ap.parse_args()

got = {"state": [], "result": [], "alarm": []}


def on_connect(c, u, f, rc, p):
    c.subscribe([(config.TOPIC_TWIN_STATE, 1), (config.TOPIC_SIM_RESULT, 1), (config.TOPIC_ALARM, 1)])


def on_message(c, u, m):
    key = {config.TOPIC_TWIN_STATE: "state", config.TOPIC_SIM_RESULT: "result",
           config.TOPIC_ALARM: "alarm"}[m.topic]
    got[key].append(json.loads(m.payload))


c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="integration-check")
c.on_connect, c.on_message = on_connect, on_message
c.connect(a.host, a.port, 30)
c.loop_start()
time.sleep(1.0)
c.publish(config.TOPIC_SIM_REQUEST, json.dumps({
    "schemaVersion": "1.0", "simulationId": "sim-0001", "timestamp": "2026-12-05T00:00:00Z",
    "initialLevelPct": 30.0, "qinLpm": 6.0, "outletK": 0.2121, "setpointPct": 70.0,
    "controlMode": "AUTO_PID", "durationSec": 300, "timeStepSec": 0.1}), qos=1)
c.publish(config.TOPIC_SIM_REQUEST, json.dumps({"simulationId": "sim-bad", "initialLevelPct": 500}), qos=1)
time.sleep(a.listen)
c.loop_stop()

ok = True
def check(name, cond):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name)

check(f"twin/state received ({len(got['state'])} msgs)", len(got["state"]) >= 3)
if got["state"]:
    last = got["state"][-1]
    print("   last twin/state:", json.dumps(last))
    check("twin/state has predictedLevelPct (number)", isinstance(last["predictedLevelPct"], float))
by_id = {r["simulationId"]: r for r in got["result"]}
print("   results:", json.dumps(list(by_id.values())))
check("valid what-if -> COMPLETED", by_id.get("sim-0001", {}).get("status") == "COMPLETED")
check("invalid what-if -> FAILED with reason", by_id.get("sim-bad", {}).get("status") == "FAILED")
sys.exit(0 if ok else 1)
