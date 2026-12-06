#!/usr/bin/env python3
"""
ON/OFF vs PID comparison on the model (Test T09 / "Expected Demo Results").
Writes compare_results.csv (+ compare_results.png if matplotlib is installed) and prints
the table.  These are MODEL results, not real-tank measurements (Spec Sec. 12).

    python compare_controllers.py [--setpoint 70] [--initial 30] [--duration 1200]
"""
import argparse
import csv

import config
import simulator


def run(mode, a):
    req = simulator.parse_request({
        "simulationId": f"cmp-{mode}", "initialLevelPct": a.initial, "qinLpm": a.qin,
        "outletK": config.OUTLET_K, "setpointPct": a.setpoint, "controlMode": mode,
        "durationSec": a.duration, "timeStepSec": 0.1})
    return simulator.run_simulation(req)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--setpoint", type=float, default=70.0)
    ap.add_argument("--initial", type=float, default=30.0)
    ap.add_argument("--qin", type=float, default=config.QIN_NOMINAL_LPM)
    ap.add_argument("--duration", type=float, default=1200.0)
    a = ap.parse_args()

    results = {m: run(m, a) for m in ("AUTO_ON_OFF", "AUTO_PID")}
    fmt = lambda v, u="": "n/a (never settled)" if v is None else f"{v:.2f}{u}"
    print(f"\nStart {a.initial}% -> setpoint {a.setpoint}%, {a.duration:.0f}s, Qin {a.qin} L/min")
    print(f"{'metric':<24}{'ON/OFF 30/80':>22}{'PID':>22}")
    for key, label in (("settlingTimeSec", "settling time (s)"), ("overshootPct", "overshoot (%)"),
                       ("meanAbsoluteErrorPct", "mean |error| (pp)"),
                       ("pumpDutyCyclePct", "pump duty cycle (%)"), ("finalLevelPct", "final level (%)")):
        print(f"{label:<24}{fmt(results['AUTO_ON_OFF'][key]):>22}{fmt(results['AUTO_PID'][key]):>22}")

    with open("compare_results.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["t_s", "onoff_level_pct", "onoff_duty", "pid_level_pct", "pid_duty"])
        o, p = results["AUTO_ON_OFF"]["series"], results["AUTO_PID"]["series"]
        for row in zip(o["t"], o["level"], o["duty"], p["level"], p["duty"]):
            w.writerow([f"{x:.3f}" for x in row])
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(2, 1, figsize=(9, 6), sharex=True)
        for name, label in (("AUTO_ON_OFF", "ON/OFF 30/80"), ("AUTO_PID", "PID")):
            s = results[name]["series"]
            ax[0].plot(s["t"], s["level"], label=label)
            ax[1].plot(s["t"], [d * 100 for d in s["duty"]], label=label)
        ax[0].axhline(a.setpoint, ls="--", c="gray", label="setpoint")
        ax[0].set_ylabel("level (%)"); ax[1].set_ylabel("pump duty (%)"); ax[1].set_xlabel("time (s)")
        ax[0].legend(); ax[0].grid(alpha=.3); ax[1].grid(alpha=.3)
        fig.suptitle("Model: ON/OFF vs PID step response")
        fig.tight_layout(); fig.savefig("compare_results.png", dpi=120)
        print("saved compare_results.csv / compare_results.png")
    except ImportError:
        print("saved compare_results.csv (matplotlib not installed - no plot)")


if __name__ == "__main__":
    main()
