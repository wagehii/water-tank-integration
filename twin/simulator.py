"""
What-if simulation engine (Spec Sec. 7.5 -> 7.6).

run_simulation() integrates the tank model in closed loop with the selected controller
and computes metrics from the ACTUAL simulated trajectory (no fabricated values;
a metric that cannot be computed is returned as None and omitted from the MQTT result).

Metric definitions (documented in MODEL_NOTES.md - please confirm with the team):
  finalLevelPct        level at the end of the run
  overshootPct         (peak beyond setpoint) / |setpoint - initial| * 100
                       (peak measured in the direction of travel; None if setpoint == initial)
  settlingTimeSec      first time after which |level - setpoint| <= SETTLING_BAND_PCT (2 pp)
                       for the rest of the run; None if it never settles
  meanAbsoluteErrorPct mean |setpoint - level| over the whole run, in percentage points
  pumpDutyCyclePct     mean pump duty over the run (proposed extra field for T09)
"""
import math
from dataclasses import dataclass

import config
from controllers import ManualController, OnOffController, PIDController, apply_safety
from tank_model import TankModel, TankParams

VALID_MODES = ("MANUAL", "AUTO_ON_OFF", "AUTO_PID")


class SimRequestError(ValueError):
    pass


@dataclass
class SimRequest:
    simulation_id: str
    initial_level_pct: float
    qin_lpm: float
    outlet_k: float
    setpoint_pct: float
    control_mode: str
    duration_s: float
    time_step_s: float
    pump_command: str = "OFF"      # only used by MANUAL


def _num(d, key, lo, hi, default=None):
    v = d.get(key, default)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise SimRequestError(f"'{key}' must be a finite number")
    if not (lo <= v <= hi):
        raise SimRequestError(f"'{key}' must be between {lo} and {hi}")
    return float(v)


def parse_request(d):
    """Validate a simulation/request payload (dict) -> SimRequest. Raises SimRequestError."""
    if not isinstance(d, dict):
        raise SimRequestError("payload must be a JSON object")
    sim_id = d.get("simulationId")
    if not isinstance(sim_id, str) or not sim_id:
        raise SimRequestError("'simulationId' is required (string)")
    mode = d.get("controlMode", "AUTO_PID")
    if mode not in VALID_MODES:
        raise SimRequestError(f"'controlMode' must be one of {VALID_MODES}")
    return SimRequest(
        simulation_id=sim_id,
        initial_level_pct=_num(d, "initialLevelPct", 0, 100, config.INITIAL_LEVEL_PCT),
        qin_lpm=_num(d, "qinLpm", 0, 60, config.QIN_NOMINAL_LPM),
        outlet_k=_num(d, "outletK", 0, 5, config.OUTLET_K),
        setpoint_pct=_num(d, "setpointPct", 0, 100, config.DEFAULT_SETPOINT_PCT),
        control_mode=mode,
        duration_s=_num(d, "durationSec", 1, config.SIM_MAX_DURATION_S, 300),
        time_step_s=_num(d, "timeStepSec", config.SIM_MIN_STEP_S, config.SIM_MAX_STEP_S,
                         config.MODEL_DT_S),
        pump_command=d.get("pumpCommand", "OFF") if d.get("pumpCommand", "OFF") in ("ON", "OFF") else "OFF",
    )


def make_controller(mode, pump_command="OFF"):
    if mode == "AUTO_PID":
        return PIDController()
    if mode == "AUTO_ON_OFF":
        return OnOffController()
    return ManualController(on=(pump_command == "ON"))


def run_simulation(req, controller=None):
    """Returns dict(metrics..., series={t, level, duty}) - series is decimated for plotting/CSV."""
    params = TankParams(outlet_k=req.outlet_k)
    model = TankModel(params, req.initial_level_pct)
    ctrl = controller or make_controller(req.control_mode, req.pump_command)

    dt = req.time_step_s
    n_steps = int(round(req.duration_s / dt))
    ctrl_every = max(1, int(round(config.CONTROL_PERIOD_S / dt)))
    rec_every = max(1, n_steps // config.SIM_MAX_SERIES_POINTS)

    sp = req.setpoint_pct
    start = req.initial_level_pct
    direction = 1.0 if sp > start else -1.0
    step_size = abs(sp - start)

    duty = 0.0
    sum_abs_err = 0.0
    sum_duty = 0.0
    peak = start
    last_outside = None            # last time the level was outside the settling band
    t_arr, lvl_arr, duty_arr = [], [], []

    for i in range(n_steps):
        t = i * dt
        level = model.level_pct
        if i % ctrl_every == 0:
            duty = ctrl.update(level, sp, ctrl_every * dt)
        duty_applied = apply_safety(duty, level)

        if i % rec_every == 0:
            t_arr.append(round(t, 3)); lvl_arr.append(level); duty_arr.append(duty_applied)

        sum_abs_err += abs(sp - level)
        sum_duty += duty_applied
        if direction * level > direction * peak:
            peak = level
        if abs(level - sp) > config.SETTLING_BAND_PCT:
            last_outside = t

        model.step(duty_applied * req.qin_lpm, dt)

    final = model.level_pct
    t_arr.append(round(n_steps * dt, 3)); lvl_arr.append(final); duty_arr.append(duty_applied)

    # ---- metrics
    if abs(final - sp) > config.SETTLING_BAND_PCT:
        settling = None                                     # not settled at the end
    elif last_outside is None:
        settling = 0.0
    else:
        settling = last_outside + dt
    overshoot = None if step_size < 1e-9 else max(0.0, direction * (peak - sp)) / step_size * 100.0

    return {
        "finalLevelPct": final,
        "settlingTimeSec": settling,
        "overshootPct": overshoot,
        "meanAbsoluteErrorPct": sum_abs_err / n_steps,
        "pumpDutyCyclePct": 100.0 * sum_duty / n_steps,
        "series": {"t": t_arr, "level": lvl_arr, "duty": duty_arr},
    }


def build_result_message(req, res, ts_iso):
    """simulation/result payload (Spec 7.6). Unavailable metrics are OMITTED, never faked."""
    msg = {
        "schemaVersion": config.SCHEMA_VERSION,
        "simulationId": req.simulation_id,
        "timestamp": ts_iso,
        "status": "COMPLETED",
        "finalLevelPct": round(res["finalLevelPct"], 2),
    }
    for key, nd in (("settlingTimeSec", 1), ("overshootPct", 2),
                    ("meanAbsoluteErrorPct", 2), ("pumpDutyCyclePct", 1)):
        if res.get(key) is not None:
            msg[key] = round(res[key], nd)
    return msg


def build_failed_message(sim_id, reason, ts_iso):
    return {"schemaVersion": config.SCHEMA_VERSION, "simulationId": sim_id or "unknown",
            "timestamp": ts_iso, "status": "FAILED", "reason": reason}
