# Benchmarks

Written by `genii-energy benchmark --out`, version 0.1.0. 55 of 55 reference values from 7 cases are met within their tolerance.

The reference values and tolerances were written down before the comparison and are never adjusted to fit.
Agreement shows that the engines are set up correctly. It says nothing about the data of another model.

## IEEE 14-bus

Engine: pandapower, genii-energy reference solver. Reference: MATPOWER runpf(case14). MATPOWER case14 (IEEE 14-bus), solved state in the file.

| Quantity | Unit | Reference | Computed | Tolerance |  |
|---|---|---|---|---|---|
| Active losses | MW | 13.393 | 13.3933 | 0.001 | met |
| Slack active power | MW | 232.393 | 232.393 | 0.001 | met |
| Voltage at bus 4 | pu | 1.019 | 1.01767 | 0.002 | met |
| Angle at bus 4 | deg | -10.33 | -10.3129 | 0.03 | met |
| Voltage at bus 5 | pu | 1.02 | 1.01951 | 0.002 | met |
| Angle at bus 5 | deg | -8.78 | -8.77385 | 0.03 | met |
| Voltage at bus 7 | pu | 1.062 | 1.06152 | 0.002 | met |
| Angle at bus 7 | deg | -13.37 | -13.3596 | 0.03 | met |
| Voltage at bus 9 | pu | 1.056 | 1.05593 | 0.002 | met |
| Angle at bus 9 | deg | -14.94 | -14.9385 | 0.03 | met |
| Voltage at bus 10 | pu | 1.051 | 1.05099 | 0.002 | met |
| Angle at bus 10 | deg | -15.1 | -15.0973 | 0.03 | met |
| Voltage at bus 14 | pu | 1.036 | 1.03553 | 0.002 | met |
| Angle at bus 14 | deg | -16.04 | -16.0336 | 0.03 | met |
| Active losses | MW | 13.393 | 13.3933 | 0.001 | met |

## WSCC 9-bus

Engine: pandapower, genii-energy transient. Reference: Anderson and Fouad, Power System Control and Stability, example 2.6. Anderson and Fouad, example 2.6.

| Quantity | Unit | Reference | Computed | Tolerance |  |
|---|---|---|---|---|---|
| Slack active power | MW | 71.6 | 71.641 | 0.06 | met |
| Slack reactive power | Mvar | 27 | 27.0459 | 0.1 | met |
| Voltage at load A | pu | 0.996 | 0.995631 | 0.001 | met |
| Voltage at load B | pu | 1.013 | 1.01265 | 0.001 | met |
| Voltage at load C | pu | 1.016 | 1.01588 | 0.001 | met |
| Internal voltage of machine 2 | pu | 1.0502 | 1.0502 | 0.001 | met |
| Internal angle of machine 2 | deg | 19.7315 | 19.7316 | 0.02 | met |
| Internal voltage of machine 3 | pu | 1.017 | 1.01697 | 0.001 | met |
| Internal angle of machine 3 | deg | 13.1752 | 13.1664 | 0.02 | met |
| Internal voltage of machine 1 | pu | 1.0566 | 1.05664 | 0.001 | met |
| Internal angle of machine 1 | deg | 2.2717 | 2.27165 | 0.02 | met |

## WSCC 9-bus, fault at bus 7

Engine: genii-energy transient. Reference: Classical-model value in the literature for this case, 0.162 to 0.163 s.

| Quantity | Unit | Reference | Computed | Tolerance |  |
|---|---|---|---|---|---|
| Critical clearing time | s | 0.162 | 0.161865 | 0.002 | met |

## One machine, infinite busbar

Engine: genii-energy transient. Reference: Equal-area criterion, closed form.

| Quantity | Unit | Reference | Computed | Tolerance |  |
|---|---|---|---|---|---|
| Critical clearing time | s | 0.302299 | 0.30229 | 0.0002 | met |

## IEEE 13-node feeder

Engine: OpenDSS. Reference: IEEE PES test feeder report.

| Quantity | Unit | Reference | Computed | Tolerance |  |
|---|---|---|---|---|---|
| Voltage at 632, phase A | pu | 1.021 | 1.02078 | 0.004 | met |
| Angle at 632, phase A | deg | -2.49 | -2.49894 | 0.15 | met |
| Voltage at 632, phase B | pu | 1.042 | 1.04181 | 0.004 | met |
| Angle at 632, phase B | deg | -121.72 | -121.739 | 0.15 | met |
| Voltage at 632, phase C | pu | 1.0174 | 1.0175 | 0.004 | met |
| Angle at 632, phase C | deg | 117.83 | 117.812 | 0.15 | met |
| Voltage at 671, phase A | pu | 0.99 | 0.989377 | 0.004 | met |
| Angle at 671, phase A | deg | -5.3 | -5.30367 | 0.15 | met |
| Voltage at 671, phase B | pu | 1.0529 | 1.05327 | 0.004 | met |
| Angle at 671, phase B | deg | -122.34 | -122.365 | 0.15 | met |
| Voltage at 671, phase C | pu | 0.9778 | 0.97897 | 0.004 | met |
| Angle at 671, phase C | deg | 116.02 | 116.073 | 0.15 | met |
| Voltage at 675, phase A | pu | 0.9835 | 0.982919 | 0.004 | met |
| Angle at 675, phase A | deg | -5.56 | -5.54945 | 0.15 | met |
| Voltage at 675, phase B | pu | 1.0553 | 1.05561 | 0.004 | met |
| Angle at 675, phase B | deg | -122.52 | -122.541 | 0.15 | met |
| Voltage at 675, phase C | pu | 0.9758 | 0.977129 | 0.004 | met |
| Angle at 675, phase C | deg | 116.03 | 116.086 | 0.15 | met |
| Voltage at 634, phase A | pu | 0.994 | 0.993775 | 0.004 | met |
| Angle at 634, phase A | deg | -3.23 | -3.23996 | 0.15 | met |
| Voltage at 634, phase B | pu | 1.0218 | 1.02156 | 0.004 | met |
| Angle at 634, phase B | deg | -122.22 | -122.24 | 0.15 | met |
| Voltage at 634, phase C | pu | 0.996 | 0.996055 | 0.004 | met |
| Angle at 634, phase C | deg | 117.34 | 117.328 | 0.15 | met |

## Radial 132/33 kV

Engine: pandapower. Reference: IEC 60909-0 by hand.

| Quantity | Unit | Reference | Computed | Tolerance |  |
|---|---|---|---|---|---|
| Three-phase fault at the 33 kV busbar | kA | 7.2478 | 7.2478 | 0.01 | met |
| Three-phase fault after 10 km of cable | kA | 5.07139 | 5.07139 | 0.01 | met |

## Two-bus system

Engine: pandapower. Reference: V²/2X, closed form.

| Quantity | Unit | Reference | Computed | Tolerance |  |
|---|---|---|---|---|---|
| Largest load | MW | 217.8 | 217.75 | 0.3 | met |

## Time of the main studies

On the demonstration region with 60 components, second run, 4 processors, Python 3.12.3. One run each, so read them as an order of magnitude.

| Study | Name | Seconds |
|---|---|---|
| Power flow | `grid.power_flow` | 0.44 |
| N-1 security | `grid.contingency` | 1.53 |
| Short-circuit currents | `grid.short_circuit` | 1.11 |
| Transient stability | `grid.transient_stability` | 0.82 |
| Generation dispatch | `generation.dispatch` | 5.93 |
| Frequency response | `balance.frequency_response` | 1.35 |
| Demand forecast | `demand.forecast` | 13.12 |
| Connection capacity at each busbar | `planning.hosting_capacity` | 3.66 |
| Three-phase distribution power flow | `distribution.three_phase_flow` | 0.02 |
