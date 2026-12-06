#!/usr/bin/env python3
"""
Stand-in for the ESP32 node - TEST TOOL ONLY (the real device is the Wokwi sketch).

It behaves like the sketch on the wire, so the twin, the broker and the dashboard can be
tested end to end when Wokwi is not running:
  * publishes waterTank/v1/telemetry at 1 Hz with the 15 contract fields (QoS 0)
  * subscribes to waterTank/v1/control/request and answers on control/ack (QoS 1)
  * honours MANUAL / AUTO_ON_OFF / AUTO_PID, the setpoint, the pump and valve commands
  * stops the pump at the 90 % interlock

The tank it simulates is NOT the twin's model: outlet k is 5 % off and the sensor is
noisy, so the twin's prediction has a real (small) error to show.

    python fake_esp32.py --host localhost
"""
import argparse
import json
import random
import time
from datetime import datetime, timezone

import paho.mqtt.client as mqtt

import config
from controllers import OnOffController, PIDController, apply_safety
from tank_model import TankModel, TankParams

ONOFF_BAND_PCT = 10.0          # same band as the sketch: setpoint +/- 10 pp
PID_WINDOW_S = 10.0            # time proportioning window of the relay pump
DEVICE_ID = "fake-esp32-01"


def utc_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class FakeDevice:
    """Device emulator: one tick() per second, handle_control() per command."""

    def __init__(self, period=1.0, k_mismatch=1.05, noise=0.2):
        self.period = period
        self.noise = noise
        self.real = TankModel(TankParams(outlet_k=config.OUTLET_K * k_mismatch),
                              config.INITIAL_LEVEL_PCT)
        self.mode = "AUTO_ON_OFF"
        self.setpoint = config.DEFAULT_SETPOINT_PCT
        self.manual_pump = False
        self.valve_open = True
        self.pump_on = False
        self.onoff = OnOffController(low=config.ONOFF_LOW_PCT, high=config.ONOFF_HIGH_PCT)
        self.pid = PIDController()
        self._window_start = 0.0
        self._latched_duty = 0.0
        self._t = 0.0

    # ------------------------------------------------------------------ control
    def handle_control(self, payload):
        """Validate a control/request and return the control/ack payload."""
        def ack(command_id, accepted, reason):
            return {
                "schemaVersion": config.SCHEMA_VERSION,
                "commandId": command_id or "unknown",
                "timestamp": utc_iso(),
                "accepted": accepted,
                "reason": reason,
                "activeControlMode": self.mode,
                "pumpState": "ON" if self.pump_on else "OFF",
                "valveState": "OPEN" if self.valve_open else "CLOSED",
            }

        if not isinstance(payload, dict):
            return ack("unknown", False, "payload must be a JSON object")
        command_id = payload.get("commandId")
        if not isinstance(command_id, str) or not command_id:
            return ack("unknown", False, "commandId is required")
        mode = payload.get("controlMode")
        if mode not in ("MANUAL", "AUTO_ON_OFF", "AUTO_PID"):
            return ack(command_id, False, "controlMode must be MANUAL, AUTO_ON_OFF or AUTO_PID")
        sp = payload.get("setpointPct")
        if isinstance(sp, bool) or not isinstance(sp, (int, float)) or not 0 <= sp <= 100:
            return ack(command_id, False, "setpointPct must be a number between 0 and 100")
        pump_cmd = payload.get("pumpCommand")
        if pump_cmd not in ("ON", "OFF", "AUTO", "KEEP"):
            return ack(command_id, False, "pumpCommand must be ON, OFF, AUTO or KEEP")
        valve_cmd = payload.get("valveCommand")
        if valve_cmd not in ("OPEN", "CLOSED", "KEEP"):
            return ack(command_id, False, "valveCommand must be OPEN, CLOSED or KEEP")

        self.mode = mode
        self.setpoint = float(sp)
        if pump_cmd == "ON":
            self.manual_pump = True
        elif pump_cmd == "OFF":
            self.manual_pump = False
        if valve_cmd == "OPEN":
            self.valve_open = True
        elif valve_cmd == "CLOSED":
            self.valve_open = False
        self.pid.reset()
        self._window_start = self._t
        return ack(command_id, True, "Command accepted")

    # ------------------------------------------------------------------ physics
    def _control_step(self):
        level = self.real.level_pct
        if self.mode == "MANUAL":
            duty = 1.0 if self.manual_pump else 0.0
            self.pump_on = duty > 0
        elif self.mode == "AUTO_ON_OFF":
            if level <= self.setpoint - ONOFF_BAND_PCT:
                self.pump_on = True
            elif level >= self.setpoint + ONOFF_BAND_PCT:
                self.pump_on = False
            duty = 1.0 if self.pump_on else 0.0
        else:
            duty = self.pid.update(level, self.setpoint, self.period)
            if self._t - self._window_start >= PID_WINDOW_S:
                self._window_start = self._t
                self._latched_duty = duty
            self.pump_on = ((self._t - self._window_start) % PID_WINDOW_S) < self._latched_duty * PID_WINDOW_S
            duty = 1.0 if self.pump_on else 0.0

        duty = apply_safety(duty, level)          # 90 % interlock
        if level >= config.MAX_OPERATING_PCT:
            self.pump_on = False
        return duty

    def tick(self):
        """Advance one period and return the telemetry payload."""
        duty = self._control_step()
        level = self.real.level_pct
        measured = min(100.0, max(0.0, level + random.gauss(0, self.noise)))
        h = measured / 100.0 * config.TANK_HEIGHT_CM
        qin = config.QIN_NOMINAL_LPM if self.pump_on else 0.0
        msg = {
            "schemaVersion": config.SCHEMA_VERSION,
            "deviceId": DEVICE_ID,
            "timestamp": utc_iso(),
            "waterLevelPct": round(measured, 1),
            "waterHeightCm": round(h, 1),
            "distanceCm": round(config.TANK_HEIGHT_CM - h, 1),
            "flowRateLpm": round(qin, 2),
            "volumeLiters": round(h * config.LITERS_PER_CM, 1),
            "pumpState": "ON" if self.pump_on else "OFF",
            "valveState": "OPEN" if self.valve_open else "CLOSED",
            "controlMode": self.mode,
            "setpointPct": round(self.setpoint, 1),
            "safetyState": "HIGH_LEVEL" if level >= config.MAX_OPERATING_PCT else "NORMAL",
            "floatSwitchActive": False,
            "sensorValid": True,
        }
        self.real.step(duty * config.QIN_NOMINAL_LPM, self.period)
        self._t += self.period
        return msg


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=config.MQTT_HOST)
    ap.add_argument("--port", type=int, default=config.MQTT_PORT)
    ap.add_argument("--period", type=float, default=1.0, help="telemetry period, seconds")
    ap.add_argument("--k-mismatch", type=float, default=1.05, help="real k = nominal k * this")
    ap.add_argument("--noise", type=float, default=0.2, help="level noise, percentage points")
    ap.add_argument("--duration", type=float, default=0, help="stop after N s (0 = forever)")
    a = ap.parse_args()

    device = FakeDevice(period=a.period, k_mismatch=a.k_mismatch, noise=a.noise)

    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=DEVICE_ID)
    c.reconnect_delay_set(min_delay=1, max_delay=15)

    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            client.subscribe(config.TOPIC_CONTROL_REQ, qos=1)
            print(f"[fake] connected to {a.host}:{a.port}, listening on {config.TOPIC_CONTROL_REQ}")

    def on_message(client, userdata, msg):
        try:
            payload = json.loads(msg.payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        ack = device.handle_control(payload)
        client.publish(config.TOPIC_CONTROL_ACK, json.dumps(ack), qos=1)
        print(f"[fake] control {ack['commandId']}: accepted={ack['accepted']} ({ack['reason']})")

    c.on_connect, c.on_message = on_connect, on_message
    c.connect(a.host, a.port, keepalive=30)
    c.loop_start()

    t0 = time.monotonic()
    while a.duration == 0 or time.monotonic() - t0 < a.duration:
        msg = device.tick()
        c.publish(config.TOPIC_TELEMETRY, json.dumps(msg), qos=0)
        if int(device._t) % 10 == 0:
            print(f"[fake] level {msg['waterLevelPct']:5.1f} %  pump {msg['pumpState']:<3}  "
                  f"mode {msg['controlMode']}  setpoint {msg['setpointPct']}")
        time.sleep(a.period)
    c.loop_stop()
    c.disconnect()


if __name__ == "__main__":
    main()
