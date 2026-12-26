# rice-water-balance

A small, dependency-free Python library that turns daily weather and
sensor readings into an irrigation decision for a rice field: **irrigate
now (and how many mm), or wait — and why.**

It combines three things that are usually kept in separate spreadsheets:

1. **FAO-56 root-zone water balance** — depletion accounting with
   `ETc = Kc × ET0`, total available water (TAW) and readily available
   water (`RAW = p × TAW`). Rain and irrigation reduce depletion;
   anything the profile cannot store is reported as drainage instead
   of disappearing from the books.
2. **Alternate Wetting and Drying (AWD)** — for paddy fields with a
   perforated observation tube. When the water level falls to the
   configured threshold (default −15 cm below the surface), the advice
   is to refill to a shallow target (+5 cm) rather than keep the field
   permanently flooded, which is where AWD saves water.
3. **Soil-moisture sensor assimilation** — a volumetric moisture
   reading (e.g. from a LoRa probe) is mapped to an observed depletion
   via field capacity / wilting point and blended with the modelled
   value (default weight 0.7), so model drift is corrected without one
   noisy sample taking over.

Forecast rain is credited before a depth is recommended, the
recommendation is grossed up by application efficiency, and it is
capped at a per-event maximum. Every day's result carries a plain
reason string, so the advice can be shown to a farmer or logged next
to the sensor data that produced it.

## Install

```bash
pip install -e .          # from a clone of this repo
```

Requires Python ≥ 3.10. No third-party dependencies — it runs fine on
a field gateway or a Raspberry Pi next to the sensor network.

## Quick start

```python
from rice_water_balance import DayInput, FieldConfig, simulate

field = FieldConfig(
    total_available_water_mm=90,   # TAW for this soil / root depth
    depletion_fraction=0.2,        # irrigate at RAW = 18 mm depletion
    application_efficiency=0.85,
)

days = [
    DayInput(label="2026-07-01", et0_mm=5.1, water_level_cm=-4),
    DayInput(label="2026-07-02", et0_mm=5.4, water_level_cm=-7),
    DayInput(label="2026-07-03", et0_mm=5.6, water_level_cm=-16),  # AWD trigger
    DayInput(label="2026-07-04", et0_mm=5.0, soil_moisture_pct=31,
             field_capacity_pct=38, wilting_point_pct=18,
             forecast_rain_mm=4),
]

result = simulate(field, days)
for day in result.days:
    print(day.label, day.depletion_end_mm, day.irrigate,
          day.recommended_mm, "-", day.reason)
```

## Command line

Scenarios can also be described as JSON and run directly — handy for
replaying a season of logged sensor data:

```bash
python -m rice_water_balance examples/rice_field.json
```

```
day             ETc   depl.  drain  advice
2026-07-01     5.36   11.36   0.00  wait — AWD: water level -4 cm still above threshold -15 cm; let the field dry down
...
2026-07-05     6.09   34.45   0.00  IRRIGATE 60.0 mm — AWD: water level -16 cm reached threshold -15 cm; refill toward +5 cm
```

## Inputs per day

| Field | Meaning |
|---|---|
| `et0_mm` | Reference evapotranspiration for the day (required) |
| `crop_coefficient` | Kc for the growth stage (default 1.05) |
| `rainfall_mm`, `irrigation_mm` | Water actually received/applied |
| `forecast_rain_mm` | Rain expected before the next irrigation chance; credited against the recommendation |
| `soil_moisture_pct` | Volumetric water content from a probe; needs `field_capacity_pct` and `wilting_point_pct` |
| `water_level_cm` | AWD tube level relative to the soil surface (negative = below) |

## Caveats

This is a planning aid, not agronomic advice. TAW, `p`, Kc and the AWD
threshold must be calibrated for your soil, variety and growth stage —
in particular, most AWD guidance keeps the field flooded around
flowering. ET0 quality dominates the result; a weather-station or
Penman–Monteith estimate beats a guess.

## Tests

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```

## License

MIT — see [LICENSE](LICENSE).

Built by Amirhossein, working on IoT for smart cities and smart
agriculture (LoRa sensor networks, GIS, Python/TypeScript).
