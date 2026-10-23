/**
 * Cyclone AI — Central Frontend Data Layer
 *
 * All API interactions for the frontend pass through this service module.
 * No operational cyclone, weather, alert, prediction, or camera data is hard-coded in JSX.
 *
 * Functions:
 * - getWeatherForecast(lat, lon, timezone) — NEW: Open-Meteo 7-day forecast
 * - getCurrentCyclone()
 * - getCycloneTrack()
 * - getActiveCyclones()
 * - getAlerts()
 * - getHistoricalCyclones()
 * - getModelStatus()
 * - getDataFeedStatus()
 * - getCameras(params)
 * - getNearbyCameras(lat, lon, radius, provider, status, limit)
 * - getCameraProviders()
 * - getCameraById(provider, cameraId)
 */

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '');

// ══════════════════════════════════════════════════════════════
// WEATHER FORECAST (Open-Meteo via backend proxy)
// ══════════════════════════════════════════════════════════════

/**
 * Fetch 7-day weather forecast from backend /api/weather/forecast.
 * Uses Open-Meteo as primary data source.
 * Returns { status, location, current, hourly[], daily[] }
 */
export async function getWeatherForecast(latitude, longitude, timezone = 'auto') {
  if (latitude == null || longitude == null || isNaN(latitude) || isNaN(longitude)) {
    return null;
  }

  try {
    const params = new URLSearchParams({
      latitude: String(latitude),
      longitude: String(longitude),
      timezone,
    });

    const response = await fetch(`${API_BASE_URL}/api/weather/forecast?${params.toString()}`, {
      headers: { Accept: 'application/json' },
    });

    if (!response.ok) {
      return { status: 'error', error: `HTTP ${response.status}` };
    }

    return await response.json();
  } catch (err) {
    console.warn('Weather forecast fetch error:', err.message);
    return { status: 'error', error: 'Weather data temporarily unavailable.' };
  }
}

/**
 * Fetch real marine meteorological data (wave height, direction, period, swell, currents, SST).
 * Open-Meteo Marine API via backend proxy.
 */
export async function getMarineWeather(latitude, longitude, timezone = 'auto') {
  if (latitude == null || longitude == null || isNaN(latitude) || isNaN(longitude)) {
    return null;
  }

  try {
    const params = new URLSearchParams({
      latitude: String(latitude),
      longitude: String(longitude),
      timezone,
    });

    const response = await fetch(`${API_BASE_URL}/api/weather/marine?${params.toString()}`, {
      headers: { Accept: 'application/json' },
    });

    if (!response.ok) {
      return { status: 'error', error: `HTTP ${response.status}`, is_marine_location: false };
    }

    return await response.json();
  } catch (err) {
    console.warn('Marine weather fetch error:', err.message);
    return { status: 'error', error: 'Marine data temporarily unavailable.', is_marine_location: false };
  }
}

/**
 * Fetch real atmospheric air quality data (PM2.5, PM10, CO, NO2, SO2, O3, European AQI, US AQI).
 * Open-Meteo Air Quality API via backend proxy.
 */
export async function getAirQuality(latitude, longitude, timezone = 'auto') {
  if (latitude == null || longitude == null || isNaN(latitude) || isNaN(longitude)) {
    return null;
  }

  try {
    const params = new URLSearchParams({
      latitude: String(latitude),
      longitude: String(longitude),
      timezone,
    });

    const response = await fetch(`${API_BASE_URL}/api/weather/air-quality?${params.toString()}`, {
      headers: { Accept: 'application/json' },
    });

    if (!response.ok) {
      return { status: 'error', error: `HTTP ${response.status}` };
    }

    return await response.json();
  } catch (err) {
    console.warn('Air quality fetch error:', err.message);
    return { status: 'error', error: 'Air quality data temporarily unavailable.' };
  }
}

// ══════════════════════════════════════════════════════════════
// CYCLONE DATA
// ══════════════════════════════════════════════════════════════

/**
 * Fetch the primary active cyclone if one is currently being tracked.
 * Returns null if no active cyclone is detected.
 */
export async function getCurrentCyclone(cycloneId) {
  try {
    const query = cycloneId ? `?cyclone_id=${encodeURIComponent(cycloneId)}` : '';
    const response = await fetch(`${API_BASE_URL}/api/cyclone/current${query}`, {
      headers: { Accept: 'application/json' },
    });

    if (!response.ok) return null;

    const data = await response.json();
    if (!data || !data.id || data.id === 'none') return null;

    return data;
  } catch (error) {
    console.info('Central API: No active cyclone feed reachable:', error.message);
    return null;
  }
}

/**
 * Fetch historical observed and forecast trajectory for a specific cyclone.
 */
export async function getCycloneTrack(cycloneId) {
  try {
    const query = cycloneId ? `?cyclone_id=${encodeURIComponent(cycloneId)}` : '';
    const response = await fetch(`${API_BASE_URL}/api/cyclone/track${query}`, {
      headers: { Accept: 'application/json' },
    });

    if (!response.ok) return { pastTrack: [], forecastTrack: [], cone: [] };

    const data = await response.json();
    return {
      pastTrack: Array.isArray(data.pastTrack) ? data.pastTrack : [],
      forecastTrack: Array.isArray(data.forecastTrack) ? data.forecastTrack : [],
      cone: Array.isArray(data.cone) ? data.cone : [],
      source: data.source || 'backend',
    };
  } catch (error) {
    console.info('Central API: Track data feed standby:', error.message);
    return { pastTrack: [], forecastTrack: [], cone: [] };
  }
}

/**
 * Fetch Cyclosence Model Forecast trajectory predictions produced by the trained multi-horizon ML model.
 * Adheres strictly to Phase 4.2B provenance and labeling requirements.
 * NEVER returns synthetic or fake coordinates.
 */
export async function getCyclonePrediction(cycloneId) {
  try {
    const query = cycloneId ? `?cyclone_id=${encodeURIComponent(cycloneId)}` : '';
    const response = await fetch(`${API_BASE_URL}/api/cyclone/prediction${query}`, {
      headers: { Accept: 'application/json' },
    });

    if (!response.ok) {
      return {
        status: 'UNAVAILABLE',
        available: false,
        reason: 'Prediction endpoint responded with error',
        predictions: [],
      };
    }

    const data = await response.json();
    return {
      status: data?.status || (data?.available ? 'OK' : 'UNAVAILABLE'),
      available: Boolean(data?.available),
      reason: data?.reason || null,
      model: data?.model || null,
      cycloneId: data?.cycloneId || data?.cyclone_id || null,
      cycloneName: data?.cycloneName || data?.cyclone_name || null,
      forecastOrigin: data?.forecastOrigin || data?.forecast_origin || null,
      forecastOriginCoords: data?.forecastOriginCoords || data?.forecast_origin_coords || null,
      predictionGeneratedAt: data?.predictionGeneratedAt || data?.prediction_generated_at || null,
      observedTrackSource: data?.observedTrackSource || data?.observed_track_source || null,
      environmentalSource: data?.environmentalSource || data?.environmental_source || null,
      horizons: Array.isArray(data?.horizons) ? data.horizons : [],
      predictions: Array.isArray(data?.predictions) ? data.predictions : [],
      uncertaintyConeStatus: data?.uncertaintyConeStatus || data?.uncertainty_cone_status || 'UNAVAILABLE',
      officialForecastStatus: data?.officialForecastStatus || data?.official_forecast_status || 'NOT_AVAILABLE',
    };
  } catch (error) {
    console.info('Central API: Cyclone prediction standby:', error.message);
    return {
      status: 'UNAVAILABLE',
      available: false,
      reason: error.message || 'Network error fetching model forecast',
      predictions: [],
    };
  }
}


/**
 * Fetch all active cyclone systems currently monitored from official warning centers.
 * Returns envelope with status ('OK' | 'UNAVAILABLE'), count, cyclones[], source, updated_at.
 */
export async function getActiveCyclones() {
  try {
    let response = await fetch(`${API_BASE_URL}/api/cyclone/active`, {
      headers: { Accept: 'application/json' },
    });

    if (!response.ok) {
      response = await fetch(`${API_BASE_URL}/api/cyclones/active`, {
        headers: { Accept: 'application/json' },
      });
    }

    if (!response.ok) {
      return {
        status: 'UNAVAILABLE',
        available: false,
        count: null,
        cyclones: [],
        source: null,
        updated_at: '',
      };
    }

    const data = await response.json();
    return {
      status: data.status || (data.available ? 'OK' : 'UNAVAILABLE'),
      available: Boolean(data.available),
      count: typeof data.count === 'number' ? data.count : null,
      cyclones: Array.isArray(data.cyclones) ? data.cyclones : [],
      source: data.source || null,
      updated_at: data.updated_at || data.updatedAt || '',
      error: data.error || null,
    };
  } catch (error) {
    console.info('Central API: Active cyclones feed standby:', error.message);
    return {
      status: 'UNAVAILABLE',
      available: false,
      count: null,
      cyclones: [],
      source: null,
      updated_at: '',
      error: error.message,
    };
  }
}

// ══════════════════════════════════════════════════════════════
// ALERTS
// ══════════════════════════════════════════════════════════════

/**
 * Fetch active regional alerts and advisories from FastAPI.
 * Returns envelope with status, highest_alert, alerts[], source, last_updated.
 */
export async function getAlerts() {
  try {
    const response = await fetch(`${API_BASE_URL}/api/alerts`, {
      headers: { Accept: 'application/json' },
    });

    if (!response.ok) {
      return {
        status: 'UNAVAILABLE',
        highest_alert: null,
        alerts: [],
        source: null,
        last_updated: '',
      };
    }

    const data = await response.json();
    return {
      status: data.status || 'ok',
      highest_alert: data.highest_alert || (Array.isArray(data.alerts) && data.alerts.length > 0 ? data.alerts[0].severity : 'All Clear'),
      alerts: Array.isArray(data.alerts) ? data.alerts : [],
      source: data.source || null,
      last_updated: data.last_updated || '',
      error: data.error || null,
    };
  } catch (error) {
    console.info('Central API: Alerts feed standby:', error.message);
    return {
      status: 'UNAVAILABLE',
      highest_alert: null,
      alerts: [],
      source: null,
      last_updated: '',
    };
  }
}

// ══════════════════════════════════════════════════════════════
// HISTORICAL DATA
// ══════════════════════════════════════════════════════════════

/**
 * Fetch historical cyclone archive records.
 * Returns empty array [] if unavailable.
 */
export async function getHistoricalCyclones(filters = {}) {
  try {
    const params = new URLSearchParams();
    if (filters.region && filters.region !== 'All Regions' && filters.region !== 'All') {
      params.append('region', filters.region);
    }
    if (filters.category && filters.category !== 'All' && filters.category !== 'All Categories') {
      params.append('category', filters.category);
    }
    if (filters.year) {
      params.append('year', filters.year);
    }

    const query = params.toString() ? `?${params.toString()}` : '';
    const response = await fetch(`${API_BASE_URL}/api/historical${query}`, {
      headers: { Accept: 'application/json' },
    });

    if (!response.ok) return [];

    const data = await response.json();
    return Array.isArray(data.records) ? data.records : [];
  } catch (error) {
    console.info('Central API: Historical records feed standby:', error.message);
    return [];
  }
}

// ══════════════════════════════════════════════════════════════
// SYSTEM STATUS & TRAINED MODEL METADATA
// ══════════════════════════════════════════════════════════════

/**
 * Get machine learning prediction service status and real evaluation metrics.
 * Calls /api/model/status directly.
 */
export async function getModelStatus() {
  try {
    const response = await fetch(`${API_BASE_URL}/api/model/status`, {
      headers: { Accept: 'application/json' },
    });

    if (!response.ok) {
      return {
        status: 'not_trained',
        deployment_status: 'offline',
        mode: 'OFFLINE HISTORICAL EVALUATION',
        model_label: 'OFFLINE TRACK MODEL',
        type: 'track_prediction',
        horizons: [6, 12, 24, 48, 72],
        test_metrics: {},
        dataset_info: null,
      };
    }

    const data = await response.json();
    return data;
  } catch (error) {
    console.info('Central API: Model status standby:', error.message);
    return {
      status: 'not_trained',
      deployment_status: 'offline',
      mode: 'OFFLINE HISTORICAL EVALUATION',
      model_label: 'OFFLINE TRACK MODEL',
      type: 'track_prediction',
      horizons: [6, 12, 24, 48, 72],
      test_metrics: {},
      dataset_info: null,
    };
  }
}

/**
 * Fetch real-time data feed operational status.
 * Returns actual backend health check data.
 */
export async function getDataFeedStatus() {
  try {
    const response = await fetch(`${API_BASE_URL}/api/health`, {
      headers: { Accept: 'application/json' },
    });

    if (!response.ok) {
      return {
        weather: 'Unavailable',
        cyclone: 'Unavailable',
        cameras: 'Unavailable',
        ai_model: 'Unavailable',
      };
    }

    const data = await response.json();
    return {
      weather: data.status === 'healthy' ? 'Live' : 'Unavailable',
      cyclone: data.cyclone_service_status || 'Unavailable',
      cameras: data.camera_service_status || 'Unavailable',
      ai_model: data.ml_service_status === 'model_active' ? 'Ready' : 'Not trained',
    };
  } catch {
    return {
      weather: 'Unavailable',
      cyclone: 'Unavailable',
      cameras: 'Unavailable',
      ai_model: 'Unavailable',
    };
  }
}

// ══════════════════════════════════════════════════════════════
// LIVE CAMERAS API LAYER
// ══════════════════════════════════════════════════════════════

/**
 * Check configuration and operational readiness of upstream camera providers:
 * GET /api/cameras/providers
 */
export async function getCameraProviders() {
  try {
    const url = `${API_BASE_URL}/api/cameras/providers`;
    const response = await fetch(url, {
      headers: { Accept: 'application/json' },
    });

    if (!response.ok) return { windy: false, mapillary: false, youtube: false };

    const data = await response.json();
    return data;
  } catch (err) {
    console.info('[Cyclone AI] Camera providers request failed:', err.message);
    return { windy: false, mapillary: false, youtube: false };
  }
}

/**
 * Query cameras by coordinates, bounding box, or filters:
 * GET /api/cameras
 */
export async function getCameras(params = {}) {
  try {
    const searchParams = new URLSearchParams();
    if (params.lat != null) searchParams.append('lat', String(params.lat));
    if (params.lon != null) searchParams.append('lon', String(params.lon));
    if (params.radius != null) searchParams.append('radius', String(params.radius));
    if (params.bbox) searchParams.append('bbox', params.bbox);
    if (params.provider && params.provider !== 'all') searchParams.append('provider', params.provider);
    if (params.status && params.status !== 'all') searchParams.append('status', params.status);
    if (params.limit) searchParams.append('limit', String(params.limit));

    const query = searchParams.toString() ? `?${searchParams.toString()}` : '';
    const url = `${API_BASE_URL}/api/cameras${query}`;

    const response = await fetch(url, {
      headers: { Accept: 'application/json' },
    });

    if (!response.ok) {
      return { total: 0, cameras: [], providers_status: {} };
    }

    const data = await response.json();
    const rawList = Array.isArray(data)
      ? data
      : Array.isArray(data?.cameras)
        ? data.cameras
        : Array.isArray(data?.data)
          ? data.data
          : [];

    return {
      total: data.total ?? rawList.length,
      cameras: rawList,
      providers_status: data.providers_status || {},
    };
  } catch (err) {
    console.info('[Cyclone AI] Cameras query failed:', err.message);
    return { total: 0, cameras: [], providers_status: {} };
  }
}

/**
 * Query cameras within a radius of specific coordinates:
 * GET /api/cameras/nearby
 */
export async function getNearbyCameras(lat, lon, radius = 100, provider = null, status = null, limit = 60) {
  try {
    const params = new URLSearchParams();
    params.append('lat', String(lat));
    params.append('lon', String(lon));
    params.append('radius', String(radius));
    if (provider && provider !== 'all') params.append('provider', provider);
    if (status && status !== 'all') params.append('status', status);
    if (limit) params.append('limit', String(limit));

    const response = await fetch(`${API_BASE_URL}/api/cameras/nearby?${params.toString()}`, {
      headers: { Accept: 'application/json' },
    });

    if (!response.ok) {
      return { total: 0, cameras: [], providers_status: {} };
    }

    const data = await response.json();
    const rawList = Array.isArray(data)
      ? data
      : Array.isArray(data?.cameras)
        ? data.cameras
        : Array.isArray(data?.data)
          ? data.data
          : [];

    return {
      total: data.total || rawList.length,
      cameras: rawList,
      providers_status: data.providers_status || {},
    };
  } catch (err) {
    console.info('Central API: Nearby cameras query standby:', err.message);
    return { total: 0, cameras: [], providers_status: {} };
  }
}

/**
 * Retrieve single camera details by provider and ID:
 * GET /api/cameras/{provider}/{camera_id}
 */
export async function getCameraById(provider, cameraId) {
  try {
    const response = await fetch(
      `${API_BASE_URL}/api/cameras/${encodeURIComponent(provider)}/${encodeURIComponent(cameraId)}`,
      { headers: { Accept: 'application/json' } }
    );

    if (!response.ok) return null;
    return await response.json();
  } catch (err) {
    console.info('Central API: Camera detail fetch standby:', err.message);
    return null;
  }
}

/**
 * Legacy compatibility: Fetch point weather forecast.
 * Now uses the new Open-Meteo backend endpoint and transforms to legacy format.
 */
export async function getPointWeatherForecast(lat, lon) {
  if (lat == null || lon == null || isNaN(lat) || isNaN(lon)) {
    return null;
  }

  try {
    const data = await getWeatherForecast(lat, lon);
    if (!data || data.status !== 'ok') return null;

    const cur = data.current || {};
    const hourly = data.hourly || [];

    return {
      latitude: lat,
      longitude: lon,
      current: {
        wind: cur.wind_speed != null ? Math.round(cur.wind_speed) : null,
        windDir: cur.wind_direction != null ? Math.round(cur.wind_direction) : null,
        windGust: cur.wind_gust != null ? Math.round(cur.wind_gust) : null,
        temp: cur.temperature != null ? Math.round(cur.temperature) : null,
        pressure: (cur.pressure_msl ?? cur.surface_pressure) != null ? Math.round(cur.pressure_msl ?? cur.surface_pressure) : null,
        humidity: cur.humidity != null ? Math.round(cur.humidity) : null,
        rain: cur.precipitation != null ? Number(cur.precipitation.toFixed(1)) : null,
        dewpoint: cur.dew_point != null ? Math.round(cur.dew_point) : null,
        waves: data.marine?.wave_height != null ? Number(data.marine.wave_height.toFixed(1)) : null,
        visibility: cur.visibility != null ? Number((cur.visibility / 1000).toFixed(1)) : null,
        cape: cur.cape != null ? Math.round(cur.cape) : null,
      },
      hourly: {
        time: hourly.map(h => h.time),
        wind: hourly.map(h => h.wind_speed != null ? Math.round(h.wind_speed) : null),
        windGust: hourly.map(h => h.wind_gust != null ? Math.round(h.wind_gust) : null),
        rain: hourly.map(h => h.precipitation != null ? Number(h.precipitation.toFixed(1)) : null),
        precip: hourly.map(h => h.precipitation != null ? Number(h.precipitation.toFixed(1)) : null),
        temp: hourly.map(h => h.temperature != null ? Math.round(h.temperature) : null),
        pressure: hourly.map(h => (h.pressure_msl ?? h.surface_pressure) != null ? Math.round(h.pressure_msl ?? h.surface_pressure) : null),
        humidity: hourly.map(h => h.humidity != null ? Math.round(h.humidity) : null),
        rh: hourly.map(h => h.humidity != null ? Math.round(h.humidity) : null),
        dewpoint: hourly.map(h => h.dew_point != null ? Math.round(h.dew_point) : null),
        visibility: hourly.map(h => h.visibility != null ? Number((h.visibility / 1000).toFixed(1)) : null),
        cape: hourly.map(h => h.cape != null ? Math.round(h.cape) : null),
        waves: hourly.map(() => (data.marine?.wave_height != null ? Number(data.marine.wave_height.toFixed(1)) : null)),
      },
      source: 'Open-Meteo Forecast API',
    };
  } catch (err) {
    console.warn('Weather forecast point fetch error:', err.message);
    return null;
  }
}
