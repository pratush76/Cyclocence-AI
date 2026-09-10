"""
Weather service layer — Open-Meteo as primary data source.
Phase 1: Real Meteorological Data Foundation.

Provides real hourly, daily, and marine meteorological data via Open-Meteo APIs.
Includes caching, data provenance, freshness status, retry, and graceful error handling.
Never returns fake or synthetic weather values.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.core.config import settings
from app.schemas.weather import (
    CurrentWeather,
    DailyForecast,
    ForecastLocation,
    ForecastSource,
    HourlyForecast,
    MarineData,
    OpenMeteoForecastResponse,
    PointForecastResponse,
    WeatherDataPoint,
    WeatherResponse,
)

logger = logging.getLogger(__name__)

# ── In-Memory Cache with Entry Timestamp ──
_forecast_cache: Dict[str, Tuple[float, OpenMeteoForecastResponse]] = {}
_MAX_CACHE_ENTRIES = 300


def _cache_key(lat: float, lon: float, tz: str) -> str:
    """Generate a cache key from rounded coordinates (0.05° resolution ~5km)."""
    return f"{round(lat, 2)}:{round(lon, 2)}:{tz}"


def _get_cached(key: str) -> Optional[Tuple[str, OpenMeteoForecastResponse]]:
    """
    Return (freshness_status, cached_response) if cache exists.
    Status logic:
      - Age < 300s (5 min): 'fresh'
      - Age 300s..1800s (30 min): 'cached'
      - Age > 1800s: 'stale' (evicted if > 3600s)
    """
    entry = _forecast_cache.get(key)
    if entry is None:
        return None
    cached_at, response = entry
    age = time.time() - cached_at

    if age > 3600:
        del _forecast_cache[key]
        return None

    if age < settings.weather_cache_ttl_seconds:
        status = "fresh"
    elif age < 1800:
        status = "cached"
    else:
        status = "stale"

    # Return deep copy or updated response with current cache status
    return status, response


def _set_cache(key: str, response: OpenMeteoForecastResponse) -> None:
    """Store response in cache, evicting oldest if capacity reached."""
    if len(_forecast_cache) >= _MAX_CACHE_ENTRIES:
        oldest_key = min(_forecast_cache, key=lambda k: _forecast_cache[k][0])
        del _forecast_cache[oldest_key]
    _forecast_cache[key] = (time.time(), response)


# ── Open-Meteo Parameter Configurations ──
HOURLY_PARAMS = [
    "temperature_2m",
    "apparent_temperature",
    "relative_humidity_2m",
    "pressure_msl",
    "surface_pressure",
    "wind_speed_10m",
    "wind_direction_10m",
    "wind_gusts_10m",
    "precipitation",
    "rain",
    "cloud_cover",
    "weather_code",
]

DAILY_PARAMS = [
    "weather_code",
    "temperature_2m_max",
    "temperature_2m_min",
    "precipitation_sum",
    "rain_sum",
    "wind_speed_10m_max",
    "wind_gusts_10m_max",
    "wind_direction_10m_dominant",
    "sunrise",
    "sunset",
    "precipitation_probability_max",
]

CURRENT_PARAMS = [
    "temperature_2m",
    "apparent_temperature",
    "relative_humidity_2m",
    "pressure_msl",
    "surface_pressure",
    "wind_speed_10m",
    "wind_direction_10m",
    "wind_gusts_10m",
    "precipitation",
    "rain",
    "cloud_cover",
    "weather_code",
]

MARINE_CURRENT_PARAMS = [
    "wave_height",
    "wave_direction",
    "wave_period",
    "sea_surface_temperature",
]


class WeatherService:
    """Service for retrieving real meteorological data from Open-Meteo."""

    async def get_forecast(
        self,
        latitude: float,
        longitude: float,
        timezone_str: str = "auto",
    ) -> OpenMeteoForecastResponse:
        """
        Fetch normalized 7-day forecast from Open-Meteo Forecast & Marine APIs.
        Includes current conditions, 168-hour timeline, daily summary, and marine data where available.
        """
        cache_k = _cache_key(latitude, longitude, timezone_str)
        cached_result = _get_cached(cache_k)
        if cached_result is not None:
            cache_status, cached_response = cached_result
            # Update cache status on cached payload
            cached_response.source.cache_status = cache_status
            logger.debug(
                f"[Weather] provider=Open-Meteo lat={latitude:.4f} lon={longitude:.4f} "
                f"valid={cached_response.source.valid_time} retrieved={cached_response.source.retrieved_at} cache={cache_status}"
            )
            return cached_response

        # 1. Fetch Atmospheric Forecast
        forecast_url = settings.open_meteo_base_url
        params = {
            "latitude": latitude,
            "longitude": longitude,
            "hourly": ",".join(HOURLY_PARAMS),
            "daily": ",".join(DAILY_PARAMS),
            "current": ",".join(CURRENT_PARAMS),
            "timezone": timezone_str,
            "forecast_days": 7,
            "wind_speed_unit": "kmh",
            "precipitation_unit": "mm",
            "temperature_unit": "celsius",
        }

        retrieval_iso = datetime.now(timezone.utc).isoformat()
        raw_data = await self._fetch_with_retry(forecast_url, params, max_retries=2, timeout=10.0)

        if raw_data is None:
            return OpenMeteoForecastResponse(
                status="error",
                location=ForecastLocation(latitude=latitude, longitude=longitude, timezone=timezone_str),
                source=ForecastSource(
                    provider="Open-Meteo",
                    model="unavailable",
                    retrieved_at=retrieval_iso,
                    valid_time=None,
                    cache_status="unavailable",
                ),
                error="Weather data temporarily unavailable. Open-Meteo API did not respond.",
            )

        # 2. Fetch Marine Forecast in parallel (optional - for oceans/coastal waters)
        marine_data = await self._fetch_marine_data(latitude, longitude, timezone_str)

        # 3. Parse and Normalize Response
        response = self._parse_forecast_response(
            raw_data=raw_data,
            marine_data=marine_data,
            req_lat=latitude,
            req_lon=longitude,
            req_tz=timezone_str,
            retrieval_iso=retrieval_iso,
        )

        _set_cache(cache_k, response)

        logger.info(
            f"[Weather] provider=Open-Meteo lat={latitude:.4f} lon={longitude:.4f} "
            f"valid={response.source.valid_time} retrieved={retrieval_iso} cache=fresh"
        )
        return response

    async def _fetch_marine_data(
        self,
        latitude: float,
        longitude: float,
        timezone_str: str,
    ) -> MarineData:
        """Fetch marine variables from Open-Meteo Marine API if location has marine data."""
        marine_url = settings.open_meteo_marine_url
        params = {
            "latitude": latitude,
            "longitude": longitude,
            "current": ",".join(MARINE_CURRENT_PARAMS),
            "timezone": timezone_str,
        }
        try:
            raw = await self._fetch_with_retry(marine_url, params, max_retries=1, timeout=5.0)
            if raw and "current" in raw:
                cur = raw["current"]
                return MarineData(
                    sea_surface_temperature=cur.get("sea_surface_temperature"),
                    wave_height=cur.get("wave_height"),
                    wave_direction=cur.get("wave_direction"),
                    wave_period=cur.get("wave_period"),
                )
        except Exception as err:
            logger.debug(f"[Weather] Marine data not available for ({latitude}, {longitude}): {err}")
        return MarineData()

    async def _fetch_with_retry(
        self,
        url: str,
        params: Dict[str, Any],
        max_retries: int = 2,
        timeout: float = 10.0,
    ) -> Optional[Dict[str, Any]]:
        """Fetch JSON with retry logic and timeout."""
        for attempt in range(max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    response = await client.get(url, params=params)
                    if response.status_code == 200:
                        return response.json()
                    elif response.status_code == 400:
                        logger.warning(f"[Weather] Open-Meteo 400 Bad Request: {response.text}")
                        return None
                    else:
                        logger.warning(
                            f"[Weather] Open-Meteo HTTP {response.status_code} (attempt {attempt + 1}/{max_retries + 1})"
                        )
            except (httpx.TimeoutException, httpx.ConnectError, httpx.RequestError) as exc:
                logger.warning(f"[Weather] Request error (attempt {attempt + 1}): {exc}")
                if attempt < max_retries:
                    time.sleep(0.5)
            except Exception as exc:
                logger.error(f"[Weather] Unexpected error: {exc}")
                return None
        return None

    def _parse_forecast_response(
        self,
        raw_data: Dict[str, Any],
        marine_data: MarineData,
        req_lat: float,
        req_lon: float,
        req_tz: str,
        retrieval_iso: str,
    ) -> OpenMeteoForecastResponse:
        """Parse raw Open-Meteo JSON into normalized OpenMeteoForecastResponse."""
        actual_lat = raw_data.get("latitude", req_lat)
        actual_lon = raw_data.get("longitude", req_lon)
        actual_tz = raw_data.get("timezone", req_tz)

        # ── Current Weather ──
        current_obj = None
        valid_time = None
        raw_curr = raw_data.get("current")
        if raw_curr:
            valid_time = raw_curr.get("time")
            current_obj = CurrentWeather(
                time=valid_time,
                temperature=raw_curr.get("temperature_2m"),
                apparent_temperature=raw_curr.get("apparent_temperature"),
                humidity=raw_curr.get("relative_humidity_2m"),
                pressure_msl=raw_curr.get("pressure_msl"),
                surface_pressure=raw_curr.get("surface_pressure"),
                wind_speed=raw_curr.get("wind_speed_10m"),
                wind_direction=raw_curr.get("wind_direction_10m"),
                wind_gust=raw_curr.get("wind_gusts_10m"),
                precipitation=raw_curr.get("precipitation"),
                rain=raw_curr.get("rain"),
                cloud_cover=raw_curr.get("cloud_cover"),
                weather_code=raw_curr.get("weather_code"),
            )

        # ── Hourly Forecast (Up to 168 hours) ──
        hourly_list: List[HourlyForecast] = []
        raw_hourly = raw_data.get("hourly")
        if raw_hourly and "time" in raw_hourly:
            times = raw_hourly["time"]
            temps = raw_hourly.get("temperature_2m", [])
            app_temps = raw_hourly.get("apparent_temperature", [])
            humidities = raw_hourly.get("relative_humidity_2m", [])
            pressures_msl = raw_hourly.get("pressure_msl", [])
            pressures_sfc = raw_hourly.get("surface_pressure", [])
            wind_speeds = raw_hourly.get("wind_speed_10m", [])
            wind_dirs = raw_hourly.get("wind_direction_10m", [])
            wind_gusts = raw_hourly.get("wind_gusts_10m", [])
            precips = raw_hourly.get("precipitation", [])
            rains = raw_hourly.get("rain", [])
            clouds = raw_hourly.get("cloud_cover", [])
            weather_codes = raw_hourly.get("weather_code", [])

            for i in range(len(times)):
                hourly_list.append(
                    HourlyForecast(
                        time=times[i],
                        temperature=temps[i] if i < len(temps) else None,
                        apparent_temperature=app_temps[i] if i < len(app_temps) else None,
                        humidity=humidities[i] if i < len(humidities) else None,
                        pressure_msl=pressures_msl[i] if i < len(pressures_msl) else None,
                        surface_pressure=pressures_sfc[i] if i < len(pressures_sfc) else None,
                        wind_speed=wind_speeds[i] if i < len(wind_speeds) else None,
                        wind_direction=wind_dirs[i] if i < len(wind_dirs) else None,
                        wind_gust=wind_gusts[i] if i < len(wind_gusts) else None,
                        precipitation=precips[i] if i < len(precips) else None,
                        rain=rains[i] if i < len(rains) else None,
                        cloud_cover=clouds[i] if i < len(clouds) else None,
                        weather_code=weather_codes[i] if i < len(weather_codes) else None,
                    )
                )

        # ── Daily Forecast (7 days) ──
        daily_list: List[DailyForecast] = []
        raw_daily = raw_data.get("daily")
        if raw_daily and "time" in raw_daily:
            dates = raw_daily["time"]
            w_codes = raw_daily.get("weather_code", [])
            t_max = raw_daily.get("temperature_2m_max", [])
            t_min = raw_daily.get("temperature_2m_min", [])
            p_sum = raw_daily.get("precipitation_sum", [])
            r_sum = raw_daily.get("rain_sum", [])
            w_max = raw_daily.get("wind_speed_10m_max", [])
            wg_max = raw_daily.get("wind_gusts_10m_max", [])
            w_dom = raw_daily.get("wind_direction_10m_dominant", [])
            sunrises = raw_daily.get("sunrise", [])
            sunsets = raw_daily.get("sunset", [])
            p_probs = raw_daily.get("precipitation_probability_max", [])

            for i in range(len(dates)):
                daily_list.append(
                    DailyForecast(
                        date=dates[i],
                        weather_code=w_codes[i] if i < len(w_codes) else None,
                        temperature_max=t_max[i] if i < len(t_max) else None,
                        temperature_min=t_min[i] if i < len(t_min) else None,
                        precipitation_sum=p_sum[i] if i < len(p_sum) else None,
                        rain_sum=r_sum[i] if i < len(r_sum) else None,
                        wind_speed_max=w_max[i] if i < len(w_max) else None,
                        wind_gusts_max=wg_max[i] if i < len(wg_max) else None,
                        wind_direction_dominant=w_dom[i] if i < len(w_dom) else None,
                        sunrise=sunrises[i] if i < len(sunrises) else None,
                        sunset=sunsets[i] if i < len(sunsets) else None,
                        precipitation_probability_max=p_probs[i] if i < len(p_probs) else None,
                    )
                )

        return OpenMeteoForecastResponse(
            status="ok",
            location=ForecastLocation(
                latitude=round(actual_lat, 4),
                longitude=round(actual_lon, 4),
                timezone=actual_tz,
            ),
            source=ForecastSource(
                provider="Open-Meteo",
                model="best_match",
                retrieved_at=retrieval_iso,
                valid_time=valid_time,
                cache_status="fresh",
            ),
            current=current_obj,
            hourly=hourly_list,
            daily=daily_list,
            marine=marine_data,
        )

    # ── Legacy compatibility methods ──
    async def get_current_weather(
        self,
        lat: Optional[float] = None,
        lon: Optional[float] = None,
        location_name: Optional[str] = None,
        model: str = "best_match",
        parameters: Optional[List[str]] = None,
        levels: Optional[List[str]] = None,
    ) -> WeatherResponse:
        """Legacy /api/weather compatibility powered by Open-Meteo."""
        if lat is None or lon is None:
            lat, lon = 16.5, 86.5

        res = await self.get_forecast(lat, lon)
        cur = res.current
        dp = None
        if cur:
            dp = WeatherDataPoint(
                temperature_c=cur.temperature,
                humidity_pct=cur.humidity,
                wind_speed_kmh=cur.wind_speed,
                wind_direction_deg=cur.wind_direction,
                pressure_hpa=cur.pressure_msl or cur.surface_pressure,
                wind_gust_kmh=cur.wind_gust,
                precipitation_mm=cur.precipitation,
                cloud_cover_pct=cur.cloud_cover,
                wave_height_m=res.marine.wave_height,
                wave_period_s=res.marine.wave_period,
                wave_direction_deg=res.marine.wave_direction,
                sea_surface_temp_c=res.marine.sea_surface_temperature,
            )

        return WeatherResponse(
            status=res.status,
            source="open_meteo",
            model=res.source.model,
            location=location_name or f"{lat:.2f}°N, {lon:.2f}°E",
            latitude=lat,
            longitude=lon,
            data=dp,
            error=res.error,
        )

    async def get_point_forecast(
        self,
        lat: float,
        lon: float,
        model: str = "best_match",
        parameters: Optional[List[str]] = None,
        levels: Optional[List[str]] = None,
    ) -> PointForecastResponse:
        """Legacy /api/weather/point-forecast compatibility powered by Open-Meteo."""
        res = await self.get_forecast(lat, lon)
        cur = res.current
        dp = None
        if cur:
            dp = WeatherDataPoint(
                temperature_c=cur.temperature,
                humidity_pct=cur.humidity,
                wind_speed_kmh=cur.wind_speed,
                wind_direction_deg=cur.wind_direction,
                pressure_hpa=cur.pressure_msl or cur.surface_pressure,
                wind_gust_kmh=cur.wind_gust,
                precipitation_mm=cur.precipitation,
                cloud_cover_pct=cur.cloud_cover,
                wave_height_m=res.marine.wave_height,
                wave_period_s=res.marine.wave_period,
                wave_direction_deg=res.marine.wave_direction,
                sea_surface_temp_c=res.marine.sea_surface_temperature,
            )

        return PointForecastResponse(
            status=res.status,
            source="open_meteo",
            model=res.source.model,
            latitude=lat,
            longitude=lon,
            current=dp,
            error=res.error,
        )


# Singleton instance
weather_service = WeatherService()
