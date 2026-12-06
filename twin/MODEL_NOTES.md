# Model notes (for the report: Modelling chapter)

## Equation
Assignment: `A·dh/dt = Qin − k·√h`.  Tank 40×30×50 cm → A = 1200 cm² = 1.2 L/cm, capacity 60 L.
Units inside the code: h [cm], V [L], Q [L/min], t [min] (API takes seconds).
Equivalent volume form: `dV/dt = Qin − k·√(V/1.2)`.

## Outlet constant
Spec: Qout = 1.5 L/min at h = 50 cm → `k = 1.5/√50 = 0.2121 L/min/√cm`.

## Numerical method
Fixed-step RK4 (dt ≤ 0.1 s), then clamp `0 ≤ V ≤ 60 L`. Verified against SciPy
`solve_ivp` (rtol 1e-10) to 4 decimals, and mass conservation with the outlet closed.

## Useful numbers
* Equilibrium with constant Qin: `h = (Qin/k)²`. With Qin = 6 L/min this is 800 cm, so the tank
  can never balance at full pump — it fills. To hold 70 % (35 cm) the outflow is
  `0.2121·√35 = 1.25 L/min`, so the needed pump duty is ≈ 21 % (matches the PID steady state).
* Filling 30 % → 70 % at full pump takes ≈ 280 s, so the default 300 s what-if only just
  reaches the setpoint. Use ≥ 600 s to see settling.

## PID design
Plant ≈ integrator: 1 unit of duty = 6 L/min = 10 %/min. PID on level error (pp) → duty 0..1:
`Kp = 0.20, Ki = 0.004 /s, Kd = 0.5 s`, derivative on measurement with α = 0.2 filter,
control period 1 s, output saturated 0..1, anti-windup by conditional integration.
Tuned by simulation, not by real-plant identification.

## Model results (setpoint 70 %, start 30 %, 1200 s, `compare_controllers.py`)
| Metric | ON/OFF 30/80 | PID |
|---|---|---|
| Settling time (±2 pp) | never settles | 280.1 s |
| Overshoot (rel. to 40 pp step) | 25.0 % (peaks at 80 %) | 2.2 % |
| Mean abs. error | 10.51 pp | 4.88 pp |
| Pump duty cycle | 30.7 % | 40.1 % |
| Final level | 52.0 % (still draining) | 70.0 % |

## Metric definitions
* overshootPct = peak beyond setpoint (in direction of travel) / |setpoint − initial| × 100
* settlingTimeSec = first time after which |level − setpoint| ≤ 2 pp until the end of the run
* meanAbsoluteErrorPct = mean |setpoint − level| over the whole run, in percentage points
* pumpDutyCyclePct = mean applied duty × 100 (safety interlock at 90 % included)

## Honest limits
Model-only comparison; no real-tank data. Real-vs-model error (T08) can only be reported
once the ESP32 simulation publishes telemetry.
