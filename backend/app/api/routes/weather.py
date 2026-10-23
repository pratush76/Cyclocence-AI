"""
Weather forecast routes.
Primary data source: Open-Meteo Forecast API.
Provides both the new /api/weather/forecast endpoint and legacy compatibility endpoints.
"""

from __future__ import annotations

from typing import List, Optional
from fastapi import APIRouter, Body, Query

from app.schemas.weather import (
    AirQualityResponse,
    MarineResponse,
    OpenMeteoForecastResponse,
    PointForecastRequest,
    PointForecastResponse,
    PressureLevelResponse,
    WeatherResponse,
)
from app.services.weather_service import weather_service
from app.utils.validation import validate_coordinates

router = APIRouter(tags=["Weather"])


@router.get(
    "/weather/forecast",
    response_model=OpenMeteoForecastResponse,
    summary="7-Day Weather Forecast (Open-Meteo)",
)
async def get_weather_forecast(
    latitude: float = Query(..., ge=-90.0, le=90.0, description="Latitude"),
    longitude: float = Query(..., ge=-180.0, le=180.0, description="Longitude"),
    timezone: str = Query("auto", description="Timezone (e.g. 'auto', 'Asia/Kolkata', 'UTC')"),
) -> OpenMeteoForecastResponse:
    """
    Retrieve a complete 7-day weather forecast for the given coordinates.

    Returns normalized JSON with:
    - current conditions (temperature, wind, pressure, humidity, etc.)
    - hourly forecast (168 hours / 7 days)
    - daily summary (7 days with min/max temps, sunrise/sunset, etc.)

    Data sourced from Open-Meteo (ECMWF/GFS models).
    Cached for 5 minutes per coordinate grid.
    """
    validate_coordinates(lat=latitude, lon=longitude)
    return await weather_service.get_forecast(latitude, longitude, timezone)


@router.get("/weather", response_model=WeatherResponse, summary="Get Atmospheric & Ocean Weather")
async def get_weather(
    lat: Optional[float] = Query(None, description="Latitude between -90.0 and 90.0"),
    lon: Optional[float] = Query(None, description="Longitude between -180.0 and 180.0"),
    location: Optional[str] = Query(None, description="Descriptive geographic location name"),
    model: str = Query("gfs", description="Weather forecast model"),
    parameters: Optional[str] = Query(None, description="Comma-separated parameters"),
    levels: Optional[str] = Query(None, description="Comma-separated levels"),
) -> WeatherResponse:
    """
    Retrieve current atmospheric conditions for coordinates.
    Now powered by Open-Meteo instead of Windy.
    """
    validate_coordinates(lat=lat, lon=lon)

    param_list = [p.strip() for p in parameters.split(",") if p.strip()] if parameters else None
    level_list = [lvl.strip() for lvl in levels.split(",") if lvl.strip()] if levels else None

    return await weather_service.get_current_weather(
        lat=lat,
        lon=lon,
        location_name=location,
        model=model,
        parameters=param_list,
        levels=level_list,
    )


@router.post("/weather/point-forecast", response_model=PointForecastResponse, summary="Point Forecast Timeseries (POST)")
async def post_point_forecast(
    body: PointForecastRequest = Body(...),
) -> PointForecastResponse:
    """
    Retrieve full multi-variable point forecast timeseries.
    Now powered by Open-Meteo.
    """
    validate_coordinates(lat=body.lat, lon=body.lon)
    return await weather_service.get_point_forecast(
        lat=body.lat,
        lon=body.lon,
        model=body.model,
        parameters=body.parameters,
        levels=body.levels,
    )


@router.get("/weather/point-forecast", response_model=PointForecastResponse, summary="Point Forecast Timeseries (GET)")
async def get_point_forecast_query(
    lat: float = Query(..., description="Latitude between -90.0 and 90.0"),
    lon: float = Query(..., description="Longitude between -180.0 and 180.0"),
    model: str = Query("gfs", description="Weather model"),
    parameters: Optional[str] = Query(None, description="Comma-separated parameters"),
    levels: Optional[str] = Query(None, description="Comma-separated pressure levels"),
) -> PointForecastResponse:
    """
    Retrieve full multi-variable point forecast timeseries via query parameters.
    Now powered by Open-Meteo.
    """
    validate_coordinates(lat=lat, lon=lon)
    param_list = [p.strip() for p in parameters.split(",") if p.strip()] if parameters else None
    level_list = [lvl.strip() for lvl in levels.split(",") if lvl.strip()] if levels else None

    return await weather_service.get_point_forecast(
        lat=lat,
        lon=lon,
        model=model,
        parameters=param_list,
        levels=level_list,
    )


@router.get(
    "/weather/pressure-levels",
    response_model=PressureLevelResponse,
    summary="Pressure-Level Atmospheric Data (Open-Meteo)",
)
async def get_pressure_level_data(
    latitude: float = Query(..., ge=-90.0, le=90.0, description="Latitude"),
    longitude: float = Query(..., ge=-180.0, le=180.0, description="Longitude"),
    levels: Optional[str] = Query(
        None,
        description="Comma-separated pressure levels in hPa (e.g. '850,500,300'). Defaults to all supported.",
    ),
    timezone: str = Query("auto", description="Timezone"),
) -> PressureLevelResponse:
    """
    Retrieve atmospheric data at specified pressure levels.

    Returns temperature, wind speed/direction, relative humidity, dew point,
    and geopotential height at each requested isobaric level.

    Supported levels: 1000, 975, 950, 925, 900, 850, 800, 700, 600, 500, 400, 300, 250, 200, 150 hPa.
    """
    validate_coordinates(lat=latitude, lon=longitude)
    level_list = None
    if levels:
        level_list = [int(l.strip()) for l in levels.split(",") if l.strip().isdigit()]
    return await weather_service.get_pressure_level_forecast(
        latitude, longitude, levels=level_list, timezone_str=timezone
    )


@router.get(
    "/weather/marine",
    response_model=MarineResponse,
    summary="Marine & Ocean Meteorological Forecast (Open-Meteo)",
)
async def get_marine_weather(
    latitude: float = Query(..., ge=-90.0, le=90.0, description="Latitude"),
    longitude: float = Query(..., ge=-180.0, le=180.0, description="Longitude"),
    timezone: str = Query("auto", description="Timezone"),
) -> MarineResponse:
    """
    Retrieve real marine meteorological and ocean state data.
    Provides wave height, period, direction, swell, wind waves, ocean currents,
    and sea surface temperature.
    """
    validate_coordinates(lat=latitude, lon=longitude)
    return await weather_service.get_marine_forecast(latitude, longitude, timezone)


@router.get(
    "/weather/air-quality",
    response_model=AirQualityResponse,
    summary="Air Quality Observations & Forecast (Open-Meteo)",
)
async def get_air_quality_data(
    latitude: float = Query(..., ge=-90.0, le=90.0, description="Latitude"),
    longitude: float = Query(..., ge=-180.0, le=180.0, description="Longitude"),
    timezone: str = Query("auto", description="Timezone"),
) -> AirQualityResponse:
    """
    Retrieve atmospheric air quality data.
    Provides PM2.5, PM10, CO, NO2, SO2, O3, European AQI, and US AQI.
    """
    validate_coordinates(lat=latitude, lon=longitude)
    return await weather_service.get_air_quality(latitude, longitude, timezone)

