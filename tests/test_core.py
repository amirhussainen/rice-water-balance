import unittest

from rice_water_balance import DayInput, FieldConfig, observed_depletion_mm, simulate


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


if __name__ == "__main__":
    unittest.main()
