"""
Shadow digital twin engine - pure logic, no MQTT (so it can be unit-tested).

For each measured telemetry message it:
  1. advances the mass-balance model over the time since the previous message, using the
     pump/valve state that was in force during that interval (zero-order hold),
  2. compares predicted vs measured level  (modelErrorPct = predicted - measured, in
     percentage points - Spec Sec. 7.2),
  3. returns the twin/state payload and any alarm transitions.

The measured value is NEVER overwritten by the prediction; they stay separate (Spec Sec. 13).
"""
import math

import config
from tank_model import TankModel, TankParams


def _is_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def make_alarm(code, severity, active, message, ts_iso):
    """Alarm payload - exactly the seven fields of the contract, nothing else."""
    msg = {
        "schemaVersion": config.SCHEMA_VERSION,
        "source": config.MODEL_ID,
        "timestamp": ts_iso,
        "alarmCode": code,
        "severity": severity,
        "active": active,
        "message": message,
    }
    return msg


class TwinEngine:
    def __init__(self):
        self.model = None
        self._last_t = None            # monotonic time of last telemetry
        self._qin_hold = 0.0           # inflow in force until the next telemetry
        self._outlet_open_hold = True
        self._stale = False
        self._diverged = False
        self._over_since = None
        self.last_error_pp = None

    # ------------------------------------------------------------------ helpers
    def _interval_inputs(self, msg):
        """Inflow / outlet state implied by one telemetry message."""
        # Inflow implied by the pump state in this frame. The spec has no duty field in
        # telemetry, so the pump is treated as nominal-flow-or-off.
        frac = 1.0 if msg.get("pumpState") == "ON" else 0.0
        if msg.get("floatSwitchActive") is True:            # float trip = pump stopped by safety
            frac = 0.0
        qin = frac * config.QIN_NOMINAL_LPM
        outlet_open = True
        if config.VALVE_GATES_OUTLET:
            outlet_open = msg.get("valveState") == "OPEN"
        return qin, outlet_open

    @staticmethod
    def valid_telemetry(msg):
        lvl = msg.get("waterLevelPct") if isinstance(msg, dict) else None
        return _is_num(lvl) and -1.0 <= lvl <= 101.0

    # ------------------------------------------------------------------ main entry
    def on_telemetry(self, msg, now, ts_iso):
        """Returns (twin_state_payload | None, [alarm_payloads])."""
        if not self.valid_telemetry(msg):
            return None, []
        alarms = []
        measured = min(100.0, max(0.0, float(msg["waterLevelPct"])))
        sensor_ok = msg.get("sensorValid", True) is not False

        if self._stale:
            self._stale = False
            alarms.append(make_alarm("TELEMETRY_STALE", "WARNING", False,
                                     "Telemetry resumed", ts_iso))
            self.model = None                               # re-sync after the gap

        if self.model is None or self._last_t is None or (now - self._last_t) > config.MAX_STEP_GAP_S:
            self.model = TankModel(TankParams(), measured)  # (re)initialise from the measurement
            self._over_since = None
        else:
            dt = now - self._last_t
            if dt > 0:
                n = max(1, math.ceil(dt / config.MODEL_DT_S))
                for _ in range(n):
                    self.model.step(self._qin_hold, dt / n, self._outlet_open_hold)
                if config.TWIN_CORRECTION_GAIN > 0 and sensor_ok:
                    self.model.blend_toward_level_pct(measured, config.TWIN_CORRECTION_GAIN)

        self._last_t = now
        self._qin_hold, self._outlet_open_hold = self._interval_inputs(msg)

        pred = self.model.level_pct
        err = pred - measured
        self.last_error_pp = err
        alarms += self._divergence_alarm(abs(err), sensor_ok, now, ts_iso, pred, measured)

        status = "DIVERGED" if self._diverged else "RUNNING"
        snap = self.model.snapshot(self._qin_hold, self._outlet_open_hold)
        state = {
            "schemaVersion": config.SCHEMA_VERSION,
            "modelId": config.MODEL_ID,
            "timestamp": ts_iso,
            "predictedLevelPct": round(pred, 2),
            "predictedHeightCm": round(snap["heightCm"], 2),
            "predictedVolumeL": round(snap["volumeL"], 2),
            "qinLpm": round(self._qin_hold, 3),
            "qoutLpm": round(snap["qoutLpm"], 3),
            "modelStatus": status,
            "modelErrorPct": round(err, 2),
        }
        return state, alarms

    def _divergence_alarm(self, abs_err, sensor_ok, now, ts_iso, pred, measured):
        if not sensor_ok:                                    # don't blame the model for a bad sensor
            return []
        out = []
        if abs_err > config.DIVERGE_PCT:
            if self._over_since is None:
                self._over_since = now
            if not self._diverged and now - self._over_since >= config.DIVERGE_HOLD_S:
                self._diverged = True
                out.append(make_alarm(
                    "MODEL_DIVERGENCE", "WARNING", True,
                    f"Predicted {pred:.1f}% vs measured {measured:.1f}% "
                    f"({abs_err:.1f} percentage points apart)",
                    ts_iso))
        else:
            self._over_since = None
            if self._diverged and abs_err < config.DIVERGE_CLEAR_PCT:
                self._diverged = False
                out.append(make_alarm("MODEL_DIVERGENCE", "WARNING", False,
                                      "Model tracking restored", ts_iso))
        return out

    def check_stale(self, now, ts_iso):
        """Call periodically. Raises one alarm when telemetry stops for STALE_TELEMETRY_S."""
        if self._last_t is None or self._stale:
            return []
        if now - self._last_t > config.STALE_TELEMETRY_S:
            self._stale = True
            return [make_alarm("TELEMETRY_STALE", "WARNING", True,
                               f"No telemetry for {config.STALE_TELEMETRY_S:.0f}s+ - "
                               "twin paused (no extrapolation)", ts_iso)]
        return []
