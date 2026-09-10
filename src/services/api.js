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
 * Fetch AI cyclone track prediction produced by trained ML model.
 * Returns { available: false, reason: 'AI model not trained', predictions: [] } if model is not trained.
 * NEVER returns synthetic or fake coordinates.
 */
export async function getCyclonePrediction(cycloneId) {
  try {
    const query = cycloneId ? `?cyclone_id=${encodeURIComponent(cycloneId)}` : '';
    const response = await fetch(`${API_BASE_URL}/api/cyclone/prediction${query}`, {
      headers: { Accept: 'application/json' },
    });

    if (!response.ok) {
      return { available: false, reason: 'AI model not trained', predictions: [] };
    }

    const data = await response.json();
    return {
      available: Boolean(data?.available),
      reason: data?.reason || (data?.available ? null : 'AI model not trained'),
      model: data?.model || null,
      predictions: Array.isArray(data?.predictions) ? data.predictions : [],
    };
  } catch (error) {
    console.info('Central API: Cyclone prediction standby:', error.message);
    return { available: false, reason: 'AI model not trained', predictions: [] };
  }
}


/**
 * Fetch all active cyclone systems currently monitored.
 * Returns empty array [] if no systems are currently active.
 */
export async function getActiveCyclones() {
  try {
    const response = await fetch(`${API_BASE_URL}/api/cyclone/current`, {
      headers: { Accept: 'application/json' },
    });

    if (!response.ok) return [];

    const data = await response.json();
    if (!data || !data.id) return [];

    return [data];
  } catch (error) {
    console.info('Central API: Active cyclones feed standby:', error.message);
    return [];
  }
}

// ══════════════════════════════════════════════════════════════
// ALERTS
// ══════════════════════════════════════════════════════════════

/**
 * Fetch active regional alerts and advisories from FastAPI.
 * Returns empty array [] if no regional alerts are issued.
 */
export async function getAlerts() {
  try {
    const response = await fetch(`${API_BASE_URL}/api/alerts`, {
      headers: { Accept: 'application/json' },
    });

    if (!response.ok) return [];

    const data = await response.json();
    return Array.isArray(data.alerts) ? data.alerts : [];
  } catch (error) {
    console.info('Central API: Alerts feed standby:', error.message);
    return [];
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
// SYSTEM STATUS
// ══════════════════════════════════════════════════════════════

/**
 * Get machine learning prediction service status.
 */
export async function getModelStatus() {
  try {
    const response = await fetch(`${API_BASE_URL}/api/health`, {
      headers: { Accept: 'application/json' },
    });

    if (!response.ok) {
      return {
        trained: false,
        confidence: null,
        statusText: 'Not trained',
      };
    }

    const data = await response.json();
    const isModelActive = data.ml_service_status === 'model_active';

    return {
      trained: isModelActive,
      confidence: isModelActive ? data.model_confidence : null,
      statusText: isModelActive ? 'Model active' : 'Not trained',
    };
  } catch (error) {
    return {
      trained: false,
      confidence: null,
      statusText: 'Not trained',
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
        pressure: cur.pressure != null ? Math.round(cur.pressure) : null,
        humidity: cur.humidity != null ? Math.round(cur.humidity) : null,
        rain: cur.precipitation != null ? Number(cur.precipitation.toFixed(1)) : null,
        dewpoint: null,
        waves: null,
      },
      hourly: {
        time: hourly.map(h => h.time),
        wind: hourly.map(h => h.wind_speed != null ? Math.round(h.wind_speed) : null),
        windGust: hourly.map(h => h.wind_gust != null ? Math.round(h.wind_gust) : null),
        rain: hourly.map(h => h.precipitation != null ? Number(h.precipitation.toFixed(1)) : null),
        precip: hourly.map(h => h.precipitation != null ? Number(h.precipitation.toFixed(1)) : null),
        temp: hourly.map(h => h.temperature != null ? Math.round(h.temperature) : null),
        pressure: hourly.map(h => h.pressure != null ? Math.round(h.pressure) : null),
        humidity: hourly.map(h => h.humidity != null ? Math.round(h.humidity) : null),
        rh: hourly.map(h => h.humidity != null ? Math.round(h.humidity) : null),
        waves: hourly.map(() => null),
      },
      source: 'Open-Meteo Forecast API',
    };
  } catch (err) {
    console.warn('Weather forecast point fetch error:', err.message);
    return null;
  }
}
