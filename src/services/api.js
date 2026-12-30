/**
 * Cyclone AI — Central Frontend Data Layer
 *
 * All API interactions for the frontend pass through this service module.
 * No operational cyclone, weather, alert, prediction, or camera data is hard-coded in JSX.
 *
 * Functions:
 * - getWeatherForecast(lat, lon, timezone)
 * - getCyclonePrediction(cycloneId)
 * - getActiveCyclones()
 * - getAlerts()
 * - getHistoricalCyclones()
 * - getModelStatus()
 * - getDataFeedStatus()
 * - getCameras(params)
 * - getCameraProviders()
 * - getCameraById(provider, cameraId)
 */

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '');
import { mapHealthToDataFeedStatus } from '../utils/cycloneTrackUtils';

const _responseCache = new Map();
const _inflightRequests = new Map();

async function cachedRequest(cacheKey, ttlMs, fetcher, force = false) {
  const now = Date.now();
  if (!force) {
    const cached = _responseCache.get(cacheKey);
    if (cached && cached.expiresAt > now) {
      return cached.value;
    }
  } else {
    _responseCache.delete(cacheKey);
  }

  if (_inflightRequests.has(cacheKey)) {
    return _inflightRequests.get(cacheKey);
  }

  const promise = (async () => {
    try {
      const value = await fetcher();
      _responseCache.set(cacheKey, { value, expiresAt: Date.now() + ttlMs });
      return value;
    } finally {
      _inflightRequests.delete(cacheKey);
    }
  })();

  _inflightRequests.set(cacheKey, promise);
  return promise;
}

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
 * Fetch Cyclosence Model Forecast trajectory predictions produced by the trained multi-horizon ML model.
 * Adheres strictly to Phase 4.2B provenance and labeling requirements.
 * NEVER returns synthetic or fake coordinates.
 */
export async function getCyclonePrediction(cycloneId, { force = false } = {}) {
  const cacheKey = `cyclone_prediction_${cycloneId || 'default'}`;
  return cachedRequest(cacheKey, 30000, async () => {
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
  }, force);
}


/**
 * Fetch versioned Phase 8 Candidate Track & Intensity shadow predictions:
 * GET /api/cyclone/prediction/candidate
 */
export async function getCandidateCyclonePrediction(cycloneId, { force = false } = {}) {
  const cacheKey = `cyclone_cand_prediction_${cycloneId || 'default'}`;
  return cachedRequest(cacheKey, 30000, async () => {
    try {
      const query = cycloneId ? `?cyclone_id=${encodeURIComponent(cycloneId)}` : '';
      const response = await fetch(`${API_BASE_URL}/api/cyclone/prediction/candidate${query}`, {
        headers: { Accept: 'application/json' },
      });
      if (!response.ok) {
        return {
          status: 'UNAVAILABLE',
          available: false,
          isCandidate: true,
          officialEndorsement: false,
          reason: `HTTP ${response.status}`,
          predictions: [],
        };
      }
      return await response.json();
    } catch (error) {
      return {
        status: 'UNAVAILABLE',
        available: false,
        isCandidate: true,
        officialEndorsement: false,
        reason: error.message || 'Candidate prediction endpoint standby',
        predictions: [],
      };
    }
  }, force);
}


/**
 * Fetch Phase 9 historical vs live comparison and promotion gate summary:
 * GET /api/model/comparison & GET /api/model/shadow-status
 */
export async function getModelComparison({ force = false } = {}) {
  return cachedRequest('model_comparison_summary', 60000, async () => {
    try {
      const res = await fetch(`${API_BASE_URL}/api/model/comparison`, {
        headers: { Accept: 'application/json' },
      });
      return res.ok ? await res.json() : null;
    } catch (_) {
      return null;
    }
  }, force);
}

export async function getModelShadowStatus({ force = false } = {}) {
  return cachedRequest('model_shadow_status', 30000, async () => {
    try {
      const res = await fetch(`${API_BASE_URL}/api/model/shadow-status`, {
        headers: { Accept: 'application/json' },
      });
      return res.ok ? await res.json() : null;
    } catch (_) {
      return null;
    }
  }, force);
}


/**
 * Fetch all active cyclone systems currently monitored from official warning centers.
 * Optionally filters by normalized display intensity (`TD|TS|STS|TY|STY|UNKNOWN`) or basin.
 * Returns envelope with status ('OK' | 'UNAVAILABLE'), count, totalActiveCount, intensityCounts, cyclones[], source, updated_at.
 */
export async function getActiveCyclones({ force = false, intensity = null, basin = null } = {}) {
  const normInt = intensity ? String(intensity).trim().toUpperCase() : '';
  const normBasin = basin ? String(basin).trim() : '';
  const cacheKey = `cyclone_active_${normInt || 'ALL'}_${normBasin || 'GLOBAL'}`;
  return cachedRequest(cacheKey, 15000, async () => {
    try {
      const qs = new URLSearchParams();
      if (normInt && normInt !== 'ALL') qs.set('intensity', normInt);
      if (normBasin && normBasin.toUpperCase() !== 'ALL') qs.set('basin', normBasin);
      const qStr = qs.toString() ? `?${qs.toString()}` : '';

      let response = await fetch(`${API_BASE_URL}/api/cyclone/active${qStr}`, {
        headers: { Accept: 'application/json' },
      });

      if (!response.ok && !qStr) {
        response = await fetch(`${API_BASE_URL}/api/cyclones/active`, {
          headers: { Accept: 'application/json' },
        });
      }

      if (!response.ok) {
        return {
          status: 'UNAVAILABLE',
          available: false,
          count: null,
          totalActiveCount: null,
          intensityCounts: {},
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
        totalActiveCount: typeof data.totalActiveCount === 'number' ? data.totalActiveCount : (data.total_active_count ?? (typeof data.count === 'number' ? data.count : null)),
        disturbanceCount: typeof data.disturbanceCount === 'number' ? data.disturbanceCount : (data.disturbance_count ?? 0),
        intensityCounts: data.intensityCounts || data.intensity_counts || {},
        cyclones: Array.isArray(data.cyclones) ? data.cyclones : [],
        disturbances: Array.isArray(data.disturbances) ? data.disturbances : [],
        providerStatuses: data.providerStatuses || data.provider_statuses || {},
        retrievedAt: data.retrievedAt || data.retrieved_at || '',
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
        totalActiveCount: null,
        disturbanceCount: 0,
        intensityCounts: {},
        cyclones: [],
        disturbances: [],
        providerStatuses: {},
        source: null,
        updated_at: '',
        error: error.message,
      };
    }
  }, force);
}


/**
 * Fetch global 5-level cyclone intensity summary across STY, TY, STS, TS, TD and ocean basins.
 */
export async function getIntensitySummary({ force = false } = {}) {
  return cachedRequest('cyclone_intensity_summary', 15000, async () => {
    try {
      const response = await fetch(`${API_BASE_URL}/api/cyclone/intensity-summary`, {
        headers: { Accept: 'application/json' },
      });
      if (!response.ok) return null;
      return await response.json();
    } catch (err) {
      console.info('Central API: Intensity summary standby:', err.message);
      return null;
    }
  }, force);
}


/**
 * Fetch bounded stored historical fixes from SQLite persistent track repository (Phase 6).
 */
export async function getCycloneHistory(cycloneId, { limit = 200, offset = 0 } = {}) {
  if (!cycloneId) return null;
  const cacheKey = `cyclone_history_${cycloneId}_${limit}_${offset}`;
  return cachedRequest(cacheKey, 60000, async () => {
    try {
      const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
      const response = await fetch(`${API_BASE_URL}/api/cyclone/${encodeURIComponent(cycloneId)}/history?${params.toString()}`, {
        headers: { Accept: 'application/json' },
      });
      if (!response.ok) return null;
      return await response.json();
    } catch (err) {
      console.info('Central API: Persisted cyclone history standby:', err.message);
      return null;
    }
  });
}


/**
 * Fetch SQLite persistent store & scheduler status (Phase 6).
 */
export async function getStorageStatus() {
  return cachedRequest('cyclone_storage_status', 30000, async () => {
    try {
      const response = await fetch(`${API_BASE_URL}/api/cyclone/storage/status`, {
        headers: { Accept: 'application/json' },
      });
      if (!response.ok) return null;
      return await response.json();
    } catch (err) {
      console.info('Central API: Storage status standby:', err.message);
      return null;
    }
  });
}

/**
 * Fetch isolated unconfirmed AI-detected potential atmospheric circulations (Phase 10.13).
 * Strictly separate from official warning-center cyclones and Invests.
 */
export async function getAiVortexCandidates({ basin = null, status = null, includeClosed = false, force = false } = {}) {
  const qs = new URLSearchParams();
  if (basin && basin !== 'ALL') qs.set('basin', basin);
  if (status && status !== 'ALL') qs.set('status', status);
  if (includeClosed) qs.set('include_closed', 'true');
  const qStr = qs.toString() ? `?${qs.toString()}` : '';
  return cachedRequest(`ai_vortex_candidates_${qStr}`, 30000, async () => {
    try {
      const response = await fetch(`${API_BASE_URL}/api/cyclone/ai-candidates${qStr}`, {
        headers: { Accept: 'application/json' },
      });
      if (!response.ok) {
        return { status: 'UNAVAILABLE', count: 0, candidates: [] };
      }
      return await response.json();
    } catch (err) {
      console.info('Central API: AI candidate vortex endpoint standby:', err.message);
      return { status: 'UNAVAILABLE', count: 0, candidates: [] };
    }
  }, force);
}

// ══════════════════════════════════════════════════════════════
// ALERTS
// ══════════════════════════════════════════════════════════════

/**
 * Fetch active regional alerts and advisories from FastAPI with optional basin/severity/history filters.
 * Returns envelope with status, highest_alert, alerts[], history[], source, last_updated.
 */
export async function getAlerts({ basin = null, severity = null, intensity = null, includeHistory = false, force = false } = {}) {
  const qs = new URLSearchParams();
  if (basin && basin !== 'ALL' && basin !== 'All Basins') qs.set('basin', basin);
  if (severity && severity !== 'ALL') qs.set('severity', severity);
  if (intensity && intensity !== 'ALL') qs.set('intensity', intensity);
  if (includeHistory) qs.set('include_history', 'true');
  const qStr = qs.toString() ? `?${qs.toString()}` : '';
  const cacheKey = `alerts_${qStr || 'default'}`;

  return cachedRequest(cacheKey, 15000, async () => {
    try {
      const response = await fetch(`${API_BASE_URL}/api/alerts${qStr}`, {
        headers: { Accept: 'application/json' },
      });

      if (!response.ok) {
        return {
          status: 'UNAVAILABLE',
          highest_alert: null,
          alerts: [],
          history: [],
          source: null,
          last_updated: '',
        };
      }

      const data = await response.json();
      return {
        status: data.status || 'ok',
        highest_alert: data.highest_alert || (Array.isArray(data.alerts) && data.alerts.length > 0 ? data.alerts[0].severity : 'All Clear'),
        alerts: Array.isArray(data.alerts) ? data.alerts : [],
        history: Array.isArray(data.history) ? data.history : [],
        active_count: typeof data.active_count === 'number' ? data.active_count : (Array.isArray(data.alerts) ? data.alerts.length : 0),
        history_count: typeof data.history_count === 'number' ? data.history_count : (Array.isArray(data.history) ? data.history.length : 0),
        notification_channels: data.notification_channels || {},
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
        history: [],
        source: null,
        last_updated: '',
      };
    }
  }, force);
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
  return cachedRequest('model_status', 30000, async () => {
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
  });
}

/**
 * Fetch real-time data feed operational status.
 * Returns actual backend health check data.
 */
export async function getDataFeedStatus({ force = false } = {}) {
  return cachedRequest('data_feed_status', 15000, async () => {
    try {
      const response = await fetch(`${API_BASE_URL}/api/health`, {
        headers: { Accept: 'application/json' },
      });

      if (!response.ok) {
        return mapHealthToDataFeedStatus(null);
      }

      const data = await response.json();
      return mapHealthToDataFeedStatus(data);
    } catch {
      return mapHealthToDataFeedStatus(null);
    }
  }, force);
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
