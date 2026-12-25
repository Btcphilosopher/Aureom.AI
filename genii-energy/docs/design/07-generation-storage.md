# 7. Generation and storage model architecture

**Weather to power.** Wind: hub-height wind by power law, turbine power curve, wake losses from the layout (Jensen or
Bastankhah-Gaussian), availability, electrical losses. Solar: solar position and transposition by pvlib, cell temperature,
DC to AC with clipping, degradation, export limit. Hydro: P = ρ g Q H η with a reservoir balance. Tidal, wave, geothermal,
concentrated solar and biomass have physical screening models.

**Thermal plant.** Heat-rate curve with part-load efficiency, fuel, start cost, ramp, minimum stable generation, minimum up
and down times, outage schedule, emission factor.

**Dispatch levels**

| Level | Formulation |
|---|---|
| Merit order | Sort by short-run marginal cost, one period |
| Economic dispatch | Linear, or quadratic cost by equal incremental cost, with limits and losses optional |
| Multi-period dispatch | Linear programme: ramps, storage, hydrogen, network limits |
| Unit commitment | Mixed-integer: commitment, start and stop cost, minimum stable level, up and down times, reserve |

Storage is a dispatch participant with state of charge, not a post-processing step.

**Battery.** Separate charge and discharge power, energy, one-way efficiencies, state-of-charge window, auxiliary load,
calendar and cycle ageing with depth-of-discharge exponent, temperature factor, replacement at end-of-life capacity. The
schedule is a mixed-integer or linear programme with throughput cost, a reserve commitment that must be backed by energy,
and services stacked without selling the same megawatt twice. Technologies are parameter sets, so a new one is an entry in
the catalogue.
