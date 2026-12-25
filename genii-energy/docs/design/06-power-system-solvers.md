# 6. Power-system solver strategy

| Problem | Engine and method | Independent evidence |
|---|---|---|
| AC power flow | pandapower Newton-Raphson; fast decoupled | Own Newton-Raphson solver on the same admittances; mismatch recomputed from the returned voltages |
| DC power flow | pandapower | Own linear solution |
| Three-phase unbalanced | OpenDSS | IEEE 13-node feeder, published voltages |
| Short circuit | pandapower, IEC 60909 | Hand calculation of a radial system |
| N-1 | Full AC solution for each outage | Islands and non-convergence are reported, never skipped |
| Voltage stability | Load scaling with bisection to the nose | Two-bus analytical maximum |
| Transient stability | Classical multi-machine model, Kron reduction, SciPy `solve_ivp` | WSCC 9-bus critical clearing time; equal-area criterion |
| Frequency | Aggregate swing equation, governors, fast storage response | Initial RoCoF and settled deviation in closed form |
| Harmonics | Nodal admittance at each harmonic | Analytical parallel resonance |
| Protection | IEC 60255 inverse-time curves, grading margins | Standard's formula |

The per-unit system uses 100 MVA. Transformers use the IEC equivalent with tap on the high-voltage side. Loads are constant
power unless a study says otherwise.

**A run that does not converge is a result**, with status `not_converged`, the largest mismatch and where it is. It has no
voltages to show.

**Limits of the models**, repeated in each result: the transient model is classical (constant voltage behind transient
reactance, no exciter or governor); frequency is one mass; harmonic loads are linear shunt impedances. They support
screening and planning. Protection settings, connection offers and operational limits need detailed models and a qualified
engineer.
