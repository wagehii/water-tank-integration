"""
Mass-balance model of the water tank (Spec Sec. 8):

        A * dh/dt = Qin - k * sqrt(h)

Units used INSIDE this file (one consistent system, as the spec requires):
    h  : cm              V : litres   (V = LITERS_PER_CM * h, 1.2 L/cm)
    Q  : L/min           t : minutes  (public API takes seconds and converts)
    k  : L/min/sqrt(cm)  (k = 1.5/sqrt(50) = 0.2121)

So the ODE actually integrated is   dV/dt = Qin - k*sqrt(V / LITERS_PER_CM)   [L/min].
State is clamped to 0 <= V <= capacity (water can't go negative / overflow).
"""
import math
from dataclasses import dataclass

import config


@dataclass
class TankParams:
    liters_per_cm: float = config.LITERS_PER_CM
    height_cm: float = config.TANK_HEIGHT_CM
    outlet_k: float = config.OUTLET_K

    @property
    def capacity_l(self):
        return self.liters_per_cm * self.height_cm


class TankModel:
    def __init__(self, params=None, level_pct=config.INITIAL_LEVEL_PCT):
        self.p = params or TankParams()
        self.v = 0.0
        self.set_level_pct(level_pct)

    # ---------------------------------------------------------------- state access
    def set_level_pct(self, pct):
        pct = min(100.0, max(0.0, float(pct)))
        self.v = self.p.capacity_l * pct / 100.0

    def blend_toward_level_pct(self, pct, gain):
        """Observer-style correction: move the state a fraction `gain` toward a measurement."""
        target = self.p.capacity_l * min(100.0, max(0.0, pct)) / 100.0
        self.v += gain * (target - self.v)

    @property
    def height_cm(self):
        return self.v / self.p.liters_per_cm

    @property
    def level_pct(self):
        return 100.0 * self.v / self.p.capacity_l

    # ---------------------------------------------------------------- dynamics
    def qout_lpm(self, v=None, outlet_open=True):
        if not outlet_open:
            return 0.0
        v = self.v if v is None else v
        h = max(v, 0.0) / self.p.liters_per_cm
        return self.p.outlet_k * math.sqrt(h)

    def _dvdt(self, v, qin_lpm, outlet_open):
        return qin_lpm - self.qout_lpm(v, outlet_open)

    def step(self, qin_lpm, dt_s, outlet_open=True):
        """Advance the model by dt_s seconds with constant inflow qin_lpm (RK4, then clamp)."""
        dt = dt_s / 60.0                                   # minutes
        v = self.v
        k1 = self._dvdt(v, qin_lpm, outlet_open)
        k2 = self._dvdt(v + 0.5 * dt * k1, qin_lpm, outlet_open)
        k3 = self._dvdt(v + 0.5 * dt * k2, qin_lpm, outlet_open)
        k4 = self._dvdt(v + dt * k3, qin_lpm, outlet_open)
        v_new = v + dt * (k1 + 2 * k2 + 2 * k3 + k4) / 6.0
        self.v = min(self.p.capacity_l, max(0.0, v_new))   # physical limits
        return self.snapshot(qin_lpm, outlet_open)

    def snapshot(self, qin_lpm=0.0, outlet_open=True):
        return {
            "levelPct": self.level_pct,
            "heightCm": self.height_cm,
            "volumeL": self.v,
            "qinLpm": qin_lpm,
            "qoutLpm": self.qout_lpm(outlet_open=outlet_open),
        }
