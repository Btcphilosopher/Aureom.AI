# 5. Energy-system data model

An `EnergySystem` is a set of components in a flat dictionary by identifier, plus settings (frequency, base MVA, currency).
Every component has `id`, `kind`, `name`, `status`, `location`, `provenance`, `assumed` (field → reason) and `protection`.

| Kind | Connects to | Main quantities |
|---|---|---|
| `substation` | – | region |
| `bus` | substation | nominal kV, voltage limits, AC or DC |
| `line` | two buses | length, r, x, c per km, rating, circuits, overhead or cable, zero sequence |
| `transformer` | two buses | MVA, vk, vkr, tap range and position |
| `hvdc_link` | two buses, or one bus and an external market | MW each way, converter and cable losses, technology |
| `switch` | bus and line | state, rated and breaking current |
| `shunt` | bus | Mvar, steps |
| `external_grid` | bus | voltage, fault level, import and export limits |
| `generator` | bus | technology, MW, minimum, efficiency, fuel, ramp, up and down times, start cost, Mvar limits, inertia |
| `wind_farm` | bus | turbine, number, layout, hub height, site wind |
| `solar_farm` | bus | DC and AC MW, tilt, azimuth, losses |
| `storage` | bus | **charge MW, discharge MW and MWh as separate required fields**, efficiency, limits, degradation |
| `electrolyser` | bus, hydrogen node | MW, kWh/kg, minimum load, pressure, stack life |
| `hydrogen_node` | – | pressure limits, demand |
| `hydrogen_store` | hydrogen node | kg, pressure, technology |
| `hydrogen_pipeline` | two hydrogen nodes | length, diameter, roughness, pressure limit |
| `load` | bus | MW, Mvar, sector, flexible share, growth |
| `distribution_network` | bus | feeders, transformers, customers, phase allocation |

**Operations** are the only way to change a system: `add`, `update`, `remove`. A set is applied to a copy, validated as a
whole, and either becomes the next version or changes nothing.

**Internal units**: MW, Mvar, MVA, MWh, kV, kA, km, ohm, bar (absolute), kg, °C, hours, tCO2e, and pounds sterling in the
price base stated by the study.

**Maturity** belongs to a version, not to a model: conceptual → preliminary → simulated → validated → independently
reviewed → operationally approved → certified. A run that passes its checks can reach `simulated` and no further. Later
levels need named people, a reviewer other than the author, and for certification an external certificate reference. A new
version starts again.
