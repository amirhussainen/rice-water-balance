import io
import json
import math
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

from rice_water_balance import DayInput, FieldConfig, observed_depletion_mm, simulate
from rice_water_balance.__main__ import main as cli_main


def config(**overrides):
    base = dict(total_available_water_mm=100.0, depletion_fraction=0.2)
    base.update(overrides)
    return FieldConfig(**base)


class BalanceTests(unittest.TestCase):
    def test_etc_accumulates_depletion(self):
        result = simulate(config(), [DayInput(et0_mm=5.0, crop_coefficient=1.2)])
        self.assertAlmostEqual(result.days[0].etc_mm, 6.0)
        self.assertAlmostEqual(result.days[0].depletion_end_mm, 6.0)
        self.assertFalse(result.days[0].irrigate)

    def test_rain_and_irrigation_reduce_depletion(self):
        days = [
            DayInput(et0_mm=10.0, crop_coefficient=1.0),
            DayInput(et0_mm=0.0, rainfall_mm=4.0, irrigation_mm=3.0),
        ]
        result = simulate(config(), days)
        self.assertAlmostEqual(result.days[1].depletion_end_mm, 3.0)

    def test_excess_water_is_drainage_not_negative_depletion(self):
        result = simulate(config(), [DayInput(et0_mm=1.0, rainfall_mm=30.0)])
        self.assertEqual(result.days[0].depletion_end_mm, 0.0)
        self.assertAlmostEqual(result.days[0].drainage_mm, 30.0 - 1.05)

    def test_depletion_capped_at_taw(self):
        result = simulate(config(), [DayInput(et0_mm=500.0)])
        self.assertEqual(result.days[0].depletion_end_mm, 100.0)
        self.assertTrue(result.days[0].stress)


class AdviceTests(unittest.TestCase):
    def test_irrigates_at_raw_grossed_up_by_efficiency(self):
        cfg = config(application_efficiency=0.8)
        result = simulate(cfg, [DayInput(et0_mm=20.0, crop_coefficient=1.0)])
        day = result.days[0]
        self.assertTrue(day.irrigate)
        self.assertAlmostEqual(day.recommended_mm, 25.0)  # 20 / 0.8

    def test_forecast_rain_is_credited(self):
        cfg = config(application_efficiency=1.0)
        result = simulate(cfg, [DayInput(et0_mm=30.0, crop_coefficient=1.0, forecast_rain_mm=12.0)])
        self.assertAlmostEqual(result.days[0].recommended_mm, 18.0)

    def test_forecast_rain_covering_depletion_defers_irrigation(self):
        result = simulate(config(), [DayInput(et0_mm=25.0, crop_coefficient=1.0, forecast_rain_mm=40.0)])
        self.assertFalse(result.days[0].irrigate)

    def test_recommendation_capped_per_event(self):
        cfg = config(max_irrigation_mm=30.0)
        result = simulate(cfg, [DayInput(et0_mm=90.0, crop_coefficient=1.0)])
        self.assertEqual(result.days[0].recommended_mm, 30.0)

    def test_awd_threshold_triggers_refill(self):
        cfg = config(application_efficiency=1.0, max_irrigation_mm=500.0)
        result = simulate(cfg, [DayInput(et0_mm=5.0, water_level_cm=-15.0)])
        day = result.days[0]
        self.assertTrue(day.irrigate)
        self.assertAlmostEqual(day.recommended_mm, 200.0)  # (-15 -> +5 cm) = 200 mm
        self.assertIn("AWD", day.reason)

    def test_awd_forecast_rain_is_credited_against_refill(self):
        cfg = config(application_efficiency=1.0, max_irrigation_mm=500.0)
        result = simulate(
            cfg,
            [DayInput(et0_mm=5.0, water_level_cm=-15.0, forecast_rain_mm=50.0)],
        )
        day = result.days[0]
        self.assertTrue(day.irrigate)
        self.assertAlmostEqual(day.recommended_mm, 150.0)  # 200 mm refill - 50 mm rain

    def test_awd_forecast_rain_covering_refill_defers_irrigation(self):
        cfg = config(application_efficiency=1.0, max_irrigation_mm=500.0)
        result = simulate(
            cfg,
            [DayInput(et0_mm=5.0, water_level_cm=-15.0, forecast_rain_mm=250.0)],
        )
        day = result.days[0]
        self.assertFalse(day.irrigate)
        self.assertEqual(day.recommended_mm, 0.0)
        self.assertIn("forecast rain", day.reason)

    def test_awd_above_threshold_waits(self):
        result = simulate(config(), [DayInput(et0_mm=2.0, water_level_cm=-10.0)])
        self.assertFalse(result.days[0].irrigate)

    def test_awd_tube_overrides_depletion_advice(self):
        # Depletion alone would trigger irrigation, but the tube says the
        # paddy water table is still above the AWD threshold: wait.
        result = simulate(config(), [DayInput(et0_mm=40.0, crop_coefficient=1.0,
                                              water_level_cm=-10.0)])
        self.assertFalse(result.days[0].irrigate)
        self.assertIn("AWD", result.days[0].reason)


class SensorTests(unittest.TestCase):
    def test_observed_depletion_mapping(self):
        day = DayInput(et0_mm=0.0, soil_moisture_pct=28.0,
                       field_capacity_pct=38.0, wilting_point_pct=18.0)
        self.assertAlmostEqual(observed_depletion_mm(config(), day), 50.0)

    def test_observed_depletion_clamped(self):
        wet = DayInput(et0_mm=0.0, soil_moisture_pct=45.0,
                       field_capacity_pct=38.0, wilting_point_pct=18.0)
        dry = DayInput(et0_mm=0.0, soil_moisture_pct=10.0,
                       field_capacity_pct=38.0, wilting_point_pct=18.0)
        self.assertEqual(observed_depletion_mm(config(), wet), 0.0)
        self.assertEqual(observed_depletion_mm(config(), dry), 100.0)

    def test_sensor_blends_with_model(self):
        cfg = config(sensor_weight=0.5)
        day = DayInput(et0_mm=10.0, crop_coefficient=1.0, soil_moisture_pct=28.0,
                       field_capacity_pct=38.0, wilting_point_pct=18.0)
        result = simulate(cfg, [day])
        # model says 10 mm, sensor says 50 mm, 50/50 blend -> 30 mm
        self.assertAlmostEqual(result.days[0].depletion_end_mm, 30.0)


class ValidationTests(unittest.TestCase):
    def test_invalid_config_rejected(self):
        with self.assertRaises(ValueError):
            FieldConfig(total_available_water_mm=0)
        with self.assertRaises(ValueError):
            FieldConfig(total_available_water_mm=100, depletion_fraction=1.5)
        with self.assertRaises(ValueError):
            FieldConfig(total_available_water_mm=100, awd_threshold_cm=5)

    def test_sensor_reading_requires_calibration(self):
        with self.assertRaises(ValueError):
            DayInput(et0_mm=5.0, soil_moisture_pct=30.0)

    def test_negative_weather_rejected(self):
        with self.assertRaises(ValueError):
            DayInput(et0_mm=-1.0)

    def test_non_finite_day_inputs_rejected(self):
        # A NaN water level used to compare false against the AWD
        # threshold and silently advise "wait"; infinite rain produced
        # infinite drainage. Sensor gateways do emit such values.
        for kwargs in (
            dict(et0_mm=math.nan),
            dict(et0_mm=math.inf),
            dict(et0_mm=5.0, rainfall_mm=math.inf),
            dict(et0_mm=5.0, forecast_rain_mm=math.inf),
            dict(et0_mm=5.0, water_level_cm=math.nan),
            dict(et0_mm=5.0, water_level_cm=-math.inf),
            dict(
                et0_mm=5.0,
                soil_moisture_pct=math.nan,
                field_capacity_pct=38.0,
                wilting_point_pct=18.0,
            ),
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                DayInput(**kwargs)

    def test_boolean_and_string_numbers_rejected(self):
        # bool is an int subclass: {"et0_mm": true} in a JSON scenario
        # used to be silently read as 1.0 mm and {"water_level_cm":
        # false} as a tube level of 0 cm. Strings raised a bare
        # TypeError from math.isfinite instead of a validation error.
        for kwargs in (
            dict(et0_mm=True),
            dict(et0_mm=5.0, water_level_cm=False),
            dict(et0_mm="5"),
            dict(et0_mm=5.0, rainfall_mm="0"),
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                DayInput(**kwargs)
        with self.assertRaises(ValueError):
            FieldConfig(total_available_water_mm=True)
        with self.assertRaises(ValueError):
            FieldConfig(total_available_water_mm="100")

    def test_non_finite_config_rejected(self):
        for kwargs in (
            dict(total_available_water_mm=math.inf),
            dict(total_available_water_mm=100.0, max_irrigation_mm=math.inf),
            dict(total_available_water_mm=100.0, awd_threshold_cm=-math.inf),
            dict(total_available_water_mm=100.0, awd_target_cm=math.nan),
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                FieldConfig(**kwargs)


class CliTests(unittest.TestCase):
    def run_cli(self, scenario_text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "scenario.json"
            path.write_text(scenario_text, encoding="utf-8")
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                code = cli_main([str(path)])
        return code, stderr.getvalue()

    def test_invalid_scenario_is_a_clean_error_not_a_traceback(self):
        # json.loads accepts NaN by default, so this reaches DayInput.
        scenario = json.dumps(
            {
                "field": {"total_available_water_mm": 90},
                "days": [{"et0_mm": 5.0, "water_level_cm": float("nan")}],
            }
        )
        code, stderr = self.run_cli(scenario)
        self.assertEqual(code, 2)
        self.assertIn("invalid scenario", stderr)
        self.assertNotIn("Traceback", stderr)

    def test_malformed_json_is_a_clean_error(self):
        code, stderr = self.run_cli("{not json")
        self.assertEqual(code, 2)
        self.assertIn("invalid scenario", stderr)


if __name__ == "__main__":
    unittest.main()
