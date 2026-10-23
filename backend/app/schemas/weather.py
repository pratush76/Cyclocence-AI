"""
Pydantic schemas for weather-related API responses.
Phase 1: Real Meteorological Data Foundation (Open-Meteo).
"""

from __future__ import annotations

from typing import Dict, List, Optional
from pydantic import BaseModel, Field


class WeatherDataPoint(BaseModel):
    """A single weather observation or forecast point with real meteorological parameters."""

    temperature_c: Optional[float] = Field(None, description="Temperature in Celsius")
    humidity_pct: Optional[float] = Field(None, ge=0, le=100, description="Relative humidity %")
    wind_speed_kmh: Optional[float] = Field(None, ge=0, description="Wind speed in km/h")
    wind_speed_ms: Optional[float] = Field(None, ge=0, description="Wind speed in m/s")
    wind_direction_deg: Optional[float] = Field(None, ge=0, lt=360, description="Wind direction 0-359°")
    pressure_hpa: Optional[float] = Field(None, description="Atmospheric pressure in hPa")
    dewpoint_c: Optional[float] = Field(None, description="Dew point in Celsius")
    wind_gust_kmh: Optional[float] = Field(None, ge=0, description="Wind gust speed in km/h")
    wind_gust_ms: Optional[float] = Field(None, ge=0, description="Wind gust speed in m/s")
    precipitation_mm: Optional[float] = Field(None, ge=0, description="Precipitation in mm")
    conv_precipitation_mm: Optional[float] = Field(None, ge=0, description="Convective precipitation in mm")
    snow_precipitation_mm: Optional[float] = Field(None, ge=0, description="Snowfall amount in mm")
    ptype: Optional[int] = Field(None, description="Precipitation type code")
    cloud_cover_pct: Optional[float] = Field(None, ge=0, le=100, description="Total cloud cover %")
    hclouds_pct: Optional[float] = Field(None, ge=0, le=100, description="High cloud cover %")
    mclouds_pct: Optional[float] = Field(None, ge=0, le=100, description="Medium cloud cover %")
    lclouds_pct: Optional[float] = Field(None, ge=0, le=100, description="Low cloud cover %")
    cape_jkg: Optional[float] = Field(None, description="CAPE convective available potential energy in J/kg")
    gh_m: Optional[float] = Field(None, description="Geopotential height in meters")
    # Ocean parameters
    wave_height_m: Optional[float] = Field(None, ge=0, description="Wave height in meters")
    wave_period_s: Optional[float] = Field(None, ge=0, description="Wave period in seconds")
    wave_direction_deg: Optional[float] = Field(None, ge=0, lt=360, description="Wave direction in degrees")
    waves_power_kwm: Optional[float] = Field(None, ge=0, description="Wave power in kW/m")
    wind_waves_m: Optional[float] = Field(None, ge=0, description="Wind wave height in meters")
    swell1_m: Optional[float] = Field(None, ge=0, description="Swell 1 wave height in meters")
    swell2_m: Optional[float] = Field(None, ge=0, description="Swell 2 wave height in meters")
    currents_speed_kmh: Optional[float] = Field(None, ge=0, description="Ocean currents speed in km/h")
    currents_direction_deg: Optional[float] = Field(None, ge=0, lt=360, description="Ocean currents direction in degrees")
    currents_tide_m: Optional[float] = Field(None, description="Currents tide height in meters")
    sea_surface_temp_c: Optional[float] = Field(None, description="Sea surface temperature in °C")


class WeatherResponse(BaseModel):
    """Response wrapper for legacy /api/weather."""

    status: str = "ok"
    source: str = Field(..., description="Data source identifier")
    model: Optional[str] = None
    location: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    data: Optional[WeatherDataPoint] = None
    timestamps: Optional[List[int]] = None
    series: Optional[Dict[str, List[Optional[float]]]] = None
    error: Optional[str] = None


class PointForecastRequest(BaseModel):
    """Request payload for legacy Point Forecast query."""

    lat: float = Field(..., ge=-90.0, le=90.0, description="Latitude between -90.0 and 90.0")
    lon: float = Field(..., ge=-180.0, le=180.0, description="Longitude between -180.0 and 180.0")
    model: str = Field(default="best_match", description="Weather forecast model")
    parameters: Optional[List[str]] = None
    levels: Optional[List[str]] = None


class PointForecastResponse(BaseModel):
    """Timeseries payload."""

    status: str = "ok"
    source: str = "open_meteo"
    model: str = "best_match"
    latitude: float
    longitude: float
    timestamps: List[int] = Field(default_factory=list)
    current: Optional[WeatherDataPoint] = None
    units: Dict[str, str] = Field(default_factory=dict)
    series: Dict[str, List[Optional[float]]] = Field(default_factory=dict)
    error: Optional[str] = None


# ══════════════════════════════════════════════════════════════
# Open-Meteo Normalized Meteorological Foundation Schemas (Phase 1)
# ══════════════════════════════════════════════════════════════


class ForecastLocation(BaseModel):
    """Geographic location metadata."""
    latitude: float
    longitude: float
    timezone: str = "auto"


class ForecastSource(BaseModel):
    """Data provenance and freshness metadata."""
    provider: str = "Open-Meteo"
    model: str = "best_match"
    retrieved_at: str
    valid_time: Optional[str] = None
    cache_status: str = "fresh"  # fresh | cached | stale | unavailable


class CurrentWeather(BaseModel):
    """Current weather conditions from Open-Meteo."""
    time: Optional[str] = None
    temperature: Optional[float] = None
    apparent_temperature: Optional[float] = None
    humidity: Optional[float] = None
    dew_point: Optional[float] = None
    pressure_msl: Optional[float] = None
    surface_pressure: Optional[float] = None
    wind_speed: Optional[float] = None
    wind_direction: Optional[float] = None
    wind_gust: Optional[float] = None
    wind_u: Optional[float] = Field(None, description="U-component of wind (derived from speed+direction)")
    wind_v: Optional[float] = Field(None, description="V-component of wind (derived from speed+direction)")
    wind_uv_derived_from: Optional[str] = Field(None, description="Source of wind U/V derivation")
    precipitation: Optional[float] = None
    rain: Optional[float] = None
    cloud_cover: Optional[float] = None
    weather_code: Optional[int] = None
    visibility: Optional[float] = Field(None, description="Visibility in meters")
    cape: Optional[float] = Field(None, description="CAPE in J/kg")


class HourlyForecast(BaseModel):
    """Single hourly forecast data point."""
    time: str
    temperature: Optional[float] = None
    apparent_temperature: Optional[float] = None
    humidity: Optional[float] = None
    dew_point: Optional[float] = None
    pressure_msl: Optional[float] = None
    surface_pressure: Optional[float] = None
    wind_speed: Optional[float] = None
    wind_direction: Optional[float] = None
    wind_gust: Optional[float] = None
    precipitation: Optional[float] = None
    rain: Optional[float] = None
    cloud_cover: Optional[float] = None
    weather_code: Optional[int] = None
    visibility: Optional[float] = Field(None, description="Visibility in meters")
    cape: Optional[float] = Field(None, description="CAPE in J/kg")


class DailyForecast(BaseModel):
    """Single daily forecast data point."""
    date: str
    weather_code: Optional[int] = None
    temperature_max: Optional[float] = None
    temperature_min: Optional[float] = None
    precipitation_sum: Optional[float] = None
    rain_sum: Optional[float] = None
    wind_speed_max: Optional[float] = None
    wind_gusts_max: Optional[float] = None
    wind_direction_dominant: Optional[float] = None
    sunrise: Optional[str] = None
    sunset: Optional[str] = None
    precipitation_probability_max: Optional[float] = None


class MarineData(BaseModel):
    """Marine meteorological data when available from Open-Meteo marine models."""
    sea_surface_temperature: Optional[float] = None
    wave_height: Optional[float] = None
    wave_direction: Optional[float] = None
    wave_period: Optional[float] = None
    wind_wave_height: Optional[float] = None
    wind_wave_direction: Optional[float] = None
    wind_wave_period: Optional[float] = None
    swell_wave_height: Optional[float] = None
    swell_wave_direction: Optional[float] = None
    swell_wave_period: Optional[float] = None
    ocean_current_velocity: Optional[float] = None
    ocean_current_direction: Optional[float] = None


class MarineHourlyPoint(BaseModel):
    """Hourly marine conditions."""
    time: str
    wave_height: Optional[float] = None
    wave_direction: Optional[float] = None
    wave_period: Optional[float] = None
    wind_wave_height: Optional[float] = None
    wind_wave_direction: Optional[float] = None
    wind_wave_period: Optional[float] = None
    swell_wave_height: Optional[float] = None
    swell_wave_direction: Optional[float] = None
    swell_wave_period: Optional[float] = None
    ocean_current_velocity: Optional[float] = None
    ocean_current_direction: Optional[float] = None
    sea_surface_temperature: Optional[float] = None


class MarineResponse(BaseModel):
    """Response wrapper for /api/weather/marine."""
    status: str = "ok"
    latitude: float
    longitude: float
    source: ForecastSource
    is_marine_location: bool = True
    current: MarineData = Field(default_factory=MarineData)
    hourly: List[MarineHourlyPoint] = Field(default_factory=list)
    error: Optional[str] = None


class AirQualityCurrent(BaseModel):
    """Current air quality variables."""
    time: Optional[str] = None
    pm10: Optional[float] = None
    pm2_5: Optional[float] = None
    carbon_monoxide: Optional[float] = None
    nitrogen_dioxide: Optional[float] = None
    sulphur_dioxide: Optional[float] = None
    ozone: Optional[float] = None
    european_aqi: Optional[float] = None
    us_aqi: Optional[float] = None


class AirQualityHourly(BaseModel):
    """Hourly air quality variables."""
    time: str
    pm10: Optional[float] = None
    pm2_5: Optional[float] = None
    carbon_monoxide: Optional[float] = None
    nitrogen_dioxide: Optional[float] = None
    sulphur_dioxide: Optional[float] = None
    ozone: Optional[float] = None
    european_aqi: Optional[float] = None
    us_aqi: Optional[float] = None


class AirQualityResponse(BaseModel):
    """Response wrapper for /api/weather/air-quality."""
    status: str = "ok"
    latitude: float
    longitude: float
    source: ForecastSource
    current: AirQualityCurrent = Field(default_factory=AirQualityCurrent)
    hourly: List[AirQualityHourly] = Field(default_factory=list)
    error: Optional[str] = None


class PressureLevelPoint(BaseModel):
    """Data at a single pressure level."""
    level_hpa: int
    temperature: Optional[float] = None
    wind_speed: Optional[float] = None
    wind_direction: Optional[float] = None
    relative_humidity: Optional[float] = None
    dew_point: Optional[float] = None
    geopotential_height: Optional[float] = None


class PressureLevelResponse(BaseModel):
    """Response for pressure-level data endpoint."""
    status: str = "ok"
    latitude: float
    longitude: float
    time: Optional[str] = None
    levels: List[PressureLevelPoint] = Field(default_factory=list)
    available_levels: List[int] = Field(default_factory=list)
    source: str = "Open-Meteo"
    model: str = "best_match"
    retrieved_at: Optional[str] = None
    cache_status: str = "fresh"
    error: Optional[str] = None


class OpenMeteoForecastResponse(BaseModel):
    """Normalized response from Open-Meteo backend service."""
    status: str = "ok"
    location: ForecastLocation
    source: ForecastSource
    current: Optional[CurrentWeather] = None
    hourly: List[HourlyForecast] = Field(default_factory=list)
    daily: List[DailyForecast] = Field(default_factory=list)
    marine: MarineData = Field(default_factory=MarineData)
    error: Optional[str] = None
