"""
Weather service layer — Open-Meteo as primary data source.
Phase 1: Real Meteorological Data Foundation.

Provides real hourly, daily, and marine meteorological data via Open-Meteo APIs.
Includes caching, data provenance, freshness status, retry, and graceful error handling.
Never returns fake or synthetic weather values.
"""

from __future__ import annotations

import logging
import math
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.core.config import settings
from app.schemas.weather import (
    AirQualityCurrent,
    AirQualityHourly,
    AirQualityResponse,
    CurrentWeather,
    DailyForecast,
    ForecastLocation,
    ForecastSource,
    HourlyForecast,
    MarineData,
    MarineHourlyPoint,
    MarineResponse,
    OpenMeteoForecastResponse,
    PointForecastResponse,
    PressureLevelPoint,
    PressureLevelResponse,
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
    "dew_point_2m",
    "pressure_msl",
    "surface_pressure",
    "wind_speed_10m",
    "wind_direction_10m",
    "wind_gusts_10m",
    "precipitation",
    "rain",
    "cloud_cover",
    "weather_code",
    "visibility",
    "cape",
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
    "dew_point_2m",
    "pressure_msl",
    "surface_pressure",
    "wind_speed_10m",
    "wind_direction_10m",
    "wind_gusts_10m",
    "precipitation",
    "rain",
    "cloud_cover",
    "weather_code",
    "visibility",
]

MARINE_CURRENT_PARAMS = [
    "wave_height",
    "wave_direction",
    "wave_period",
    "wind_wave_height",
    "wind_wave_direction",
    "wind_wave_period",
    "swell_wave_height",
    "swell_wave_direction",
    "swell_wave_period",
    "ocean_current_velocity",
    "ocean_current_direction",
]

# Sea surface temperature uses a separate API call in some Open-Meteo versions
MARINE_HOURLY_PARAMS = [
    "sea_surface_temperature",
]

# ── Pressure Level Configuration ──
PRESSURE_LEVELS = [1000, 975, 950, 925, 900, 850, 800, 700, 600, 500, 400, 300, 250, 200, 150]

PRESSURE_LEVEL_VARS = [
    "temperature",
    "wind_speed",
    "wind_direction",
    "relative_humidity",
    "dew_point",
    "geopotential_height",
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
            "current": ",".join(MARINE_CURRENT_PARAMS + MARINE_HOURLY_PARAMS),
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
                    wind_wave_height=cur.get("wind_wave_height"),
                    wind_wave_direction=cur.get("wind_wave_direction"),
                    wind_wave_period=cur.get("wind_wave_period"),
                    swell_wave_height=cur.get("swell_wave_height"),
                    swell_wave_direction=cur.get("swell_wave_direction"),
                    swell_wave_period=cur.get("swell_wave_period"),
                    ocean_current_velocity=cur.get("ocean_current_velocity"),
                    ocean_current_direction=cur.get("ocean_current_direction"),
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
            ws = raw_curr.get("wind_speed_10m")
            wd = raw_curr.get("wind_direction_10m")

            # Wind U/V derivation from speed + direction
            # Meteorological convention: wind direction is where wind blows FROM
            # u = -speed * sin(direction_rad), v = -speed * cos(direction_rad)
            wind_u = None
            wind_v = None
            uv_source = None
            if ws is not None and wd is not None:
                wind_u = round(-ws * math.sin(math.radians(wd)), 2)
                wind_v = round(-ws * math.cos(math.radians(wd)), 2)
                uv_source = "derived_from_speed_direction"

            # Extract current cape from hourly[0] if present
            raw_hourly_for_cur = raw_data.get("hourly", {})
            curr_cape = None
            if raw_hourly_for_cur and "cape" in raw_hourly_for_cur and raw_hourly_for_cur["cape"]:
                curr_cape = raw_hourly_for_cur["cape"][0]

            current_obj = CurrentWeather(
                time=valid_time,
                temperature=raw_curr.get("temperature_2m"),
                apparent_temperature=raw_curr.get("apparent_temperature"),
                humidity=raw_curr.get("relative_humidity_2m"),
                dew_point=raw_curr.get("dew_point_2m"),
                pressure_msl=raw_curr.get("pressure_msl"),
                surface_pressure=raw_curr.get("surface_pressure"),
                wind_speed=ws,
                wind_direction=wd,
                wind_gust=raw_curr.get("wind_gusts_10m"),
                wind_u=wind_u,
                wind_v=wind_v,
                wind_uv_derived_from=uv_source,
                precipitation=raw_curr.get("precipitation"),
                rain=raw_curr.get("rain"),
                cloud_cover=raw_curr.get("cloud_cover"),
                weather_code=raw_curr.get("weather_code"),
                visibility=raw_curr.get("visibility"),
                cape=curr_cape,
            )

        # ── Hourly Forecast (Up to 168 hours) ──
        hourly_list: List[HourlyForecast] = []
        raw_hourly = raw_data.get("hourly")
        if raw_hourly and "time" in raw_hourly:
            times = raw_hourly["time"]
            temps = raw_hourly.get("temperature_2m", [])
            app_temps = raw_hourly.get("apparent_temperature", [])
            humidities = raw_hourly.get("relative_humidity_2m", [])
            dew_points = raw_hourly.get("dew_point_2m", [])
            pressures_msl = raw_hourly.get("pressure_msl", [])
            pressures_sfc = raw_hourly.get("surface_pressure", [])
            wind_speeds = raw_hourly.get("wind_speed_10m", [])
            wind_dirs = raw_hourly.get("wind_direction_10m", [])
            wind_gusts = raw_hourly.get("wind_gusts_10m", [])
            precips = raw_hourly.get("precipitation", [])
            rains = raw_hourly.get("rain", [])
            clouds = raw_hourly.get("cloud_cover", [])
            weather_codes = raw_hourly.get("weather_code", [])
            visibilities = raw_hourly.get("visibility", [])
            capes = raw_hourly.get("cape", [])

            for i in range(len(times)):
                hourly_list.append(
                    HourlyForecast(
                        time=times[i],
                        temperature=temps[i] if i < len(temps) else None,
                        apparent_temperature=app_temps[i] if i < len(app_temps) else None,
                        humidity=humidities[i] if i < len(humidities) else None,
                        dew_point=dew_points[i] if i < len(dew_points) else None,
                        pressure_msl=pressures_msl[i] if i < len(pressures_msl) else None,
                        surface_pressure=pressures_sfc[i] if i < len(pressures_sfc) else None,
                        wind_speed=wind_speeds[i] if i < len(wind_speeds) else None,
                        wind_direction=wind_dirs[i] if i < len(wind_dirs) else None,
                        wind_gust=wind_gusts[i] if i < len(wind_gusts) else None,
                        precipitation=precips[i] if i < len(precips) else None,
                        rain=rains[i] if i < len(rains) else None,
                        cloud_cover=clouds[i] if i < len(clouds) else None,
                        weather_code=weather_codes[i] if i < len(weather_codes) else None,
                        visibility=visibilities[i] if i < len(visibilities) else None,
                        cape=capes[i] if i < len(capes) else None,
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

    async def get_pressure_level_forecast(
        self,
        latitude: float,
        longitude: float,
        levels: Optional[List[int]] = None,
        timezone_str: str = "auto",
    ) -> PressureLevelResponse:
        """
        Fetch pressure-level data from Open-Meteo.
        Returns temperature, wind, humidity, dew point, and geopotential height
        at requested isobaric levels.
        """
        target_levels = levels or PRESSURE_LEVELS
        # Validate levels
        target_levels = [l for l in target_levels if l in PRESSURE_LEVELS]
        if not target_levels:
            return PressureLevelResponse(
                status="error",
                latitude=latitude,
                longitude=longitude,
                error="No valid pressure levels requested.",
            )

        # Build parameter list: variable_level format for Open-Meteo
        hourly_vars = []
        for var in PRESSURE_LEVEL_VARS:
            for lvl in target_levels:
                hourly_vars.append(f"{var}_{lvl}hPa")

        retrieval_iso = datetime.now(timezone.utc).isoformat()

        forecast_url = settings.open_meteo_base_url
        params = {
            "latitude": latitude,
            "longitude": longitude,
            "hourly": ",".join(hourly_vars),
            "timezone": timezone_str,
            "forecast_days": 1,
            "forecast_hours": 1,
        }

        raw = await self._fetch_with_retry(forecast_url, params, max_retries=2, timeout=10.0)
        if raw is None:
            return PressureLevelResponse(
                status="error",
                latitude=latitude,
                longitude=longitude,
                retrieved_at=retrieval_iso,
                cache_status="unavailable",
                error="Pressure-level data temporarily unavailable.",
            )

        # Parse first timestep from hourly data
        hourly = raw.get("hourly", {})
        time_val = None
        times = hourly.get("time", [])
        if times:
            time_val = times[0]

        level_points = []
        available = []
        for lvl in target_levels:
            point = PressureLevelPoint(level_hpa=lvl)
            has_data = False
            t = hourly.get(f"temperature_{lvl}hPa", [])
            if t and len(t) > 0 and t[0] is not None:
                point.temperature = t[0]
                has_data = True
            ws = hourly.get(f"wind_speed_{lvl}hPa", [])
            if ws and len(ws) > 0 and ws[0] is not None:
                point.wind_speed = ws[0]
                has_data = True
            wd = hourly.get(f"wind_direction_{lvl}hPa", [])
            if wd and len(wd) > 0 and wd[0] is not None:
                point.wind_direction = wd[0]
                has_data = True
            rh = hourly.get(f"relative_humidity_{lvl}hPa", [])
            if rh and len(rh) > 0 and rh[0] is not None:
                point.relative_humidity = rh[0]
                has_data = True
            dp = hourly.get(f"dew_point_{lvl}hPa", [])
            if dp and len(dp) > 0 and dp[0] is not None:
                point.dew_point = dp[0]
                has_data = True
            gh = hourly.get(f"geopotential_height_{lvl}hPa", [])
            if gh and len(gh) > 0 and gh[0] is not None:
                point.geopotential_height = gh[0]
                has_data = True

            level_points.append(point)
            if has_data:
                available.append(lvl)

        return PressureLevelResponse(
            status="ok",
            latitude=latitude,
            longitude=longitude,
            time=time_val,
            levels=level_points,
            available_levels=available,
            source="Open-Meteo",
            model="best_match",
            retrieved_at=retrieval_iso,
            cache_status="fresh",
        )

    async def get_marine_forecast(
        self,
        latitude: float,
        longitude: float,
        timezone_str: str = "auto",
    ) -> MarineResponse:
        """
        Fetch comprehensive marine forecast from Open-Meteo Marine API.
        Includes wave height, wave direction, wave period, wind waves, swell,
        ocean currents, and sea-surface temperature.
        """
        marine_url = settings.open_meteo_marine_url
        params = {
            "latitude": latitude,
            "longitude": longitude,
            "current": ",".join(MARINE_CURRENT_PARAMS + MARINE_HOURLY_PARAMS),
            "hourly": ",".join(MARINE_CURRENT_PARAMS + MARINE_HOURLY_PARAMS),
            "timezone": timezone_str,
        }
        retrieval_iso = datetime.now(timezone.utc).isoformat()
        try:
            raw = await self._fetch_with_retry(marine_url, params, max_retries=1, timeout=8.0)
            if raw:
                cur = raw.get("current", {})
                hourly_raw = raw.get("hourly", {})

                # Check if coordinates correspond to an ocean/marine location
                has_wave = cur.get("wave_height") is not None
                has_sst = cur.get("sea_surface_temperature") is not None
                is_marine = has_wave or has_sst

                current_data = MarineData(
                    sea_surface_temperature=cur.get("sea_surface_temperature"),
                    wave_height=cur.get("wave_height"),
                    wave_direction=cur.get("wave_direction"),
                    wave_period=cur.get("wave_period"),
                    wind_wave_height=cur.get("wind_wave_height"),
                    wind_wave_direction=cur.get("wind_wave_direction"),
                    wind_wave_period=cur.get("wind_wave_period"),
                    swell_wave_height=cur.get("swell_wave_height"),
                    swell_wave_direction=cur.get("swell_wave_direction"),
                    swell_wave_period=cur.get("swell_wave_period"),
                    ocean_current_velocity=cur.get("ocean_current_velocity"),
                    ocean_current_direction=cur.get("ocean_current_direction"),
                )

                hourly_points = []
                times = hourly_raw.get("time", [])
                for i in range(len(times)):
                    def _g(key: str):
                        arr = hourly_raw.get(key, [])
                        return arr[i] if i < len(arr) else None

                    hourly_points.append(
                        MarineHourlyPoint(
                            time=times[i],
                            wave_height=_g("wave_height"),
                            wave_direction=_g("wave_direction"),
                            wave_period=_g("wave_period"),
                            wind_wave_height=_g("wind_wave_height"),
                            wind_wave_direction=_g("wind_wave_direction"),
                            wind_wave_period=_g("wind_wave_period"),
                            swell_wave_height=_g("swell_wave_height"),
                            swell_wave_direction=_g("swell_wave_direction"),
                            swell_wave_period=_g("swell_wave_period"),
                            ocean_current_velocity=_g("ocean_current_velocity"),
                            ocean_current_direction=_g("ocean_current_direction"),
                            sea_surface_temperature=_g("sea_surface_temperature"),
                        )
                    )

                return MarineResponse(
                    status="ok",
                    latitude=raw.get("latitude", latitude),
                    longitude=raw.get("longitude", longitude),
                    source=ForecastSource(
                        provider="Open-Meteo Marine",
                        model="best_match",
                        retrieved_at=retrieval_iso,
                        valid_time=cur.get("time"),
                        cache_status="fresh",
                    ),
                    is_marine_location=is_marine,
                    current=current_data,
                    hourly=hourly_points,
                )
        except Exception as err:
            logger.warning(f"[Weather] Marine forecast error for ({latitude}, {longitude}): {err}")

        return MarineResponse(
            status="error",
            latitude=latitude,
            longitude=longitude,
            source=ForecastSource(
                provider="Open-Meteo Marine",
                model="unavailable",
                retrieved_at=retrieval_iso,
                valid_time=None,
                cache_status="unavailable",
            ),
            is_marine_location=False,
            error="Marine forecast data temporarily unavailable.",
        )

    async def get_air_quality(
        self,
        latitude: float,
        longitude: float,
        timezone_str: str = "auto",
    ) -> AirQualityResponse:
        """
        Fetch real atmospheric air quality data from Open-Meteo Air Quality API.
        Includes PM2.5, PM10, CO, NO2, SO2, O3, European AQI, and US AQI.
        """
        aq_url = settings.open_meteo_air_quality_url
        aq_vars = [
            "pm10",
            "pm2_5",
            "carbon_monoxide",
            "nitrogen_dioxide",
            "sulphur_dioxide",
            "ozone",
            "european_aqi",
            "us_aqi",
        ]
        params = {
            "latitude": latitude,
            "longitude": longitude,
            "current": ",".join(aq_vars),
            "hourly": ",".join(aq_vars),
            "timezone": timezone_str,
        }
        retrieval_iso = datetime.now(timezone.utc).isoformat()
        try:
            raw = await self._fetch_with_retry(aq_url, params, max_retries=1, timeout=8.0)
            if raw:
                cur = raw.get("current", {})
                hourly_raw = raw.get("hourly", {})

                current_aq = AirQualityCurrent(
                    time=cur.get("time"),
                    pm10=cur.get("pm10"),
                    pm2_5=cur.get("pm2_5"),
                    carbon_monoxide=cur.get("carbon_monoxide"),
                    nitrogen_dioxide=cur.get("nitrogen_dioxide"),
                    sulphur_dioxide=cur.get("sulphur_dioxide"),
                    ozone=cur.get("ozone"),
                    european_aqi=cur.get("european_aqi"),
                    us_aqi=cur.get("us_aqi"),
                )

                hourly_points = []
                times = hourly_raw.get("time", [])
                for i in range(len(times)):
                    def _g(key: str):
                        arr = hourly_raw.get(key, [])
                        return arr[i] if i < len(arr) else None

                    hourly_points.append(
                        AirQualityHourly(
                            time=times[i],
                            pm10=_g("pm10"),
                            pm2_5=_g("pm2_5"),
                            carbon_monoxide=_g("carbon_monoxide"),
                            nitrogen_dioxide=_g("nitrogen_dioxide"),
                            sulphur_dioxide=_g("sulphur_dioxide"),
                            ozone=_g("ozone"),
                            european_aqi=_g("european_aqi"),
                            us_aqi=_g("us_aqi"),
                        )
                    )

                return AirQualityResponse(
                    status="ok",
                    latitude=raw.get("latitude", latitude),
                    longitude=raw.get("longitude", longitude),
                    source=ForecastSource(
                        provider="Open-Meteo Air Quality",
                        model="best_match",
                        retrieved_at=retrieval_iso,
                        valid_time=cur.get("time"),
                        cache_status="fresh",
                    ),
                    current=current_aq,
                    hourly=hourly_points,
                )
        except Exception as err:
            logger.warning(f"[Weather] Air quality fetch error for ({latitude}, {longitude}): {err}")

        return AirQualityResponse(
            status="error",
            latitude=latitude,
            longitude=longitude,
            source=ForecastSource(
                provider="Open-Meteo Air Quality",
                model="unavailable",
                retrieved_at=retrieval_iso,
                valid_time=None,
                cache_status="unavailable",
            ),
            error="Air quality data temporarily unavailable.",
        )


# Singleton instance
weather_service = WeatherService()
