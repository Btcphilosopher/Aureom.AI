# 8. Hydrogen modelling architecture

| Part | Model |
|---|---|
| Electrolysis | Specific consumption at rated load, part-load curve, balance of plant, stack degradation to end of life, water, oxygen, heat, availability |
| Reforming | Natural gas balance by efficiency, carbon balance, capture rate, power and steam use, residual and upstream emissions |
| Compression | Multi-stage with intercooling; enthalpies from CoolProp; stage ratio limit; isentropic and motor efficiency |
| Pipelines | Isothermal general flow equation with Colebrook-White friction, real-gas compressibility from CoolProp, erosional velocity limit, linepack; marched in segments |
| Networks | Nodal mass balance and pressure solved by Newton's method |
| Storage | Real-gas density; tanks and caverns with cushion gas; hourly balance |
| Use | Industry demand, refuelling, turbines and fuel cells |
| Operation | Linear programme against prices or renewable output, hydrogen demand and storage |
| Economics | Levelised cost from discounted cost and discounted mass |

Heating value basis is always written: LHV 33.33 kWh/kg, HHV 39.41 kWh/kg. Efficiency is given on both.

A plant "for 100 t/day" is sized on its load factor and availability: the average electrical demand and the installed
capacity are different results.
