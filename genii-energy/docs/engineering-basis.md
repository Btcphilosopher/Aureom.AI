# Engineering basis

By which method each module calculates, what confirms it, and what it leaves out. Every result carries the same information:
its *engine*, *checks*, *assumptions* and *limitations*. All studies with their inputs are in
[reference/studies.md](reference/studies.md), the reference values in [benchmarks.md](benchmarks.md), and the reasons for the
choice of solvers in the design documents [06](design/06-power-system-solvers.md) to [09](design/09-optimisation.md).

## Rules for every study

- **Inputs have units.** Each quantity has one internal unit. Words, forms and the API are converted on the way in.
- **Power and energy are never mixed.** A battery has MW and MWh. If only one is given, the other is assumed, said, and asked.
- **No answer is no answer.** A solver that does not converge or finds no solution gives a result with that status. Nothing is
  filled in.
- **Every result is checked.** All values must be finite and physically possible. Where it applies: the balance closes, limits
  are kept, and a second method agrees.
- **The model is fixed.** A result names the version and the fingerprint of the model it was calculated from.

## Networks

| Study | Method | Confirmed by | Leaves out |
|---|---|---|---|
| Power flow | Newton-Raphson, fast decoupled or DC, with reactive limits and discrete taps (pandapower) | A second solver written for this purpose, to 10⁻⁶ pu; the power balance | Unbalance on the transmission network |
| Short circuit | IEC 60909, maximum and minimum, with inverters as limited current sources (pandapower) | IEC 60909-0 by hand, at two places | Autotransformers without delta tertiary understate earth-fault current |
| N-1 security | A full AC power flow for each outage, taps held | Second solver on the intact network | What happens between the fault and the new steady state |
| Voltage stability | Demand raised to the last solution, by bisection | Largest load of a two-bus system, closed form | Load dynamics, tap action |
| Rotor-angle stability | Classical model, Kron reduction, Runge-Kutta 4(5); critical clearing time by bisection | Critical clearing time of the WSCC 9-bus system in the literature, and the equal-area criterion | Exciters, governors, stabilisers. Valid for the first swing |
| Harmonics | Nodal admittance at each harmonic | – | Background distortion, unbalance |
| Protection grading | IEC 60255-151 inverse-time curves | – | Real relay models. Not for settings in service |
| Line parameters, corridor | Mean distances and radii, exact long-line equations | Long-line equations by hand | Skin effect, corona, sheath and dielectric losses |
| Transfer capability | Distribution factors, intact and after each outage | AC power flow at the limit | Voltage and stability limits |
| Three-phase distribution | Unbalanced power flow (OpenDSS) | IEEE 13-node test feeder | – |

**The operating point.** A study at one instant takes output from the set points in the model. Other plant follows the merit
order; the external grid takes its place in it with its import limit, and covers the losses. A model without an external grid
stands alone: one running machine covers the losses, and wind and solar are turned down when nobody needs them.

## Generation, renewables and storage

- **Dispatch** is a least-cost plan by the hour with unit commitment, ramps, minimum up and down times, start costs, reserve,
  storage and hydrogen, inside linear network limits (PyPSA with HiGHS). Prices are the marginal cost at each busbar. The
  busiest hour is solved again as an AC power flow. Weather and demand are known in advance.
- **Wind** uses a Weibull climate, turbine power curves corrected for air density, and Bastankhah-Gaussian or Jensen wakes
  over 36 directions. A real site needs a measured wind climate, terrain and a blockage model.
- **Solar** uses pvlib: Ineichen clear sky, Erbs split, Hay-Davies transposition, Faiman cell temperature, row shading,
  clipping and export limits. An investment needs measured or satellite irradiance.
- **Hydro, tidal, wave, geothermal and biomass** are screening models from first principles.
- **Batteries** have charge and discharge efficiency, a range of charge, self-discharge, and wear by cycles and by age. The
  parameters of the actual cell should replace the defaults.
- **Bulk stores** follow from their size: head and water, pressure and air, mass and temperature.

## Hydrogen

- Densities, compression work and flow use real-gas properties (CoolProp).
- Pipes are isothermal and steady with Colebrook-White friction; networks are solved by Newton's method on squared pressures.
  The gas stored by packing the pipes is left out, and so are embrittlement and wall thickness.
- Electrolysers have a part-load curve, minimum load and stack ageing. They describe a class of equipment, not a product.
- The integrated study couples dispatch, an AC power flow of the busiest hour and the hydraulics of every hour, and runs again
  without hydrogen to show the difference.

## Balance and demand

- **Frequency** is the swing equation of one equivalent mass with governors, batteries, load damping and automatic
  disconnection, in steps of 10 ms. The whole system has one frequency; the operator's later actions are left out.
- **Adequacy** is a sequential Monte Carlo over random outages and three synthetic weather years, compared with the
  reliability standard. Three years are a rough picture of calm winters.
- **Forecasts** compare methods in a rolling backtest that never sees the future. The interval comes from the errors of that
  backtest, not from a formula.

## Markets and trading

- Clearing, coupling and capacity auctions maximise welfare as linear programmes; prices are duals. No block orders.
- Hourly prices come from the merit order of a **synthetic** national fleet, not from a market.
- Contracts, hedges and procurement are valued over many futures of price and volume. Value at risk is variance-covariance over
  ten days. Counterparty default and margin calls are left out.
- This is analysis. There is no function that places, changes or confirms an order.

## Microgrids and industry

- **Operation** is a linear programme by the hour. The separation from the grid is not known beforehand: the site enters it
  with the charge the battery happens to have. **Design** finds the capacities of lowest yearly cost over eight weeks so that
  critical load survives a loss of the grid at any hour. One busbar without cable limits.
- **Black start** is simulated minute by minute: which source forms the voltage, blocks of load with cold pick-up, and how
  engines, sun and grid join. Inrush needs a study of the real switchgear.
- **Industrial** studies are energy balances: steam from IAPWS-95 properties with the indirect method for boiler losses,
  exchangers by logarithmic mean and effectiveness, cogeneration as a mixed-integer programme. Specific energy use is that of a
  typical plant; put in your own.

## Planning, economics and carbon

- **Expansion** decides investment and hourly operation on representative days together. Representative days leave out long
  calm periods, so test a plan with the low-wind scenario.
- **Reinforcement** adds circuits and transformers year by year until AC power flow and every single outage are within limits,
  and takes needless ones out again. That search does not prove the lowest cost; a mixed-integer programme gives a lower bound
  for the intact network, and the result shows both.
- **Connection capacity** is found by bisection on the AC power flow of the intact network. It is not a connection offer.
- **Economics** is a yearly cash flow in real terms. Levelised cost leaves out the value of firm output and the cost of
  integrating variable output.
- **Carbon** follows the scopes of the GHG Protocol with a source and boundary for each factor. Average intensity is for
  reporting, marginal intensity for decisions. Avoided emissions are reported apart from the inventory.

## Data

- The reference systems, their names, prices and weather are synthetic. *Great Britain* and *Scotland* follow the size and
  shape of the real systems so that results have a plausible scale, but hold no operator's data.
- Default values of equipment come from the catalogue in `src/genii_energy/catalogue.py`. Each has a source. Where none was
  found, it says *illustrative planning assumption*.
- Synthetic series are reproducible: the same seed gives the same year.

## Maturity of a model

A version starts as *conceptual* or *preliminary*. A study that passes its checks makes it *simulated*, which is as far as the
programme goes. *Validated*, *independently reviewed*, *operationally approved* and *certified* are decisions of named
people, recorded with their reason.
A change of the model starts again.
