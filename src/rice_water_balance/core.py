"""Daily root-zone water balance and irrigation advice for rice fields.

The model is deliberately small and dependency-free so it can run on a
gateway next to LoRa soil-moisture / water-level sensors:

* FAO-56 style root-zone depletion accounting (TAW, RAW = p * TAW,
  ETc = Kc * ET0), with rainfall and irrigation reducing depletion and
  any excess reported as drainage instead of being silently dropped.
* Optional assimilation of a volumetric soil-moisture sensor reading:
  the reading is converted to an observed depletion and blended with
  the modelled value, so a drifting model is pulled back to reality
  without one noisy sample taking over.
* Alternate Wetting and Drying (AWD) support for paddy fields: when a
  perforated-tube water level (cm relative to the soil surface) falls
  to the configured threshold, the advice is to refill to a shallow
  target depth instead of keeping the field permanently flooded.
* Forecast-aware advice: expected rain is credited before recommending
  an irrigation depth, and the recommendation is grossed up by the
  application efficiency and capped at a per-event maximum.

This is a planning aid with configurable parameters, not a substitute
for local agronomic advice: calibrate TAW, p, Kc and the AWD threshold
for your soil, variety and growth stage.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _require_finite(name: str, value: float) -> None:
    # Sensor gateways and JSON scenario files can both produce NaN or
    # Infinity (Python's json module accepts them by default). Range
    # checks alone let some of those through -- a NaN water level, for
    # example, compares false against the AWD threshold and silently
    # produced "wait" advice -- so reject non-finite values outright.
    # Booleans need an explicit check too: bool is an int subclass, so
    # a malformed JSON payload like {"et0_mm": true} would otherwise
    # be silently read as 1.0 mm, and {"water_level_cm": false} as a
    # tube level of exactly 0 cm. Strings get the same clean error
    # instead of a TypeError from math.isfinite.
    _require(
        isinstance(value, (int, float)) and not isinstance(value, bool),
        f"{name} must be a number",
    )
    _require(math.isfinite(value), f"{name} must be a finite number")


@dataclass(frozen=True)
class FieldConfig:
    """Static field / soil parameters.

    Attributes:
        total_available_water_mm: TAW, water held in the root zone
            between field capacity and wilting point, in mm.
        depletion_fraction: p in FAO-56 terms; irrigation is advised
            once depletion reaches RAW = p * TAW. Must be in (0, 1].
        initial_depletion_mm: depletion at the start of day one.
        application_efficiency: fraction of applied water that reaches
            the root zone, in (0, 1].
        max_irrigation_mm: largest gross depth advised per event.
        sensor_weight: weight of a soil-moisture observation when it is
            blended with the modelled depletion, in [0, 1].
        awd_threshold_cm: AWD re-irrigation trigger, as a negative
            water level below the soil surface (e.g. -15).
        awd_target_cm: water level to refill to under AWD (e.g. +5).
    """

    total_available_water_mm: float
    depletion_fraction: float = 0.2
    initial_depletion_mm: float = 0.0
    application_efficiency: float = 0.85
    max_irrigation_mm: float = 60.0
    sensor_weight: float = 0.7
    awd_threshold_cm: float = -15.0
    awd_target_cm: float = 5.0

    def __post_init__(self) -> None:
        for name in (
            "total_available_water_mm",
            "depletion_fraction",
            "initial_depletion_mm",
            "application_efficiency",
            "max_irrigation_mm",
            "sensor_weight",
            "awd_threshold_cm",
            "awd_target_cm",
        ):
            _require_finite(name, getattr(self, name))
        _require(self.total_available_water_mm > 0, "total_available_water_mm must be > 0")
        _require(0 < self.depletion_fraction <= 1, "depletion_fraction must be in (0, 1]")
        _require(
            0 <= self.initial_depletion_mm <= self.total_available_water_mm,
            "initial_depletion_mm must be within [0, TAW]",
        )
        _require(0 < self.application_efficiency <= 1, "application_efficiency must be in (0, 1]")
        _require(self.max_irrigation_mm > 0, "max_irrigation_mm must be > 0")
        _require(0 <= self.sensor_weight <= 1, "sensor_weight must be in [0, 1]")
        _require(self.awd_threshold_cm < 0, "awd_threshold_cm must be negative (below surface)")
        _require(self.awd_target_cm > 0, "awd_target_cm must be positive (above surface)")

    @property
    def readily_available_water_mm(self) -> float:
        """RAW: depletion level at which irrigation should be scheduled."""
        return self.depletion_fraction * self.total_available_water_mm


@dataclass(frozen=True)
class DayInput:
    """One day of weather / sensor inputs.

    Only ``et0_mm`` is required. ``soil_moisture_pct`` is volumetric
    water content in percent; when present, ``field_capacity_pct`` and
    ``wilting_point_pct`` must also be given so the reading can be
    mapped onto depletion. ``water_level_cm`` is the AWD tube reading
    relative to the soil surface (negative = below surface).
    ``forecast_rain_mm`` is rain expected before the next irrigation
    opportunity and is credited against the recommendation.
    """

    et0_mm: float
    crop_coefficient: float = 1.05
    rainfall_mm: float = 0.0
    irrigation_mm: float = 0.0
    forecast_rain_mm: float = 0.0
    soil_moisture_pct: float | None = None
    field_capacity_pct: float | None = None
    wilting_point_pct: float | None = None
    water_level_cm: float | None = None
    label: str = ""

    def __post_init__(self) -> None:
        for name in (
            "et0_mm",
            "crop_coefficient",
            "rainfall_mm",
            "irrigation_mm",
            "forecast_rain_mm",
            "soil_moisture_pct",
            "field_capacity_pct",
            "wilting_point_pct",
            "water_level_cm",
        ):
            value = getattr(self, name)
            if value is not None:
                _require_finite(name, value)
        for name in ("et0_mm", "rainfall_mm", "irrigation_mm", "forecast_rain_mm"):
            _require(getattr(self, name) >= 0, f"{name} must be >= 0")
        _require(self.crop_coefficient > 0, "crop_coefficient must be > 0")
        if self.soil_moisture_pct is not None:
            _require(
                self.field_capacity_pct is not None and self.wilting_point_pct is not None,
                "field_capacity_pct and wilting_point_pct are required with soil_moisture_pct",
            )
            _require(
                self.field_capacity_pct > self.wilting_point_pct >= 0,
                "field_capacity_pct must exceed wilting_point_pct (>= 0)",
            )
            _require(0 <= self.soil_moisture_pct <= 100, "soil_moisture_pct must be in [0, 100]")


@dataclass(frozen=True)
class DayResult:
    label: str
    etc_mm: float
    depletion_start_mm: float
    depletion_end_mm: float
    drainage_mm: float
    sensor_depletion_mm: float | None
    stress: bool
    irrigate: bool
    recommended_mm: float
    reason: str


@dataclass
class Simulation:
    days: list[DayResult] = field(default_factory=list)

    @property
    def total_etc_mm(self) -> float:
        return sum(d.etc_mm for d in self.days)

    @property
    def total_drainage_mm(self) -> float:
        return sum(d.drainage_mm for d in self.days)

    @property
    def irrigation_events(self) -> int:
        return sum(1 for d in self.days if d.irrigate)


def observed_depletion_mm(config: FieldConfig, day: DayInput) -> float | None:
    """Map a soil-moisture reading to root-zone depletion in mm."""
    if day.soil_moisture_pct is None:
        return None
    span = day.field_capacity_pct - day.wilting_point_pct
    fraction_depleted = (day.field_capacity_pct - day.soil_moisture_pct) / span
    fraction_depleted = min(1.0, max(0.0, fraction_depleted))
    return fraction_depleted * config.total_available_water_mm


def simulate(config: FieldConfig, days: list[DayInput]) -> Simulation:
    """Run the daily balance and produce per-day irrigation advice."""
    depletion = config.initial_depletion_mm
    result = Simulation()

    for index, day in enumerate(days):
        start = depletion
        etc = day.et0_mm * day.crop_coefficient

        # Water in vs. crop use; excess over a full profile drains away.
        depletion += etc - day.rainfall_mm - day.irrigation_mm
        drainage = 0.0
        if depletion < 0:
            drainage = -depletion
            depletion = 0.0
        depletion = min(depletion, config.total_available_water_mm)

        # Pull the model toward the sensor, if one reported today.
        sensor = observed_depletion_mm(config, day)
        if sensor is not None:
            w = config.sensor_weight
            depletion = (1 - w) * depletion + w * sensor

        stress = depletion > config.readily_available_water_mm
        irrigate, recommended, reason = _advise(config, day, depletion)

        result.days.append(
            DayResult(
                label=day.label or f"day-{index + 1}",
                etc_mm=round(etc, 3),
                depletion_start_mm=round(start, 3),
                depletion_end_mm=round(depletion, 3),
                drainage_mm=round(drainage, 3),
                sensor_depletion_mm=None if sensor is None else round(sensor, 3),
                stress=stress,
                irrigate=irrigate,
                recommended_mm=round(recommended, 3),
                reason=reason,
            )
        )
    return result


def _advise(config: FieldConfig, day: DayInput, depletion: float) -> tuple[bool, float, str]:
    # AWD tube reading takes precedence on flooded paddy fields: it is a
    # direct observation of the water table the roots actually see.
    if day.water_level_cm is not None:
        if day.water_level_cm <= config.awd_threshold_cm:
            refill_mm = (config.awd_target_cm - day.water_level_cm) * 10.0
            # Forecast rain raises the tube level just as irrigation
            # does, so credit it against the refill (as the depletion
            # branch below does) instead of recommending the full
            # refill on top of expected rain.
            net_refill_mm = refill_mm - min(day.forecast_rain_mm, refill_mm)
            if net_refill_mm <= 0:
                return False, 0.0, (
                    f"AWD: water level {day.water_level_cm:g} cm reached threshold "
                    f"{config.awd_threshold_cm:g} cm, but forecast rain "
                    f"{day.forecast_rain_mm:g} mm covers the refill toward "
                    f"+{config.awd_target_cm:g} cm"
                )
            gross = min(
                config.max_irrigation_mm,
                net_refill_mm / config.application_efficiency,
            )
            return True, gross, (
                f"AWD: water level {day.water_level_cm:g} cm reached threshold "
                f"{config.awd_threshold_cm:g} cm; refill toward +{config.awd_target_cm:g} cm"
                + (
                    f" after {day.forecast_rain_mm:g} mm forecast rain"
                    if day.forecast_rain_mm > 0
                    else ""
                )
            )
        return False, 0.0, (
            f"AWD: water level {day.water_level_cm:g} cm still above threshold "
            f"{config.awd_threshold_cm:g} cm; let the field dry down"
        )

    raw = config.readily_available_water_mm
    if depletion < raw:
        return False, 0.0, f"depletion {depletion:.1f} mm below RAW {raw:.1f} mm"

    # Credit forecast rain (only the part that can actually be stored).
    net_need = depletion - min(day.forecast_rain_mm, depletion)
    if net_need <= 0:
        return False, 0.0, "forecast rain covers the current depletion"

    gross = min(config.max_irrigation_mm, net_need / config.application_efficiency)
    return True, gross, (
        f"depletion {depletion:.1f} mm at/above RAW {raw:.1f} mm; "
        f"net need {net_need:.1f} mm after forecast rain"
    )
