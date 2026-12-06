"""
MQTT Communication Layer & JSON Contract Validator — Team 2 / Pair 4
Implements Integration Specification v1.0 (Sections 6 & 7).
"""

import json
import os
from datetime import datetime, timezone
from typing import Any, Callable, Optional
import paho.mqtt.client as mqtt

# ---------------------------------------------------------------------------
# Configuration (env-var driven — never hard-coded)
# ---------------------------------------------------------------------------
MQTT_HOST = os.getenv("MQTT_HOST", "localhost")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
SCHEMA_VERSION = "1.0"

# Frozen Topic Contract (Spec Section 6 — case-sensitive)
TOPICS = {
    "telemetry": "waterTank/v1/telemetry",
    "twin_state": "waterTank/v1/twin/state",
    "control_request": "waterTank/v1/control/request",
    "control_ack": "waterTank/v1/control/ack",
    "simulation_request": "waterTank/v1/simulation/request",
    "simulation_result": "waterTank/v1/simulation/result",
    "alarm": "waterTank/v1/alarm",
}

# Spec Sec. 6: only telemetry is QoS 0 (lossy on purpose, a new frame follows in 1 s).
# Everything else is QoS 1. (This file originally had twin/state at 0; corrected in the
# integration phase so all consumers agree.)
TOPIC_QOS = {
    TOPICS["telemetry"]: 0,
    TOPICS["twin_state"]: 1,
    TOPICS["control_request"]: 1,
    TOPICS["control_ack"]: 1,
    TOPICS["simulation_request"]: 1,
    TOPICS["simulation_result"]: 1,
    TOPICS["alarm"]: 1,
}

# Required fields and expected Python types per topic (Spec Section 7)
REQUIRED_FIELDS: dict[str, dict[str, tuple[type, ...]]] = {
    TOPICS["telemetry"]: {
        "schemaVersion": (str,),
        "deviceId": (str,),
        "timestamp": (str,),
        "waterLevelPct": (int, float),
        "waterHeightCm": (int, float),
        "distanceCm": (int, float),
        "flowRateLpm": (int, float),
        "volumeLiters": (int, float),
        "pumpState": (str,),
        "valveState": (str,),
        "controlMode": (str,),
        "setpointPct": (int, float),
        "safetyState": (str,),
        "floatSwitchActive": (bool,),
        "sensorValid": (bool,),
    },
    TOPICS["twin_state"]: {
        "schemaVersion": (str,),
        "modelId": (str,),
        "timestamp": (str,),
        "predictedLevelPct": (int, float),
        "predictedHeightCm": (int, float),
        "predictedVolumeL": (int, float),
        "qinLpm": (int, float),
        "qoutLpm": (int, float),
        "modelStatus": (str,),
    },
    TOPICS["control_request"]: {
        "schemaVersion": (str,),
        "commandId": (str,),
        "timestamp": (str,),
        "requestedBy": (str,),
        "controlMode": (str,),
        "setpointPct": (int, float),
        "pumpCommand": (str,),
        "valveCommand": (str,),
    },
    TOPICS["control_ack"]: {
        "schemaVersion": (str,),
        "commandId": (str,),
        "timestamp": (str,),
        "accepted": (bool,),
        "reason": (str,),
        "activeControlMode": (str,),
        "pumpState": (str,),
        "valveState": (str,),
    },
    TOPICS["simulation_request"]: {
        "schemaVersion": (str,),
        "simulationId": (str,),
        "timestamp": (str,),
        "initialLevelPct": (int, float),
        "qinLpm": (int, float),
        "outletK": (int, float),
        "setpointPct": (int, float),
        "controlMode": (str,),
        "durationSec": (int, float),
        "timeStepSec": (int, float),
    },
    TOPICS["simulation_result"]: {
        "schemaVersion": (str,),
        "simulationId": (str,),
        "timestamp": (str,),
        "status": (str,),
    },
    TOPICS["alarm"]: {
        "schemaVersion": (str,),
        "source": (str,),
        "timestamp": (str,),
        "alarmCode": (str,),
        "severity": (str,),
        "active": (bool,),
        "message": (str,),
    },
}

ALLOWED_ENUMS = {
    "pumpState": {"ON", "OFF"},
    "valveState": {"OPEN", "CLOSED"},
    "controlMode": {"MANUAL", "AUTO_ON_OFF", "AUTO_PID"},
    "activeControlMode": {"MANUAL", "AUTO_ON_OFF", "AUTO_PID"},
    "pumpCommand": {"ON", "OFF", "AUTO", "KEEP"},
    "valveCommand": {"OPEN", "CLOSED", "KEEP"},
    "safetyState": {"NORMAL", "HIGH_LEVEL", "FLOAT_TRIP", "SENSOR_FAULT", "MQTT_LOSS"},
    "status": {"COMPLETED", "FAILED"},
}


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO 8601 format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def validate_payload(topic: str, payload: dict[str, Any]) -> tuple[bool, list[str]]:
    """
    Validate a JSON payload dictionary against the Spec v1.0 contract.
    Returns (is_valid, list_of_errors).
    """
    errors: list[str] = []

    if topic not in REQUIRED_FIELDS:
        return False, [f"Unknown topic: {topic}"]

    if not isinstance(payload, dict):
        return False, ["Payload must be a JSON object"]

    if payload.get("schemaVersion") != SCHEMA_VERSION:
        errors.append(f"schemaVersion must be '{SCHEMA_VERSION}'")

    for field, expected_types in REQUIRED_FIELDS[topic].items():
        if field not in payload:
            errors.append(f"Missing required field: '{field}'")
            continue
        val = payload[field]
        # In Python, bool is a subclass of int; reject bool where numeric is expected
        if isinstance(val, bool) and bool not in expected_types:
            errors.append(f"Field '{field}' must be numeric, got bool")
        elif not isinstance(val, expected_types):
            errors.append(f"Field '{field}' has invalid type {type(val).__name__}")

    for field, allowed in ALLOWED_ENUMS.items():
        if field in payload and payload[field] not in allowed:
            errors.append(f"Field '{field}'='{payload[field]}' not in {sorted(allowed)}")

    return len(errors) == 0, errors


class WaterTankMQTTClient:
    """Reusable Python MQTT wrapper with built-in JSON validation."""

    def __init__(
        self,
        client_id: str,
        host: str = MQTT_HOST,
        port: int = MQTT_PORT,
        on_message_callback: Optional[Callable[[str, dict[str, Any], bool, list[str]], None]] = None,
    ):
        self.client_id = client_id
        self.host = host
        self.port = port
        self.on_message_callback = on_message_callback
        self._subscriptions: list[tuple[str, int]] = []

        self.client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=client_id,
        )
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            for topic, qos in self._subscriptions:
                client.subscribe(topic, qos=qos)

    def _on_message(self, client, userdata, msg):
        try:
            payload = json.loads(msg.payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            if self.on_message_callback:
                self.on_message_callback(msg.topic, {}, False, [f"Invalid JSON: {exc}"])
            return

        is_valid, errors = validate_payload(msg.topic, payload)
        if self.on_message_callback:
            self.on_message_callback(msg.topic, payload, is_valid, errors)

    def subscribe(self, topic: str, qos: Optional[int] = None):
        resolved_qos = TOPIC_QOS.get(topic, 0) if qos is None else qos
        self._subscriptions.append((topic, resolved_qos))
        if self.client.is_connected():
            self.client.subscribe(topic, qos=resolved_qos)

    def connect(self):
        self.client.connect(self.host, self.port, keepalive=60)
        self.client.loop_start()

    def disconnect(self):
        self.client.loop_stop()
        self.client.disconnect()

    def publish(self, topic: str, payload: dict[str, Any], validate: bool = True) -> bool:
        if validate:
            is_valid, errors = validate_payload(topic, payload)
            if not is_valid:
                raise ValueError(f"Payload failed validation for {topic}: {errors}")

        qos = TOPIC_QOS.get(topic, 0)
        info = self.client.publish(topic, json.dumps(payload), qos=qos)
        info.wait_for_publish(timeout=5.0)
        return info.is_published()
