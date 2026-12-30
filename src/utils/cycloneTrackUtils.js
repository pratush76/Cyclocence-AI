/**
 * Shared Pure Utilities for Tropical Cyclone Track Normalization,
 * Hemisphere Coordinate Formatting, and Independent Leaflet Layer Rendering.
 *
 * Strictly guarantees:
 * - Never fabricates cyclone positions, timestamps, winds, or uncertainty cones.
 * - Keeps Observed Track, Official Agency Forecast, and Cyclosence ML Forecast separate.
 * - Rejects out-of-range / non-finite coordinates and future-leaking observed timestamps.
 */

export const EXPECTED_ML_HORIZONS = ['6h', '12h', '24h', '48h', '72h'];

/** Validates latitude [-90, 90] and longitude [-180, 180]. */
export function isValidCoord(lat, lon) {
  if (lat == null || lon == null || lat === '' || lon === '') return false;
  const nLat = Number(lat);
  const nLon = Number(lon);
  if (!Number.isFinite(nLat) || !Number.isFinite(nLon)) return false;
  return nLat >= -90 && nLat <= 90 && nLon >= -180 && nLon <= 180;
}

/** Formats latitude with explicit N/S hemisphere indicator (e.g. -20.4 -> "20.40°S"). */
export function formatLat(lat, decimals = 2) {
  const n = Number(lat);
  if (!Number.isFinite(n) || n < -90 || n > 90) return '—';
  const abs = Math.abs(n).toFixed(decimals);
  return `${abs}°${n < 0 ? 'S' : 'N'}`;
}

/** Formats longitude with explicit E/W hemisphere indicator (e.g. -165.8 -> "165.80°W"). */
export function formatLon(lon, decimals = 2) {
  const n = Number(lon);
  if (!Number.isFinite(n) || n < -180 || n > 180) return '—';
  const abs = Math.abs(n).toFixed(decimals);
  return `${abs}°${n < 0 ? 'W' : 'E'}`;
}

/** Formats a (lat, lon) coordinate pair with proper N/S and E/W hemispheres. */
export function formatCoords(lat, lon, decimals = 2) {
  if (!isValidCoord(lat, lon)) return 'Unavailable';
  return `${formatLat(lat, decimals)}, ${formatLon(lon, decimals)}`;
}

/** Parses an ISO/UTC timestamp into epoch milliseconds, or null if invalid. */
export function parseTimestampMs(ts) {
  if (!ts) return null;
  const ms = Date.parse(String(ts));
  return Number.isFinite(ms) ? ms : null;
}

/** Formats a timestamp cleanly into readable UTC text. */
export function formatTimeUtc(isoStr) {
  if (!isoStr) return 'Standby';
  const ms = parseTimestampMs(isoStr);
  if (ms === null) return String(isoStr);
  const d = new Date(ms);
  const yyyy = d.getUTCFullYear();
  const mm = String(d.getUTCMonth() + 1).padStart(2, '0');
  const dd = String(d.getUTCDate()).padStart(2, '0');
  const hh = String(d.getUTCHours()).padStart(2, '0');
  const min = String(d.getUTCMinutes()).padStart(2, '0');
  return `${yyyy}-${mm}-${dd} ${hh}:${min} UTC`;
}

/** Splits coordinate pairs across the ±180° antimeridian so polylines never wrap globally. */
export function splitAcrossDateline(coords) {
  if (!Array.isArray(coords) || coords.length === 0) return [];
  if (coords.length < 2) return [coords];
  const segments = [];
  let current = [];

  for (let i = 0; i < coords.length; i++) {
    const pt = coords[i];
    if (current.length > 0) {
      const prev = current[current.length - 1];
      if (Math.abs(pt[1] - prev[1]) > 180) {
        segments.push(current);
        current = [];
      }
    }
    current.push(pt);
  }
  if (current.length > 0) {
    segments.push(current);
  }
  return segments;
}

/**
 * Canonical 5-level normalized tropical cyclone intensity bands (1-min equivalent km/h).
 */
export const INTENSITY_LEVELS = [
  {
    code: 'STY',
    name: 'SUPER TYPHOON',
    label: 'Super Typhoon',
    rangeLabel: '≥185 km/h',
    min: 185,
    max: null,
    color: '#a855f7',
    bg: 'bg-purple-500/20',
    text: 'text-purple-300',
    border: 'border-purple-500/40',
    markerSizeClass: 'w-12 h-12',
    iconSizeClass: 'text-[28px]',
  },
  {
    code: 'TY',
    name: 'TYPHOON',
    label: 'Typhoon',
    rangeLabel: '118–184 km/h',
    min: 118,
    max: 184.9,
    color: '#ef4444',
    bg: 'bg-red-500/20',
    text: 'text-red-300',
    border: 'border-red-500/40',
    markerSizeClass: 'w-11 h-11',
    iconSizeClass: 'text-[26px]',
  },
  {
    code: 'STS',
    name: 'SEVERE TROPICAL STORM',
    label: 'Severe Tropical Storm',
    rangeLabel: '89–117 km/h',
    min: 89,
    max: 117.9,
    color: '#f97316',
    bg: 'bg-orange-500/20',
    text: 'text-orange-300',
    border: 'border-orange-500/40',
    markerSizeClass: 'w-10 h-10',
    iconSizeClass: 'text-[23px]',
  },
  {
    code: 'TS',
    name: 'TROPICAL STORM',
    label: 'Tropical Storm',
    rangeLabel: '62–88 km/h',
    min: 62,
    max: 88.9,
    color: '#eab308',
    bg: 'bg-yellow-500/20',
    text: 'text-yellow-300',
    border: 'border-yellow-500/40',
    markerSizeClass: 'w-9 h-9',
    iconSizeClass: 'text-[20px]',
  },
  {
    code: 'TD',
    name: 'TROPICAL DEPRESSION',
    label: 'Tropical Depression',
    rangeLabel: '≤61 km/h',
    min: 0,
    max: 61.9,
    color: '#06b6d4',
    bg: 'bg-cyan-500/20',
    text: 'text-cyan-300',
    border: 'border-cyan-500/40',
    markerSizeClass: 'w-8 h-8',
    iconSizeClass: 'text-[18px]',
  },
];

export const UNKNOWN_INTENSITY_LEVEL = {
  code: 'UNKNOWN',
  name: 'UNKNOWN INTENSITY',
  label: 'Unknown Intensity',
  rangeLabel: 'Wind unavailable',
  min: null,
  max: null,
  color: '#94a3b8',
  bg: 'bg-slate-700/40',
  text: 'text-slate-300',
  border: 'border-slate-500/50',
  markerSizeClass: 'w-8 h-8',
  iconSizeClass: 'text-[18px]',
};

/** Converts 10-min or 3-min wind to WMO 1-min equivalent (km/h) without altering raw speed. */
export function convertTo1minWindKmh(windKmh, averagingPeriod = '1min') {
  if (windKmh == null || !Number.isFinite(Number(windKmh))) return null;
  const val = Number(windKmh);
  if (val < 0) return null;
  const period = String(averagingPeriod || '1min').toLowerCase();
  if (period === '10min') return Math.round((val / 0.88) * 10) / 10;
  if (period === '3min') return Math.round((val / 0.93) * 10) / 10;
  return Math.round(val * 10) / 10;
}

/**
 * Classifies a storm into STY / TY / STS / TS / TD / UNKNOWN without guessing missing wind as TD.
 */
export function classifyStormIntensity(stormOrWind, maybeCategory = null, maybePeriod = '1min') {
  if (stormOrWind != null && typeof stormOrWind === 'object') {
    const backendCode = String(stormOrWind.normalizedCategory || stormOrWind.normalized_category || '').trim().toUpperCase();
    const matchedBackend = INTENSITY_LEVELS.find((lvl) => lvl.code === backendCode);
    if (matchedBackend) return matchedBackend;
    if (backendCode === 'UNKNOWN') {
      const cat = String(stormOrWind.category || '').toUpperCase();
      if (!cat) return UNKNOWN_INTENSITY_LEVEL;
    }

    const explicit1min = stormOrWind.windSpeed1minKmh ?? stormOrWind.wind_speed_1min_kmh;
    const rawWind = stormOrWind.windSpeed ?? stormOrWind.wind_speed;
    const period = stormOrWind.windAveragingPeriod || stormOrWind.wind_averaging_period || '1min';
    const wind1min =
      explicit1min != null && Number.isFinite(Number(explicit1min))
        ? Number(explicit1min)
        : convertTo1minWindKmh(rawWind, period);

    if (wind1min != null) {
      if (wind1min >= 185) return INTENSITY_LEVELS[0];
      if (wind1min >= 118) return INTENSITY_LEVELS[1];
      if (wind1min >= 89) return INTENSITY_LEVELS[2];
      if (wind1min >= 62) return INTENSITY_LEVELS[3];
      return INTENSITY_LEVELS[4];
    }

    const cat = String(stormOrWind.category || '').toUpperCase();
    return classifyByAgencyCategoryOnly(cat) || UNKNOWN_INTENSITY_LEVEL;
  }

  const numWind = stormOrWind != null && stormOrWind !== '' && Number.isFinite(Number(stormOrWind))
    ? convertTo1minWindKmh(Number(stormOrWind), maybePeriod)
    : null;
  if (numWind != null) {
    if (numWind >= 185) return INTENSITY_LEVELS[0];
    if (numWind >= 118) return INTENSITY_LEVELS[1];
    if (numWind >= 89) return INTENSITY_LEVELS[2];
    if (numWind >= 62) return INTENSITY_LEVELS[3];
    return INTENSITY_LEVELS[4];
  }
  return classifyByAgencyCategoryOnly(String(maybeCategory || '').toUpperCase()) || UNKNOWN_INTENSITY_LEVEL;
}

function classifyByAgencyCategoryOnly(upperCat) {
  if (!upperCat) return null;
  if (
    upperCat.includes('SUPER TYPHOON') ||
    upperCat.includes('SUPER CYCLONIC') ||
    upperCat.includes('CATEGORY 5') ||
    upperCat.includes('CATEGORY 4') ||
    upperCat.includes('CAT 5') ||
    upperCat.includes('CAT 4') ||
    /\b(STY|SUCS)\b/.test(upperCat)
  ) {
    return INTENSITY_LEVELS[0];
  }
  if (
    upperCat.includes('TYPHOON') ||
    upperCat.includes('HURRICANE') ||
    upperCat.includes('VERY SEVERE') ||
    upperCat.includes('EXTREMELY SEVERE') ||
    upperCat.includes('INTENSE TROPICAL') ||
    /\b(TY|HU|MH|VSCS|ESCS)\b/.test(upperCat)
  ) {
    return INTENSITY_LEVELS[1];
  }
  if (upperCat.includes('SEVERE TROPICAL STORM') || upperCat.includes('SEVERE CYCLONIC') || /\b(STS|SCS)\b/.test(upperCat)) {
    return INTENSITY_LEVELS[2];
  }
  if (
    upperCat.includes('TROPICAL STORM') ||
    upperCat.includes('CYCLONIC STORM') ||
    upperCat.includes('MODERATE TROPICAL') ||
    upperCat.includes('SUBTROPICAL STORM') ||
    /\b(TS|CS|SS)\b/.test(upperCat)
  ) {
    return INTENSITY_LEVELS[3];
  }
  if (
    upperCat.includes('TROPICAL DEPRESSION') ||
    upperCat.includes('DEEP DEPRESSION') ||
    upperCat.includes('SUBTROPICAL DEPRESSION') ||
    upperCat.includes('TROPICAL LOW') ||
    upperCat.includes('POTENTIAL TROPICAL') ||
    upperCat.includes('DEPRESSION') ||
    /\b(TD|DD|PTC|SD|D)\b/.test(upperCat)
  ) {
    return INTENSITY_LEVELS[4];
  }
  return null;
}

/** Returns color & marker styling tokens across STY / TY / STS / TS / TD / UNKNOWN. */
export function getCategoryColor(category, windKmh, storm = null) {
  const level = storm ? classifyStormIntensity(storm) : classifyStormIntensity(windKmh, category);
  const tokensByCode = {
    STY: {
      primary: '#9333ea',
      border: 'border-purple-500',
      bg: 'bg-purple-950/90',
      text: 'text-purple-300',
      badge: 'bg-purple-500/20 text-purple-300 border-purple-500/40',
      pulse: 'bg-purple-500',
      polyline: '#a855f7',
      markerSizeClass: 'w-12 h-12',
      iconSizeClass: 'text-[28px]',
    },
    TY: {
      primary: '#ef4444',
      border: 'border-red-500',
      bg: 'bg-red-950/90',
      text: 'text-red-300',
      badge: 'bg-red-500/20 text-red-300 border-red-500/40',
      pulse: 'bg-red-500',
      polyline: '#f87171',
      markerSizeClass: 'w-11 h-11',
      iconSizeClass: 'text-[26px]',
    },
    STS: {
      primary: '#f97316',
      border: 'border-orange-500',
      bg: 'bg-orange-950/90',
      text: 'text-orange-300',
      badge: 'bg-orange-500/20 text-orange-300 border-orange-500/40',
      pulse: 'bg-orange-500',
      polyline: '#fb923c',
      markerSizeClass: 'w-10 h-10',
      iconSizeClass: 'text-[23px]',
    },
    TS: {
      primary: '#eab308',
      border: 'border-yellow-500',
      bg: 'bg-yellow-950/90',
      text: 'text-yellow-300',
      badge: 'bg-yellow-500/20 text-yellow-300 border-yellow-500/40',
      pulse: 'bg-yellow-400',
      polyline: '#facc15',
      markerSizeClass: 'w-9 h-9',
      iconSizeClass: 'text-[20px]',
    },
    TD: {
      primary: '#06b6d4',
      border: 'border-cyan-500',
      bg: 'bg-cyan-950/90',
      text: 'text-cyan-300',
      badge: 'bg-cyan-500/20 text-cyan-300 border-cyan-500/40',
      pulse: 'bg-cyan-400',
      polyline: '#38bdf8',
      markerSizeClass: 'w-8 h-8',
      iconSizeClass: 'text-[18px]',
    },
    UNKNOWN: {
      primary: '#94a3b8',
      border: 'border-slate-500',
      bg: 'bg-slate-900/90',
      text: 'text-slate-300',
      badge: 'bg-slate-700/40 text-slate-300 border-slate-500/50',
      pulse: 'bg-slate-400',
      polyline: '#cbd5e1',
      markerSizeClass: 'w-8 h-8',
      iconSizeClass: 'text-[18px]',
    },
  };
  return { ...(tokensByCode[level.code] || tokensByCode.UNKNOWN), code: level.code, label: level.label };
}

/**
 * Normalizes the genuine observed pastTrack:
 * - Validates coordinates
 * - Rejects points with timestamps strictly newer than storm.lastUpdated (zero future leakage)
 * - Sorts chronologically when timestamps are valid
 * - Deduplicates coincident consecutive fixes and anchors current position
 */
export function normalizeObservedTrack(storm) {
  if (!storm) return [];
  const rawPast = storm.past_track || storm.pastTrack || [];
  const stormLat = Number(storm.latitude);
  const stormLon = Number(storm.longitude);
  const lastUpdated = storm.last_updated || storm.lastUpdated || '';
  const lastUpdatedMs = parseTimestampMs(lastUpdated);

  const candidates = [];
  if (Array.isArray(rawPast)) {
    for (const pt of rawPast) {
      const lat = Number(pt?.latitude ?? pt?.lat);
      const lon = Number(pt?.longitude ?? pt?.lon);
      if (!isValidCoord(lat, lon)) continue;

      const ts = pt.timestamp || pt.time || '';
      const tsMs = parseTimestampMs(ts);
      if (lastUpdatedMs !== null && tsMs !== null && tsMs > lastUpdatedMs) {
        continue;
      }

      candidates.push({
        lat,
        lon,
        timestamp: ts,
        tsMs,
        windSpeed: pt.wind_speed ?? pt.windSpeed ?? null,
        pressure: pt.pressure ?? null,
        classification: pt.classification || null,
      });
    }
  }

  if (candidates.length > 1 && candidates.every((p) => p.tsMs !== null)) {
    candidates.sort((a, b) => a.tsMs - b.tsMs);
  }

  const deduped = [];
  for (const pt of candidates) {
    if (deduped.length > 0) {
      const prev = deduped[deduped.length - 1];
      if (Math.abs(prev.lat - pt.lat) < 0.0001 && Math.abs(prev.lon - pt.lon) < 0.0001) {
        continue;
      }
    }
    deduped.push(pt);
  }

  if (isValidCoord(stormLat, stormLon)) {
    const stormWind = storm.wind_speed ?? storm.windSpeed ?? null;
    if (deduped.length === 0) {
      deduped.push({
        lat: stormLat,
        lon: stormLon,
        timestamp: lastUpdated,
        tsMs: lastUpdatedMs,
        windSpeed: stormWind,
        pressure: storm.pressure ?? null,
        classification: storm.category || null,
      });
    } else {
      const last = deduped[deduped.length - 1];
      if (Math.abs(last.lat - stormLat) > 0.001 || Math.abs(last.lon - stormLon) > 0.001) {
        deduped.push({
          lat: stormLat,
          lon: stormLon,
          timestamp: lastUpdated,
          tsMs: lastUpdatedMs,
          windSpeed: stormWind,
          pressure: storm.pressure ?? null,
          classification: storm.category || null,
        });
      }
    }
  }

  return deduped;
}

/**
 * Normalizes official agency forecast points and anchors the polyline at genuine current position t0.
 * Handles 1-point official forecasts cleanly and never fabricates points.
 */
export function normalizeOfficialForecastTrack(storm) {
  const empty = { issueTime: null, origin: null, waypoints: [], polylineCoords: [], coneCoords: [] };
  if (!storm) return empty;

  const stormLat = Number(storm.latitude);
  const stormLon = Number(storm.longitude);
  const hasOrigin = isValidCoord(stormLat, stormLon);
  const issueTime = storm.last_updated || storm.lastUpdated || null;
  const issueMs = parseTimestampMs(issueTime);
  const rawForecast = storm.forecast_track || storm.forecastTrack || [];

  const waypoints = [];
  if (Array.isArray(rawForecast)) {
    for (const pt of rawForecast) {
      const lat = Number(pt?.latitude ?? pt?.lat);
      const lon = Number(pt?.longitude ?? pt?.lon);
      if (!isValidCoord(lat, lon)) continue;

      const ts = pt.timestamp || pt.time || '';
      const tsMs = parseTimestampMs(ts);
      if (issueMs !== null && tsMs !== null && tsMs < issueMs) {
        continue;
      }

      waypoints.push({
        lat,
        lon,
        timestamp: ts,
        tsMs,
        windSpeed: pt.wind_speed ?? pt.windSpeed ?? null,
        pressure: pt.pressure ?? null,
        classification: pt.classification || 'Official Forecast',
      });
    }
  }

  if (waypoints.length > 1 && waypoints.every((p) => p.tsMs !== null)) {
    waypoints.sort((a, b) => a.tsMs - b.tsMs);
  }

  const polylineCoords = [];
  if (waypoints.length >= 1) {
    if (hasOrigin) {
      polylineCoords.push([stormLat, stormLon]);
    }
    for (const pt of waypoints) {
      polylineCoords.push([pt.lat, pt.lon]);
    }
  }

  const rawCone = storm.cone || [];
  const coneCoords = Array.isArray(rawCone)
    ? rawCone
        .map((pt) => {
          const lat = Number(pt?.latitude ?? pt?.lat);
          const lon = Number(pt?.longitude ?? pt?.lon);
          return isValidCoord(lat, lon) ? [lat, lon] : null;
        })
        .filter(Boolean)
    : [];

  return {
    issueTime,
    origin: hasOrigin ? [stormLat, stormLon] : null,
    waypoints,
    polylineCoords,
    coneCoords: coneCoords.length >= 3 ? coneCoords : [],
  };
}

/**
 * Normalizes Cyclosence ML prediction track from /api/cyclone/prediction response.
 * Starts from genuine current storm coordinate and validates each predicted milestone.
 */
export function normalizeMlForecastTrack(storm, predData) {
  const empty = {
    available: false,
    status: predData?.status || 'UNAVAILABLE',
    reason: predData?.reason || null,
    origin: null,
    waypoints: [],
    polylineCoords: [],
    missingHorizons: [...EXPECTED_ML_HORIZONS],
    environmentalSource: predData?.environmentalSource || predData?.environmental_source || null,
    predictionGeneratedAt: predData?.predictionGeneratedAt || predData?.prediction_generated_at || null,
    forecastOrigin: predData?.forecastOrigin || predData?.forecast_origin || null,
  };

  if (!storm || !predData || !predData.available || !Array.isArray(predData.predictions)) {
    return empty;
  }

  const stormLat = Number(storm.latitude);
  const stormLon = Number(storm.longitude);
  const hasOrigin = isValidCoord(stormLat, stormLon);

  const waypoints = [];
  for (const pt of predData.predictions) {
    const lat = Number(pt?.latitude);
    const lon = Number(pt?.longitude);
    if (!isValidCoord(lat, lon)) continue;

    const horizon = String(pt.horizon || (pt.horizonHours != null ? `${pt.horizonHours}h` : '')).replace(/^\+/, '');
    const horizonHours = Number(pt.horizonHours ?? pt.horizon_hours ?? parseInt(horizon, 10)) || 0;
    waypoints.push({
      horizon,
      horizonHours,
      lat,
      lon,
      targetTimestamp: pt.targetTimestamp || pt.target_timestamp || pt.timestamp || '',
      labelTimestamp: pt.timestamp || '',
      displacementLat: pt.displacementLat ?? pt.displacement_lat ?? null,
      displacementLon: pt.displacementLon ?? pt.displacement_lon ?? null,
      modelVersion: pt.modelVersion || pt.model_version || predData?.model?.version || '3.2.0',
    });
  }

  waypoints.sort((a, b) => a.horizonHours - b.horizonHours);

  const presentSet = new Set(waypoints.map((w) => w.horizon));
  const missingHorizons = EXPECTED_ML_HORIZONS.filter((h) => !presentSet.has(h));

  const polylineCoords = [];
  if (waypoints.length >= 1) {
    if (hasOrigin) {
      polylineCoords.push([stormLat, stormLon]);
    }
    for (const pt of waypoints) {
      polylineCoords.push([pt.lat, pt.lon]);
    }
  }

  return {
    available: waypoints.length > 0,
    status: waypoints.length > 0 ? predData.status || 'OK' : 'UNAVAILABLE',
    reason: predData.reason || null,
    origin: hasOrigin ? [stormLat, stormLon] : null,
    waypoints,
    polylineCoords,
    missingHorizons,
    environmentalSource: predData.environmentalSource || predData.environmental_source || null,
    predictionGeneratedAt: predData.predictionGeneratedAt || predData.prediction_generated_at || null,
    forecastOrigin: predData.forecastOrigin || predData.forecast_origin || storm.last_updated || storm.lastUpdated || null,
  };
}

/**
 * Normalizes Phase 8 Candidate Track & Intensity predictions from /api/cyclone/prediction/candidate.
 * Strictly keeps Candidate outputs distinct from Production v3.2.0 & Official Agency guidance.
 */
export function normalizeCandidateForecastTrack(storm, candData) {
  const empty = {
    available: false,
    isCandidate: true,
    officialEndorsement: false,
    status: candData?.status || 'UNAVAILABLE',
    reason: candData?.reason || null,
    origin: null,
    waypoints: [],
    polylineCoords: [],
    candidateModelVersion: candData?.candidateModelVersion || '8.0.0-candidate',
    productionModelVersion: candData?.productionModelVersion || '3.2.0',
    schemaVersion: candData?.schemaVersion || '8.0.0',
    featureCount: candData?.featureCount || 244,
    forecastOrigin: candData?.forecastOrigin || null,
    predictionGeneratedAt: candData?.predictionGeneratedAt || null,
    environmentalStatus: candData?.environmentalStatus || null,
    environmentalSource: candData?.environmentalSource || null,
    environmentalCacheAgeSeconds: candData?.environmentalCacheAgeSeconds ?? null,
    environmentalAssessment: candData?.environmentalAssessment || null,
    observedWindAtT0: candData?.observedWindAtT0 || null,
    observedPressureAtT0Hpa: candData?.observedPressureAtT0Hpa ?? null,
    deploymentState: candData?.deploymentState || null,
  };

  if (!storm || !candData || !candData.available || !Array.isArray(candData.predictions)) {
    return empty;
  }

  const stormLat = Number(storm.latitude);
  const stormLon = Number(storm.longitude);
  const hasOrigin = isValidCoord(stormLat, stormLon);

  const waypoints = [];
  for (const pt of candData.predictions) {
    const lat = Number(pt?.predictedLat ?? pt?.latitude);
    const lon = Number(pt?.predictedLon ?? pt?.longitude);
    if (!isValidCoord(lat, lon)) continue;

    const horizon = String(pt.horizon || '').replace(/^\+/, '');
    const horizonHours = Number(pt.horizonHours ?? parseInt(horizon, 10)) || 0;
    waypoints.push({
      horizon,
      horizonHours,
      lat,
      lon,
      targetTimestamp: pt.targetTimestamp || pt.timestamp || '',
      displacementLat: pt.displacementLat ?? null,
      displacementLon: pt.displacementLon ?? null,
      trackDiffVsProdKm: pt.trackDiffVsProdKm ?? null,
      predictedWind1minKmh: pt.predictedWind1minKmh ?? null,
      predictedWindQ10Kmh: pt.predictedWindQ10Kmh ?? null,
      predictedWindQ90Kmh: pt.predictedWindQ90Kmh ?? null,
      predictedWindQ10CalKmh: pt.predictedWindQ10CalKmh ?? null,
      predictedWindQ90CalKmh: pt.predictedWindQ90CalKmh ?? null,
      conformalPadKmh: pt.conformalPadKmh ?? 0,
      calibratedCoveragePct: pt.calibratedCoveragePct ?? null,
      predictedCategory: pt.predictedCategory || null,
      predictedTransition: pt.predictedTransition || null,
      predictedPressureHpa: pt.predictedPressureHpa ?? null,
      pressureUnavailableReason: pt.pressureUnavailableReason || null,
      historicalSkillLabel: pt.historicalSkillLabel || 'Moderate historical skill',
      riStandaloneAlertEnabled: false,
    });
  }

  waypoints.sort((a, b) => a.horizonHours - b.horizonHours);

  const polylineCoords = [];
  if (waypoints.length >= 1) {
    if (hasOrigin) polylineCoords.push([stormLat, stormLon]);
    for (const pt of waypoints) polylineCoords.push([pt.lat, pt.lon]);
  }

  return {
    ...empty,
    available: waypoints.length > 0,
    status: waypoints.length > 0 ? candData.status || 'SHADOW_OK' : 'UNAVAILABLE',
    origin: hasOrigin ? [stormLat, stormLon] : null,
    waypoints,
    polylineCoords,
  };
}

/** Formats dual wind display cleanly (`120 km/h (65 kt)`). */
function formatWindDual(windKmh) {
  if (windKmh == null || !Number.isFinite(Number(windKmh))) return null;
  const kmh = Math.round(Number(windKmh));
  const kt = Math.round(Number(windKmh) / 1.852);
  return `${kmh} km/h (${kt} kt)`;
}

/** Returns human-readable sustained wind averaging period attribution. */
export function formatWindAveragingLabel(storm) {
  const period = String(storm?.wind_averaging_period || storm?.windAveragingPeriod || '1min').toLowerCase();
  if (period === '10min') return '10-min sustained avg (WMO/JMA)';
  if (period === '3min') return '3-min sustained avg (IMD)';
  return '1-min sustained avg';
}

/**
 * Renders Observed, Official Agency Forecast, Cyclosence ML Forecast, Center Markers,
 * and optional Developing Disturbances / Invests into the target Leaflet LayerGroup.
 */
export function renderActiveCyclonesOnMap(L, layerGroup, {
  cyclones = [],
  disturbances = [],
  aiCandidates = [],
  predictionsByStorm = {},
  candidatePredictionsByStorm = {},
  visibility = { observed: true, officialForecast: true, mlForecast: true, candidateForecast: false, disturbances: false, aiCandidates: false },
  selectedStormId = null,
  selectedAiCandidateId = null,
  onSelectStorm = () => {},
  onSelectAiCandidate = () => {},
  onOpenDrawer = () => {},
} = {}) {
  if (!L || !layerGroup) return { renderedStorms: 0, renderedDisturbances: 0, renderedAiCandidates: 0, observedMarkers: 0, officialMarkers: 0, mlMarkers: 0, candidateMarkers: 0 };

  layerGroup.clearLayers();
  const counts = { renderedStorms: 0, renderedDisturbances: 0, renderedAiCandidates: 0, observedMarkers: 0, officialMarkers: 0, mlMarkers: 0, candidateMarkers: 0 };

  cyclones.forEach((storm) => {
    const stormLat = Number(storm?.latitude);
    const stormLon = Number(storm?.longitude);
    if (!isValidCoord(stormLat, stormLon)) return;

    counts.renderedStorms += 1;
    const style = getCategoryColor(storm.category, storm.wind_speed ?? storm.windSpeed, storm);
    const stormName = (storm.name || storm.id || 'ACTIVE SYSTEM').toUpperCase();
    const windKmh = storm.wind_speed ?? storm.windSpeed;
    const pressureHpa = storm.pressure;
    const isSelected = selectedStormId === storm.id;

    // ── LAYER A: OBSERVED TRACK (Solid Line + Chronological Waypoints) ──
    if (visibility.observed !== false) {
      const obsPoints = normalizeObservedTrack(storm);
      if (obsPoints.length >= 2) {
        const segments = splitAcrossDateline(obsPoints.map((p) => [p.lat, p.lon]));
        segments.forEach((seg) => {
          if (seg.length >= 2) {
            const line = L.polyline(seg, {
              color: style.polyline,
              weight: isSelected ? 4 : 3,
              opacity: isSelected ? 0.95 : 0.82,
              dashArray: null,
              pane: 'cycloneTrackPane',
            });
            layerGroup.addLayer(line);
          }
        });
      }

      obsPoints.forEach((pt, idx) => {
        if (idx === obsPoints.length - 1) return;
        const dot = L.circleMarker([pt.lat, pt.lon], {
          radius: isSelected ? 4.5 : 3.5,
          fillColor: style.primary,
          color: '#ffffff',
          weight: 1.5,
          fillOpacity: 0.9,
          pane: 'cycloneTrackPane',
        });

        const windTxt = formatWindDual(pt.windSpeed);
        const lines = [
          `<strong class="text-sky-300">${stormName} • Observed Fix</strong>`,
          `Time: ${formatTimeUtc(pt.timestamp)}`,
          `Position: ${formatCoords(pt.lat, pt.lon)}`,
          windTxt ? `Wind: ${windTxt}` : null,
          pt.pressure != null ? `Pressure: ${pt.pressure} hPa` : null,
          pt.classification ? `Fix: ${pt.classification}` : null,
        ].filter(Boolean);

        dot.bindTooltip(`<div class="text-[11px] font-mono leading-tight">${lines.join('<br/>')}</div>`, {
          direction: 'top',
          offset: [0, -4],
          className: 'bg-slate-900 text-slate-100 border border-slate-700 rounded px-2 py-1 shadow-md',
        });
        dot.on('click', () => onSelectStorm(storm.id));
        layerGroup.addLayer(dot);
        counts.observedMarkers += 1;
      });
    }

    // ── LAYER B: OFFICIAL AGENCY FORECAST (Dashed Line anchored at t0 + Markers) ──
    if (visibility.officialForecast !== false) {
      const official = normalizeOfficialForecastTrack(storm);
      if (official.polylineCoords.length >= 2) {
        const fSegments = splitAcrossDateline(official.polylineCoords);
        fSegments.forEach((seg) => {
          if (seg.length >= 2) {
            const forecastLine = L.polyline(seg, {
              color: '#f43f5e',
              weight: isSelected ? 3 : 2.5,
              opacity: 0.92,
              dashArray: '8, 6',
              pane: 'cycloneTrackPane',
            });
            layerGroup.addLayer(forecastLine);
          }
        });
      }

      official.waypoints.forEach((pt) => {
        const fcDot = L.circleMarker([pt.lat, pt.lon], {
          radius: isSelected ? 5.5 : 4.5,
          fillColor: '#fb7185',
          color: '#881337',
          weight: 2,
          fillOpacity: 0.95,
          pane: 'cycloneTrackPane',
        });

        const windTxt = formatWindDual(pt.windSpeed);
        const lines = [
          `<div class="font-bold text-rose-300 border-b border-rose-800/60 pb-0.5 mb-0.5">Official Agency Forecast • ${stormName}</div>`,
          `<div><strong>Horizon:</strong> ${pt.classification}</div>`,
          `<div><strong>Position:</strong> ${formatCoords(pt.lat, pt.lon)}</div>`,
          `<div><strong>Valid Time:</strong> ${formatTimeUtc(pt.timestamp)}</div>`,
          official.issueTime ? `<div><strong>Issued:</strong> ${formatTimeUtc(official.issueTime)}</div>` : null,
          windTxt ? `<div><strong>Intensity:</strong> ${windTxt}</div>` : null,
          `<div><strong>Source:</strong> ${storm.source || 'Official Warning Center'}</div>`,
        ].filter(Boolean);

        fcDot.bindTooltip(`<div class="text-[11px] font-mono leading-tight p-0.5">${lines.join('')}</div>`, {
          direction: 'top',
          offset: [0, -6],
          className: 'bg-slate-950 text-slate-100 border border-rose-500/70 rounded-lg shadow-xl',
        });
        fcDot.on('click', () => onSelectStorm(storm.id));
        layerGroup.addLayer(fcDot);
        counts.officialMarkers += 1;
      });

      if (official.coneCoords.length >= 3) {
        const conePoly = L.polygon(official.coneCoords, {
          color: '#ef4444',
          weight: 1.5,
          dashArray: '4, 4',
          fillColor: '#ef4444',
          fillOpacity: 0.12,
          interactive: false,
          pane: 'cycloneTrackPane',
        });
        layerGroup.addLayer(conePoly);
      }
    }

    // ── LAYER C: CYCLOSENCE ML PREDICTION TRACK (Dotted Violet Line + Markers) ──
    if (visibility.mlForecast !== false) {
      const ml = normalizeMlForecastTrack(storm, predictionsByStorm[storm.id]);
      if (ml.available && ml.polylineCoords.length >= 2) {
        const mlSegments = splitAcrossDateline(ml.polylineCoords);
        mlSegments.forEach((seg) => {
          if (seg.length >= 2) {
            const mlLine = L.polyline(seg, {
              color: '#a855f7',
              weight: isSelected ? 3.5 : 2.5,
              opacity: isSelected ? 0.95 : 0.85,
              dashArray: '2, 6',
              pane: 'cycloneTrackPane',
            });
            layerGroup.addLayer(mlLine);
          }
        });

        const originCoordsStr = ml.origin ? formatCoords(ml.origin[0], ml.origin[1]) : formatCoords(stormLat, stormLon);
        const generatedStr = ml.predictionGeneratedAt ? formatTimeUtc(ml.predictionGeneratedAt) : 'Live';
        const envTimedOut = Boolean(ml.environmentalSource && ml.environmentalSource.toLowerCase().includes('timed out'));

        ml.waypoints.forEach((pt) => {
          const predDot = L.circleMarker([pt.lat, pt.lon], {
            radius: isSelected ? 5.5 : 4.5,
            fillColor: '#c084fc',
            color: '#581c87',
            weight: 2,
            fillOpacity: 0.95,
            pane: 'cycloneTrackPane',
          });

          const dispStr =
            pt.displacementLat != null && pt.displacementLon != null
              ? `ΔLat: ${pt.displacementLat > 0 ? '+' : ''}${pt.displacementLat}°, ΔLon: ${pt.displacementLon > 0 ? '+' : ''}${pt.displacementLon}°`
              : null;

          const tooltipHtml = `
            <div class="text-[11px] font-mono leading-tight space-y-1 p-1">
              <div class="font-bold text-purple-300 flex items-center justify-between gap-2 border-b border-purple-800/60 pb-1">
                <span>Cyclosence ML Forecast</span>
                <span class="text-[10px] font-extrabold text-white px-1.5 py-0.5 bg-purple-900 rounded">+${pt.horizon}</span>
              </div>
              <div class="text-slate-300 font-sans">${stormName} (${storm.id}) • Status: ${ml.status}</div>
              <div class="text-slate-200"><strong>Valid Time:</strong> ${formatTimeUtc(pt.targetTimestamp)}</div>
              <div class="text-emerald-300 font-bold"><strong>Predicted:</strong> ${formatCoords(pt.lat, pt.lon)}</div>
              ${dispStr ? `<div class="text-slate-400"><strong>Displacement:</strong> ${dispStr}</div>` : ''}
              <div class="text-[10px] text-slate-400 border-t border-slate-700/80 pt-1 mt-1 space-y-0.5">
                <div><strong>Origin (t0):</strong> ${originCoordsStr}</div>
                <div><strong>Generated:</strong> ${generatedStr}</div>
                <div><strong>Env Inputs:</strong> ${envTimedOut ? 'Timed out (learned split-path inference)' : (ml.environmentalSource || 'Open-Meteo GFS/IFS')}</div>
                <div class="text-amber-400/90 italic">Point displacement model (no cone)</div>
              </div>
            </div>
          `;

          predDot.bindTooltip(tooltipHtml, {
            direction: 'top',
            offset: [0, -6],
            className: 'bg-slate-950 text-slate-100 border border-purple-500/70 rounded-lg shadow-xl backdrop-blur-md',
          });
          predDot.on('click', () => onSelectStorm(storm.id));
          layerGroup.addLayer(predDot);
          counts.mlMarkers += 1;
        });
      }
    }

    // ── LAYER C2: PHASE 8 CANDIDATE AI TRACK + INTENSITY (Dash-dot Teal Line, Distinct from Production v3.2.0) ──
    if (visibility.candidateForecast === true) {
      const cand = normalizeCandidateForecastTrack(storm, candidatePredictionsByStorm[storm.id]);
      if (cand.available && cand.polylineCoords.length >= 2) {
        const cSegments = splitAcrossDateline(cand.polylineCoords);
        cSegments.forEach((seg) => {
          if (seg.length >= 2) {
            const candLine = L.polyline(seg, {
              color: '#14b8a6',
              weight: isSelected ? 3.5 : 2.5,
              opacity: isSelected ? 0.95 : 0.85,
              dashArray: '10, 4, 2, 4',
              pane: 'cycloneTrackPane',
            });
            layerGroup.addLayer(candLine);
          }
        });

        cand.waypoints.forEach((pt) => {
          const cDot = L.circleMarker([pt.lat, pt.lon], {
            radius: isSelected ? 6 : 5,
            fillColor: '#2dd4bf',
            color: '#115e59',
            weight: 2,
            fillOpacity: 0.95,
            pane: 'cycloneTrackPane',
          });
          const wDual = formatWindDual(pt.predictedWind1minKmh);
          const calRange =
            pt.predictedWindQ10CalKmh != null && pt.predictedWindQ90CalKmh != null
              ? `${Math.round(pt.predictedWindQ10CalKmh)}–${Math.round(pt.predictedWindQ90CalKmh)} km/h (80% cal)`
              : null;
          const cTooltip = `
            <div class="text-[11px] font-mono leading-tight space-y-1 p-1">
              <div class="font-bold text-teal-300 flex items-center justify-between gap-2 border-b border-teal-800/60 pb-1">
                <span>Phase 8 Candidate AI (${cand.candidateModelVersion})</span>
                <span class="text-[10px] font-extrabold text-slate-950 px-1.5 py-0.5 bg-teal-400 rounded">+${pt.horizon}</span>
              </div>
              <div class="text-slate-300 font-sans">${stormName} • Not Official Guidance</div>
              <div class="text-emerald-300 font-bold">Pos: ${formatCoords(pt.lat, pt.lon)}${pt.trackDiffVsProdKm != null ? ` (${pt.trackDiffVsProdKm} km vs v3.2.0)` : ''}</div>
              ${wDual ? `<div class="text-amber-300">Wind (1-min): <strong>${wDual}</strong> • ${pt.predictedCategory || 'UNKNOWN'} (${pt.predictedTransition || '—'})</div>` : ''}
              ${calRange ? `<div class="text-slate-300">Uncertainty: ${calRange}</div>` : ''}
              <div class="text-slate-400">Pressure: ${pt.predictedPressureHpa != null ? `${pt.predictedPressureHpa} hPa` : 'N/A (missing t0 pressure)'}</div>
              <div class="text-[10px] text-teal-200/90 border-t border-slate-700/80 pt-1">Skill: ${pt.historicalSkillLabel}</div>
            </div>
          `;
          cDot.bindTooltip(cTooltip, {
            direction: 'top',
            offset: [0, -6],
            className: 'bg-slate-950 text-slate-100 border border-teal-500/70 rounded-lg shadow-xl backdrop-blur-md',
          });
          cDot.on('click', () => onSelectStorm(storm.id));
          layerGroup.addLayer(cDot);
          counts.candidateMarkers += 1;
        });
      }
    }

    // ── LAYER D: CURRENT POSITION EYE MARKER (Always rendered independently) ──
    const pulseColorClass = isSelected ? 'ring-4 ring-white shadow-2xl scale-110' : '';
    const markerHtml = `
      <div class="relative cursor-pointer group flex flex-col items-center" style="transform: translate(-50%, -50%);">
        <div class="absolute -inset-2.5 rounded-full ${style.pulse} opacity-40 animate-ping pointer-events-none"></div>
        <div class="relative ${style.markerSizeClass || 'w-11 h-11'} rounded-full ${style.bg} border-2 ${style.border} flex items-center justify-center shadow-lg transition-transform hover:scale-125 ${pulseColorClass}">
          <span class="material-symbols-outlined ${style.iconSizeClass || 'text-[26px]'} ${style.text} animate-spin-slow">cyclone</span>
        </div>
        <div class="mt-1 px-2 py-0.5 rounded shadow-md border ${style.border} ${style.bg} flex items-center gap-1.5 whitespace-nowrap backdrop-blur-md">
          <span class="w-1.5 h-1.5 rounded-full ${style.pulse} animate-pulse"></span>
          <span class="text-[9px] font-mono font-extrabold ${style.text}">${style.code}</span>
          <span class="text-[11px] font-bold tracking-wider text-white uppercase">${stormName}</span>
          ${windKmh ? `<span class="text-[10px] font-mono ${style.text}">${Math.round(windKmh)} km/h</span>` : ''}
        </div>
      </div>
    `;

    const centerIcon = L.divIcon({
      className: 'active-cyclone-center-marker',
      html: markerHtml,
      iconSize: [0, 0],
      iconAnchor: [0, 0],
    });

    const centerMarker = L.marker([stormLat, stormLon], {
      icon: centerIcon,
      zIndexOffset: isSelected ? 1500 : 1000,
      pane: 'cycloneMarkerPane',
    });

    const centerWind = formatWindDual(windKmh);
    const windAvgPeriod = storm.wind_averaging_period || storm.windAveragingPeriod || '1min';
    const isSupplementary = Boolean(storm.is_supplementary ?? storm.isSupplementary);
    centerMarker.bindTooltip(
      `<div class="p-1 text-xs font-mono">
        <div class="font-bold text-white uppercase text-sm">${stormName}</div>
        <div class="text-sky-300">${storm.category || 'Active System'}${isSupplementary ? ' • Supplementary' : ''}</div>
        <div>Coords: ${formatCoords(stormLat, stormLon)}</div>
        ${centerWind ? `<div>Wind: ${centerWind} <span class="text-slate-400">(${windAvgPeriod})</span></div>` : ''}
        ${pressureHpa ? `<div>Pressure: ${Math.round(pressureHpa)} hPa</div>` : ''}
        <div class="text-[10px] text-slate-400 mt-0.5">Observed: ${formatTimeUtc(storm.observation_time || storm.observationTime || storm.last_updated || storm.lastUpdated)}</div>
      </div>`,
      {
        direction: 'top',
        offset: [0, -22],
        className: 'bg-slate-900 text-slate-100 border border-slate-700 rounded-lg shadow-xl',
      }
    );

    centerMarker.on('click', (e) => {
      if (e?.originalEvent?.stopPropagation) {
        e.originalEvent.stopPropagation();
      }
      onSelectStorm(storm.id);
      onOpenDrawer();
    });

    layerGroup.addLayer(centerMarker);
  });

  // ── LAYER E: DEVELOPING DISTURBANCES / INVESTS (Distinct dashed markers when opted-in) ──
  if (visibility.disturbances && Array.isArray(disturbances)) {
    disturbances.forEach((dist) => {
      const lat = Number(dist?.latitude);
      const lon = Number(dist?.longitude);
      if (!isValidCoord(lat, lon)) return;

      counts.renderedDisturbances += 1;
      const isSelected = selectedStormId === dist.id;
      const distName = (dist.name || dist.original_id || dist.id || 'INVEST').toUpperCase();
      const windStr = formatWindDual(dist.wind_speed ?? dist.windSpeed);

      const distMarker = L.circleMarker([lat, lon], {
        radius: isSelected ? 10 : 8,
        color: '#f59e0b',
        fillColor: '#f59e0b',
        fillOpacity: 0.2,
        weight: 2,
        dashArray: '4 3',
        pane: 'cycloneMarkerPane',
      });

      distMarker.bindTooltip(
        `<div class="p-1 text-xs font-mono">
          <div class="font-bold text-amber-300 uppercase">${distName}</div>
          <div class="text-slate-300">${dist.status || 'Developing Disturbance'}</div>
          <div>Coords: ${formatCoords(lat, lon)}</div>
          ${windStr ? `<div>Est. Wind: ${windStr}</div>` : ''}
          <div class="text-[10px] text-slate-400 mt-0.5">${dist.source || 'Warning Center'} • ${formatTimeUtc(dist.last_updated || dist.lastUpdated)}</div>
        </div>`,
        {
          direction: 'top',
          offset: [0, -8],
          className: 'bg-slate-950 text-slate-100 border border-amber-500/70 rounded-lg shadow-xl',
        }
      );

      distMarker.on('click', (e) => {
        if (e?.originalEvent?.stopPropagation) {
          e.originalEvent.stopPropagation();
        }
        onSelectStorm(dist.id);
      });

      layerGroup.addLayer(distMarker);
    });
  }

  // ── LAYER F: AI-DETECTED POTENTIAL CIRCULATIONS (UNCONFIRMED — CYAN DASHED VORTEX) ──
  if (visibility.aiCandidates && Array.isArray(aiCandidates)) {
    aiCandidates.forEach((cand) => {
      const lat = Number(cand?.latitude);
      const lon = Number(cand?.longitude);
      if (!isValidCoord(lat, lon)) return;

      counts.renderedAiCandidates += 1;
      const isSelected = selectedAiCandidateId === cand.candidateId;
      const confPct = Math.round(Number(cand.detectionConfidence || 0) * 100);
      const hist = Array.isArray(cand.trackingHistory) ? cand.trackingHistory : [];

      if (hist.length >= 2) {
        const pts = hist
          .filter((h) => isValidCoord(h.latitude, h.longitude))
          .map((h) => [Number(h.latitude), Number(h.longitude)]);
        splitAcrossDateline(pts).forEach((seg) => {
          if (seg.length >= 2) {
            layerGroup.addLayer(
              L.polyline(seg, {
                color: '#06b6d4',
                weight: isSelected ? 3 : 2,
                opacity: 0.85,
                dashArray: '5, 5',
                pane: 'cycloneTrackPane',
              })
            );
          }
        });
      }

      const aiMarker = L.circleMarker([lat, lon], {
        radius: isSelected ? 11 : 9,
        color: '#06b6d4',
        fillColor: '#0891b2',
        fillOpacity: 0.25,
        weight: 2.5,
        dashArray: '3 3',
        pane: 'cycloneMarkerPane',
      });

      aiMarker.bindTooltip(
        `<div class="p-1 text-xs font-mono">
          <div class="font-bold text-cyan-300 uppercase">AI VORTEX CANDIDATE • ${cand.candidateId}</div>
          <div class="text-amber-300 text-[10px]">UNCONFIRMED • NOT AN OFFICIAL CYCLONE</div>
          <div>Status: ${cand.lifecycleStatus || 'NEW_CANDIDATE'} • Conf: ${confPct}%</div>
          <div>Coords: ${formatCoords(lat, lon)} • ${cand.basin || 'Global'}</div>
          ${cand.estimatedPressureHpa ? `<div>MSLP: ${Math.round(cand.estimatedPressureHpa)} hPa</div>` : ''}
          <div class="text-[10px] text-slate-400 mt-0.5">Last Obs: ${formatTimeUtc(cand.lastObservedAt)}</div>
        </div>`,
        {
          direction: 'top',
          offset: [0, -10],
          className: 'bg-slate-950 text-slate-100 border border-cyan-500/70 rounded-lg shadow-xl',
        }
      );

      aiMarker.on('click', (e) => {
        if (e?.originalEvent?.stopPropagation) {
          e.originalEvent.stopPropagation();
        }
        onSelectAiCandidate(cand.candidateId);
      });

      layerGroup.addLayer(aiMarker);
    });
  }

  return counts;
}

/**
 * Derive top DataFeedStatus labels from GET /api/health response payload.
 * Preserves explicit 'Stale' (amber), 'available' (green), 'Unavailable', and 'not_monitored' states.
 */
export function mapHealthToDataFeedStatus(data) {
  if (!data || (data.status !== 'ok' && data.status !== 'healthy')) {
    return {
      weather: 'Unavailable',
      cyclone: 'Unavailable',
      cameras: 'Unavailable',
      ai_model: 'Unavailable',
      worker_alive: false,
      poll_age_seconds: null,
    };
  }

  const feedHealthUpper = String(data.cyclone_feed_health || '').toUpperCase();
  const isStale = data.cyclone_service_status === 'stale' || feedHealthUpper === 'STALE';
  const cycloneLabel = isStale
    ? 'Stale'
    : data.cyclone_service_status === 'available'
      ? 'available'
      : (data.cyclone_service_status || 'Unavailable');

  return {
    weather: data.weather_service_status || 'not_monitored',
    cyclone: cycloneLabel,
    cameras: data.camera_service_status || 'not_monitored',
    ai_model: data.ml_service_status === 'model_active' ? 'Active' : 'Not loaded',
    worker_alive: Boolean(data.worker_alive),
    poll_age_seconds: data.poll_age_seconds ?? null,
    last_successful_poll_at: data.last_successful_poll_at ?? null,
  };
}

/**
 * Derive ActiveCycloneLayer / ActiveStormsLeftPanel feed badge state:
 *   OFFLINE (API unreachable / error), STALE (worker stopped or core poll exceeded threshold), SYNCING, LIVE.
 */
export function deriveCycloneFeedState({ apiError = null, loading = false, storageStatus = null } = {}) {
  if (apiError) {
    return 'OFFLINE';
  }
  const healthFlag = String(
    storageStatus?.cyclone_feed_health || storageStatus?.scheduler?.feedHealth || ''
  ).toUpperCase();
  if (healthFlag === 'STALE') {
    return 'STALE';
  }
  if (storageStatus && storageStatus.worker_alive === false && storageStatus?.scheduler?.running === false) {
    return 'STALE';
  }
  if (loading) {
    return 'SYNCING';
  }
  return 'LIVE';
}
