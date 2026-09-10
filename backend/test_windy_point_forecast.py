"""
Automated validation test suite for Real Windy Point Forecast API v2 integration.
"""

import math
import sys
import unittest
from unittest.mock import AsyncMock, patch
import httpx

from app.core.config import settings
from app.core.exceptions import ExternalServiceError, NotConfiguredError
from app.schemas.weather import WeatherDataPoint, WeatherResponse, PointForecastResponse
from app.services.windy_service import WindyService, ALL_SUPPORTED_PARAMETERS, ALL_SUPPORTED_LEVELS
from app.services.weather_service import WeatherService


class TestWindyPointForecast(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.windy_service = WindyService()
        self.weather_service = WeatherService()

    def test_parameter_level_filtering(self):
        """Verify parameters and levels are validated and sanitized without unsupported combos."""
        clean_params, clean_levels = self.windy_service.validate_and_filter_parameters(
            parameters=["temp", "wind", "fake_param", "rh", "pressure", "precip", "waves", "aqi"],
            levels=["surface", "850h", "500h", "invalid_level"],
        )
        self.assertIn("temp", clean_params)
        self.assertIn("wind", clean_params)
        self.assertIn("rh", clean_params)
        self.assertIn("pressure", clean_params)
        self.assertIn("precip", clean_params)
        self.assertIn("waves", clean_params)
        self.assertIn("aqi", clean_params)
        self.assertNotIn("fake_param", clean_params)

        self.assertIn("surface", clean_levels)
        self.assertIn("850h", clean_levels)
        self.assertIn("500h", clean_levels)
        self.assertNotIn("invalid_level", clean_levels)

    def test_unit_conversions_and_zero_mock_data(self):
        """Verify raw Windy payload is parsed with exact meteorological conversions and NO fake values."""
        sample_raw = {
            "ts": [1700000000000, 1700010800000],
            "units": {"temp": "K", "wind_u": "m/s", "wind_v": "m/s", "pressure": "Pa"},
            "temp-surface": [300.15, 301.15],         # 27.0 °C, 28.0 °C
            "dewpoint-surface": [295.15, 296.15],     # 22.0 °C, 23.0 °C
            "pressure-surface": [101325.0, 101200.0], # 1013.25 hPa, 1012.0 hPa
            "wind_u-surface": [3.0, 0.0],             # Eastward 3 m/s (~10.8 km/h)
            "wind_v-surface": [4.0, 5.0],             # Northward 4 m/s (Speed = 5.0 m/s = 18.0 km/h)
            "windGust-surface": [8.0, 10.0],          # 28.8 km/h
            "rh-surface": [75.5, 78.0],
            "precip-surface": [2.5, 0.0],
            "clouds-surface": [60.0, 40.0],
            "cape-surface": [450.0, 500.0],
            "waves_height-surface": [1.8, 2.0],
            "aqi-surface": [42.0, 45.0],
        }

        parsed = self.windy_service.parse_point_forecast(
            raw=sample_raw,
            lat=16.5,
            lon=88.0,
            model="gfs",
            levels=["surface"],
        )

        self.assertEqual(parsed["status"], "ok")
        self.assertEqual(parsed["source"], "windy_point_forecast_v2")
        self.assertEqual(parsed["model"], "gfs")
        self.assertEqual(parsed["latitude"], 16.5)
        self.assertEqual(parsed["longitude"], 88.0)

        current = parsed["current"]
        # Temp: 300.15 K -> 27.0 °C
        self.assertAlmostEqual(current["temperature_c"], 27.0, places=1)
        # Dewpoint: 295.15 K -> 22.0 °C
        self.assertAlmostEqual(current["dewpoint_c"], 22.0, places=1)
        # Pressure: 101325 Pa -> 1013.25 hPa
        self.assertAlmostEqual(current["pressure_hpa"], 1013.25, places=2)
        # Wind: sqrt(3^2 + 4^2) = 5 m/s = 18.0 km/h
        self.assertAlmostEqual(current["wind_speed_kmh"], 18.0, places=1)
        self.assertAlmostEqual(current["wind_speed_ms"], 5.0, places=1)
        # Wind Gust: 8.0 m/s -> 28.8 km/h
        self.assertAlmostEqual(current["wind_gust_kmh"], 28.8, places=1)
        # Humidity
        self.assertEqual(current["humidity_pct"], 75.5)
        # Precipitation
        self.assertEqual(current["precipitation_mm"], 2.5)
        # Cloud Cover
        self.assertEqual(current["cloud_cover_pct"], 60.0)
        # CAPE
        self.assertEqual(current["cape_jkg"], 450.0)
        # Waves
        self.assertEqual(current["wave_height_m"], 1.8)
        # AQI
        self.assertEqual(current["aqi"], 42.0)

        # Multi-level timeseries check
        series = parsed["series"]
        self.assertEqual(len(series["temp_surface_c"]), 2)
        self.assertEqual(series["temp_surface_c"][0], 27.0)
        self.assertEqual(series["temp_surface_c"][1], 28.0)

    def test_upper_air_levels_parsing(self):
        """Verify upper-air pressure levels (850h, 500h) are correctly parsed."""
        sample_raw = {
            "ts": [1700000000000],
            "temp-850h": [288.15], # 15.0 °C
            "temp-500h": [253.15], # -20.0 °C
            "wind_u-850h": [10.0],
            "wind_v-850h": [0.0],
            "gh-500h": [5500.0],
        }

        parsed = self.windy_service.parse_point_forecast(
            raw=sample_raw,
            lat=16.5,
            lon=88.0,
            model="ecmwf",
            levels=["850h", "500h"],
        )

        series = parsed["series"]
        self.assertEqual(series["temp_850h_c"], [15.0])
        self.assertEqual(series["temp_500h_c"], [-20.0])
        self.assertEqual(series["wind_speed_850h_kmh"], [36.0])
        self.assertEqual(series["gh_500h_m"], [5500.0])

    async def test_unconfigured_error_state_no_fake_data(self):
        """Verify that when API key is missing, honest unavailable state is returned with NO fake weather numbers."""
        with patch.object(WindyService, "is_configured", False):
            weather_res = await self.weather_service.get_current_weather(lat=16.5, lon=88.0)
            self.assertEqual(weather_res.status, "unavailable")
            self.assertIsNone(weather_res.data)
            self.assertIn("WINDY_POINT_FORECAST_API_KEY", weather_res.error)

            point_res = await self.weather_service.get_point_forecast(lat=16.5, lon=88.0)
            self.assertEqual(point_res.status, "unavailable")
            self.assertIsNone(point_res.current)

    async def test_upstream_error_state_no_fake_data(self):
        """Verify that when Windy upstream returns an error, honest error state is returned."""
        with patch.object(WindyService, "is_configured", True):
            with patch.object(WindyService, "get_point_forecast", side_effect=ExternalServiceError("Windy Point Forecast API", "HTTP 400: Bad Request")):
                weather_res = await self.weather_service.get_current_weather(lat=16.5, lon=88.0)
                self.assertEqual(weather_res.status, "error")
                self.assertIsNone(weather_res.data)
                self.assertIn("Bad Request", weather_res.error)


if __name__ == "__main__":
    unittest.main()
