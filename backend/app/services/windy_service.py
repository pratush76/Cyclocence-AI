"""
Windy Point Forecast API v2 integration service.
Official API Documentation: https://api.windy.com/point-forecast/docs

Operates strictly against the real Windy Point Forecast API v2 endpoint via HTTP POST.
Never returns synthetic or mock weather metrics.
"""

from __future__ import annotations

import logging
import math
from typing import Any, Dict, List, Optional, Set
import httpx

from app.core.config import settings
from app.core.exceptions import ExternalServiceError, NotConfiguredError

logger = logging.getLogger(__name__)

WINDY_POINT_FORECAST_URL = "https://api.windy.com/api/point-forecast/v2"

# ── Supported Atmospheric Parameters ──
ATMOSPHERIC_PARAMETERS: List[str] = [
    "wind",
    "windGust",
    "temp",
    "dewpoint",
    "rh",
    "pressure",
    "precip",
    "convPrecip",
    "snowPrecip",
    "ptype",
    "cape",
    "clouds",
    "hclouds",
    "mclouds",
    "lclouds",
    "gh",
]

# ── Supported Ocean Parameters ──
OCEAN_PARAMETERS: List[str] = [
    "waves",
    "wavesPower",
    "windWaves",
    "swell1",
    "swell2",
    "currents",
    "currentsTide",
]

# ── Supported Air Quality Parameters ──
AIR_QUALITY_PARAMETERS: List[str] = [
    "aqi",
    "pm10",
    "pm2p5",
    "no2",
    "so2sm",
    "cosc",
    "go3",
    "dustsm",
]

ALL_SUPPORTED_PARAMETERS: Set[str] = set(
    ATMOSPHERIC_PARAMETERS + OCEAN_PARAMETERS + AIR_QUALITY_PARAMETERS
)

# Parameters that support isobaric upper-air levels
UPPER_AIR_COMPATIBLE_PARAMS: Set[str] = {
    "wind",
    "temp",
    "dewpoint",
    "rh",
    "gh",
}

# ── Supported Pressure Levels ──
ALL_SUPPORTED_LEVELS: List[str] = [
    "surface",
    "1000h",
    "950h",
    "925h",
    "900h",
    "850h",
    "800h",
    "700h",
    "600h",
    "500h",
    "400h",
    "300h",
    "200h",
    "150h",
]

# ── Supported Models ──
SUPPORTED_MODELS: List[str] = [
    "gfs",
    "ecmwf",
    "icon",
    "iconEu",
    "iconD2",
    "arome",
    "namConus",
    "hrrrConus",
    "cams",
    "wavewatch",
]


class WindyService:
    """Production client for the official Windy Point Forecast API v2."""

    def __init__(self) -> None:
        self.base_url = settings.windy_api_base_url or WINDY_POINT_FORECAST_URL

    @property
    def api_key(self) -> str:
        """Point Forecast API key loaded securely from backend environment."""
        return settings.effective_windy_point_forecast_key

    @property
    def is_configured(self) -> bool:
        """Returns True if a valid Windy Point Forecast key is present."""
        return bool(self.api_key)

    def validate_and_filter_parameters(
        self,
        parameters: Optional[List[str]],
        levels: Optional[List[str]],
    ) -> tuple[List[str], List[str]]:
        """
        Validates and sanitizes parameters and pressure levels.
        Prevents requesting unsupported combinations.
        """
        # Default standard telemetry suite
        if not parameters:
            req_params = ["wind", "windGust", "temp", "dewpoint", "rh", "pressure", "precip", "clouds"]
        else:
            # Filter to known supported parameters
            req_params = [p for p in parameters if p in ALL_SUPPORTED_PARAMETERS]
            if not req_params:
                req_params = ["wind", "temp", "rh", "pressure", "precip"]

        if not levels:
            req_levels = ["surface"]
        else:
            req_levels = [lvl for lvl in levels if lvl in ALL_SUPPORTED_LEVELS]
            if not req_levels:
                req_levels = ["surface"]

        return req_params, req_levels

    async def get_point_forecast(
        self,
        lat: float,
        lon: float,
        model: str = "gfs",
        parameters: Optional[List[str]] = None,
        levels: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Execute POST request against official Windy Point Forecast API v2.
        Raises NotConfiguredError if API key is missing.
        Raises ExternalServiceError if upstream fails or returns non-200.
        Zero synthetic or mock data.
        """
        if not self.is_configured:
            logger.warning("[Windy Service] WINDY_POINT_FORECAST_API_KEY is not configured in backend/.env")
            raise NotConfiguredError("WINDY_POINT_FORECAST_API_KEY")

        clean_params, clean_levels = self.validate_and_filter_parameters(parameters, levels)

        payload: Dict[str, Any] = {
            "lat": lat,
            "lon": lon,
            "model": model if model in SUPPORTED_MODELS else "gfs",
            "parameters": clean_params,
            "levels": clean_levels,
            "key": self.api_key,
        }

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.post(self.base_url, json=payload)
                if response.status_code != 200:
                    err_snippet = response.text[:300]
                    logger.warning("[Windy Point Forecast API Error] HTTP %s: %s", response.status_code, err_snippet)
                    raise ExternalServiceError(
                        service="Windy Point Forecast API",
                        detail=f"HTTP {response.status_code}: {err_snippet}",
                    )

                raw_data = response.json()
                return self.parse_point_forecast(raw_data, lat=lat, lon=lon, model=payload["model"], levels=clean_levels)

        except httpx.RequestError as exc:
            logger.error("[Windy Point Forecast API Network Error] %s", exc)
            raise ExternalServiceError(
                service="Windy Point Forecast API",
                detail=f"Network communication failed: {str(exc)}",
            ) from exc

    def parse_point_forecast(
        self,
        raw: Dict[str, Any],
        lat: float,
        lon: float,
        model: str = "gfs",
        levels: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Parses and standardizes native Windy Point Forecast JSON output.
        Converts:
          - Kelvin -> °C (temp, dewpoint)
          - Pa -> hPa (pressure)
          - u, v wind components (m/s) -> speed (km/h & m/s) and meteorological direction (0-359°)
          - Wind gust m/s -> km/h
          - Precipitation, Waves, Clouds, Air Quality
        Extracts both the current observation point and full multi-level timeseries.
        """
        ts_list: List[int] = raw.get("ts", [])
        units: Dict[str, str] = raw.get("units", {})

        series: Dict[str, List[Optional[float]]] = {}
        target_levels = levels or ["surface"]
        primary_level = target_levels[0] if target_levels else "surface"

        # ── 1. Temperature Timeseries (Kelvin -> Celsius) ──
        for lvl in target_levels:
            k_key = f"temp-{lvl}"
            if k_key in raw:
                c_vals = [
                    round(v - 273.15, 2) if v is not None else None
                    for v in raw[k_key]
                ]
                series[f"temp_{lvl}_c"] = c_vals

        # ── 2. Dewpoint Timeseries (Kelvin -> Celsius) ──
        for lvl in target_levels:
            k_key = f"dewpoint-{lvl}"
            if k_key in raw:
                c_vals = [
                    round(v - 273.15, 2) if v is not None else None
                    for v in raw[k_key]
                ]
                series[f"dewpoint_{lvl}_c"] = c_vals

        # ── 3. Pressure Timeseries (Pa -> hPa) ──
        for lvl in target_levels:
            p_key = f"pressure-{lvl}"
            if p_key in raw:
                hpa_vals = [
                    round(v / 100.0, 2) if v is not None else None
                    for v in raw[p_key]
                ]
                series[f"pressure_{lvl}_hpa"] = hpa_vals

        # ── 4. Wind Speed & Direction (u, v in m/s -> speed km/h, m/s, direction °) ──
        for lvl in target_levels:
            u_key = f"wind_u-{lvl}"
            v_key = f"wind_v-{lvl}"
            if u_key in raw and v_key in raw:
                u_list = raw[u_key]
                v_list = raw[v_key]
                speed_kmh_list: List[Optional[float]] = []
                speed_ms_list: List[Optional[float]] = []
                dir_deg_list: List[Optional[float]] = []

                for u, v in zip(u_list, v_list):
                    if u is not None and v is not None:
                        spd_ms = math.hypot(u, v)
                        spd_kmh = spd_ms * 3.6
                        # Meteorological direction (direction from which wind blows)
                        direction_deg = (math.atan2(-u, -v) * 180.0 / math.pi + 360.0) % 360.0
                        speed_ms_list.append(round(spd_ms, 2))
                        speed_kmh_list.append(round(spd_kmh, 1))
                        dir_deg_list.append(round(direction_deg, 1))
                    else:
                        speed_ms_list.append(None)
                        speed_kmh_list.append(None)
                        dir_deg_list.append(None)

                series[f"wind_speed_{lvl}_kmh"] = speed_kmh_list
                series[f"wind_speed_{lvl}_ms"] = speed_ms_list
                series[f"wind_dir_{lvl}_deg"] = dir_deg_list

        # ── 5. Wind Gust (m/s -> km/h & m/s) ──
        if "windGust-surface" in raw:
            gust_ms_vals = [round(v, 2) if v is not None else None for v in raw["windGust-surface"]]
            gust_kmh_vals = [round(v * 3.6, 1) if v is not None else None for v in raw["windGust-surface"]]
            series["wind_gust_kmh"] = gust_kmh_vals
            series["wind_gust_ms"] = gust_ms_vals

        # ── 6. Relative Humidity (%) ──
        for lvl in target_levels:
            rh_key = f"rh-{lvl}"
            if rh_key in raw:
                series[f"rh_{lvl}_pct"] = [round(float(v), 1) if v is not None else None for v in raw[rh_key]]

        # ── 7. Precipitation (mm) ──
        if "precip-surface" in raw:
            series["precip_mm"] = [round(float(v), 2) if v is not None else None for v in raw["precip-surface"]]
        if "convPrecip-surface" in raw:
            series["conv_precip_mm"] = [round(float(v), 2) if v is not None else None for v in raw["convPrecip-surface"]]
        if "snowPrecip-surface" in raw:
            series["snow_precip_mm"] = [round(float(v), 2) if v is not None else None for v in raw["snowPrecip-surface"]]
        if "ptype-surface" in raw:
            series["ptype"] = [int(v) if v is not None else None for v in raw["ptype-surface"]]

        # ── 8. Clouds (%) ──
        if "clouds-surface" in raw:
            series["clouds_pct"] = [round(float(v), 1) if v is not None else None for v in raw["clouds-surface"]]
        if "hclouds-surface" in raw:
            series["hclouds_pct"] = [round(float(v), 1) if v is not None else None for v in raw["hclouds-surface"]]
        if "mclouds-surface" in raw:
            series["mclouds_pct"] = [round(float(v), 1) if v is not None else None for v in raw["mclouds-surface"]]
        if "lclouds-surface" in raw:
            series["lclouds_pct"] = [round(float(v), 1) if v is not None else None for v in raw["lclouds-surface"]]

        # ── 9. CAPE & Geopotential Height ──
        if "cape-surface" in raw:
            series["cape_jkg"] = [round(float(v), 1) if v is not None else None for v in raw["cape-surface"]]
        for lvl in target_levels:
            gh_key = f"gh-{lvl}"
            if gh_key in raw:
                series[f"gh_{lvl}_m"] = [round(float(v), 1) if v is not None else None for v in raw[gh_key]]

        # ── 10. Ocean Telemetry ──
        if "waves_height-surface" in raw:
            series["wave_height_m"] = [round(float(v), 2) if v is not None else None for v in raw["waves_height-surface"]]
        if "waves_period-surface" in raw:
            series["wave_period_s"] = [round(float(v), 1) if v is not None else None for v in raw["waves_period-surface"]]
        if "waves_direction-surface" in raw:
            series["wave_direction_deg"] = [round(float(v), 1) if v is not None else None for v in raw["waves_direction-surface"]]
        if "wavesPower-surface" in raw:
            series["waves_power_kwm"] = [round(float(v), 2) if v is not None else None for v in raw["wavesPower-surface"]]
        if "windWaves-surface" in raw:
            series["wind_waves_m"] = [round(float(v), 2) if v is not None else None for v in raw["windWaves-surface"]]
        if "swell1_height-surface" in raw:
            series["swell1_m"] = [round(float(v), 2) if v is not None else None for v in raw["swell1_height-surface"]]
        if "swell2_height-surface" in raw:
            series["swell2_m"] = [round(float(v), 2) if v is not None else None for v in raw["swell2_height-surface"]]
        if "currents_u-surface" in raw and "currents_v-surface" in raw:
            cu_list = raw["currents_u-surface"]
            cv_list = raw["currents_v-surface"]
            c_spd_list: List[Optional[float]] = []
            c_dir_list: List[Optional[float]] = []
            for cu, cv in zip(cu_list, cv_list):
                if cu is not None and cv is not None:
                    c_spd = math.hypot(cu, cv) * 3.6
                    c_dir = (math.atan2(-cu, -cv) * 180.0 / math.pi + 360.0) % 360.0
                    c_spd_list.append(round(c_spd, 2))
                    c_dir_list.append(round(c_dir, 1))
                else:
                    c_spd_list.append(None)
                    c_dir_list.append(None)
            series["currents_speed_kmh"] = c_spd_list
            series["currents_direction_deg"] = c_dir_list
        if "currentsTide-surface" in raw:
            series["currents_tide_m"] = [round(float(v), 2) if v is not None else None for v in raw["currentsTide-surface"]]

        # ── 11. Air Quality ──
        for aq_param in ["aqi", "pm10", "pm2p5", "no2", "so2sm", "cosc", "go3", "dustsm"]:
            aq_key = f"{aq_param}-surface"
            if aq_key in raw:
                series[aq_param] = [round(float(v), 3) if v is not None else None for v in raw[aq_key]]

        # ── 12. Current Observation Point (index 0) ──
        def _get_first(key: str) -> Optional[float]:
            val_list = series.get(key)
            if val_list and len(val_list) > 0:
                return val_list[0]
            return None

        current_data = {
            "temperature_c": _get_first(f"temp_{primary_level}_c") or _get_first("temp_surface_c"),
            "humidity_pct": _get_first(f"rh_{primary_level}_pct") or _get_first("rh_surface_pct"),
            "wind_speed_kmh": _get_first(f"wind_speed_{primary_level}_kmh") or _get_first("wind_speed_surface_kmh"),
            "wind_speed_ms": _get_first(f"wind_speed_{primary_level}_ms") or _get_first("wind_speed_surface_ms"),
            "wind_direction_deg": _get_first(f"wind_dir_{primary_level}_deg") or _get_first("wind_dir_surface_deg"),
            "pressure_hpa": _get_first(f"pressure_{primary_level}_hpa") or _get_first("pressure_surface_hpa"),
            "dewpoint_c": _get_first(f"dewpoint_{primary_level}_c") or _get_first("dewpoint_surface_c"),
            "wind_gust_kmh": _get_first("wind_gust_kmh"),
            "wind_gust_ms": _get_first("wind_gust_ms"),
            "precipitation_mm": _get_first("precip_mm"),
            "conv_precipitation_mm": _get_first("conv_precip_mm"),
            "snow_precipitation_mm": _get_first("snow_precip_mm"),
            "ptype": int(_get_first("ptype")) if _get_first("ptype") is not None else None,
            "cloud_cover_pct": _get_first("clouds_pct"),
            "hclouds_pct": _get_first("hclouds_pct"),
            "mclouds_pct": _get_first("mclouds_pct"),
            "lclouds_pct": _get_first("lclouds_pct"),
            "cape_jkg": _get_first("cape_jkg"),
            "gh_m": _get_first(f"gh_{primary_level}_m") or _get_first("gh_surface_m"),
            "wave_height_m": _get_first("wave_height_m"),
            "wave_period_s": _get_first("wave_period_s"),
            "wave_direction_deg": _get_first("wave_direction_deg"),
            "waves_power_kwm": _get_first("waves_power_kwm"),
            "wind_waves_m": _get_first("wind_waves_m"),
            "swell1_m": _get_first("swell1_m"),
            "swell2_m": _get_first("swell2_m"),
            "currents_speed_kmh": _get_first("currents_speed_kmh"),
            "currents_direction_deg": _get_first("currents_direction_deg"),
            "currents_tide_m": _get_first("currents_tide_m"),
            "sea_surface_temp_c": None,
            "aqi": _get_first("aqi"),
            "pm10": _get_first("pm10"),
            "pm2p5": _get_first("pm2p5"),
            "no2": _get_first("no2"),
            "so2sm": _get_first("so2sm"),
            "cosc": _get_first("cosc"),
            "go3": _get_first("go3"),
            "dustsm": _get_first("dustsm"),
        }

        return {
            "status": "ok",
            "source": "windy_point_forecast_v2",
            "model": model,
            "latitude": lat,
            "longitude": lon,
            "timestamps": ts_list,
            "units": units,
            "current": current_data,
            "data": current_data,  # Compatibility alias for current weather cards
            "series": series,
            "raw": raw,
        }


# Singleton instance
windy_service = WindyService()
