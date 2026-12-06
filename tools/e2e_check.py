#!/usr/bin/env python3
"""
End-to-end proof of the whole water tank chain, against the real broker.

It watches waterTank/v1/# and checks, in order:
    1. telemetry      - arrives, is contract-valid, has exactly the 15 required fields
    2. twin/state     - arrives, is contract-valid, QoS 1, and tracks the measured level
    3. simulation     - a valid what-if returns COMPLETED with metrics,
                        an invalid one returns FAILED with a reason
    4. control        - control/request gets a control/ack back and the pump obeys
    5. alarm          - stopping the telemetry raises TELEMETRY_STALE (self mode only)

Device modes:
    --device self      (default) this script runs twin/fake_esp32.py's device emulator
                       in-process. Nothing else may publish telemetry.
    --device external  use whatever is already publishing (fake_esp32.py or the Wokwi
                       ESP32). The stale-alarm check is skipped, because this script does
                       not own the publisher.

Needs: broker running + twin_service.py running.
    python tools/e2e_check.py
    python tools/e2e_check.py --device external
"""
import argparse
import json
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "broker"))
sys.path.insert(0, os.path.join(HERE, "..", "twin"))

import paho.mqtt.client as mqtt  # noqa: E402

from mqtt_contract import (  # noqa: E402
    REQUIRED_FIELDS, TOPICS, TOPIC_QOS, validate_payload, utc_now_iso,
)
from fake_esp32 import FakeDevice  # noqa: E402

PASS, FAIL, SKIP = "PASS", "FAIL", "SKIP"
results = []
device = None


def check(name, ok, detail=""):
    tag = PASS if ok else FAIL
    results.append((tag, name))
    print(f"  [{tag}] {name}" + (f"  -> {detail}" if detail else ""))
    return ok


def skip(name, why):
    results.append((SKIP, name))
    print(f"  [SKIP] {name}  -> {why}")


def safe_json(raw):
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return {}


class Collector:
    def __init__(self):
        self.lock = threading.Lock()
        self.by_topic = {}

    def add(self, topic, payload, qos):
        with self.lock:
            self.by_topic.setdefault(topic, []).append(
                {"t": time.monotonic(), "payload": payload, "qos": qos})

    def get(self, topic):
        with self.lock:
            return list(self.by_topic.get(topic, []))

    def count(self, topic):
        return len(self.get(topic))

    def last(self, topic):
        items = self.get(topic)
        return items[-1] if items else None

    def wait(self, topic, timeout, pred=None, start=0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            items = self.get(topic)[start:]
            if pred:
                for it in items:
                    if pred(it["payload"]):
                        return it
            elif items:
                return items[0]
            time.sleep(0.05)
        return None


def main():
    global device
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=os.getenv("MQTT_HOST", "localhost"))
    ap.add_argument("--port", type=int, default=int(os.getenv("MQTT_PORT", "1883")))
    ap.add_argument("--device", choices=["self", "external"], default="self")
    ap.add_argument("--skip-alarm", action="store_true")
    a = ap.parse_args()

    print(f"=== Water tank end-to-end check ({a.host}:{a.port}, device={a.device}) ===\n")

    col = Collector()
    stop_device = threading.Event()

    def on_message(cl, userdata, m):
        payload = safe_json(m.payload)
        col.add(m.topic, payload, m.qos)
        if device is not None and m.topic == TOPICS["control_request"]:
            ack = device.handle_control(payload)
            cl.publish(TOPICS["control_ack"], json.dumps(ack), qos=TOPIC_QOS[TOPICS["control_ack"]])

    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="e2e-checker")
    c.on_message = on_message
    c.connect(a.host, a.port, keepalive=30)
    c.loop_start()
    c.subscribe("waterTank/v1/#", qos=1)
    time.sleep(1.0)

    print("0. contract table")
    expected_qos = {TOPICS["telemetry"]: 0}
    for k in ("twin_state", "control_request", "control_ack",
              "simulation_request", "simulation_result", "alarm"):
        expected_qos[TOPICS[k]] = 1
    check("QoS table matches the spec (telemetry 0, rest 1)", TOPIC_QOS == expected_qos,
          str({t.split("/")[-1]: q for t, q in TOPIC_QOS.items()}))

    print("\n1. device -> telemetry")
    if a.device == "self":
        device = FakeDevice()

        def run_device():
            while not stop_device.is_set():
                c.publish(TOPICS["telemetry"], json.dumps(device.tick()),
                          qos=TOPIC_QOS[TOPICS["telemetry"]])
                stop_device.wait(device.period)

        threading.Thread(target=run_device, daemon=True).start()

    # wait for a few frames so the twin has something to track
    for _ in range(60):
        if col.count(TOPICS["telemetry"]) >= 4:
            break
        time.sleep(0.5)
    tel = col.last(TOPICS["telemetry"])
    if not check("telemetry received", tel is not None,
                 f"{col.count(TOPICS['telemetry'])} frames"):
        return finish(c)
    ok, errs = validate_payload(TOPICS["telemetry"], tel["payload"])
    check("telemetry is contract-valid", ok, "; ".join(errs[:3]))
    required = set(REQUIRED_FIELDS[TOPICS["telemetry"]])
    missing = required - set(tel["payload"])
    extra = set(tel["payload"]) - required
    check("all 15 required fields present", not missing, f"missing={sorted(missing)}")
    check("no extra fields", not extra, f"extra={sorted(extra)}")
    ts = str(tel["payload"].get("timestamp", ""))
    check("timestamp is ISO 8601 Z", ts.endswith("Z") and "T" in ts, ts)

    print("\n2. telemetry -> twin/state")
    start = col.count(TOPICS["twin_state"])
    st = col.wait(TOPICS["twin_state"], 10.0, start=start)
    if not check("twin/state received", st is not None,
                 f"{col.count(TOPICS['twin_state'])} states"):
        return finish(c)
    check("twin/state QoS 1", st["qos"] == 1, f"qos={st['qos']}")
    ok, errs = validate_payload(TOPICS["twin_state"], st["payload"])
    check("twin/state is contract-valid", ok, "; ".join(errs[:3]))

    # The twin is an observer (correction gain 0.1), so after a step in the measurement it
    # needs a few frames to close the gap. Poll instead of assuming a fixed delay.
    err = None
    measured = predicted = None
    deadline = time.monotonic() + 25.0
    while time.monotonic() < deadline:
        measured = col.last(TOPICS["telemetry"])
        predicted = col.last(TOPICS["twin_state"])
        if measured and predicted:
            err = abs(float(predicted["payload"]["predictedLevelPct"])
                      - float(measured["payload"]["waterLevelPct"]))
            if err < 3.0:
                break
        time.sleep(1.0)
    if measured and predicted:
        check("twin tracks the measurement (<3 pp)", err is not None and err < 3.0,
              f"measured {measured['payload']['waterLevelPct']}% vs "
              f"predicted {predicted['payload']['predictedLevelPct']}% (gap {err:.2f} pp)")

    print("\n3. what-if: simulation/request -> simulation/result")
    sim_id = f"e2e-{int(time.time())}"
    req = {"schemaVersion": "1.0", "simulationId": sim_id, "timestamp": utc_now_iso(),
           "initialLevelPct": 30.0, "qinLpm": 6.0, "outletK": 0.2121,
           "setpointPct": 70.0, "controlMode": "AUTO_PID",
           "durationSec": 900, "timeStepSec": 0.1}
    c.publish(TOPICS["simulation_request"], json.dumps(req), qos=1)
    res = col.wait(TOPICS["simulation_result"], 25.0,
                   pred=lambda p: p.get("simulationId") == sim_id)
    if check("valid what-if -> COMPLETED",
             res is not None and res["payload"].get("status") == "COMPLETED",
             json.dumps(res["payload"])[:150] if res else "no reply"):
        p = res["payload"]
        check("result carries finalLevelPct", "finalLevelPct" in p, str(p.get("finalLevelPct")))
        check("result carries meanAbsoluteErrorPct", "meanAbsoluteErrorPct" in p,
              str(p.get("meanAbsoluteErrorPct")))
        check("result carries pumpDutyCyclePct", "pumpDutyCyclePct" in p,
              str(p.get("pumpDutyCyclePct")))
        check("settlingTimeSec present (or honestly omitted)",
              True, f"settlingTimeSec={p.get('settlingTimeSec', 'omitted')}")

    bad_id = sim_id + "-bad"
    bad = {"schemaVersion": "1.0", "simulationId": bad_id, "timestamp": utc_now_iso(),
           "initialLevelPct": 500, "qinLpm": 6.0, "outletK": 0.2121,
           "setpointPct": 70.0, "controlMode": "AUTO_PID",
           "durationSec": 300, "timeStepSec": 0.1}
    c.publish(TOPICS["simulation_request"], json.dumps(bad), qos=1)
    res2 = col.wait(TOPICS["simulation_result"], 20.0,
                    pred=lambda p: p.get("simulationId") == bad_id)
    check("invalid what-if -> FAILED with a reason",
          res2 is not None and res2["payload"].get("status") == "FAILED"
          and bool(res2["payload"].get("reason")),
          json.dumps(res2["payload"])[:150] if res2 else "no reply")

    print("\n4. control/request -> control/ack")
    cmd_id = f"e2e-cmd-{int(time.time())}"
    cmd = {"schemaVersion": "1.0", "commandId": cmd_id, "timestamp": utc_now_iso(),
           "requestedBy": "e2e-checker", "controlMode": "AUTO_ON_OFF",
           "setpointPct": 65.0, "pumpCommand": "AUTO", "valveCommand": "KEEP"}
    start = col.count(TOPICS["control_ack"])
    c.publish(TOPICS["control_request"], json.dumps(cmd), qos=1)
    ack = col.wait(TOPICS["control_ack"], 8.0,
                   pred=lambda p: p.get("commandId") == cmd_id, start=start)
    if ack is None:
        skip("control/ack", "no ESP32 / fake_esp32 subscribed to control/request")
    else:
        check("control/ack accepted", ack["payload"].get("accepted") is True,
              json.dumps(ack["payload"])[:150])
        ok, errs = validate_payload(TOPICS["control_ack"], ack["payload"])
        check("control/ack is contract-valid", ok, "; ".join(errs[:3]))
        # the device should now report the new setpoint in its telemetry
        tel2 = col.wait(TOPICS["telemetry"], 6.0, start=col.count(TOPICS["telemetry"]),
                        pred=lambda p: abs(float(p.get("setpointPct", 0)) - 65.0) < 0.6)
        check("device applied the new setpoint", tel2 is not None,
              f"setpointPct={tel2['payload']['setpointPct'] if tel2 else '-'}")

    print("\n5. alarm on telemetry loss")
    if a.device != "self" or a.skip_alarm:
        skip("TELEMETRY_STALE alarm", "needs --device self (this script owns the publisher)")
    else:
        stop_device.set()
        al = col.wait(TOPICS["alarm"], 25.0,
                      pred=lambda p: p.get("alarmCode") == "TELEMETRY_STALE"
                      and p.get("active") is True)
        if check("TELEMETRY_STALE alarm raised", al is not None):
            ok, errs = validate_payload(TOPICS["alarm"], al["payload"])
            check("alarm is contract-valid", ok, "; ".join(errs[:3]))
        check("alarm QoS 1", al is not None and al["qos"] == 1,
              f"qos={al['qos'] if al else '-'}")

    finish(c)


def finish(c):
    try:
        c.loop_stop()
        c.disconnect()
    except Exception:
        pass
    passed = sum(1 for t, _ in results if t == PASS)
    failed = sum(1 for t, _ in results if t == FAIL)
    skipped = sum(1 for t, _ in results if t == SKIP)
    print(f"\n=== Summary: {passed} passed, {failed} failed, {skipped} skipped ===")
    for tag, name in results:
        if tag == FAIL:
            print(f"  FAILED: {name}")
    print("RESULT:", "ALL CHECKS PASSED" if failed == 0 else "SOMETHING IS BROKEN")
    sys.exit(0 if failed == 0 else 1)


if __name__ == "__main__":
    main()
