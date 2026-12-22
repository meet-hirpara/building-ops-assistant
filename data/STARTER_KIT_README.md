# GIFT City Ops Assistant: starter kit

| File | What it holds |
| --- | --- |
| `buildings.json` | 4 buildings: type, size, facility manager and the teams for work orders |
| `readings.csv` | Hourly sensor readings for 7 to 13 December 2026 (IST): 4 buildings, 4 metrics, 2,688 rows |
| `sops/*.md` | 4 standard operating procedures with thresholds and actions |
| `sample_queries.md` | 10 queries to run against your service |

Metrics in `readings.csv`:

| metric | unit | meaning |
| --- | --- | --- |
| `energy_kwh` | kWh per hour | electricity use |
| `water_kl` | kilolitres per hour | water flow |
| `chw_supply_temp_c` | °C | chilled-water supply temperature |
| `pm25_ugm3` | µg/m³ | indoor PM2.5 |

All data is synthetic. Treat these files as read-only inputs. You can load them into any store you like.
