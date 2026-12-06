"""
Live MQTT Traffic Monitor & Real-Time Schema Validator — Team 2 / Pair 4
Subscribes to waterTank/v1/# and prints every message with a [VALID] or [INVALID] tag.

Usage:
    python monitor.py
"""

import json
import signal
import sys
import time

from mqtt_contract import MQTT_HOST, MQTT_PORT, WaterTankMQTTClient


def on_message(topic: str, payload: dict, is_valid: bool, errors: list[str]) -> None:
    status = "VALID" if is_valid else "INVALID"
    print(f"\n[{status}] Topic: {topic}")
    print(json.dumps(payload, indent=2))
    if errors:
        print("  Validation errors:")
        for err in errors:
            print(f"    - {err}")


def main() -> None:
    monitor = WaterTankMQTTClient(
        client_id="pair4-traffic-monitor",
        host=MQTT_HOST,
        port=MQTT_PORT,
        on_message_callback=on_message,
    )
    monitor.subscribe("waterTank/v1/#", qos=1)
    monitor.connect()

    print(f"Monitoring waterTank/v1/# on {MQTT_HOST}:{MQTT_PORT} (Press Ctrl+C to stop)...")

    def handle_exit(signum, frame):
        print("\nStopping monitor...")
        monitor.disconnect()
        sys.exit(0)

    signal.signal(signal.SIGINT, handle_exit)
    signal.signal(signal.SIGTERM, handle_exit)

    while True:
        time.sleep(0.5)


if __name__ == "__main__":
    main()
