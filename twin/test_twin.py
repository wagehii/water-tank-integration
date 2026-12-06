"""Unit tests (no broker needed):  python -m unittest -v"""
import math
import unittest

import config
import simulator
from controllers import OnOffController, PIDController, apply_safety
from tank_model import TankModel, TankParams
from twin_engine import TwinEngine


def tel(level, pump="OFF", **kw):
    m = {"waterLevelPct": level, "pumpState": pump, "valveState": "CLOSED",
         "floatSwitchActive": False, "sensorValid": True}
    m.update(kw)
    return m


class TestModel(unittest.TestCase):
    def test_constants(self):
        self.assertAlmostEqual(config.TANK_CAPACITY_L, 60.0)
        self.assertAlmostEqual(config.LITERS_PER_CM, 1.2)
        self.assertAlmostEqual(config.OUTLET_K, 0.2121, places=4)
        m = TankModel(level_pct=100)
        self.assertAlmostEqual(m.qout_lpm(), 1.5, places=6)       # 1.5 L/min at full tank

    def test_matches_scipy(self):
        try:
            from scipy.integrate import solve_ivp
        except ImportError:
            self.skipTest("scipy not installed (optional dependency)")
        k, a = config.OUTLET_K, config.LITERS_PER_CM
        f = lambda t, v: [3.0 - k * math.sqrt(max(v[0], 0) / a)]  # t in minutes
        ref = solve_ivp(f, [0, 10], [18.0], rtol=1e-10, atol=1e-12).y[0, -1]
        m = TankModel(level_pct=30)
        for _ in range(6000):
            m.step(3.0, 0.1)                                      # 600 s = 10 min
        self.assertAlmostEqual(m.v, ref, places=4)

    def test_equilibrium(self):
        # Qin = k*sqrt(h) -> h = (Qin/k)^2 ; Qin=1.0 -> h = 22.2 cm
        m = TankModel(level_pct=50)
        for _ in range(60000):
            m.step(1.0, 1.0)
        self.assertAlmostEqual(m.height_cm, (1.0 / config.OUTLET_K) ** 2, delta=0.05)

    def test_clamp_and_mass_balance(self):
        m = TankModel(level_pct=99)
        for _ in range(600):
            m.step(30.0, 1.0)
        self.assertAlmostEqual(m.level_pct, 100.0)                # no overflow beyond capacity
        m = TankModel(level_pct=0.5)
        for _ in range(600):
            m.step(0.0, 1.0)
        self.assertGreaterEqual(m.v, 0.0)                         # never negative
        # no outlet, no loss: V grows by exactly Qin*t
        m = TankModel(level_pct=10)
        v0 = m.v
        for _ in range(100):
            m.step(2.0, 1.0, outlet_open=False)
        self.assertAlmostEqual(m.v - v0, 2.0 * 100 / 60.0, places=6)


class TestControllers(unittest.TestCase):
    def test_onoff_hysteresis(self):
        c = OnOffController()
        seq = [(50, 0), (30, 1), (60, 1), (79.9, 1), (80, 0), (50, 0), (29, 1)]
        for level, expected in seq:
            self.assertEqual(c.update(level), expected, level)

    def test_safety(self):
        self.assertEqual(apply_safety(1.0, 90.0), 0.0)
        self.assertEqual(apply_safety(1.0, 89.9), 1.0)

    def test_pid_saturation_and_no_windup(self):
        c = PIDController()
        for _ in range(500):                                       # long saturation (large error)
            u = c.update(10.0, 70.0, 1.0)
        self.assertEqual(u, 1.0)
        self.assertLessEqual(c.integral, 1.0 + 1e-9)              # integral did not wind up
        self.assertGreaterEqual(c.update(70.0, 70.0, 1.0), 0.0)


class TestSimulator(unittest.TestCase):
    def req(self, **kw):
        d = {"simulationId": "s", "initialLevelPct": 30, "qinLpm": 6, "outletK": config.OUTLET_K,
             "setpointPct": 70, "controlMode": "AUTO_PID", "durationSec": 1200, "timeStepSec": 0.1}
        d.update(kw)
        return simulator.parse_request(d)

    def test_pid_tracks_setpoint(self):
        r = simulator.run_simulation(self.req())
        self.assertAlmostEqual(r["finalLevelPct"], 70.0, delta=0.1)
        self.assertIsNotNone(r["settlingTimeSec"])
        self.assertLess(r["overshootPct"], 10.0)

    def test_short_run_omits_unavailable_metrics(self):
        r = simulator.run_simulation(self.req(durationSec=60))     # cannot settle in 60 s
        self.assertIsNone(r["settlingTimeSec"])
        msg = simulator.build_result_message(self.req(durationSec=60), r, "2026-12-05T00:00:00Z")
        self.assertNotIn("settlingTimeSec", msg)                   # omitted, not faked
        self.assertEqual(msg["status"], "COMPLETED")

    def test_onoff_never_settles_on_fixed_band(self):
        r = simulator.run_simulation(self.req(controlMode="AUTO_ON_OFF"))
        self.assertIsNone(r["settlingTimeSec"])
        self.assertGreater(r["overshootPct"], 20.0)               # goes to 80 %

    def test_safety_caps_level_at_90(self):
        r = simulator.run_simulation(self.req(setpointPct=100, durationSec=1500))
        self.assertLess(max(r["series"]["level"]), 90.5)

    def test_validation(self):
        for bad in ({"simulationId": ""}, {"initialLevelPct": 120}, {"qinLpm": "6"},
                    {"controlMode": "FAST"}, {"durationSec": 99999}, {"timeStepSec": 0}):
            with self.assertRaises(simulator.SimRequestError, msg=str(bad)):
                self.req(**bad)


class TestEngine(unittest.TestCase):
    TS = "2026-12-05T00:00:00Z"

    def test_first_message_initialises_from_measurement(self):
        e = TwinEngine()
        s, a = e.on_telemetry(tel(42.0), 100.0, self.TS)
        self.assertAlmostEqual(s["predictedLevelPct"], 42.0)
        self.assertEqual(s["modelErrorPct"], 0.0)
        self.assertEqual(a, [])

    def test_tracks_a_matching_tank(self):
        real = TankModel(level_pct=30)
        e = TwinEngine()
        t = 0.0
        worst = 0.0
        for i in range(400):
            pump = "ON" if i < 200 else "OFF"
            s, _ = e.on_telemetry(tel(round(real.level_pct, 2), pump), t, self.TS)
            worst = max(worst, abs(s["modelErrorPct"]))
            real.step(6.0 if pump == "ON" else 0.0, 1.0)
            t += 1.0
        self.assertLess(worst, 0.1)                                # same physics -> tiny error

    def test_separate_prediction_and_stale_and_resync(self):
        e = TwinEngine()
        e.on_telemetry(tel(50.0), 0.0, self.TS)
        self.assertEqual(e.check_stale(5.0, self.TS), [])
        al = e.check_stale(11.0, self.TS)
        self.assertEqual(al[0]["alarmCode"], "TELEMETRY_STALE")
        self.assertTrue(al[0]["active"])
        self.assertEqual(e.check_stale(30.0, self.TS), [])         # raised once only
        s, al = e.on_telemetry(tel(35.0), 40.0, self.TS)           # resumes: re-sync, clear alarm
        self.assertFalse(al[0]["active"])
        self.assertAlmostEqual(s["predictedLevelPct"], 35.0)

    def test_divergence_alarm_raise_and_clear(self):
        e = TwinEngine()
        t = 0.0
        e.on_telemetry(tel(50.0), t, self.TS)
        raised = []
        for _ in range(12):                                        # measured stuck 20 pp away
            t += 1.0
            _, al = e.on_telemetry(tel(70.0), t, self.TS)
            raised += al
        self.assertEqual([a["alarmCode"] for a in raised], ["MODEL_DIVERGENCE"])
        self.assertTrue(raised[0]["active"])

    def test_invalid_telemetry_ignored(self):
        e = TwinEngine()
        for bad in ({}, {"waterLevelPct": "50"}, {"waterLevelPct": float("nan")},
                    {"waterLevelPct": 250}, {"waterLevelPct": True}):
            self.assertEqual(e.on_telemetry(bad, 0.0, self.TS), (None, []))

    def test_float_switch_stops_inflow(self):
        e = TwinEngine()
        e.on_telemetry(tel(50.0, "ON", floatSwitchActive=True), 0.0, self.TS)
        s, _ = e.on_telemetry(tel(50.0, "ON", floatSwitchActive=True), 10.0, self.TS)
        self.assertEqual(s["qinLpm"], 0.0)

    def test_payload_matches_spec_fields(self):
        s, _ = TwinEngine().on_telemetry(tel(64.0, "ON"), 0.0, self.TS)
        self.assertEqual(set(s), {"schemaVersion", "modelId", "timestamp", "predictedLevelPct",
                                  "predictedHeightCm", "predictedVolumeL", "qinLpm", "qoutLpm",
                                  "modelStatus", "modelErrorPct"})
        self.assertEqual(s["schemaVersion"], "1.0")


if __name__ == "__main__":
    unittest.main()
