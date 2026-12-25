<!-- Written by `genii-energy reference`. Change the code, not this page. -->

# Studies

77 studies. Each is started from its page, in words, with `POST /api/runs` or with `genii-energy study <name>`.
A study that needs a model runs on a stored version of it, and its record keeps the version's hash.

## Balance

### `balance.frequency_response` Frequency response

Frequency over a minute after a sudden loss of generation or surge of demand, with inertia, governors, batteries, load damping and automatic demand disconnection.

Runs on its own. Agent: Balance agent.

In words: “What happens to frequency if we lose 150 MW?”; “Simulate frequency after losing the largest unit without the external grid”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `loss_mw` | Power lost (the largest unit when empty) | MW | number, from 0 |  |
| `unit` | Generator, link or wind farm that trips |  | text |  |
| `demand_mw` | Demand, without a model | MW | number, from 0 | `1000.0` |
| `inertia_gws` | Stored energy after the loss, GW s (from the model when empty) |  | number, from 0 |  |
| `load_percent` | Demand, share of peak | % | number, 0 to 300 | `100.0` |
| `wind_percent` | Wind output, share of capacity | % | number, 0 to 100 | `60.0` |
| `solar_percent` | Solar output, share of capacity | % | number, 0 to 100 | `0.0` |
| `battery_mw` | Battery power for frequency response (from the model when empty) | MW | number, from 0 |  |
| `grid_strength_gws` | Stored energy of the external grid when connected, GW s |  | number, from 0 | `120.0` |
| `islanded` | Without the external grid |  | yes or no | `false` |
| `scenario` | Event: loss of generation or surge of demand |  | `loss`, `surge` | `"loss"` |

### `balance.snapshot` Balance of the system now

Demand, generation, reserve and margin at one instant, by merit order, with the largest loss the system must cover.

Needs a model. Agent: Balance agent.

In words: “Show the balance of demand and generation”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `load_percent` | Demand, share of peak | % | number, 0 to 300 | `80.0` |
| `wind_percent` | Wind output, share of capacity | % | number, 0 to 100 | `45.0` |
| `solar_percent` | Solar output, share of capacity | % | number, 0 to 100 | `10.0` |
| `carbon_price` | Carbon price | GBP/tCO2e | number, from 0 | `60.0` |

### `balance.scenario` Operating scenario

The same days dispatched twice, once as normal and once under a scenario: calm spell, high demand, outage of a unit or interconnector, or loss of sunshine. Reports what changes in cost, price, imports, storage, emissions and unserved demand.

Needs a model. Agent: Balance agent.

In words: “Simulate a prolonged period of low wind generation”; “What happens over a week with an outage of the nuclear plant?”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `scenario` | Scenario |  | `low_wind`, `high_demand`, `generation_outage`, `interconnector_outage`, `solar_drop`, `high_wind` | `"low_wind"` |
| `days` | Period | day | whole number, 1 to 21 | `7` |
| `start` | First day |  | text | `"2030-01-14"` |
| `calm_days` | Low wind: length of the calm spell | day | number, 0 to 20 | `4.0` |
| `demand_increase_percent` | High demand: increase | % | number, 0 to 200 | `15.0` |
| `unit` | Unit that is out (the largest when empty) |  | text |  |
| `carbon_price` | Carbon price | GBP/tCO2e | number, from 0 | `60.0` |
| `seed` | Synthetic weather series |  | whole number, from 0 | `1` |

### `balance.adequacy` Adequacy of supply

Hours a year in which supply may fall short, by Monte Carlo over random outages of each unit, several weather years and storage that empties. Compared with the reliability standard.

Needs a model. Agent: Balance agent.

In words: “What is the loss of load expectation of this system?”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `years` | Years to simulate |  | whole number, 20 to 2000 | `200` |
| `peak_mw` | Peak demand (from the model when empty) | MW | number, from 0 |  |
| `islanded` | Without the external grid |  | yes or no | `false` |
| `target_lole` | Reliability standard: hours a year of lost load |  | number, 0 to 100 | `3.0` |
| `seed` | Random series |  | whole number, from 0 | `1` |

## Renewables

### `renewables.solar_farm` Solar farm design and yield

Energy yield of a photovoltaic plant from solar position, transposition, cell temperature, row shading, clipping and export limits, with tilt and orientation sensitivity.

Runs on its own. Agent: Renewables agent.

In words: “What does a 50 MW solar farm with 25 degree tilt yield?”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `farm` | Solar farm in the model (the inputs below when empty) |  | text |  |
| `p_ac_mw` | Inverter capacity | MW | number, 0 to 5000 | `50.0` |
| `dc_ac_ratio` | DC to AC ratio |  | number, 0.8 to 2 | `1.25` |
| `latitude` | Latitude | deg | number, -66 to 66 | `52.5` |
| `longitude` | Longitude | deg | number, -180 to 180 | `-1.5` |
| `tilt_deg` | Tilt | deg | number, 0 to 90 | `30.0` |
| `azimuth_deg` | Azimuth from north | deg | number, 0 to 360 | `180.0` |
| `tracking` | Single-axis tracking |  | yes or no | `false` |
| `rooftop` | On roofs: no spacing between rows and warmer modules |  | yes or no | `false` |
| `ground_cover` | Module area over ground area |  | number, 0.1 to 0.9 | `0.45` |
| `export_limit_mw` | Export limit | MW | number, from 0 |  |
| `seed` | Synthetic weather series |  | whole number, from 0 | `1` |

### `renewables.wind_farm` Wind farm design and yield

Layout, wake losses by direction, energy yield, capacity factor, curtailment and sensitivity of a wind farm, with an hourly synthetic year.

Runs on its own. Agent: Renewables agent.

In words: “Design a 400 MW offshore wind farm with 7 rotor diameter spacing”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `farm` | Wind farm in the model (the inputs below when empty) |  | text |  |
| `p_max_mw` | Installed capacity | MW | number, 0 to 10000 | `400.0` |
| `offshore` | Offshore |  | yes or no | `true` |
| `turbine` | Turbine from the catalogue |  | text |  |
| `mean_wind_ms` | Mean wind at hub height | m/s | number, 2 to 16 |  |
| `weibull_k` | Weibull shape |  | number, 1 to 4 | `2.1` |
| `spacing_d` | Spacing in rotor diameters |  | number, 3 to 16 | `8.0` |
| `wake_model` | Wake model |  | `gaussian`, `jensen` | `"gaussian"` |
| `export_limit_mw` | Export limit | MW | number, from 0 |  |
| `availability` | Availability |  | number, 0.5 to 1 | `0.95` |
| `seed` | Synthetic weather series |  | whole number, from 0 | `1` |

### `renewables.hydro` Hydroelectric plant

Output, reservoir level, spill and capacity factor over a year of daily inflows, with the release planned by linear programme to earn most from seasonal prices.

Runs on its own. Agent: Renewables agent.

In words: “Model a hydroelectric plant with 200 m of head and 50 m3/s discharge”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `head_m` | Gross head | m | number, 1 to 2000 | `180.0` |
| `flow_m3s` | Rated discharge | m3/s | number, 0 to 20000 | `60.0` |
| `inflow_m3s` | Mean inflow | m3/s | number, 0 to 20000 | `24.0` |
| `storage_million_m3` | Usable reservoir volume, million m³ |  | number, 0 to 100000 | `60.0` |
| `efficiency` | Turbine and generator efficiency |  | number, 0.4 to 0.96 | `0.9` |
| `head_loss_percent` | Head loss in the waterway at rated flow | % | number, 0 to 30 | `4.0` |
| `minimum_flow_m3s` | Compensation flow past the turbines | m3/s | number, from 0 | `3.0` |
| `winter_share` | Strength of the winter peak in inflow |  | number, 0 to 0.95 | `0.45` |
| `seed` | Synthetic inflow series |  | whole number, from 0 | `1` |

### `renewables.other` Tidal, wave, geothermal, concentrated solar and biomass

Screening models from physical first principles: resource, number of devices, output and capacity factor.

Runs on its own. Agent: Renewables agent.

In words: “Model a 100 MW tidal stream array with 3 m/s currents”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `technology` | Technology |  | `tidal`, `wave`, `geothermal`, `csp`, `biomass`, `waste_to_energy` | `"tidal"` |
| `p_max_mw` | Installed capacity | MW | number, 0 to 5000 | `50.0` |
| `current_ms` | Tidal: peak spring current | m/s | number, 0.5 to 6 | `2.8` |
| `wave_height_m` | Wave: mean significant wave height | m | number, 0.3 to 8 | `2.6` |
| `wave_period_s` | Wave: energy period | s | number, 3 to 18 | `9.0` |
| `reservoir_c` | Geothermal: reservoir temperature | degC | number, 70 to 400 | `170.0` |
| `brine_kg_s` | Geothermal: flow of one well | kg/s | number, 5 to 400 | `80.0` |
| `dni_kwh_m2_year` | Concentrated solar: direct irradiation, kWh/m² a year |  | number, 300 to 3200 | `2000.0` |
| `storage_h` | Concentrated solar: thermal storage | h | number, 0 to 20 | `8.0` |

### `renewables.profiles` Demand and renewable profiles

Hourly demand, wind and solar output of the open model, and the residual demand that other plant, storage and imports must cover.

Needs a model. Agent: Renewables agent.

In words: “Show the demand and renewable profiles of this system for two weeks”; “How large is the residual demand after wind and solar?”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `days` | Period | day | whole number, 1 to 366 | `7` |
| `start` | First day |  | text | `"2030-01-14"` |
| `load_percent` | Demand, share of the model's peak | % | number, 0 to 300 | `100.0` |
| `seed` | Synthetic weather series |  | whole number, from 0 | `1` |

## Generation

### `generation.dispatch` Generation dispatch

Least-cost hourly operation with unit commitment, ramps, minimum up and down times, start costs, reserve, storage, hydrogen, interconnectors, curtailment and network limits. The busiest hour is checked by AC power flow.

Needs a model. Agent: Generation agent.

In words: “Dispatch the system for the next 48 hours”; “Run unit commitment for a week with a carbon price of £90/t”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `hours` | Period | h | whole number, 2 to 744 | `24` |
| `start` | First day (sets season and weekday) |  | text | `"2030-01-14"` |
| `load_percent` | Demand level | % | number, 0 to 300 | `100.0` |
| `wind_percent` | Constant wind output (synthetic weather when empty) | % | number, 0 to 100 |  |
| `solar_percent` | Constant solar output (synthetic weather when empty) | % | number, 0 to 100 |  |
| `seed` | Synthetic weather series |  | whole number, from 0 | `1` |
| `carbon_price` | Carbon price | GBP/tCO2e | number, 0 to 1000 | `60.0` |
| `gas_price` | Gas price (catalogue when empty) | GBP/MWh | number, from 0 |  |
| `reserve_percent` | Reserve, share of demand | % | number, 0 to 100 | `5.0` |
| `commitment` | Decide on and off (unit commitment) |  | yes or no | `true` |
| `network` | Respect line and transformer ratings |  | yes or no | `true` |
| `gas_limit_mwh` | Gas available in the period | MWh | number, from 0 |  |
| `hydrogen_price` | Price for hydrogen beyond the demand | GBP/kg | number, from 0 | `0.0` |

### `generation.economic_dispatch` Economic dispatch of one hour

Share of a demand between the dispatchable units at equal incremental cost, with quadratic cost curves. Solved by lambda iteration and again as a quadratic programme.

Needs a model. Agent: Generation agent.

In words: “Economic dispatch for 600 MW”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `demand_mw` | Demand on the dispatchable plant (three quarters of its range) | MW | number, from 0 |  |
| `carbon_price` | Carbon price | GBP/tCO2e | number, from 0 | `60.0` |
| `curvature` | Rise in incremental cost from minimum to full output |  | number, 0 to 1 | `0.1` |

### `generation.unit` Generating unit performance

Fuel use, part-load efficiency, marginal cost, start cost, emissions and flexibility of a generating unit.

Runs on its own. Agent: Generation agent.

In words: “Model a 500 MW gas turbine plant running 4,000 hours a year”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `technology` | Technology |  | `csp`, `hydro`, `tidal`, `wave`, `geothermal`, `biomass`, `nuclear`, `ccgt`, `ocgt`, `coal`, `chp`, `waste_to_energy` … | `"ccgt"` |
| `p_max_mw` | Installed capacity | MW | number, 0 to 10000 | `500.0` |
| `full_load_hours` | Full-load hours a year |  | number, 0 to 8760 | `4000` |
| `starts_per_year` | Starts a year |  | whole number, 0 to 2000 | `80` |
| `carbon_price` | Carbon price | GBP/tCO2e | number, from 0 | `60.0` |
| `fuel_price` | Fuel price | GBP/MWh | number, from -100 |  |

## Carbon

### `carbon.inventory` Emissions inventory by scope

Scope 1, 2 and 3 emissions from activity data, with electricity by location and by market, and the source and boundary of every factor.

Runs on its own. Agent: Carbon agent.

In words: “Calculate scope 1, 2 and 3 emissions for a site with 80 GWh of electricity and 50 GWh of gas”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `gas_mwh` | Natural gas burnt in a year | MWh | number, from 0 | `50000.0` |
| `diesel_mwh` | Diesel burnt in a year | MWh | number, from 0 | `2000.0` |
| `coal_mwh` | Coal burnt in a year | MWh | number, from 0 | `0.0` |
| `process_t` | Process emissions in a year, tCO2e |  | number, from 0 | `0.0` |
| `electricity_mwh` | Electricity bought in a year | MWh | number, from 0 | `80000.0` |
| `renewable_contract_percent` | Share of electricity with renewable certificates | % | number, 0 to 100 | `30.0` |
| `residual_factor` | Residual mix for the market-based figure, tCO2e/MWh |  | number, from 0 | `0.35` |
| `steel_t` | Primary steel bought in a year, tonnes |  | number, from 0 | `0.0` |
| `freight_ktkm` | Road freight bought in a year, thousand tonne-km |  | number, from 0 | `0.0` |
| `factor_year` | Year of the UK electricity factors |  | `2025`, `2026` | `"2026"` |

### `carbon.grid_intensity` Carbon intensity of electricity

Average, marginal and lifecycle carbon intensity by hour from the least-cost operation of the open model or of a synthetic national fleet, and the cleanest hours. The marginal figure is the change of emissions when demand rises by 1 %.

Runs on its own. Agent: Carbon agent.

In words: “Show the hourly carbon intensity of our system and the cleanest hours”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `start` | First day |  | text | `"2030-01-14"` |
| `hours` | Length | h | whole number, 24 to 168 | `48` |
| `use_model` | Use the open model (a synthetic national fleet when there is none) |  | yes or no | `true` |
| `carbon_price` | Carbon price | GBP/tCO2e | number, from 0 | `60.0` |
| `seed` | Synthetic series |  | whole number, from 0 | `1` |

### `carbon.avoided` Lifecycle and avoided emissions of a project

Lifecycle emissions of a plant, emissions avoided against the average and the marginal grid as the grid gets cleaner, and carbon payback.

Runs on its own. Agent: Carbon agent.

In words: “How much CO2 does a 400 MW offshore wind farm avoid?”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `technology` | Technology |  | `wind_offshore`, `wind_onshore`, `solar_pv`, `nuclear`, `hydro`, `tidal`, `biomass`, `ccgt` | `"wind_offshore"` |
| `p_max_mw` | Capacity | MW | number, from 0 | `400.0` |
| `capacity_factor_percent` | Capacity factor (catalogue when empty) | % | number, 0 to 100 |  |
| `life_years` | Life in years (catalogue when empty) |  | whole number, 1 to 100 |  |
| `average_now` | Average intensity of the grid now | gCO2e/kWh | number, from 0 | `131.0` |
| `marginal_now` | Marginal intensity of the grid now | gCO2e/kWh | number, from 0 | `380.0` |
| `years_to_clean` | Years until the grid is almost clean |  | number, 0 to 60 | `20` |

### `carbon.pathway` Decarbonisation pathway

Cheapest timing of eight kinds of measure that keeps yearly emissions below a falling limit, by linear programme, with an abatement cost curve and the marginal cost of the target.

Runs on its own. Agent: Carbon agent.

In words: “Find the cheapest pathway to cut our emissions by 90% in 20 years”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `electricity_t` | Emissions from electricity now, tCO2e a year |  | number, from 0 | `10500.0` |
| `gas_t` | Emissions from gas now, tCO2e a year |  | number, from 0 | `10100.0` |
| `diesel_t` | Emissions from vehicles and diesel now, tCO2e a year |  | number, from 0 | `530.0` |
| `process_t` | Process emissions now, tCO2e a year |  | number, from 0 | `0.0` |
| `target_percent` | Cut at the end | % | number, 0 to 100 | `90.0` |
| `years` | Years to the target | year | whole number, 3 to 40 | `20` |
| `interim_percent` | Cut at half time (half of the target when empty) | % | number, 0 to 100 |  |
| `grid_fall_percent` | Yearly fall of the grid's intensity | % | number, 0 to 50 | `6.0` |
| `discount_percent` | Discount rate | % | number, 0 to 30 | `7.0` |

## Demand

### `demand.forecast` Demand forecast

Forecast from calendar, temperature and past demand. Methods are compared in a rolling backtest that never sees the future; intervals come from the errors of that backtest.

Runs on its own. Agent: Demand agent.

In words: “Forecast British electricity demand for the next 48 hours”; “Forecast demand of the model for the next week with a neural network”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `scope` | What to forecast: a system of British size, the open model, or one sector |  | `national`, `model`, `sector` | `"national"` |
| `sector` | Sector, when the scope is one sector |  | `residential`, `commercial`, `industrial`, `data_centre`, `ev_charging`, `heating`, `hydrogen`, `mixed`, `railway` | `"mixed"` |
| `peak_mw` | Peak demand (47,000 MW for the national scope) | MW | number, from 0 |  |
| `horizon_hours` | Horizon | h | whole number, 1 to 744 | `48` |
| `resolution` | Resolution |  | `5min`, `30min`, `hourly`, `daily` | `"hourly"` |
| `method` | Method (the best in the backtest) |  | `best`, `seasonal_naive`, `regression`, `gradient_boosting`, `random_forest`, `neural_network`, `exponential_smoothing` | `"best"` |
| `start` | First day of the forecast |  | text | `"2030-03-04"` |
| `history` | Past hourly demand in MW, ending at the start of the forecast (synthetic when empty) |  | list of number |  |
| `interval_percent` | Coverage of the prediction interval | % | number, 50 to 100 | `90.0` |
| `temperature_error_c` | Error of the temperature forecast after a day, °C |  | number, 0 to 5 | `1.2` |
| `seed` | Synthetic series |  | whole number, from 0 | `1` |

### `demand.long_term` Long-term demand scenarios

Annual energy and peak by use over decades: efficiency, vehicles, heat pumps, data centres, industry and hydrogen, with a slower and a faster case.

Runs on its own. Agent: Demand agent.

In words: “Project electricity demand to 2050”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `base_twh` | Annual demand at the start | TWh | number, from 0 | `290.0` |
| `base_year` | First year |  | whole number, 2000 to 2060 | `2026` |
| `years` | Horizon | year | whole number, 1 to 50 | `25` |
| `ev_millions` | Electric vehicles at the end, millions |  | number, 0 to 60 | `28.0` |
| `heat_pump_millions` | Homes with heat pumps at the end, millions |  | number, 0 to 35 | `15.0` |
| `data_centre_gw` | Data centre load at the end | MW | number, from 0 | `6000.0` |
| `industry_electrification_percent` | Industrial heat moved to electricity at the end | % | number, 0 to 100 | `35.0` |
| `hydrogen_mt` | Hydrogen by electrolysis at the end, million t a year |  | number, 0 to 20 | `1.5` |
| `efficiency_percent` | Saving a year in present uses | % | number, 0 to 5 | `0.8` |

## Distribution

### `distribution.three_phase_flow` Three-phase distribution power flow

Unbalanced power flow from the 33 kV supply to the last customer: phase voltages, unbalance, loading and losses.

Runs on its own. Agent: Distribution agent.

In words: “Run a three-phase load flow on the distribution network”; “Model a distribution feeder with 25 MW peak and 2000 EV chargers”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `network` | Distribution network in the model (the first one when empty) |  | text |  |
| `peak_mw` | Peak demand of one primary substation, when the model has no network | MW | number, 0 to 200 | `30.0` |
| `feeders` | Feeders |  | whole number, 1 to 60 | `6` |
| `feeder_length_km` | Feeder length | km | number, 0 to 80 | `4.0` |
| `phase_a_percent` | Demand on phase A | % | number, 20 to 60 | `36.0` |
| `phase_b_percent` | Demand on phase B | % | number, 20 to 60 | `33.0` |
| `load_percent` | Demand, share of peak | % | number, 1 to 300 | `100.0` |
| `pv_mw` | Embedded solar output | MW | number, from 0 | `0.0` |
| `ev_chargers` | Electric vehicle chargers |  | whole number, 0 to 500000 | `0` |
| `ev_kw` | Power of a charger | kW | number, 0 to 350 | `7.4` |
| `ev_coincidence_percent` | Chargers in use at the same time | % | number, 0 to 100 | `30.0` |
| `battery_mw` | Local battery discharge (negative charges) | MW | number | `0.0` |

### `distribution.daily` Distribution network over a day

24 three-phase power flows over a day with vehicle charging, solar, a local battery and flexible demand. Managed charging fills the valley; the battery lowers the peak.

Runs on its own. Agent: Distribution agent.

In words: “What do 5000 EV chargers do to the local network?”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `network` | Distribution network in the model (the first one when empty) |  | text |  |
| `peak_mw` | Peak demand of one primary substation, when the model has no network | MW | number, 0 to 200 | `30.0` |
| `feeders` | Feeders |  | whole number, 1 to 60 | `6` |
| `feeder_length_km` | Feeder length | km | number, 0 to 80 | `4.0` |
| `phase_a_percent` | Demand on phase A | % | number, 20 to 60 | `36.0` |
| `phase_b_percent` | Demand on phase B | % | number, 20 to 60 | `33.0` |
| `load_percent` | Demand, share of peak | % | number, 1 to 300 | `100.0` |
| `pv_mw` | Installed embedded solar | MW | number, from 0 | `5.0` |
| `ev_chargers` | Electric vehicle chargers |  | whole number, 0 to 500000 | `4000` |
| `ev_kw` | Power of a charger | kW | number, 0 to 350 | `7.4` |
| `ev_coincidence_percent` | Chargers in use at the same time | % | number, 0 to 100 | `30.0` |
| `battery_mw` | Local battery power | MW | number, from 0 | `0.0` |
| `charging` | Charging: as people arrive, or managed |  | `evening`, `managed` | `"evening"` |
| `battery_mwh` | Local battery energy | MWh | number, from 0 | `0.0` |
| `flexible_percent` | Demand that can move out of the peak | % | number, 0 to 40 | `0.0` |

### `distribution.reinforcement` Distribution reinforcement plan

Finds upgrades that bring the network within limits after growth. Each step takes the upgrade that removes most violation for its cost, and the network is solved again after each.

Runs on its own. Agent: Distribution agent.

In words: “Plan distribution reinforcement for 40% demand growth”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `network` | Distribution network in the model (the first one when empty) |  | text |  |
| `peak_mw` | Peak demand of one primary substation, when the model has no network | MW | number, 0 to 200 | `30.0` |
| `feeders` | Feeders |  | whole number, 1 to 60 | `6` |
| `feeder_length_km` | Feeder length | km | number, 0 to 80 | `4.0` |
| `phase_a_percent` | Demand on phase A | % | number, 20 to 60 | `36.0` |
| `phase_b_percent` | Demand on phase B | % | number, 20 to 60 | `33.0` |
| `load_percent` | Demand, share of peak | % | number, 1 to 300 | `100.0` |
| `pv_mw` | Embedded solar output | MW | number, from 0 | `0.0` |
| `ev_chargers` | Electric vehicle chargers |  | whole number, 0 to 500000 | `0` |
| `ev_kw` | Power of a charger | kW | number, 0 to 350 | `7.4` |
| `ev_coincidence_percent` | Chargers in use at the same time | % | number, 0 to 100 | `30.0` |
| `battery_mw` | Local battery discharge (negative charges) | MW | number | `0.0` |
| `growth_percent` | Growth in peak demand | % | number, 0 to 300 | `40.0` |
| `max_steps` | Most upgrades to try |  | whole number, 1 to 60 | `20` |

### `distribution.design` Design a local distribution network

Sizes the primary substation, feeders, secondary substations and cables for a district, then solves the design with OpenDSS and corrects it until all limits are kept.

Runs on its own. Agent: Distribution agent.

In words: “Design a distribution network for 8000 homes”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `customers` | Homes |  | whole number, 20 to 200000 | `5000` |
| `admd_kw` | Peak demand of a home after diversity | kW | number, 0.2 to 15 | `2.0` |
| `commercial_mw` | Commercial and industrial peak | MW | number, from 0 | `2.0` |
| `radius_km` | Distance from the primary substation to the edge | km | number, 0.2 to 40 | `3.0` |
| `ev_share_percent` | Homes with a vehicle charger | % | number, 0 to 100 | `30.0` |
| `heat_pump_share_percent` | Homes with a heat pump | % | number, 0 to 100 | `20.0` |
| `margin_percent` | Spare capacity | % | number, 0 to 100 | `20.0` |

## Economics

### `economics.project` Project economics

Cash flow of a generation project from construction to decommissioning: levelised cost, present value, internal rate of return, payback, break-even price, financing cost and sensitivity.

Runs on its own. Agent: Planning agent.

In words: “What is the IRR of a 500 MW offshore wind farm at £75/MWh?”; “Calculate the LCOE of a 50 MW solar farm at 6% discount rate”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `technology` | Technology |  | `wind_offshore`, `wind_onshore`, `solar_pv`, `nuclear`, `ccgt`, `ocgt`, `biomass`, `hydro`, `tidal`, `wave`, `geothermal`, `csp` … | `"wind_offshore"` |
| `p_max_mw` | Installed capacity | MW | number, from 0 | `500.0` |
| `price` | Price of the energy sold | GBP/MWh | number | `75.0` |
| `capex_gbp_per_kw` | Construction cost (catalogue when empty) | GBP/kW | number, from 0 |  |
| `fixed_opex_gbp_per_kw` | Fixed operating cost, £/kW a year (catalogue when empty) |  | number, from 0 |  |
| `capacity_factor_percent` | Capacity factor (catalogue when empty) | % | number, 0 to 100 |  |
| `life_years` | Life in years (catalogue when empty) |  | whole number, 1 to 100 |  |
| `discount_percent` | Discount rate (from the financing when empty) | % | number, 0 to 40 |  |
| `debt_percent` | Share of debt | % | number, 0 to 95 | `60.0` |
| `debt_rate_percent` | Interest on debt | % | number, 0 to 30 | `5.5` |
| `equity_return_percent` | Return on equity | % | number, 0 to 50 | `11.0` |
| `carbon_price` | Carbon price | GBP/tCO2e | number, from 0 | `60.0` |
| `fuel_price` | Fuel price (catalogue when empty) | GBP/MWh | number |  |
| `capacity_payment` | Capacity payment, £/kW a year |  | number, from 0 | `0.0` |
| `ancillary_payment` | Ancillary service income, £/kW a year |  | number, from 0 | `0.0` |
| `connection_cost_m` | Connection cost, £m |  | number, from 0 | `0.0` |
| `replacement_share` | Major replacement at half life, share of construction cost |  | number, 0 to 1 | `0.0` |
| `tax_percent` | Tax on profit | % | number, 0 to 60 | `0.0` |

### `economics.compare` Comparison of generation technologies

Levelised cost by part, present value, return, emissions and sensitivity to interest, carbon, gas price and capacity factor for several technologies on the same basis.

Runs on its own. Agent: Planning agent.

In words: “Compare the economics of nuclear, offshore wind and gas generation”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `technologies` | Technologies |  | list of `wind_offshore`, `wind_onshore`, `solar_pv`, `nuclear`, `ccgt`, `ocgt`, `biomass`, `hydro`, `tidal`, `wave`, `geothermal`, `csp` … | `["nuclear", "wind_offshore", "ccgt"]` |
| `p_max_mw` | Installed capacity of each | MW | number, from 0 | `1000.0` |
| `discount_percent` | Discount rate | % | number, 0 to 40 | `7.5` |
| `price` | Mean electricity price | GBP/MWh | number | `75.0` |
| `carbon_price` | Carbon price | GBP/tCO2e | number, from 0 | `60.0` |
| `gas_price` | Gas price | GBP/MWh | number, from 0 | `33.0` |
| `use_capture_prices` | Value wind and solar at their capture rate in the synthetic market |  | yes or no | `true` |

### `economics.hydrogen` Hydrogen economics and break-even

Levelised cost of electrolytic hydrogen, the electricity price at which it breaks even, and its sensitivity to electricity price and running hours.

Runs on its own. Agent: Planning agent.

In words: “What electricity price makes hydrogen break even at £4/kg?”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `p_max_mw` | Electrolyser capacity | MW | number, from 0 | `100.0` |
| `technology` | Technology |  | `pem`, `alkaline`, `soec` | `"pem"` |
| `full_load_hours` | Full-load hours a year |  | number, 0 to 8760 | `5000` |
| `electricity_price` | Electricity price | GBP/MWh | number, from 0 | `55.0` |
| `hydrogen_price` | Hydrogen price | GBP/kg | number, from 0 | `5.0` |
| `discount_percent` | Discount rate | % | number, 0 to 30 | `8.0` |

## Grid

### `grid.power_flow` Power flow

Steady-state voltages, flows, loading and losses at one operating point, by Newton-Raphson, fast decoupled or DC power flow. AC results are solved again by an independent solver.

Needs a model. Agent: Grid agent.

In words: “Show the voltage profile across this electricity network”; “Run a DC power flow at 80% demand”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `load_percent` | Demand, share of peak | % | number, 0 to 300 | `100.0` |
| `wind_percent` | Wind output, share of capacity | % | number, 0 to 100 | `60.0` |
| `solar_percent` | Solar output, share of capacity | % | number, 0 to 100 | `0.0` |
| `storage_percent` | Storage discharge, share of rated power (negative charges) | % | number, -100 to 100 | `0.0` |
| `method` | Method |  | `newton`, `fast_decoupled`, `dc` | `"newton"` |
| `q_limits` | Keep generators within their reactive limits |  | yes or no | `true` |
| `tap_control` | Let transformer taps regulate voltage |  | yes or no | `true` |

### `grid.short_circuit` Short-circuit currents

Initial symmetrical, peak and earth-fault currents at every busbar to IEC 60909, with synchronous machines and the current-limited contribution of inverters. Compared with switchgear ratings where the model has them.

Needs a model. Agent: Grid agent.

In words: “Calculate the fault levels”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `load_percent` | Demand, share of peak | % | number, 0 to 300 | `100.0` |
| `wind_percent` | Wind output, share of capacity | % | number, 0 to 100 | `60.0` |
| `solar_percent` | Solar output, share of capacity | % | number, 0 to 100 | `0.0` |
| `storage_percent` | Storage discharge, share of rated power (negative charges) | % | number, -100 to 100 | `0.0` |
| `case` | Case: highest or lowest fault current |  | `max`, `min` | `"max"` |
| `faults` | Fault types |  | list of `3ph`, `2ph`, `1ph` | `["3ph", "2ph", "1ph"]` |
| `bus` | Busbar (all when empty) |  | text |  |

### `grid.harmonics` Harmonic distortion

Harmonic voltages from converter currents, by nodal analysis at each harmonic, with total distortion and the impedance scan that shows resonances.

Needs a model. Agent: Grid agent.

In words: “Analyse the harmonics on this network”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `load_percent` | Demand, share of peak | % | number, 0 to 300 | `100.0` |
| `wind_percent` | Wind output, share of capacity | % | number, 0 to 100 | `60.0` |
| `solar_percent` | Solar output, share of capacity | % | number, 0 to 100 | `0.0` |
| `storage_percent` | Storage discharge, share of rated power (negative charges) | % | number, -100 to 100 | `0.0` |
| `bus` | Busbar where harmonic current enters (every inverter when empty) |  | text |  |
| `source_mva` | Size of the source | MVA | number, from 0 |  |
| `spectrum` | Spectrum |  | `vsc`, `six_pulse`, `twelve_pulse` | `"vsc"` |

### `grid.protection_grading` Overcurrent protection grading

Time multipliers for inverse-time overcurrent relays on a radial circuit, so that each one leaves the next time to clear the fault. Inputs come from the fault and power-flow studies.

Runs on its own. Agent: Grid agent.

In words: “Check the protection grading of a radial feeder”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `fault_currents_ka` | Largest fault current at each relay, from the source outwards, kA |  | list of number | `[13.0, 8.0, 4.5, 2.2]` |
| `load_currents_a` | Largest load current at each relay, A |  | list of number | `[800.0, 500.0, 300.0, 150.0]` |
| `curve` | Curve |  | `standard_inverse`, `very_inverse`, `extremely_inverse`, `long_time_inverse` | `"standard_inverse"` |
| `margin_s` | Grading margin | s | number, 0.1 to 1 | `0.3` |
| `pickup` | Setting over load current |  | number, 1.05 to 3 | `1.3` |

### `grid.contingency` N-1 security

Takes out each circuit, transformer and unit in turn and solves the full AC power flow. An outage that isolates busbars or does not converge is reported, never skipped.

Needs a model. Agent: Grid agent.

In words: “Run an N-1 security analysis”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `load_percent` | Demand, share of peak | % | number, 0 to 300 | `100.0` |
| `wind_percent` | Wind output, share of capacity | % | number, 0 to 100 | `60.0` |
| `solar_percent` | Solar output, share of capacity | % | number, 0 to 100 | `0.0` |
| `storage_percent` | Storage discharge, share of rated power (negative charges) | % | number, -100 to 100 | `0.0` |
| `element` | Only the outage of this line, transformer or unit (every one when empty) |  | text |  |
| `lines` | Outages of line circuits |  | yes or no | `true` |
| `transformers` | Outages of transformers |  | yes or no | `true` |
| `units` | Outages of generating units and interconnectors |  | yes or no | `true` |
| `whole_double_circuits` | Also lose both circuits of double-circuit lines (N-D) |  | yes or no | `false` |
| `post_fault_rating_percent` | Permitted loading after a fault | % | number, 80 to 150 | `100.0` |

### `grid.voltage_stability` Voltage stability

Raises demand until the power flow has no solution, and finds that point by bisection. Generators stop holding voltage at their reactive limits; the external grid supplies the added demand.

Needs a model. Agent: Grid agent.

In words: “How close is this network to voltage collapse?”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `load_percent` | Demand, share of peak | % | number, 0 to 300 | `100.0` |
| `wind_percent` | Wind output, share of capacity | % | number, 0 to 100 | `60.0` |
| `solar_percent` | Solar output, share of capacity | % | number, 0 to 100 | `0.0` |
| `storage_percent` | Storage discharge, share of rated power (negative charges) | % | number, -100 to 100 | `0.0` |
| `bus` | Raise demand only at this busbar (all demand when empty) |  | text |  |
| `steps` | Points on the curve |  | whole number, 8 to 80 | `24` |
| `margin_percent` | Margin wanted before collapse | % | number, 0 to 100 | `5.0` |

### `grid.transient_stability` Transient stability

Rotor angles through a three-phase fault and its clearance, and the critical clearing time. Classical model: constant voltage behind transient reactance, loads as constant impedance.

Needs a model. Agent: Grid agent.

In words: “Find the critical clearing time”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `load_percent` | Demand, share of peak | % | number, 0 to 300 | `100.0` |
| `wind_percent` | Wind output, share of capacity | % | number, 0 to 100 | `60.0` |
| `solar_percent` | Solar output, share of capacity | % | number, 0 to 100 | `0.0` |
| `storage_percent` | Storage discharge, share of rated power (negative charges) | % | number, -100 to 100 | `0.0` |
| `fault_bus` | Busbar with the three-phase fault (the most loaded one when empty) |  | text |  |
| `trip` | Line or transformer opened to clear the fault |  | text |  |
| `clearing_ms` | Clearing time | ms | number, 0 to 2000 | `100.0` |
| `duration_s` | Simulated time | s | number, 0.5 to 30 | `5.0` |
| `damping` | Damping, per unit torque per unit speed on machine inertia |  | number, 0 to 5 | `0.0` |

## Planning

### `planning.hosting_capacity` Connection capacity at each busbar

The largest generation or demand each busbar takes before a rating or voltage limit is broken in the intact network, from the AC power flow by bisection.

Needs a model. Agent: Planning agent.

In words: “Where can we connect more generation?”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `bus` | Busbar (every busbar when empty) |  | text |  |
| `kind` | What is connected |  | `generation`, `demand` | `"generation"` |
| `load_percent` | Demand at the time, share of peak | % | number, 0 to 200 | `40.0` |
| `wind_percent` | Wind output at the time | % | number, 0 to 100 | `80.0` |
| `solar_percent` | Solar output at the time | % | number, 0 to 100 | `0.0` |
| `ceiling_mw` | Stop at | MW | number, from 0 | `3000.0` |

### `planning.expansion` Long-term generation and storage plan

Cheapest building programme of generation and storage in five-year steps, with hourly operation on representative days, retirement, reserve margin, a falling carbon limit and building rates, and how it changes under other assumptions.

Runs on its own. Agent: Planning agent.

In words: “Plan the generation mix for the next 20 years with a carbon target of 15 g/kWh”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `peak_demand_mw` | Peak demand now (from the open model, or 50 GW) | MW | number, from 0 |  |
| `growth_percent` | Demand growth a year | % | number, -5 to 15 | `2.0` |
| `horizon_years` | Years to plan for |  | `5`, `10`, `15`, `20`, `25`, `30` | `20` |
| `carbon_now` | Carbon intensity now | gCO2e/kWh | number, from 0 | `130.0` |
| `carbon_target` | Carbon intensity at the end | gCO2e/kWh | number, from 0 | `15.0` |
| `reserve_margin_percent` | De-rated capacity above the peak | % | number, 0 to 60 | `8.0` |
| `gas_price` | Gas price | GBP/MWh | number, from 0 | `33.0` |
| `carbon_price` | Carbon price now, rising by £4 a year | GBP/tCO2e | number, from 0 | `60.0` |
| `discount_percent` | Discount rate | % | number, 0 to 20 | `6.0` |
| `from_model` | Start from the plant in the open model when there is one |  | yes or no | `true` |
| `sensitivities` | Also solve with other growth, gas price, interest and without the carbon limit |  | yes or no | `true` |
| `seed` | Synthetic weather |  | whole number, from 0 | `1` |

### `planning.reinforcement` Long-term network reinforcement

New circuits and transformers by year as demand grows, so that the network stays within limits with AC power flow and any single outage. Needless ones are taken out again, and a mixed-integer programme gives the lowest possible cost for the intact network.

Needs a model. Agent: Planning agent.

In words: “Plan network reinforcement for the next 20 years at 2% demand growth”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `growth_percent` | Demand growth a year | % | number, -5 to 20 | `2.0` |
| `horizon_years` | Years to plan for |  | `1`, `5`, `10`, `15`, `20`, `25`, `30` | `20` |
| `n_minus_1` | Stay within limits after any single outage |  | yes or no | `true` |
| `rating_percent` | Permitted loading after an outage | % | number, 80 to 150 | `100.0` |
| `wind_percent` | Wind output at the peak | % | number, 0 to 100 | `30.0` |
| `discount_percent` | Discount rate | % | number, 0 to 20 | `6.0` |
| `loss_price` | Value of losses | GBP/MWh | number, from 0 | `75.0` |
| `max_steps` | Most reinforcements to consider |  | whole number, 1 to 60 | `25` |

## Hydrogen

### `hydrogen.electrolyser` Electrolyser sizing and performance

Capacity for a daily production, or production of a capacity, with electricity, water, oxygen, heat, compression, stack life, part load and levelised cost.

Runs on its own. Agent: Hydrogen agent.

In words: “Calculate the electrolyser capacity required to produce 100 tonnes of hydrogen per day”; “How much hydrogen does a 20 MW alkaline electrolyser make?”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `production_t_per_day` | Hydrogen to produce (sets the capacity) | t/day | number, from 0 |  |
| `p_max_mw` | Electrical input (when no production is given) | MW | number, from 0 |  |
| `technology` | Technology |  | `pem`, `alkaline`, `soec` | `"pem"` |
| `kwh_per_kg` | System consumption (catalogue when empty) | kWh/kg | number, 20 to 120 |  |
| `full_load_hours` | Full-load hours a year |  | number, 0 to 8760 | `8000` |
| `electricity_price` | Electricity price | GBP/MWh | number, from 0 | `60.0` |
| `outlet_bar` | Delivery pressure | bar | number, 1 to 1000 | `30.0` |
| `discount_percent` | Discount rate | % | number, 0 to 30 | `8.0` |

### `hydrogen.operation` Hydrogen plant operation on renewable electricity

Hourly operation of an electrolyser on wind and grid electricity with minimum load, part-load efficiency, a hydrogen store and a steady demand. A mixed-integer programme decides when it runs.

Runs on its own. Agent: Hydrogen agent.

In words: “Model a hydrogen production plant using surplus renewable electricity”; “Design a 500 MW PEM hydrogen production facility connected to an offshore wind farm”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `p_max_mw` | Electrolyser capacity | MW | number, from 0 | `100.0` |
| `technology` | Technology |  | `pem`, `alkaline`, `soec` | `"pem"` |
| `supply` | Electricity supply |  | `wind_and_grid`, `wind_only`, `grid`, `surplus` | `"wind_and_grid"` |
| `wind_mw` | Wind farm capacity (1.6 times the electrolyser when empty) | MW | number, from 0 |  |
| `offshore` | Offshore wind |  | yes or no | `true` |
| `mean_price` | Mean of the synthetic electricity prices | GBP/MWh | number, from 0 | `75.0` |
| `hydrogen_price` | Hydrogen price | GBP/kg | number, from 0 | `5.0` |
| `demand_kg_per_h` | Steady demand that must be met from the store | kg/h | number, from 0 | `0.0` |
| `storage_kg` | Hydrogen store | kg | number, from 0 | `0.0` |
| `days` | Period | day | whole number, 1 to 60 | `14` |
| `start` | First day |  | text | `"2030-03-01"` |
| `grid_margin` | Network and other charges on grid electricity | GBP/MWh | number, from 0 | `12.0` |
| `discount_percent` | Discount rate | % | number, 0 to 30 | `8.0` |
| `seed` | Synthetic weather series |  | whole number, from 0 | `1` |

### `hydrogen.reforming` Hydrogen from natural gas, with and without capture

Gas use, CO2 emitted and captured, energy balance and levelised cost of steam methane or autothermal reforming, compared with the other routes.

Runs on its own. Agent: Hydrogen agent.

In words: “Model autothermal reforming with carbon capture for 200 t/day”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `route` | Route |  | `smr`, `smr_ccs`, `atr_ccs` | `"atr_ccs"` |
| `production_t_per_day` | Hydrogen | t/day | number, from 0 | `200.0` |
| `gas_price` | Natural gas price | GBP/MWh | number, from 0 | `33.0` |
| `electricity_price` | Electricity price | GBP/MWh | number, from 0 | `75.0` |
| `carbon_price` | Carbon price | GBP/tCO2e | number, from 0 | `60.0` |
| `transport_storage_gbp_per_t` | Transport and storage of captured CO2 | GBP/t | number, from 0 | `30.0` |
| `load_factor` | Load factor |  | number, 0.1 to 1 | `0.9` |
| `discount_percent` | Discount rate | % | number, 0 to 30 | `8.0` |

### `hydrogen.power` Electricity from hydrogen

Hydrogen use, storage need and cost of electricity from a hydrogen turbine or fuel cell.

Runs on its own. Agent: Hydrogen agent.

In words: “How much hydrogen does a 100 MW hydrogen turbine burn?”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `p_max_mw` | Electrical output | MW | number, from 0 | `100.0` |
| `technology` | Technology |  | `hydrogen_turbine`, `fuel_cell` | `"hydrogen_turbine"` |
| `hours` | Full-load hours a year |  | number, 0 to 8760 | `500` |
| `hydrogen_price` | Hydrogen price | GBP/kg | number, from 0 | `4.0` |
| `discount_percent` | Discount rate | % | number, 0 to 30 | `8.0` |

### `hydrogen.pipeline` Hydrogen pipeline

Pressure drop with real-gas properties and Colebrook-White friction, compression, velocity, diameter with the lowest cost and cost of transport.

Runs on its own. Agent: Hydrogen agent.

In words: “Calculate the cost of transporting hydrogen through a 100 km pipeline”; “Size a 60 km hydrogen pipeline for 200 t/day”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `flow_t_per_day` | Hydrogen flow | t/day | number, 0 to 50000 | `100.0` |
| `length_km` | Length | km | number, 0 to 5000 | `100.0` |
| `diameter_mm` | Inner diameter (chosen for the lowest cost when empty) | mm | number, 50 to 2000 |  |
| `p_in_bar` | Inlet pressure | bar | number, 5 to 250 | `70.0` |
| `p_out_min_bar` | Lowest pressure at the end | bar | number, 2 to 250 | `40.0` |
| `p_source_bar` | Pressure of the hydrogen before compression | bar | number, from 1 | `30.0` |
| `roughness_mm` | Roughness | mm | number, from 0 | `0.02` |
| `temperature_c` | Gas temperature | degC | number | `10.0` |
| `electricity_price` | Electricity price | GBP/MWh | number, from 0 | `75.0` |
| `load_factor` | Load factor |  | number, 0.05 to 1 | `0.85` |
| `discount_percent` | Discount rate | % | number, 0 to 30 | `7.0` |
| `life_years` | Life in years |  | whole number, 5 to 80 | `40` |

### `hydrogen.compression` Hydrogen compression

Power for compression in stages with cooling, from real-gas properties.

Runs on its own. Agent: Hydrogen agent.

In words: “Compress 500 kg/h of hydrogen from 30 bar to 700 bar”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `p_in_bar` | Inlet pressure | bar | number, 0.5 to 900 | `30.0` |
| `p_out_bar` | Outlet pressure | bar | number, 1 to 1000 | `350.0` |
| `flow_kg_per_h` | Flow | kg/h | number, from 0 | `1000.0` |
| `isentropic` | Isentropic efficiency |  | number, 0.3 to 0.95 | `0.78` |
| `stages` | Stages (ratio of at most 3 when empty) |  | whole number, 1 to 10 |  |

### `hydrogen.storage` Hydrogen storage

Volume, cushion gas, energy and cost of a tank, salt cavern, pipe or liquid store, from real-gas density.

Runs on its own. Agent: Hydrogen agent.

In words: “Store 500 t of hydrogen in a salt cavern”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `mass_t` | Hydrogen to store | t | number, from 0 | `100.0` |
| `kind` | Store |  | `tank`, `salt_cavern`, `linepack`, `liquid` | `"salt_cavern"` |
| `p_max_bar` | Highest pressure | bar | number, from 1 |  |
| `p_min_bar` | Lowest pressure | bar | number, from 0.5 |  |

### `hydrogen.refuelling` Hydrogen refuelling station

Compression, cooling, dispensers, buffer and cost for a refuelling station.

Runs on its own. Agent: Hydrogen agent.

In words: “Design a hydrogen refuelling station for 80 buses a day”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `vehicles_per_day` | Vehicles a day |  | whole number, 1 to 5000 | `60` |
| `kg_per_vehicle` | Hydrogen for each vehicle | kg | number, 0 to 200 | `35.0` |
| `pressure_bar` | Vehicle tank pressure | bar | number, 200 to 900 | `350.0` |
| `supply_bar` | Supply pressure | bar | number, from 1 | `30.0` |
| `hydrogen_price` | Hydrogen price at the gate | GBP/kg | number, from 0 | `5.0` |

### `hydrogen.network` Hydrogen network flow

Pressures and flows in a network of hydrogen pipes in steady state, by Newton's method with real-gas properties.

Needs a model. Agent: Hydrogen agent.

In words: “Show the pressures in the hydrogen network”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `p_supply_bar` | Pressure held at the main source | bar | number, from 2 | `70.0` |
| `electrolyser_percent` | Load of the electrolysers | % | number, 0 to 100 | `100.0` |

## Industrial

### `industrial.facility` Industrial site energy balance

Electricity, heat, load, cost, energy intensity and emissions of a site in twelve industries, with the split of the cost.

Runs on its own. Agent: Industrial agent.

In words: “What is the energy intensity of a 1.2 Mt electric arc furnace steel plant?”; “Model the energy use of a 50 MW data centre”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `industry` | Industry |  | `steel_bf`, `steel_eaf`, `aluminium`, `chemicals`, `fertiliser`, `cement`, `glass`, `food`, `data_centre`, `port`, `railway`, `district_heat` | `"steel_eaf"` |
| `output_t` | Product in a year, tonnes (a typical site when empty) |  | number, from 0 |  |
| `it_mw` | Data centre: computing load | MW | number, from 0 | `50.0` |
| `pue` | Data centre: power usage effectiveness |  | number, 1 to 3 | `1.3` |
| `electricity_price` | Electricity price | GBP/MWh | number, from 0 | `90.0` |
| `gas_price` | Gas price | GBP/MWh | number, from 0 | `33.0` |
| `carbon_price` | Carbon price | GBP/tCO2e | number, from 0 | `60.0` |
| `grid_factor` | Grid emission factor, tCO2e/MWh |  | number, from 0 | `0.13096` |

### `industrial.conversion` Conversion to electricity or hydrogen

Present process against electric and hydrogen routes: added electrical load, hydrogen, electrolyser size, running cost, emissions, cost of abatement and the carbon price at which each pays.

Runs on its own. Agent: Industrial agent.

In words: “Compare hydrogen and electric routes for a 3 Mt steelworks”; “What happens to electricity demand if we electrify a glass factory?”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `industry` | Industry |  | `steel_bf`, `chemicals`, `fertiliser`, `cement`, `glass`, `food`, `port`, `district_heat` | `"steel_bf"` |
| `output_t` | Product in a year, tonnes (a typical site when empty) |  | number, from 0 |  |
| `electricity_price` | Electricity price | GBP/MWh | number, from 0 | `65.0` |
| `hydrogen_price` | Hydrogen price | GBP/kg | number, from 0 | `4.0` |
| `gas_price` | Gas price | GBP/MWh | number, from 0 | `33.0` |
| `carbon_price` | Carbon price | GBP/tCO2e | number, from 0 | `90.0` |
| `grid_factor` | Emission factor of the electricity supply, tCO2e/MWh |  | number, from 0 | `0.05` |

### `industrial.steam` Steam system and boiler

Fuel, efficiency and losses of a boiler from steam properties and the indirect method, and the saving from condensate return, an economiser and less excess air.

Runs on its own. Agent: Industrial agent.

In words: “Calculate the gas needed for 40 t/h of steam at 11 bar”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `steam_t_per_h` | Steam demand, t/h |  | number, from 0 | `50.0` |
| `pressure_bar` | Steam pressure, absolute | bar | number, 1.1 to 160 | `11.0` |
| `superheat_c` | Superheat, K |  | number, 0 to 300 | `0.0` |
| `condensate_percent` | Condensate returned | % | number, 0 to 100 | `70.0` |
| `flue_c` | Flue gas temperature | degC | number, 50 to 450 | `180.0` |
| `excess_air_percent` | Excess air | % | number, 0 to 200 | `15.0` |
| `blowdown_percent` | Blowdown | % | number, 0 to 30 | `3.0` |
| `fuel` | Fuel |  | `natural_gas`, `hydrogen`, `electric` | `"natural_gas"` |
| `hours` | Operating hours a year |  | number, 0 to 8760 | `7000` |
| `fuel_price` | Fuel or electricity price (catalogue when empty) | GBP/MWh | number, from 0 |  |
| `carbon_price` | Carbon price | GBP/tCO2e | number, from 0 | `60.0` |

### `industrial.heat_recovery` Waste heat recovery

Heat and exchanger area by the logarithmic mean and effectiveness methods, and the best use of the heat: directly, upgraded by a heat pump, or turned into electricity.

Runs on its own. Agent: Industrial agent.

In words: “How much heat can we recover from 30 kg/s of exhaust at 350 °C?”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `flow_kg_s` | Waste gas flow, kg/s |  | number, from 0 | `30.0` |
| `source_c` | Waste heat temperature | degC | number, 20 to 1200 | `350.0` |
| `exit_c` | Lowest exit temperature | degC | number, from 5 | `150.0` |
| `sink_in_c` | Water inlet | degC | number, from 0 | `60.0` |
| `sink_out_c` | Water outlet | degC | number, from 0 | `110.0` |
| `u_w_m2k` | Overall heat transfer coefficient, W/m2/K |  | number, from 0 | `60.0` |
| `hours` | Operating hours a year |  | number, 0 to 8760 | `7000` |
| `heat_price` | Value of the heat | GBP/MWh | number, from 0 | `48.0` |
| `electricity_price` | Electricity price | GBP/MWh | number, from 0 | `90.0` |

### `industrial.chp` Combined heat and power

Best size and hourly operation of a cogeneration engine with a heat store against boiler and grid: running hours, primary energy saving, value and emissions.

Runs on its own. Agent: Industrial agent.

In words: “Size a CHP plant for a site with 20 MW heat and 12 MW electricity”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `heat_mw` | Peak heat demand | MW | number, from 0 | `20.0` |
| `power_mw` | Peak electricity demand | MW | number, from 0 | `12.0` |
| `chp_mw` | Electrical size of the engine (the best size when empty) | MW | number, from 0 |  |
| `electric_efficiency` | Electrical efficiency |  | number, 0.1 to 0.65 | `0.42` |
| `thermal_efficiency` | Thermal efficiency |  | number, 0.1 to 0.8 | `0.43` |
| `gas_price` | Gas price | GBP/MWh | number, from 0 | `33.0` |
| `electricity_price` | Electricity price | GBP/MWh | number, from 0 | `105.0` |
| `carbon_price` | Carbon price | GBP/tCO2e | number, from 0 | `60.0` |
| `store_hours` | Heat store, hours of the engine's heat |  | number, 0 to 48 | `3.0` |
| `discount_percent` | Discount rate | % | number, 0 to 30 | `8.0` |

### `industrial.drives` Motors, compressed air and refrigeration

Energy saving of variable speed for pumps and fans by the affinity laws, of lower pressure and less leakage for compressed air, and of better temperatures for refrigeration.

Runs on its own. Agent: Industrial agent.

In words: “How much does a variable speed drive save on a 2 MW pump at 70% flow?”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `equipment` | Equipment |  | `pump`, `fan`, `air_compressor`, `refrigeration` | `"pump"` |
| `motor_mw` | Motor power at full load | MW | number, 0 to 200 | `1.0` |
| `mean_flow_percent` | Mean flow, share of full flow | % | number, 10 to 100 | `70.0` |
| `hours` | Operating hours a year |  | number, 0 to 8760 | `6500` |
| `electricity_price` | Electricity price | GBP/MWh | number, from 0 | `90.0` |
| `evaporating_c` | Refrigeration: evaporating temperature | degC | number, -60 to 20 | `-10.0` |
| `condensing_c` | Refrigeration: condensing temperature | degC | number, 0 to 70 | `35.0` |
| `pressure_bar` | Air: discharge pressure, absolute | bar | number, 1.2 to 40 | `8.0` |
| `leak_percent` | Air: leakage | % | number, 0 to 80 | `25.0` |

### `industrial.heat_network` District heating network

Pipe size, pressure drop, pumping and heat loss of a district heating network, and the cost of heat from gas boilers, cogeneration-free heat pumps or both.

Runs on its own. Agent: Industrial agent.

In words: “Design a district heating network for 30 MW with 12 km of trench”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `heat_mw` | Peak heat demand | MW | number, from 0 | `30.0` |
| `trench_km` | Trench length | km | number, from 0 | `12.0` |
| `supply_c` | Supply temperature | degC | number, 30 to 150 | `80.0` |
| `return_c` | Return temperature | degC | number, from 10 | `50.0` |
| `load_factor` | Mean over peak heat demand |  | number, 0.05 to 1 | `0.32` |
| `source_c` | Heat pump source temperature | degC | number, -10 to 60 | `10.0` |
| `electricity_price` | Electricity price | GBP/MWh | number, from 0 | `90.0` |
| `gas_price` | Gas price | GBP/MWh | number, from 0 | `33.0` |
| `carbon_price` | Carbon price | GBP/tCO2e | number, from 0 | `60.0` |
| `discount_percent` | Discount rate | % | number, 0 to 30 | `6.0` |

## Markets

### `markets.clear` Market auction

Uniform-price or pay-as-bid auction of one delivery period: clearing price, accepted volume, settlement and welfare. Orders are given or made from the marginal costs of the open model.

Runs on its own. Agent: Markets agent.

In words: “Clear the day-ahead market for this system with 30% wind”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `product` |  |  | object | `{"market": "day_ahead", "region": "GB", "location": "", "currency": "GBP", "delivery_start": null, "delivery_hours": 1.0, "name": ""}` |
| `orders` | Bids and offers (from the open model when empty) |  | list of object |  |
| `demand_mw` | Demand to serve at any price | MW | number, from 0 |  |
| `wind_percent` | Wind output, share of capacity | % | number, 0 to 100 | `45.0` |
| `solar_percent` | Solar output, share of capacity | % | number, 0 to 100 | `10.0` |
| `carbon_price` | Carbon price | GBP/tCO2e | number, from 0 | `60.0` |
| `pay_as_bid` | Settle at the price of each order, as in the balancing mechanism |  | yes or no | `false` |

### `markets.simulate` Price simulation for a year

8,760 hourly prices from the merit order of a synthetic national fleet, with storage and interconnectors, before and after a change: new wind, solar, storage or interconnection, nuclear outage, fuel, carbon or demand.

Runs on its own. Agent: Markets agent.

In words: “Simulate the effect of 5 GW more offshore wind on electricity prices”; “What does a higher gas price do to the power market?”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `change` | Change to test |  | `none`, `wind`, `solar`, `nuclear_outage`, `gas_price`, `carbon_price`, `interconnector`, `storage`, `demand`, `gas_capacity` | `"none"` |
| `amount` | Size: MW for capacity, £/MWh for gas, £/t for carbon, % for demand |  | number |  |
| `p_mw` | Capacity added or lost | MW | number, from 0 |  |
| `gas_price` | Gas price before the change | GBP/MWh | number, from 0 | `33.0` |
| `carbon_price` | Carbon price before the change | GBP/tCO2e | number, from 0 | `60.0` |
| `seed` | Synthetic weather series |  | whole number, from 0 | `1` |

### `markets.price_analytics` Price analytics and forward curve

Mean, volatility, negative hours, daily spreads and capture prices of an hourly series, and a forward curve by month and quarter.

Runs on its own. Agent: Markets agent.

In words: “Show the forward curve and price volatility”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `prices` | Hourly prices, £/MWh (the synthetic year when empty) |  | list of number |  |
| `output` | Hourly output of a plant, MW, for its capture price |  | list of number |  |
| `p_max_mw` | Capacity for revenue figures | MW | number, from 0 | `100.0` |

### `markets.spreads` Spark and dark spreads

Margin of gas and coal plant over fuel and carbon, and the prices at which each breaks even.

Runs on its own. Agent: Markets agent.

In words: “What is the clean spark spread at £85 power and £35 gas?”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `power_price` | Electricity price | GBP/MWh | number | `82.0` |
| `gas_price` | Gas price | GBP/MWh | number, from 0 | `33.0` |
| `coal_price` | Coal price | GBP/MWh | number, from 0 | `13.0` |
| `carbon_price` | Carbon price | GBP/tCO2e | number, from 0 | `60.0` |
| `gas_efficiency` | Gas plant efficiency (net calorific value) |  | number, 0.2 to 0.7 | `0.49` |
| `coal_efficiency` | Coal plant efficiency |  | number, 0.2 to 0.6 | `0.38` |

### `markets.coupling` Price differences between zones

Two zones cleared together with limited transfer: zone prices, flow, congestion rent and the value of more capacity.

Runs on its own. Agent: Markets agent.

In words: “How does congestion split prices between north and south with 2 GW of capacity?”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `capacity_mw` | Transfer capacity between the zones | MW | number, from 0 | `1000.0` |
| `demand_north_mw` | Demand in the north | MW | number, from 0 | `3500.0` |
| `demand_south_mw` | Demand in the south | MW | number, from 0 | `9000.0` |
| `wind_north_mw` | Wind output in the north | MW | number, from 0 | `6000.0` |

### `markets.capacity` Capacity auction

Descending-price capacity auction with a sloping demand curve and a synthetic set of existing and new plant.

Runs on its own. Agent: Markets agent.

In words: “Simulate a capacity auction for 44 GW”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `target_mw` | Capacity to secure | MW | number, from 0 | `44000.0` |
| `cap_gbp_per_kw` | Price cap | GBP/kW | number, from 0 | `75.0` |
| `cone_gbp_per_kw` | Net cost of new entry | GBP/kW | number, from 0 | `49.0` |

## Microgrid

### `microgrid.simulate` Microgrid operation and islanding

Least-cost operation of a site with its own sources, an unplanned separation from the grid, the frequency at that moment, unserved demand, and how long critical load survives from any hour of the year.

Runs on its own. Agent: Microgrid agent.

In words: “Design a 20 MW industrial microgrid with 15 MW solar, 5 MW battery storage and a grid connection”; “Simulate a 6 hour islanding of our microgrid”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `load_mw` | Peak demand of the site | MW | number, 0 to 2000 | `20.0` |
| `sector` | Kind of demand |  | `industrial`, `commercial`, `residential`, `mixed`, `data_centre` | `"industrial"` |
| `critical_percent` | Share of demand that must stay on | % | number, 0 to 100 | `40.0` |
| `solar_mw` | Solar | MW | number, from 0 | `15.0` |
| `wind_mw` | Wind | MW | number, from 0 | `0.0` |
| `battery_mw` | Battery power | MW | number, from 0 | `5.0` |
| `battery_mwh` | Battery energy (four hours when empty) | MWh | number, from 0 |  |
| `chp_mw` | Combined heat and power, electrical | MW | number, from 0 | `0.0` |
| `engine_mw` | Diesel or gas engines | MW | number, from 0 | `0.0` |
| `fuel_cell_mw` | Hydrogen fuel cell | MW | number, from 0 | `0.0` |
| `ev_chargers` | Vehicle chargers of 7.4 kW |  | whole number, 0 to 50000 | `0` |
| `grid_mw` | Grid connection (a little above the peak when empty, 0 for off-grid) | MW | number, from 0 |  |
| `response_percent` | Demand that can move within the day | % | number, 0 to 60 | `5.0` |
| `import_price` | Mean price of imported electricity | GBP/MWh | number, from 0 | `110.0` |
| `export_share` | Export price as a share of the import price |  | number, 0 to 1 | `0.55` |
| `start` | First day |  | text | `"2030-01-14"` |
| `hours` | Length | h | whole number, 24 to 744 | `168` |
| `island_hours` | Separation from the grid | h | whole number, 0 to 168 | `4` |
| `island_start` | Hour of the separation (the hour with the highest demand when empty) |  | whole number, 0 to 743 |  |
| `seed` | Synthetic series |  | whole number, from 0 | `1` |

### `microgrid.design` Microgrid sizing

Capacities of solar, wind, battery and engines with the lowest yearly cost, such that critical load survives a loss of the grid of the given length starting at any hour. Linear programme over eight weeks spread across the year.

Runs on its own. Agent: Microgrid agent.

In words: “Find the cheapest microgrid for a 20 MW site that survives 12 hours without the grid”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `load_mw` | Peak demand of the site | MW | number, 0 to 2000 | `20.0` |
| `sector` | Kind of demand |  | `industrial`, `commercial`, `residential`, `mixed`, `data_centre` | `"industrial"` |
| `critical_percent` | Share of demand that must stay on | % | number, 0 to 100 | `40.0` |
| `autonomy_hours` | Hours without the grid that critical load must survive | h | whole number, 0 to 72 | `8` |
| `grid_mw` | Grid connection (a little above the peak when empty, 0 for off-grid) | MW | number, from 0 |  |
| `import_price` | Mean price of imported electricity | GBP/MWh | number, from 0 | `110.0` |
| `carbon_price` | Carbon price | GBP/tCO2e | number, from 0 | `60.0` |
| `solar_max_mw` | Room for solar | MW | number, from 0 | `40.0` |
| `wind_max_mw` | Room for wind | MW | number, from 0 | `15.0` |
| `allow_engines` | Diesel engines are allowed |  | yes or no | `true` |
| `discount_percent` | Discount rate | % | number, 0 to 30 | `7.0` |
| `seed` | Synthetic series |  | whole number, from 0 | `1` |

### `microgrid.black_start` Black start

Minute-by-minute restart of a dead site: which source forms the voltage, how load returns in blocks with cold pick-up, when engines, sun and grid join, and the battery charge.

Runs on its own. Agent: Microgrid agent.

In words: “Simulate a black start of a 20 MW microgrid with a 5 MW battery”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `load_mw` | Peak demand of the site | MW | number, 0 to 2000 | `20.0` |
| `sector` | Kind of demand |  | `industrial`, `commercial`, `residential`, `mixed`, `data_centre` | `"industrial"` |
| `critical_percent` | Share of demand that must stay on | % | number, 0 to 100 | `40.0` |
| `solar_mw` | Solar | MW | number, from 0 | `15.0` |
| `wind_mw` | Wind | MW | number, from 0 | `0.0` |
| `battery_mw` | Battery power | MW | number, from 0 | `5.0` |
| `battery_mwh` | Battery energy (four hours when empty) | MWh | number, from 0 |  |
| `chp_mw` | Combined heat and power, electrical | MW | number, from 0 | `0.0` |
| `engine_mw` | Diesel or gas engines | MW | number, from 0 | `0.0` |
| `fuel_cell_mw` | Hydrogen fuel cell | MW | number, from 0 | `0.0` |
| `ev_chargers` | Vehicle chargers of 7.4 kW |  | whole number, 0 to 50000 | `0` |
| `grid_mw` | Grid connection (a little above the peak when empty, 0 for off-grid) | MW | number, from 0 |  |
| `response_percent` | Demand that can move within the day | % | number, 0 to 60 | `5.0` |
| `import_price` | Mean price of imported electricity | GBP/MWh | number, from 0 | `110.0` |
| `export_share` | Export price as a share of the import price |  | number, 0 to 1 | `0.55` |
| `hour` | Hour of the day |  | whole number, 0 to 23 | `12` |
| `month` | Month |  | whole number, 1 to 12 | `1` |
| `soc_percent` | Charge of the battery at the start | % | number, 0 to 100 | `60.0` |
| `blocks` | Load blocks |  | whole number, 1 to 60 | `8` |
| `grid_returns_min` | Minutes until the grid is back (empty: it stays away) |  | whole number, 5 to 179 | `90` |

## Storage

### `storage.battery_design` Storage facility design

Size, efficiency, equipment, degradation, replacement and levelised cost of a storage facility. Power in MW and energy in MWh are separate inputs.

Runs on its own. Agent: Storage agent.

In words: “Design a battery storage facility with 250 MW of power and 1 GWh of capacity”; “How does a 50 MW, 100 MWh battery degrade at two cycles a day?”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `p_mw` | Power | MW | number, 0 to 10000 | `100.0` |
| `e_mwh` | Energy (from the duration when empty) | MWh | number, from 0 |  |
| `hours` | Duration at full power | h | number, 0 to 2000 |  |
| `technology` | Technology |  | `lithium_ion`, `sodium_ion`, `flow`, `solid_state`, `lead_acid`, `pumped_hydro`, `compressed_air`, `thermal`, `hydrogen` | `"lithium_ion"` |
| `cycles_per_year` | Full cycles a year |  | number, 0 to 2000 | `365` |
| `depth_of_discharge` | Depth of discharge (operating window when empty) |  | number, 0.05 to 1 |  |
| `temperature_c` | Cell temperature | degC | number, -10 to 60 | `25.0` |
| `charge_price` | Price of the energy it charges with | GBP/MWh | number | `45.0` |
| `discount_percent` | Discount rate | % | number, 0 to 30 | `7.5` |

### `storage.battery_dispatch` Battery dispatch against prices

Schedule of charging, discharging and services that earns most from hourly prices, after losses and battery wear, by mixed-integer programme.

Runs on its own. Agent: Storage agent.

In words: “Optimise our battery dispatch against electricity market prices”; “Optimise a 50 MW, 200 MWh battery for a week with frequency response”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `battery` | Storage unit in the model (the inputs below when empty) |  | text |  |
| `p_mw` | Power | MW | number, from 0 | `100.0` |
| `e_mwh` | Energy | MWh | number, from 0 | `200.0` |
| `technology` | Technology |  | `lithium_ion`, `sodium_ion`, `flow`, `solid_state`, `lead_acid`, `pumped_hydro`, `compressed_air`, `thermal`, `hydrogen` | `"lithium_ion"` |
| `days` | Period | day | whole number, 1 to 31 | `7` |
| `start` | First day |  | text | `"2030-01-14"` |
| `prices` | Hourly prices, £/MWh (synthetic when empty) |  | list of number |  |
| `mean_price` | Mean of the synthetic prices | GBP/MWh | number, from 0 | `75.0` |
| `frequency_response` | Offer frequency response |  | yes or no | `false` |
| `response_price` | Payment for frequency response, per MW and hour | GBP/MWh | number, from 0 | `8.0` |
| `reserve` | Offer reserve |  | yes or no | `false` |
| `reserve_price` | Payment for reserve, per MW and hour | GBP/MWh | number, from 0 | `5.0` |
| `backup_mwh` | Energy kept for backup | MWh | number, from 0 | `0.0` |
| `max_cycles_per_day` | Most cycles in a day |  | number, 0 to 10 |  |
| `seed` | Synthetic price series |  | whole number, from 0 | `1` |

### `storage.applications` Storage for peak shaving, smoothing, congestion or backup

Smallest storage power in MW and energy in MWh that does the job, by linear programme over a synthetic year or outage.

Runs on its own. Agent: Storage agent.

In words: “Size a battery for peak shaving of a 20 MW site to 16 MW”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `application` | Purpose |  | `peak_shaving`, `smoothing`, `congestion_relief`, `backup` | `"peak_shaving"` |
| `load_mw` | Peak demand of the site or feeder | MW | number, from 0 | `20.0` |
| `limit_mw` | Limit to stay under (85 % of the peak when empty) | MW | number, from 0 |  |
| `wind_mw` | Smoothing: wind capacity | MW | number, from 0 | `50.0` |
| `ramp_percent` | Smoothing: largest change in an hour, share of capacity | % | number, 0 to 100 | `10.0` |
| `backup_hours` | Backup: time to cover | h | number, 0 to 200 | `4.0` |
| `critical_percent` | Backup: critical share of demand | % | number, 0 to 100 | `60.0` |
| `seed` | Synthetic series |  | whole number, from 0 | `1` |

### `storage.compare_technologies` Comparison of storage technologies

Levelised cost of storage of every technology in the catalogue for the same duty, and how it changes with duration.

Runs on its own. Agent: Storage agent.

In words: “Compare storage technologies for 100 MW and 8 hours”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `p_mw` | Power | MW | number, from 0 | `100.0` |
| `hours` | Duration | h | number, 0 to 2000 | `4.0` |
| `cycles_per_year` | Full cycles a year |  | number, 0 to 2000 | `300` |
| `charge_price` | Price of the energy it charges with | GBP/MWh | number | `45.0` |
| `discount_percent` | Discount rate | % | number, 0 to 30 | `7.5` |

### `storage.physical` Pumped hydro, compressed air and thermal stores

Energy, duration and efficiency of a bulk store from its physical size: water and head, air and pressure, or mass and temperature.

Runs on its own. Agent: Storage agent.

In words: “How much energy is in a pumped hydro scheme with 400 m head and 8 million m3?”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `kind` | Store |  | `pumped_hydro`, `compressed_air`, `thermal` | `"pumped_hydro"` |
| `p_mw` | Discharge power | MW | number, from 0 | `300.0` |
| `head_m` | Pumped hydro: head | m | number, 10 to 1500 | `350.0` |
| `volume_million_m3` | Pumped hydro: upper reservoir, million m³ |  | number, 0 to 1000 | `6.0` |
| `cavern_m3` | Compressed air: cavern volume | m3 | number, from 0 | `500000.0` |
| `p_low_bar` | Compressed air: lowest pressure | bar | number, from 1 | `45.0` |
| `p_high_bar` | Compressed air: highest pressure | bar | number, from 2 | `75.0` |
| `mass_t` | Thermal: mass of the store | t | number, from 0 | `20000.0` |
| `cold_c` | Thermal: cold temperature | degC | number | `290.0` |
| `hot_c` | Thermal: hot temperature | degC | number | `565.0` |
| `heat_capacity` | Thermal: specific heat, kJ/kg K (molten salt) |  | number, 0.3 to 5 | `1.53` |

## System

### `system.integrated` Integrated electricity and hydrogen network

Joint least-cost operation of power stations, storage, electrolysers, hydrogen stores and pipelines, followed by an AC power flow of the busiest hour and the hydraulics of the hydrogen network in every hour. A second run without hydrogen shows what the electrolysers change.

Runs on its own. Agent: Hydrogen agent.

In words: “Design an integrated electricity and hydrogen network for Scotland”; “Run the electricity and hydrogen system for the next 48 hours”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `hours` | Period | h | whole number, 6 to 168 | `48` |
| `start` | First day (sets season and weekday) |  | text | `"2030-01-14"` |
| `load_percent` | Demand level | % | number, 0 to 300 | `100.0` |
| `wind_percent` | Constant wind output (synthetic weather when empty) | % | number, 0 to 100 |  |
| `solar_percent` | Constant solar output (synthetic weather when empty) | % | number, 0 to 100 |  |
| `seed` | Synthetic weather series |  | whole number, from 0 | `1` |
| `region` | Network to study |  | `open_model`, `scotland` | `"open_model"` |
| `carbon_price` | Carbon price | GBP/tCO2e | number, 0 to 1000 | `60.0` |
| `p_supply_bar` | Pressure held at the main hydrogen store | bar | number, from 2 | `70.0` |

### `system.benchmarks` Engine benchmarks

Published test networks and hand-calculated examples run through the installed engines, with the difference and the tolerance of each value.

Runs on its own. Agent: Validation agent.

In words: “Run the engine benchmarks”; “Validate the solvers against the IEEE test networks”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `case` | Case, or all of them |  | text | `"all"` |

## Trading

### `trading.ppa` Power purchase agreement

Value and risk of a renewable contract against selling in the market: capture price, shape cost, volume risk and the distribution over many price futures.

Runs on its own. Agent: Trading agent.

In words: “Value a 10 year PPA for a 100 MW wind farm at £58/MWh”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `technology` | Output shape |  | `wind`, `solar`, `base_load` | `"wind"` |
| `p_max_mw` | Capacity | MW | number, from 0 | `100.0` |
| `price` | Contract price | GBP/MWh | number, from 0 | `58.0` |
| `years` | Term | year | whole number, 1 to 30 | `10` |
| `structure` | Structure: paid for what is produced, for a flat volume, or market price with a floor |  | `pay_as_produced`, `base_load`, `floor` | `"pay_as_produced"` |
| `base_load_percent` | Base-load volume, share of capacity | % | number, 0 to 100 | `35.0` |
| `volatility_percent` | Uncertainty of the yearly price | % | number, 0 to 100 | `22.0` |
| `discount_percent` | Discount rate | % | number, 0 to 30 | `7.0` |
| `seed` | Random series |  | whole number, from 0 | `1` |

### `trading.hedge` Hedge of a generation portfolio

Income of a wind portfolio with a share sold forward: mean, worst cases, the best share for a given aversion to risk, and exposure to price and volume.

Runs on its own. Agent: Trading agent.

In words: “What hedge ratio minimises the risk of a 300 MW wind portfolio?”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `p_max_mw` | Wind capacity in the portfolio | MW | number, from 0 | `300.0` |
| `forward_price` | Forward base-load price (the synthetic mean when empty) | GBP/MWh | number, from 0 |  |
| `risk_aversion` | Weight of the worst 5 % against the mean |  | number, 0 to 20 | `1.0` |
| `volatility_percent` | Uncertainty of the yearly price | % | number, 0 to 100 | `25.0` |
| `seed` | Random series |  | whole number, from 0 | `1` |

### `trading.procurement` Energy procurement

Cheapest mix of fixed price, price cap and market supply for a yearly volume that keeps the worst cases within a limit, by linear programme over price futures.

Runs on its own. Agent: Trading agent.

In words: “Plan gas procurement for 200 GWh a year with limited risk”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `commodity` | Commodity |  | `electricity`, `gas`, `hydrogen` | `"electricity"` |
| `volume_gwh` | Volume a year (energy) | MWh | number, from 0 | `200000.0` |
| `spot_price` | Expected market price | GBP/MWh | number, from 0 |  |
| `fixed_premium_percent` | Premium of a fixed price over the market | % | number, -20 to 100 | `6.0` |
| `max_worst_increase_percent` | Largest acceptable rise of the cost in the worst 5 % | % | number, 0 to 200 | `15.0` |
| `seed` | Random series |  | whole number, from 0 | `1` |

### `trading.position` Position and exposure

Open volume, mark to market, exposure to power, gas and carbon, and ten-day value at risk against a limit.

Runs on its own. Agent: Trading agent.

In words: “What is our open position and value at risk?”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `generation_gwh` | Expected generation in a year | MWh | number, from 0 | `900000.0` |
| `sold_forward_gwh` | Sold forward | MWh | number, from 0 | `500000.0` |
| `forward_sale_price` | Price of the forward sales | GBP/MWh | number, from 0 | `80.0` |
| `market_price` | Market price now | GBP/MWh | number, from 0 | `75.0` |
| `gas_share_percent` | Share of generation from gas | % | number, 0 to 100 | `30.0` |
| `gas_hedged_percent` | Share of gas bought forward | % | number, 0 to 100 | `50.0` |
| `gas_price` | Gas price now | GBP/MWh | number, from 0 | `33.0` |
| `limit_m` | Limit on value at risk, £m |  | number, from 0 | `25.0` |

### `trading.revenue` Expected market revenue

Revenue and margin of a plant over a synthetic year of hourly prices, by month.

Runs on its own. Agent: Trading agent.

In words: “What revenue does a 50 MW battery earn in the market in a year?”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `p_max_mw` | Capacity | MW | number, from 0 | `100.0` |
| `plant` | Plant |  | `wind`, `solar`, `gas`, `battery`, `nuclear` | `"wind"` |
| `battery_hours` | Battery duration | h | number, 0 to 12 | `2.0` |
| `gas_efficiency` | Gas plant efficiency |  | number, 0.2 to 0.7 | `0.55` |

## Transmission

### `transmission.corridor` Transmission losses and capability of a corridor

Losses, voltage drop, loading, reactive power and transfer limit of an AC line or cable, from the exact long-line equations.

Runs on its own. Agent: Transmission agent.

In words: “Calculate the transmission losses for 500 MW of electricity”; “Voltage drop on a 40 km 132 kV line carrying 80 MW”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `p_mw` | Power delivered | MW | number, 0 to 20000 | `500.0` |
| `v_kv` | Voltage | kV | number, 0.4 to 1200 | `400.0` |
| `length_km` | Length | km | number, 0 to 3000 | `100.0` |
| `construction` | Construction |  | `overhead`, `cable` | `"overhead"` |
| `line_type` | Conductor from the catalogue (chosen by voltage and current when empty) |  | text |  |
| `circuits` | Circuits (enough for the current when empty) |  | whole number, 1 to 12 |  |
| `power_factor` | Power factor at the far end |  | number, 0.5 to 1 | `0.98` |
| `load_factor` | Load factor over the year |  | number, 0 to 1 | `0.6` |
| `v_min_pu` | Lowest voltage at the far end | pu | number, 0.5 to 1.1 | `0.95` |

### `transmission.line_parameters` Line parameters from geometry

Positive-sequence resistance, reactance and capacitance of a transposed overhead line from conductor data, bundle and spacing.

Runs on its own. Agent: Transmission agent.

In words: “Calculate the impedance of a 400 kV line with a quad bundle”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `v_kv` | Voltage | kV | number, from 0 | `400.0` |
| `phase_spacing_m` | Mean distance between phases (GMD) | m | number, from 0.1 | `10.0` |
| `conductor_diameter_mm` | Conductor diameter | mm | number, 2 to 80 | `28.6` |
| `r_dc20_ohm_per_km` | DC resistance at 20 °C | ohm/km | number, from 0 | `0.0674` |
| `subconductors` | Conductors in the bundle |  | whole number, 1 to 8 | `4` |
| `bundle_spacing_m` | Bundle spacing | m | number, 0.05 to 1 | `0.5` |
| `temperature_c` | Conductor temperature | degC | number, -20 to 200 | `75.0` |
| `current_per_conductor_a` | Rating of one conductor | A | number, from 0 | `800.0` |

### `transmission.hvdc` HVDC compared with AC

Losses, charging and cost of an HVDC bipole against an AC line or cable, over a range of distance.

Runs on its own. Agent: Transmission agent.

In words: “Compare HVDC and AC for 1 GW over 250 km of subsea cable”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `p_mw` | Power delivered | MW | number, 0 to 12000 | `1000.0` |
| `length_km` | Length | km | number, 0 to 5000 | `250.0` |
| `construction` | Construction |  | `overhead`, `cable` | `"cable"` |
| `v_dc_kv` | DC voltage, pole to ground | kV | number, 50 to 1100 | `525.0` |
| `v_ac_kv` | Voltage of the AC alternative | kV | number, 50 to 1200 | `400.0` |
| `converter` | Converter |  | `vsc`, `lcc` | `"vsc"` |
| `r_ohm_per_km` | Resistance of one pole | ohm/km | number, from 0 | `0.0072` |
| `dc_cost_m_per_km` | HVDC route cost, £m per km (2.0 for cable, 0.9 overhead when empty) |  | number, from 0 |  |
| `ac_cost_m_per_km` | AC route cost of one circuit, £m per km (3.3 for cable, 1.5 overhead when empty) |  | number, from 0 |  |

### `transmission.connection_impact` Impact of a new connection

Solves the network before and after a change, intact and for each single outage, and reports what the change causes.

Needs a model. Agent: Transmission agent.

In words: “Model the impact of connecting a new industrial facility to the grid”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `load_percent` | Demand, share of peak | % | number, 0 to 300 | `100.0` |
| `wind_percent` | Wind output, share of capacity | % | number, 0 to 100 | `60.0` |
| `solar_percent` | Solar output, share of capacity | % | number, 0 to 100 | `0.0` |
| `storage_percent` | Storage discharge, share of rated power (negative charges) | % | number, -100 to 100 | `0.0` |
| `kind` | What is connected |  | `industrial_load`, `data_centre`, `generation`, `wind_farm`, `solar_farm`, `storage`, `electrolyser` | `"industrial_load"` |
| `p_mw` | Size | MW | number, 0 to 5000 | `100.0` |
| `bus` | Busbar (the strongest at a suitable voltage when empty) |  | text |  |
| `operations` | Other changes to study instead |  | list of object |  |
| `n_minus_1` | Also study single outages |  | yes or no | `true` |

### `transmission.transfer_capability` Transfer capability between two points

The added power that can flow from one point to another before a rating is exceeded, intact and after any single outage, from distribution factors, with an AC solution at the limit.

Needs a model. Agent: Transmission agent.

In words: “What is the transfer capability between two substations?”.

| Input | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `load_percent` | Demand, share of peak | % | number, 0 to 300 | `100.0` |
| `wind_percent` | Wind output, share of capacity | % | number, 0 to 100 | `60.0` |
| `solar_percent` | Solar output, share of capacity | % | number, 0 to 100 | `0.0` |
| `storage_percent` | Storage discharge, share of rated power (negative charges) | % | number, -100 to 100 | `0.0` |
| `source` | Sending substation or busbar (the one with most generation when empty) |  | text |  |
| `sink` | Receiving substation or busbar (the one with most demand when empty) |  | text |  |
| `n_minus_1` | Keep the network secure for single outages |  | yes or no | `true` |
