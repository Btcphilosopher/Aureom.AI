# 9. Optimisation architecture

| Problem | Type | Tool |
|---|---|---|
| Dispatch, unit commitment | LP, MILP | PyPSA, HiGHS |
| Battery schedule and service stacking | LP, MILP | SciPy, HiGHS |
| Electrolyser operation | LP | SciPy, HiGHS |
| Procurement portfolio | LP with CVaR | SciPy, HiGHS |
| Market clearing and coupling | LP; prices are the dual values | SciPy, HiGHS |
| Capacity expansion over 1 to 30 years | LP by investment period | PyPSA, HiGHS |
| Network reinforcement | MILP on the DC model, then AC check of the answer | SciPy, HiGHS and pandapower |
| Microgrid sizing | LP | SciPy, HiGHS |
| Distribution reinforcement | Greedy upgrades, each step re-solved in OpenDSS | OpenDSS |

**Each result states** solver, status, objective, optimality gap and time. An infeasible problem is reported as infeasible.
Where demand may go unserved, that is a variable with a stated value of lost load, so a shortage appears as energy not
served and not as an error.

**Checks after solving** recompute the constraints from the returned schedule: energy balance in each period, state of
charge, limits, and no simultaneous charge and discharge.

**A linear network answer is not final.** Reinforcement and dispatch use the DC approximation; the result is solved again
with the AC power flow before it is presented.
