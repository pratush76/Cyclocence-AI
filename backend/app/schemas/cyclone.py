"""
Pydantic schemas for cyclone-related API requests and responses.

Defines typed data transfer objects for:
1. Official Warning-Center Cyclone Telemetry & Observed Tracks (Step 5)
2. Non-ML GFS Numerical Cyclone Detection & Tracking (Step 6)
3. ML Cyclone Predictions (Placeholder / Inactive until trained)
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, ConfigDict, Field


# ═══════════════════════════════════════════════════════════════
# 1. CORE TRACK & GEOGRAPHIC PRIMITIVES
# ═══════════════════════════════════════════════════════════════

class TrackPoint(BaseModel):
    """Represents a coordinate along a cyclone's past observed or forecast track."""

    model_config = ConfigDict(populate_by_name=True)

    latitude: float = Field(..., ge=-90.0, le=90.0, description="Latitude in decimal degrees")
    longitude: float = Field(..., ge=-180.0, le=180.0, description="Longitude in decimal degrees")
    timestamp: str = Field(..., description="Observation or forecast milestone timestamp (UTC/Source)")
    wind_speed: Optional[float] = Field(None, alias="windSpeed", ge=0, description="Wind speed in km/h or knots at this point")
    pressure: Optional[float] = Field(None, description="Atmospheric pressure in hPa at this point")
    classification: Optional[str] = Field(None, description="Intensity classification at this point")
    normalized_category: Optional[str] = Field(None, alias="normalizedCategory", description="Normalized display tier (TD|TS|STS|TY|STY|UNKNOWN)")


class ConePoint(BaseModel):
    """Represents a single vertex of the cone of uncertainty polygon."""

    model_config = ConfigDict(populate_by_name=True)

    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)


# ═══════════════════════════════════════════════════════════════
# 2. OFFICIAL WARNING-CENTER CYCLONE SCHEMAS (STEP 5)
# ═══════════════════════════════════════════════════════════════

class CycloneIntensity(BaseModel):
    """Normalized intensity metadata."""

    model_config = ConfigDict(populate_by_name=True)

    maximum_wind_kmh: Optional[float] = Field(None, alias="maxWindKmh")
    maximum_wind_knots: Optional[float] = Field(None, alias="maxWindKnots")
    central_pressure_hpa: Optional[float] = Field(None, alias="centralPressureHpa")
    category: Optional[str] = None
    wind_speed_unit: str = Field("km/h", alias="windSpeedUnit")
    pressure_unit: str = Field("hPa", alias="pressureUnit")


class CycloneMovement(BaseModel):
    """Movement direction and translation speed."""

    model_config = ConfigDict(populate_by_name=True)

    direction: Optional[str] = None
    direction_degrees: Optional[float] = Field(None, alias="directionDegrees")
    speed_kmh: Optional[float] = Field(None, alias="speedKmh")
    speed_knots: Optional[float] = Field(None, alias="speedKnots")
    is_calculated: bool = Field(False, alias="isCalculated", description="True if derived from consecutive positions")
    attribution: str = Field("Official agency report", description="Measurement provenance")


class ProviderStatus(BaseModel):
    """Operational availability and freshness telemetry for a single meteorological provider."""

    model_config = ConfigDict(populate_by_name=True)

    provider: str
    status: str = Field(
        "operational_no_storms",
        description="operational_warnings | operational_disturbances | operational_no_storms | blocked | timed_out | unavailable",
    )
    basins: List[str] = Field(default_factory=list)
    retrieved_at: str = Field(..., alias="retrievedAt")
    advisory_issue_time: Optional[str] = Field(None, alias="advisoryIssueTime")
    active_count: int = Field(0, alias="activeCount")
    disturbance_count: int = Field(0, alias="disturbanceCount")
    endpoint: Optional[str] = None
    detail: Optional[str] = None


class Cyclone(BaseModel):
    """Model for active official warning center cyclone telemetry."""

    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(..., description="Unique cyclone identifier (e.g. EP122026, BOB-01)")
    canonical_id: Optional[str] = Field(None, alias="canonicalId", description="Normalized WMO-style canonical identifier")
    original_id: Optional[str] = Field(None, alias="originalId", description="Original agency identifier before canonical normalization")
    name: str = Field(..., description="Cyclone system name (e.g. Lowell, Dana)")
    basin: str = Field("Global", description="Ocean basin e.g. North Indian Ocean, Eastern Pacific, Atlantic")
    status: str = Field("active", description="Current system status e.g. Active, Intensifying, Monitoring")
    agency: Optional[str] = Field(None, description="Primary reporting meteorological agency")
    classification_tier: str = Field(
        "tropical_storm_or_cyclone",
        alias="classificationTier",
        description="official_named_cyclone | tropical_storm_or_cyclone | tropical_depression | developing_disturbance | supplementary",
    )
    is_disturbance: bool = Field(False, alias="isDisturbance")
    is_supplementary: bool = Field(False, alias="isSupplementary")
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    wind_speed: Optional[float] = Field(None, alias="windSpeed", ge=0, description="Wind speed in km/h (provider native averaging period)")
    wind_averaging_period: str = Field("1min", alias="windAveragingPeriod", description="Sustained wind averaging period: 1min | 3min | 10min")
    wind_speed_1min_kmh: Optional[float] = Field(None, alias="windSpeed1minKmh", ge=0, description="Explicit 1-minute equivalent wind speed in km/h when converted")
    original_wind_value: Optional[float] = Field(None, alias="originalWindValue", ge=0, description="Raw sustained wind numeric value reported by agency before unit conversion")
    original_wind_unit: Optional[str] = Field(None, alias="originalWindUnit", description="Original wind unit reported by agency (kt | km/h | m/s)")
    wind_normalization_method: str = Field(
        "unavailable",
        alias="windNormalizationMethod",
        description="direct_1min | wmo_factor_3min_to_1min | wmo_factor_10min_to_1min | agency_classification_only | unavailable",
    )
    normalized_category: str = Field(
        "UNKNOWN",
        alias="normalizedCategory",
        description="Normalized display category: TD | TS | STS | TY | STY | UNKNOWN",
    )
    normalized_category_label: str = Field(
        "Unknown Intensity",
        alias="normalizedCategoryLabel",
        description="Human-readable normalized display category label",
    )
    classification_source: Optional[str] = Field(None, alias="classificationSource", description="Authoritative agency or rule providing intensity classification")
    pressure: Optional[float] = Field(None, description="Central pressure in hPa")
    movement_direction: Optional[str] = Field(None, alias="movementDirection", description="Direction of movement (e.g. NW, 280°)")
    movement_speed_kmh: Optional[float] = Field(None, alias="movementSpeedKmh", description="Translation speed in km/h")
    last_updated: str = Field(..., alias="lastUpdated", description="Timestamp of latest observation (source time)")
    observation_time: Optional[str] = Field(None, alias="observationTime", description="Valid UTC timestamp of latest meteorological fix")
    advisory_issue_time: Optional[str] = Field(None, alias="advisoryIssueTime", description="UTC timestamp when agency bulletin/advisory was issued")
    freshness_status: Optional[str] = Field(None, alias="freshnessStatus", description="Fresh | Aging | Stale Advisory")
    source: str = Field("Official Warning Center", description="Official agency attribution e.g. IMD, NHC, JTWC")
    category: Optional[str] = Field(None, description="Cyclone intensity classification")
    forecast_landfall: Optional[str] = Field(None, alias="forecastLandfall", description="Official landfall advisory if issued")
    past_track: List[TrackPoint] = Field(default_factory=list, alias="pastTrack", description="Chronological observed track")
    forecast_track: List[TrackPoint] = Field(default_factory=list, alias="forecastTrack", description="Official agency forecast guidance")
    cone: List[ConePoint] = Field(default_factory=list, description="Official cone of uncertainty")


class CycloneTrack(BaseModel):
    """Model for past observed track, official agency forecast track, and uncertainty cone."""

    model_config = ConfigDict(populate_by_name=True)

    cyclone_id: str = Field(..., alias="cycloneId")
    past_track: List[TrackPoint] = Field(default_factory=list, alias="pastTrack")
    forecast_track: List[TrackPoint] = Field(default_factory=list, alias="forecastTrack")
    cone: List[ConePoint] = Field(default_factory=list)
    source: str = Field("Official Warning Center", description="Data source indicator")


class ActiveCyclonesResponse(BaseModel):
    """Response container for all active official warning-center cyclones."""

    model_config = ConfigDict(populate_by_name=True)

    status: str = Field("OK", description="Status e.g. OK or UNAVAILABLE")
    available: bool = Field(True, description="True if upstream warning center feed responded successfully")
    source: Optional[str] = Field("Official Warning Centers", description="Primary data sources queried")
    updated_at: str = Field(..., alias="updatedAt", description="Response generation timestamp")
    retrieved_at: Optional[str] = Field(None, alias="retrievedAt", description="Backend retrieval UTC timestamp")
    count: Optional[int] = Field(0, description="Number of currently active cyclone systems matching filter (or global total), null if unavailable")
    total_active_count: Optional[int] = Field(None, alias="totalActiveCount", description="Unfiltered global count of active official cyclones")
    disturbance_count: int = Field(0, alias="disturbanceCount", description="Number of active developing disturbances / Invests")
    intensity_counts: Dict[str, int] = Field(default_factory=dict, alias="intensityCounts", description="Counts across STY, TY, STS, TS, TD, UNKNOWN")
    cyclones: List[Cyclone] = Field(default_factory=list, description="List of active cyclone objects")
    disturbances: List[Cyclone] = Field(default_factory=list, description="Developing tropical disturbances / Invests kept separate from active cyclones")
    provider_statuses: Dict[str, ProviderStatus] = Field(
        default_factory=dict,
        alias="providerStatuses",
        description="Per-agency live availability, issue time, and gap telemetry",
    )
    error: Optional[str] = Field(None, description="Error explanation if unavailable")


class IntensityCategorySummary(BaseModel):
    """Summary bucket for one normalized tropical cyclone display category."""

    model_config = ConfigDict(populate_by_name=True)

    code: str = Field(..., description="TD | TS | STS | TY | STY")
    label: str
    wind_range_label: str = Field(..., alias="windRangeLabel")
    min_wind_kmh: float = Field(..., alias="minWindKmh")
    max_wind_kmh: Optional[float] = Field(None, alias="maxWindKmh")
    color: str
    count: int = 0
    storm_ids: List[str] = Field(default_factory=list, alias="stormIds")


class IntensitySummaryResponse(BaseModel):
    """Global multi-intensity live cyclone summary and provider telemetry."""

    model_config = ConfigDict(populate_by_name=True)

    status: str = Field("OK")
    available: bool = True
    updated_at: str = Field(..., alias="updatedAt")
    retrieved_at: Optional[str] = Field(None, alias="retrievedAt")
    latest_provider_update: Optional[str] = Field(None, alias="latestProviderUpdate")
    total_active_cyclones: int = Field(0, alias="totalActiveCyclones")
    disturbance_count: int = Field(0, alias="disturbanceCount")
    unknown_intensity_count: int = Field(0, alias="unknownIntensityCount")
    counts_by_intensity: Dict[str, int] = Field(default_factory=dict, alias="countsByIntensity")
    categories: List[IntensityCategorySummary] = Field(default_factory=list)
    basin_counts: Dict[str, int] = Field(default_factory=dict, alias="basinCounts")
    provider_statuses: Dict[str, ProviderStatus] = Field(default_factory=dict, alias="providerStatuses")
    wind_normalization_policy: Dict[str, Any] = Field(default_factory=dict, alias="windNormalizationPolicy")


# ═══════════════════════════════════════════════════════════════
# 3. NON-ML GFS CYCLONE DETECTION & TRACKING SCHEMAS (STEP 6)
# ═══════════════════════════════════════════════════════════════

class GeoCenter(BaseModel):
    """Geographic position of detected center."""

    model_config = ConfigDict(populate_by_name=True)

    latitude: float = Field(..., ge=-90.0, le=90.0, description="Latitude in decimal degrees")
    longitude: float = Field(..., ge=-180.0, le=180.0, description="Longitude in decimal degrees")


class DetectedIntensity(BaseModel):
    """Model-derived cyclone intensity estimates."""

    model_config = ConfigDict(populate_by_name=True)

    central_pressure_hpa: float = Field(..., alias="centralPressureHpa", description="Minimum central pressure from GFS (hPa)")
    max_wind_10m_kmh: float = Field(..., alias="maxWind10mKmh", description="Maximum 10m wind within circulation radius (km/h)")
    max_wind_10m_knots: float = Field(..., alias="maxWind10mKnots", description="Maximum 10m wind (knots)")
    max_wind_850_kmh: Optional[float] = Field(None, alias="maxWind850Kmh", description="Maximum 850 hPa wind (km/h)")
    pressure_drop_hpa: float = Field(..., alias="pressureDropHpa", description="Pressure deficit below environmental background")
    attribution: str = Field("Model-derived intensity estimate (source: NOAA GFS)", description="Intensity provenance")


class DetectedMovement(BaseModel):
    """Movement vector derived from GFS detection history."""

    model_config = ConfigDict(populate_by_name=True)

    direction_degrees: Optional[float] = Field(None, alias="directionDegrees")
    direction_cardinal: Optional[str] = Field(None, alias="directionCardinal")
    speed_kmh: Optional[float] = Field(None, alias="speedKmh")
    speed_knots: Optional[float] = Field(None, alias="speedKnots")
    distance_moved_km: Optional[float] = Field(None, alias="distanceMovedKm")
    time_delta_hours: Optional[float] = Field(None, alias="timeDeltaHours")
    attribution: str = Field("Calculated from GFS-detected centers", description="Movement provenance")


class DetectedCycloneObservation(BaseModel):
    """Individual detection point along a GFS-derived cyclone track."""

    model_config = ConfigDict(populate_by_name=True)

    timestamp: str = Field(..., description="GFS valid time (ISO 8601 UTC)")
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    central_pressure: float = Field(..., alias="centralPressure")
    max_wind_10m: float = Field(..., alias="maxWind10m")
    vorticity_850: Optional[float] = Field(None, alias="vorticity850", description="850 hPa relative vorticity in 10^-5 s^-1")
    detection_score: float = Field(..., alias="detectionScore", ge=0.0, le=100.0)
    classification: str = Field(..., description="TROPICAL CYCLONE CANDIDATE, SUBTROPICAL/UNCERTAIN, NON-TROPICAL LOW")


class DetectedCyclone(BaseModel):
    """Complete representation of a system detected by the non-ML meteorological algorithm."""

    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(..., description="Stable internal track identifier (e.g. GFS-DET-20260910-01)")
    name: Optional[str] = Field(None, description="Official name if cross-referenced, otherwise null")
    classification: str = Field(..., description="TROPICAL CYCLONE CANDIDATE, SUBTROPICAL/UNCERTAIN, NON-TROPICAL LOW")
    basin: str = Field("Global", description="Basin of origin/presence")
    status: str = Field("active", description="active / dissipated")
    source: str = Field("NOAA GFS derived", description="Source indicator")
    detection_method: str = Field("Meteorological algorithm", description="Detection method")
    intensity_label: str = Field("Model-derived estimate", description="Intensity label")
    valid_time: str = Field(..., alias="validTime", description="Current GFS analysis valid time")
    center: GeoCenter
    intensity: DetectedIntensity
    movement: DetectedMovement
    vorticity_850_peak: Optional[float] = Field(None, alias="vorticity850Peak", description="Peak 850 hPa relative vorticity (10^-5 s^-1)")
    circulation_closed: bool = Field(..., alias="circulationClosed", description="True if low-level circulation is closed across 4 quadrants")
    detection_score: float = Field(..., alias="detectionScore", ge=0.0, le=100.0, description="Cyclone Detection Score (0-100%)")
    track: List[DetectedCycloneObservation] = Field(default_factory=list, description="Historical observed track from GFS cycles")


class DetectedCycloneTrack(BaseModel):
    """Historical and current detection trajectory for a specific system."""

    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(..., description="Track identifier")
    name: Optional[str] = None
    source: str = Field("NOAA GFS derived")
    observations: List[DetectedCycloneObservation] = Field(default_factory=list)


class OfficialValidationComparison(BaseModel):
    """Validation report comparing GFS-detected center with official warning-center position."""

    model_config = ConfigDict(populate_by_name=True)

    status: str = Field("validated", description="validated / no_official_storm_to_compare")
    official_cyclone_id: Optional[str] = Field(None, alias="officialCycloneId")
    official_name: Optional[str] = Field(None, alias="officialName")
    official_source: Optional[str] = Field(None, alias="officialSource")
    official_center: Optional[GeoCenter] = Field(None, alias="officialCenter")
    detected_id: Optional[str] = Field(None, alias="detectedId")
    detected_center: Optional[GeoCenter] = Field(None, alias="detectedCenter")
    distance_error_km: Optional[float] = Field(None, alias="distanceErrorKm", description="Great-circle distance error (km)")
    distance_error_nm: Optional[float] = Field(None, alias="distanceErrorNm", description="Distance error (nautical miles)")
    intensity_difference_pressure_hpa: Optional[float] = Field(None, alias="intensityDifferencePressureHpa")
    intensity_difference_wind_kmh: Optional[float] = Field(None, alias="intensityDifferenceWindKmh")
    notes: str = Field("Validation against official warning agency position (Not an AI accuracy metric)")


class CycloneDetectionResponse(BaseModel):
    """Response returned by GET /api/cyclone/detected."""

    model_config = ConfigDict(populate_by_name=True)

    available: bool = Field(True, description="True if GFS numerical data was successfully analyzed")
    source: str = Field("NOAA GFS derived", description="Source data foundation")
    detection_method: str = Field("Meteorological algorithm (Non-ML)", description="Method indicator")
    gfs_run_time: Optional[str] = Field(None, alias="gfsRunTime")
    valid_time: Optional[str] = Field(None, alias="validTime")
    region: Dict[str, float] = Field(default_factory=dict, description="Analyzed geographic bounds")
    candidates_found: int = Field(0, alias="candidatesFound", description="Total pressure minima evaluated")
    candidates_classified: int = Field(0, alias="candidatesClassified", description="Candidates meeting classification thresholds")
    active_cyclones_count: int = Field(0, alias="activeCyclonesCount", description="Number of active tropical/subtropical cyclone candidates")
    cyclones: List[DetectedCyclone] = Field(default_factory=list, description="List of detected cyclone candidates")
    validation: Optional[List[OfficialValidationComparison]] = Field(default_factory=list, description="Cross-comparisons against official warning centers")
    error: Optional[str] = Field(None, description="Error reason if available=False")


# ═══════════════════════════════════════════════════════════════
# 4. ML PREDICTION SCHEMAS (PHASE 4.2B LIVE INFERENCE)
# ═══════════════════════════════════════════════════════════════

class PredictionModelInfo(BaseModel):
    """Metadata for the registered ML prediction model."""

    model_config = ConfigDict(populate_by_name=True)

    name: str = Field("CyclosenceTrackEnsemble", description="Name of the ML model architecture")
    version: str = Field("3.2.0", description="Model version or checkpoint identifier")
    horizons: List[str] = Field(default_factory=lambda: ["6h", "12h", "24h", "48h", "72h"])
    num_features: int = Field(211, alias="numFeatures", description="Number of input features")
    algorithm: str = Field("HistGradientBoostingRegressor", description="Model regressor family")


class ModelPredictionPoint(BaseModel):
    """A single geographic forecast milestone generated by the trained ML model."""

    model_config = ConfigDict(populate_by_name=True)

    horizon: str = Field("6h", description="Target forecast milestone (e.g. +6h, +12h, +24h, +48h, +72h)")
    horizon_hours: int = Field(6, alias="horizonHours", description="Lead time hours (6, 12, 24, 48, 72)")
    target_timestamp: Optional[str] = Field(None, alias="targetTimestamp", description="Projected target timestamp (ISO UTC)")
    timestamp: str = Field(..., description="Display milestone label (e.g. '+6h (2026-09-23 20:00 UTC)')")
    latitude: float = Field(..., ge=-90.0, le=90.0, description="Predicted latitude in decimal degrees")
    longitude: float = Field(..., ge=-180.0, le=180.0, description="Predicted longitude in decimal degrees")
    displacement_lat: Optional[float] = Field(None, alias="displacementLat", description="Predicted delta latitude (deg) from t0")
    displacement_lon: Optional[float] = Field(None, alias="displacementLon", description="Predicted delta longitude (deg) from t0")
    wind_speed: Optional[float] = Field(None, alias="windSpeed", ge=0, description="Predicted wind speed in km/h")
    pressure: Optional[float] = Field(None, description="Predicted central pressure in hPa")
    model_version: Optional[str] = Field("3.2.0", alias="modelVersion", description="Model version producing this point")
    feature_schema_version: Optional[str] = Field("3.2.0 (211 features)", alias="featureSchemaVersion")


class CyclonePredictionResponse(BaseModel):
    """
    Response schema for ML cyclone track predictions.
    Adheres strictly to Phase 4.2B provenance and integrity requirements.
    """

    model_config = ConfigDict(populate_by_name=True)

    status: str = Field("OK", description="Inference status: OK, INSUFFICIENT_HISTORY, UNAVAILABLE, NO_ACTIVE_STORMS")
    available: bool = Field(..., description="Whether a valid trained ML model produced these predictions")
    reason: Optional[str] = Field(None, description="Reason if prediction is unavailable")
    model: Optional[PredictionModelInfo] = Field(None, description="Active ML model metadata")
    cyclone_id: Optional[str] = Field(None, alias="cycloneId", description="Storm identifier")
    cyclone_name: Optional[str] = Field(None, alias="cycloneName", description="Storm name")
    forecast_origin: Optional[str] = Field(None, alias="forecastOrigin", description="Timestamp of the t0 observation")
    forecast_origin_coords: Optional[Dict[str, float]] = Field(None, alias="forecastOriginCoords", description="Origin (lat, lon) at t0")
    prediction_generated_at: Optional[str] = Field(None, alias="predictionGeneratedAt", description="Timestamp when prediction was generated")
    observed_track_source: Optional[str] = Field(None, alias="observedTrackSource", description="Source of the observed historical track")
    environmental_source: Optional[str] = Field(None, alias="environmentalSource", description="Source of environmental predictors")
    environmental_status: Optional[str] = Field(
        None,
        alias="environmentalStatus",
        description="Environmental fetch status: available, partial, timed_out, or unavailable",
    )
    environmental_variables_available: Optional[List[str]] = Field(
        None,
        alias="environmentalVariablesAvailable",
        description="Environmental variable keys populated for t0",
    )
    environmental_cache_age_seconds: Optional[float] = Field(
        None,
        alias="environmentalCacheAgeSeconds",
        description="Age in seconds when served from location/time-keyed cache",
    )
    horizons: List[str] = Field(default_factory=lambda: ["6h", "12h", "24h", "48h", "72h"], description="Predicted lead horizons")
    predictions: List[ModelPredictionPoint] = Field(default_factory=list, description="ML predicted trajectory points")
    uncertainty_cone_status: Optional[str] = Field(
        "UNAVAILABLE (Model provides point displacement forecasts only; empirical uncertainty cone not fitted)",
        alias="uncertaintyConeStatus",
    )
    official_forecast_status: Optional[str] = Field("NOT_AVAILABLE", alias="officialForecastStatus")
