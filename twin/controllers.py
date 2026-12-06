"""
Controllers used by the what-if simulator (Python = SHADOW controller only;
the ESP32 stays the only authority on the real pump - Spec Sec. 3, 9).

Every controller returns a pump DUTY in 0..1:
  * ON/OFF -> 0 or 1
  * PID    -> continuous (models a PWM-capable pump / time-proportioning output;
              a plain relay pump cannot do continuous speed - Spec Sec. 9).
"""
import config


class OnOffController:
    """Hysteresis: ON at/below `low`, OFF at/above `high`, keep previous state in between."""

    def __init__(self, low=config.ONOFF_LOW_PCT, high=config.ONOFF_HIGH_PCT):
        self.low, self.high = low, high
        self.on = False

    def update(self, level_pct, setpoint_pct=None, dt=None):
        if level_pct <= self.low:
            self.on = True
        elif level_pct >= self.high:
            self.on = False
        return 1.0 if self.on else 0.0


class PIDController:
    """
    PID on level error (percentage points) -> pump duty 0..1.
      * derivative on the MEASUREMENT (no kick on setpoint change) + 1st-order filter
      * output saturation 0..1
      * anti-windup by conditional integration (stop integrating while saturated
        in the direction of the error)
    """

    def __init__(self, kp=config.PID_KP, ki=config.PID_KI, kd=config.PID_KD,
                 alpha=config.PID_D_FILTER_ALPHA, out_min=0.0, out_max=1.0):
        self.kp, self.ki, self.kd, self.alpha = kp, ki, kd, alpha
        self.out_min, self.out_max = out_min, out_max
        self.reset()

    def reset(self):
        self.integral = 0.0          # already multiplied by ki (units: duty)
        self._prev_meas = None
        self._d_filt = 0.0

    def update(self, level_pct, setpoint_pct, dt):
        e = setpoint_pct - level_pct
        if self._prev_meas is None:
            self._prev_meas = level_pct
        raw_d = (level_pct - self._prev_meas) / dt
        self._d_filt += self.alpha * (raw_d - self._d_filt)
        self._prev_meas = level_pct

        p_term = self.kp * e
        d_term = -self.kd * self._d_filt
        i_candidate = self.integral + self.ki * e * dt
        u_unsat = p_term + i_candidate + d_term
        u = min(self.out_max, max(self.out_min, u_unsat))

        pushing_further = (u_unsat > self.out_max and e > 0) or (u_unsat < self.out_min and e < 0)
        if not pushing_further:
            self.integral = i_candidate
        return u


class ManualController:
    """Constant duty (what-if MANUAL mode): pumpCommand ON -> 1, OFF -> 0."""

    def __init__(self, on=False):
        self.on = on

    def update(self, level_pct, setpoint_pct=None, dt=None):
        return 1.0 if self.on else 0.0


def apply_safety(duty, level_pct):
    """Independent interlock: no pump at/above the maximum operating level (90 %)."""
    return 0.0 if level_pct >= config.MAX_OPERATING_PCT else duty
