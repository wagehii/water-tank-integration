"""
Standalone Verification Test Suite — Team 2 / Pair 4
Proves that the Mosquitto broker, all 7 MQTT topics, QoS levels,
and JSON contract validation work end-to-end independently.

Usage:
    python test_broker.py
    MQTT_HOST=localhost MQTT_PORT=1883 python test_broker.py
"""

import threading
import time
from mqtt_contract import (
    MQTT_HOST,
    MQTT_PORT,
    TOPICS,
    WaterTankMQTTClient,
    utc_now_iso,
    validate_payload,
)


def build_sample_messages() -> dict[str, dict]:
    ts = utc_now_iso()
    return {
        TOPICS["telemetry"]: {
            "schemaVersion": "1.0",
            "deviceId": "esp32-tank-01",
            "timestamp": ts,
            "waterLevelPct": 65.0,
            "waterHeightCm": 32.5,
            "distanceCm": 17.5,
            "flowRateLpm": 2.5,
            "volumeLiters": 39.0,
            "pumpState": "ON",
            "valveState": "CLOSED",
            "controlMode": "AUTO_ON_OFF",
            "setpointPct": 70.0,
            "safetyState": "NORMAL",
            "floatSwitchActive": False,
            "sensorValid": True,
        },
        TOPICS["twin_state"]: {
            "schemaVersion": "1.0",
            "modelId": "python-twin-01",
            "timestamp": ts,
            "predictedLevelPct": 64.2,
            "predictedHeightCm": 32.1,
            "predictedVolumeL": 38.52,
            "qinLpm": 6.0,
            "qoutLpm": 1.4,
            "modelStatus": "RUNNING",
            "modelErrorPct": -0.8,
        },
        TOPICS["control_request"]: {
            "schemaVersion": "1.0",
            "commandId": "cmd-000123",
            "timestamp": ts,
            "requestedBy": "node-red-dashboard",
            "controlMode": "AUTO_ON_OFF",
            "setpointPct": 70.0,
            "pumpCommand": "AUTO",
            "valveCommand": "KEEP",
        },
        TOPICS["control_ack"]: {
            "schemaVersion": "1.0",
            "commandId": "cmd-000123",
            "timestamp": ts,
            "accepted": True,
            "reason": "Command accepted",
            "activeControlMode": "AUTO_ON_OFF",
            "pumpState": "OFF",
            "valveState": "CLOSED",
        },
        TOPICS["simulation_request"]: {
            "schemaVersion": "1.0",
            "simulationId": "sim-0007",
            "timestamp": ts,
            "initialLevelPct": 30.0,
            "qinLpm": 6.0,
            "outletK": 0.2121,
            "setpointPct": 70.0,
            "controlMode": "AUTO_PID",
            "durationSec": 300,
            "timeStepSec": 0.1,
        },
        TOPICS["simulation_result"]: {
            "schemaVersion": "1.0",
            "simulationId": "sim-0007",
            "timestamp": ts,
            "status": "COMPLETED",
            "finalLevelPct": 69.4,
            "settlingTimeSec": 82.0,
            "overshootPct": 1.2,
            "meanAbsoluteErrorPct": 0.9,
        },
        TOPICS["alarm"]: {
            "schemaVersion": "1.0",
            "source": "esp32-tank-01",
            "timestamp": ts,
            "alarmCode": "HIGH_LEVEL",
            "severity": "CRITICAL",
            "active": True,
            "message": "Water level reached 90% operating limit",
        },
    }


def main():
    print(f"=== Pair 4 MQTT Broker Verification ({MQTT_HOST}:{MQTT_PORT}) ===\n")

    received: dict[str, tuple[bool, list[str]]] = {}
    all_done = threading.Event()
    samples = build_sample_messages()

    def on_msg(topic: str, payload: dict, is_valid: bool, errors: list[str]):
        received[topic] = (is_valid, errors)
        status = "PASS" if is_valid else f"FAIL ({errors})"
        print(f"  [RECV] {topic:<34} -> {status}")
        if len(received) == len(samples):
            all_done.set()

    # 1. Start subscriber
    sub = WaterTankMQTTClient(client_id="pair4-verifier-sub", on_message_callback=on_msg)
    for topic in samples:
        sub.subscribe(topic)
    sub.connect()
    time.sleep(0.5)

    # 2. Start publisher and send all 7 spec-compliant payloads
    pub = WaterTankMQTTClient(client_id="pair4-verifier-pub")
    pub.connect()
    time.sleep(0.5)

    print("1. Publishing valid Spec v1.0 payloads across all 7 topics...")
    for topic, payload in samples.items():
        pub.publish(topic, payload, validate=True)

    all_done.wait(timeout=5.0)

    # 3. Negative test: verify validator catches bad payloads
    print("\n2. Running negative schema validation checks...")
    bad_payload = {"schemaVersion": "1.0", "waterLevelPct": "65%"}  # string instead of float + missing fields
    ok, errs = validate_payload(TOPICS["telemetry"], bad_payload)
    neg_pass = (not ok) and len(errs) > 0
    print(f"  [NEG ] Invalid telemetry rejected        -> {'PASS' if neg_pass else 'FAIL'}")

    # Cleanup
    pub.disconnect()
    sub.disconnect()

    # Summary
    passed_topics = sum(1 for ok, _ in received.values() if ok)
    print("\n=== Summary ===")
    print(f"Topics verified : {passed_topics}/{len(samples)}")
    print(f"Negative check  : {'PASS' if neg_pass else 'FAIL'}")

    if passed_topics == len(samples) and neg_pass:
        print("RESULT: ALL CHECKS PASSED — Broker & MQTT contract are ready for integration.")
    else:
        missing = set(samples.keys()) - set(received.keys())
        if missing:
            print(f"Missing topics  : {sorted(missing)}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
