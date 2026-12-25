<!-- Written by `genii-energy reference`. Change the code, not this page. -->

# Components

A model is a set of these components. They are changed only by the operations `add`, `update` and `remove`.

## `substation`

A site that holds busbars, transformers and connections.

| Field | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `region` | Region |  | text |  |

## `bus`

A busbar or an electrical node.

| Field | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `substation` | Substation |  | text |  |
| `v_nom_kv` | Nominal voltage | kV | number, 0 to 1500 | required |
| `v_min_pu` | Lowest voltage | pu | number, 0 to 1.5 | `0.95` |
| `v_max_pu` | Highest voltage | pu | number, 0 to 1.5 | `1.05` |
| `current` | Current |  | `ac`, `dc` | `"ac"` |
| `switchgear` | Switchgear |  | text |  |
| `fault_rating_ka` | Switchgear fault rating | kA | number, from 0 |  |

## `line`

An overhead line or cable between two busbars, with one or more circuits.

| Field | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `bus_from` | Bus From |  | text | required |
| `bus_to` | Bus To |  | text | required |
| `length_km` | Length | km | number, 0 to 3000 | required |
| `construction` | Construction |  | `overhead`, `cable` | `"overhead"` |
| `line_type` | Line Type |  | text |  |
| `r_ohm_per_km` | Resistance | ohm/km | number, from 0 | required |
| `x_ohm_per_km` | Reactance | ohm/km | number, from 0 | required |
| `c_nf_per_km` | Capacitance | nF/km | number, from 0 | `0.0` |
| `r0_ohm_per_km` | Zero-sequence resistance | ohm/km | number, from 0 |  |
| `x0_ohm_per_km` | Zero-sequence reactance | ohm/km | number, from 0 |  |
| `c0_nf_per_km` | Zero-sequence capacitance | nF/km | number, from 0 |  |
| `max_i_ka` | Thermal rating per circuit | kA | number, from 0 | required |
| `circuits` | Circuits |  | whole number, 1 to 8 | `1` |
| `transfer_limit_mw` | Transfer limit for security or stability | MW | number, from 0 |  |

## `transformer`

A transformer between two voltages, with tap changer when it has one.

| Field | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `bus_hv` | Bus Hv |  | text | required |
| `bus_lv` | Bus Lv |  | text | required |
| `sn_mva` | Rated power | MVA | number, from 0 | required |
| `vk_percent` | Short-circuit voltage | % | number, 0 to 100 | required |
| `vkr_percent` | Resistive part of the short-circuit voltage | % | number, 0 to 50 | required |
| `pfe_kw` | No-load loss | kW | number, from 0 | `0.0` |
| `i0_percent` | No-load current | % | number, from 0 | `0.0` |
| `tap_pos` | Tap position |  | whole number | `0` |
| `tap_min` | Lowest tap |  | whole number | `-8` |
| `tap_max` | Highest tap |  | whole number | `8` |
| `tap_step_percent` | Tap step | % | number, 0 to 10 | `1.25` |
| `vector_group` | Vector Group |  | text | `"YNd11"` |
| `units` | Units in parallel |  | whole number, 1 to 12 | `1` |
| `regulates_lv` | On-load tap changer holds the low-voltage side |  | yes or no | `true` |
| `v_target_pu` | Voltage held by the tap changer | pu | number, 0.8 to 1.2 | `1.0` |

## `hvdc_link`

A direct-current link between two busbars, or from a busbar to a market abroad.

| Field | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `bus_from` | Bus From |  | text | required |
| `bus_to` | Bus To |  | text |  |
| `market` | Market |  | text |  |
| `p_max_mw` | Capacity | MW | number, from 0 | required |
| `p_mw` | Scheduled flow into bus_from (import positive) | MW | number | `0.0` |
| `converter` | Converter |  | `vsc`, `lcc` | `"vsc"` |
| `converter_loss_percent` | Loss in each converter station | % | number, 0 to 10 | `1.0` |
| `v_dc_kv` | DC voltage, pole to ground | kV | number, from 0 | `320.0` |
| `length_km` | Route length | km | number, from 0 | `100.0` |
| `r_ohm_per_km` | Resistance of one pole | ohm/km | number, from 0 | `0.012` |
| `market_price_gbp_per_mwh` | Price at the far end | GBP/MWh | number | `70.0` |

## `switch`

A circuit breaker or disconnector.

| Field | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `bus` | Bus |  | text | required |
| `line` | Line |  | text | required |
| `type` | Type |  | `circuit_breaker`, `disconnector`, `load_break_switch` | `"circuit_breaker"` |
| `closed` | Closed |  | yes or no | `true` |
| `rated_ka` | Rated current | kA | number, from 0 |  |
| `breaking_ka` | Breaking current | kA | number, from 0 |  |

## `shunt`

A capacitor bank or reactor.

| Field | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `bus` | Bus |  | text | required |
| `q_mvar` | Reactive power at nominal voltage (positive supplies the network) | Mvar | number | required |
| `steps` | Steps in service |  | whole number, from 0 | `1` |

## `external_grid`

The network beyond the model. It holds voltage and frequency and has a limit in each direction.

| Field | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `bus` | Bus |  | text | required |
| `vm_pu` | Voltage | pu | number, 0.8 to 1.2 | `1.0` |
| `s_sc_max_mva` | Highest fault level | MVA | number, from 0 | `20000.0` |
| `s_sc_min_mva` | Lowest fault level | MVA | number, from 0 | `10000.0` |
| `rx_max` | R/X of the source |  | number, from 0 | `0.1` |
| `import_max_mw` | Import limit | MW | number, from 0 | `1000.0` |
| `export_max_mw` | Export limit | MW | number, from 0 | `1000.0` |
| `price_gbp_per_mwh` | Price of imported energy | GBP/MWh | number | `75.0` |

## `generator`

A dispatchable or nuclear unit.

| Field | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `bus` | Bus |  | text | required |
| `technology` | Technology |  | `csp`, `hydro`, `tidal`, `wave`, `geothermal`, `biomass`, `nuclear`, `ccgt`, `ocgt`, `coal`, `chp`, `waste_to_energy` … | required |
| `p_max_mw` | Installed capacity | MW | number, from 0 | required |
| `p_min_mw` | Minimum stable generation | MW | number, from 0 | `0.0` |
| `p_mw` | Output set for single studies | MW | number, from 0 |  |
| `efficiency` | Efficiency at rated output (net calorific value) |  | number, 0 to 1 | `0.4` |
| `ramp_mw_per_h` | Ramp in one hour | MW | number, from 0 | required |
| `min_up_h` | Minimum up time, hours |  | whole number, from 0 | `0` |
| `min_down_h` | Minimum down time, hours |  | whole number, from 0 | `0` |
| `start_cost_gbp` | Cost of a start | GBP | number, from 0 | `0.0` |
| `start_hours` | Time to start | h | number, from 0 | `0.0` |
| `availability` | Availability |  | number, 0 to 1 | `0.9` |
| `outages` | Outages |  | list of list of value |  |
| `fuel` | Fuel |  | text | `"none"` |
| `fuel_price_gbp_per_mwh` | Fuel price, if not the catalogue price | GBP/MWh | number |  |
| `variable_opex_gbp_per_mwh` | Variable operating cost | GBP/MWh | number, from 0 | `0.0` |
| `vm_pu` | Voltage set point | pu | number, 0.8 to 1.2 | `1.0` |
| `voltage_control` | Voltage Control |  | yes or no | `true` |
| `condenser` | Synchronous condenser: turns at zero output to supply reactive power, inertia and fault current |  | yes or no | `false` |
| `q_min_mvar` | Lowest reactive power | Mvar | number |  |
| `q_max_mvar` | Highest reactive power | Mvar | number |  |
| `inertia_h_s` | Inertia constant on the machine rating | s | number, 0 to 20 | `0.0` |
| `xdss_pu` | Subtransient reactance | pu | number, from 0 | `0.2` |
| `xd_transient_pu` | Transient reactance | pu | number, from 0 | `0.3` |
| `power_factor` | Rated power factor |  | number, 0 to 1 | `0.9` |

## `wind_farm`

Turbines of one type that share a connection.

| Field | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `bus` | Bus |  | text | required |
| `offshore` | Offshore |  | yes or no | `false` |
| `p_max_mw` | Installed capacity | MW | number, from 0 | required |
| `p_mw` | Output set for single studies | MW | number, from 0 |  |
| `turbine` | Turbine |  | text | `"onshore_5"` |
| `turbines` | Number of turbines |  | whole number, 1 to 5000 | required |
| `spacing_d` | Spacing in rotor diameters |  | number, 2 to 20 | `7.0` |
| `mean_wind_ms` | Mean wind at hub height | m/s | number, 0 to 20 | `8.0` |
| `weibull_k` | Weibull shape |  | number, 0.8 to 5 | `2.1` |
| `availability` | Availability |  | number, 0 to 1 | `0.96` |
| `electrical_loss` | Collection losses |  | number, 0 to 0.3 | `0.03` |
| `export_limit_mw` | Export limit | MW | number, from 0 |  |
| `power_factor` | Power factor at the connection |  | number, 0 to 1 | `1.0` |

## `solar_farm`

Panels and inverters that share a connection.

| Field | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `bus` | Bus |  | text | required |
| `p_ac_mw` | Inverter capacity | MW | number, from 0 | required |
| `p_dc_mw` | Module capacity | MW | number, from 0 | required |
| `p_mw` | Output set for single studies | MW | number, from 0 |  |
| `tilt_deg` | Tilt | deg | number, 0 to 90 | `30.0` |
| `azimuth_deg` | Azimuth, clockwise from north | deg | number, 0 to 360 | `180.0` |
| `tracking` | Tracking |  | yes or no | `false` |
| `temperature_coefficient` | Power change per degree |  | number, -0.02 to 0 | `-0.0035` |
| `inverter_efficiency` | Inverter efficiency |  | number, 0 to 1 | `0.97` |
| `system_loss` | Soiling, mismatch, shading and wiring losses |  | number, 0 to 0.6 | `0.1` |
| `degradation_per_year` | Degradation a year |  | number, 0 to 0.1 | `0.005` |
| `export_limit_mw` | Export limit | MW | number, from 0 |  |
| `power_factor` | Power factor at the connection |  | number, 0 to 1 | `1.0` |

## `storage`

A battery, pumped storage or other electrical store. Power and energy are separate quantities.

| Field | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `bus` | Bus |  | text | required |
| `technology` | Technology |  | `lithium_ion`, `sodium_ion`, `flow`, `solid_state`, `lead_acid`, `pumped_hydro`, `compressed_air`, `thermal`, `hydrogen` | `"lithium_ion"` |
| `p_discharge_mw` | Discharge power | MW | number, from 0 | required |
| `p_charge_mw` | Charge power | MW | number, from 0 | required |
| `e_mwh` | Energy capacity | MWh | number, from 0 | required |
| `p_mw` | Output set for single studies (charging negative) | MW | number |  |
| `charge_efficiency` | Charge efficiency |  | number, 0 to 1 | `0.94` |
| `discharge_efficiency` | Discharge efficiency |  | number, 0 to 1 | `0.94` |
| `soc_min` | Lowest state of charge |  | number, 0 to 1 | `0.05` |
| `soc_max` | Highest state of charge |  | number, 0 to 1 | `0.95` |
| `soc_initial` | State of charge at the start |  | number, 0 to 1 | `0.5` |
| `self_discharge_per_day` | Self-discharge a day |  | number, 0 to 0.5 | `0.001` |
| `auxiliary_mw` | Auxiliary load | MW | number, from 0 | `0.0` |
| `grid_forming` | Grid-forming inverter |  | yes or no | `false` |
| `power_factor` | Rated power factor |  | number, 0 to 1 | `0.95` |

## `hydrogen_node`

A point of a hydrogen network, with its demand.

| Field | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `demand_kg_per_h` | Hydrogen demand | kg/h | number, from 0 | `0.0` |
| `p_min_bar` | Lowest pressure | bar | number, from 0 | `20.0` |
| `p_max_bar` | Highest pressure | bar | number, from 0 | `80.0` |
| `use` | Use |  | text |  |

## `electrolyser`

Turns electricity into hydrogen.

| Field | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `bus` | Bus |  | text | required |
| `node` | Node |  | text |  |
| `technology` | Technology |  | `pem`, `alkaline`, `soec` | `"pem"` |
| `p_max_mw` | Rated electrical input | MW | number, from 0 | required |
| `p_mw` | Input set for single studies | MW | number, from 0 |  |
| `kwh_per_kg` | System consumption at rated load | kWh/kg | number, 33.49 to 100 | `53.0` |
| `min_load` | Minimum load, share of rated |  | number, 0 to 1 | `0.1` |
| `pressure_bar` | Outlet pressure | bar | number, from 0 | `30.0` |
| `water_l_per_kg` | Water, litres per kg |  | number, from 8.9 | `12.0` |
| `availability` | Availability |  | number, 0 to 1 | `0.96` |

## `hydrogen_store`

Tanks, a cavern or another store of hydrogen.

| Field | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `node` | Node |  | text | required |
| `technology` | Technology |  | `tank`, `salt_cavern`, `linepack`, `liquid` | `"tank"` |
| `capacity_kg` | Working capacity | kg | number, from 0 | required |
| `p_max_bar` | Highest pressure | bar | number, from 0 | `200.0` |
| `p_min_bar` | Lowest pressure | bar | number, from 0 | `20.0` |
| `level_initial` | Level at the start |  | number, 0 to 1 | `0.5` |
| `max_rate_kg_per_h` | Largest injection or withdrawal | kg/h | number, from 0 |  |

## `hydrogen_pipeline`

A pipeline between two hydrogen nodes.

| Field | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `node_from` | Node From |  | text | required |
| `node_to` | Node To |  | text | required |
| `length_km` | Length | km | number, from 0 | required |
| `diameter_mm` | Inner diameter | mm | number, from 10 | required |
| `roughness_mm` | Roughness | mm | number, from 0 | `0.02` |
| `p_max_bar` | Design pressure | bar | number, from 0 | `80.0` |

## `load`

Demand at a busbar.

| Field | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `bus` | Bus |  | text | required |
| `p_mw` | Peak demand | MW | number, from 0 | required |
| `q_mvar` | Reactive demand at peak | Mvar | number |  |
| `power_factor` | Power factor when reactive demand is not given |  | number, 0 to 1 | `0.97` |
| `sector` | Sector |  | `residential`, `commercial`, `industrial`, `data_centre`, `ev_charging`, `heating`, `hydrogen`, `mixed`, `railway` | `"mixed"` |
| `industry` | Industry |  | text |  |
| `load_factor` | Mean over peak |  | number, 0 to 1 | `0.6` |
| `flexible_share` | Share that can move or stop |  | number, 0 to 1 | `0.0` |
| `growth_per_year` | Growth a year |  | number, -0.2 to 0.5 | `0.0` |

## `distribution_network`

The feeders and customers below a busbar, as one component with its own three-phase model.

| Field | Meaning | Unit | Values | Default |
|---|---|---|---|---|
| `bus` | Bus |  | text | required |
| `p_peak_mw` | Peak demand | MW | number, from 0 | required |
| `v_primary_kv` | Feeder voltage | kV | number, from 0 | `11.0` |
| `v_low_kv` | Low voltage | kV | number, from 0 | `0.4` |
| `primary_substations` | Primary substations, all alike |  | whole number, 1 to 200 | `1` |
| `primary_mva` | Capacity of each primary substation | MVA | number, from 0 | `48.0` |
| `feeders` | Feeders from each primary substation |  | whole number, 1 to 60 | `6` |
| `feeder_length_km` | Feeder length | km | number, 0 to 80 | `4.0` |
| `substations_per_feeder` | Secondary substations on a feeder |  | whole number, 1 to 40 | `8` |
| `feeder_type` | Feeder Type |  | text | `"cable_11_300"` |
| `transformer_kva` | Secondary transformer rating | kVA | number, from 0 | `500.0` |
| `lv_type` | Lv Type |  | text | `"cable_04_185"` |
| `lv_length_m` | Low-voltage feeder length | m | number, 0 to 2000 | `200.0` |
| `customers` | Customers |  | whole number, from 1 | `20000` |
| `power_factor` | Power factor |  | number, 0 to 1 | `0.97` |
| `load_factor` | Mean over peak |  | number, 0 to 1 | `0.55` |
| `phase_split` | Share of single-phase load on each phase |  | list of value | `[0.36, 0.33, 0.31]` |
| `pv_mw` | Embedded solar | MW | number, from 0 | `0.0` |
| `ev_chargers` | Electric vehicle chargers |  | whole number, from 0 | `0` |
| `battery_mw` | Local battery power | MW | number, from 0 | `0.0` |
| `battery_mwh` | Local battery energy | MWh | number, from 0 | `0.0` |

## Reference systems

All synthetic.

| Name | System | Contents |
|---|---|---|
| `british_region` | Demonstration region | Five substations, 1,000 MW of peak demand, wind, solar, nuclear, gas, storage and hydrogen |
| `great_britain` | Great Britain, simplified | Eleven zones at 400 kV with interconnectors, for national studies |
| `scotland` | Scotland, electricity and hydrogen | Wind, electrolysers, pipelines and storage in one model |
| `network_132kv` | 132 kV network | A grid supply point, a ring and five towns |
