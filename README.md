# Sustainable_Project
The following is a repository for CS 4962 (Sustainable Computing) final project. It will create a map that combines biodiversity, carbon intensity, and existing infrastructure to find the "best" locations to create datacenters without destroying our enviorment.

## Datacenter assumptions

- Rated facility power: **100 MW**.
- Average load: **70%**, giving an average electricity draw of **70 MW**.
- Operating period: **8,760 hours per year** (a non-leap year).
- Annual electricity consumption: **70 MW × 8,760 h = 613,200 MWh**, or
  **613,200,000 kWh**.
- The 70 MW represents the entire facility's electricity draw; no additional
  power usage effectiveness (PUE) multiplier is applied.
- For the initial FABRIC operational biodiversity work, use **state-level**
  electricity generation emission rates. Multiply each pollutant's output rate
  (lb/MWh) by annual electricity consumption (MWh) to estimate annual emissions.
  Do not multiply the state's total annual emissions by electricity consumption.
- Use NOx and SO₂ rates from `data/raw/egrid/egrid2023_data_rev2.xlsx` (`ST23`).
  NH₃ comes from the draft `egrid2021-draft-nh3-emissions.xlsx` (2021 state data),
  so the initial estimate combines 2023 NOx/SO₂ with a 2021 NH₃ proxy. That draft
  has NH₃ descriptive headers but inconsistent PM2.5 field codes in its 2021
  state sheet; this source uncertainty must remain visible in derived outputs.
- State generation rates are a first approximation to the electricity supplying
  a site. Interstate electricity imports and exports are not modeled here.

These assumptions supersede the earlier zone-level OBI plan in
`docs/REQUIREMENTS.md` for this initial state-level implementation.
