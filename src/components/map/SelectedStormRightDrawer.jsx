import React, { useState, useMemo } from 'react';
import StormStrengthGraph, { getStormLevel } from './StormStrengthGraph';
import {
  formatCoords,
  formatTimeUtc,
  formatWindAveragingLabel,
  normalizeCandidateForecastTrack,
  normalizeMlForecastTrack,
  normalizeObservedTrack,
  normalizeOfficialForecastTrack,
} from '../../utils/cycloneTrackUtils';

/**
 * Computes human-friendly observation freshness (relative age).
 */
function computeFreshness(isoStr) {
  if (!isoStr) return 'Standby';
  try {
    const d = new Date(isoStr);
    if (isNaN(d.getTime())) return 'Standby';
    const diffHours = (Date.now() - d.getTime()) / (1000 * 3600);
    if (diffHours < 0) return 'Recent bulletin';
    if (diffHours < 1) return `Observed ${Math.round(diffHours * 60)}m ago (Fresh)`;
    return `Observed ${diffHours.toFixed(1)}h ago`;
  } catch (_) {
    return 'Standby';
  }
}

/**
 * Returns the authoritative meteorological classification scale for the basin.
 */
function getBasinClassificationScale(basin) {
  const b = String(basin || '').toLowerCase();
  if (b.includes('atlantic') || b.includes('eastern pacific') || b.includes('central pacific')) {
    return 'Saffir-Simpson Hurricane Wind Scale (Cat 1-5)';
  }
  if (b.includes('western north pacific') || b.includes('typhoon') || b.includes('wp')) {
    return 'WMO / JTWC / JMA Typhoon Scale';
  }
  if (b.includes('indian ocean') || b.includes('arabian') || b.includes('bengal') || b.includes('north indian')) {
    return 'IMD RSMC New Delhi Cyclonic Scale';
  }
  if (b.includes('australian') || b.includes('south pacific') || b.includes('south indian')) {
    return 'BoM Australian Tropical Cyclone Scale';
  }
  return 'WMO Regional Warning Center Scale';
}

/**
 * Computes observed intensity trend from sequential past best-track waypoints.
 * Standard meteorological threshold: ±10 km/h (approx ±5 kt) change.
 */
function computeObservedTrend(pastTrack, currentWindKmh) {
  if (!Array.isArray(pastTrack) || pastTrack.length === 0) {
    return {
      status: 'single_fix',
      label: 'Single Observation Fix',
      icon: 'radio_button_checked',
      badgeClass: 'bg-slate-800 text-slate-300 border-slate-700',
      description: 'Initial advisory fix — awaiting subsequent operational bulletin.',
      deltaKmh: 0,
      deltaKt: 0,
    };
  }

  // Filter waypoints with valid wind speeds
  const validPoints = pastTrack
    .map((p) => {
      const w = p.wind_speed ?? p.windSpeed;
      return {
        ...p,
        windKmh: w != null && !isNaN(w) ? Number(w) : null,
      };
    })
    .filter((p) => p.windKmh != null && p.windKmh > 0);

  if (validPoints.length < 2) {
    return {
      status: 'single_fix',
      label: 'Single Observation Fix',
      icon: 'radio_button_checked',
      badgeClass: 'bg-slate-800 text-slate-300 border-slate-700',
      description: 'Baseline observation — awaiting subsequent advisory fix to compute trend.',
      deltaKmh: 0,
      deltaKt: 0,
    };
  }

  const latest = validPoints[validPoints.length - 1];
  // Compare against previous fix (or 6h-12h prior if multi-point history exists)
  const prev = validPoints[Math.max(0, validPoints.length - 2)];

  const deltaKmh = latest.windKmh - prev.windKmh;
  const deltaKt = Math.round(latest.windKmh / 1.852) - Math.round(prev.windKmh / 1.852);

  // Time delta if available
  let hoursStr = '';
  try {
    if (latest.timestamp && prev.timestamp) {
      const h = Math.abs(new Date(latest.timestamp).getTime() - new Date(prev.timestamp).getTime()) / (1000 * 3600);
      if (h > 0 && h < 72) hoursStr = `over past ${h.toFixed(0)}h`;
    }
  } catch (_) {}
  if (!hoursStr) hoursStr = 'since previous advisory fix';

  if (deltaKmh >= 10) {
    return {
      status: 'strengthening',
      label: 'Strengthening (Intensifying)',
      icon: 'trending_up',
      badgeClass: 'bg-rose-950/80 text-rose-300 border-rose-700/80',
      deltaKmh,
      deltaKt,
      description: `+${Math.round(deltaKmh)} km/h (+${deltaKt} kt) ${hoursStr}.`,
    };
  } else if (deltaKmh <= -10) {
    return {
      status: 'weakening',
      label: 'Weakening (Decaying)',
      icon: 'trending_down',
      badgeClass: 'bg-cyan-950/80 text-cyan-300 border-cyan-700/80',
      deltaKmh,
      deltaKt,
      description: `${Math.round(deltaKmh)} km/h (${deltaKt} kt) ${hoursStr}.`,
    };
  } else {
    return {
      status: 'stable',
      label: 'Approximately Stable',
      icon: 'trending_flat',
      badgeClass: 'bg-amber-950/80 text-amber-300 border-amber-700/80',
      deltaKmh,
      deltaKt,
      description: `Steady intensity (within ±${Math.abs(Math.round(deltaKmh))} km/h) ${hoursStr}.`,
    };
  }
}

/**
 * Computes official forecast intensity progression from agency forecastTrack waypoints.
 */
function computeForecastTrend(forecastTrack, currentWindKmh) {
  if (!Array.isArray(forecastTrack) || forecastTrack.length === 0) {
    return {
      hasForecast: false,
      text: 'No official forecast intensity waypoints provided in current bulletin.',
    };
  }

  const validPoints = forecastTrack
    .map((p) => {
      const w = p.wind_speed ?? p.windSpeed;
      return {
        ...p,
        windKmh: w != null && !isNaN(w) ? Number(w) : null,
      };
    })
    .filter((p) => p.windKmh != null && p.windKmh > 0);

  if (validPoints.length === 0) {
    return {
      hasForecast: false,
      text: 'Official forecast track coordinates available; wind intensities omitted by agency.',
    };
  }

  const maxPoint = validPoints.reduce((max, p) => (p.windKmh > max.windKmh ? p : max), validPoints[0]);
  const finalPoint = validPoints[validPoints.length - 1];
  const cur = Number(currentWindKmh) || 0;

  const maxKt = Math.round(maxPoint.windKmh / 1.852);
  const curKt = Math.round(cur / 1.852);

  let trendSummary = '';
  if (maxPoint.windKmh > cur + 10) {
    trendSummary = `Projected to intensify to peak ${Math.round(maxPoint.windKmh)} km/h (${maxKt} kt) before decaying to ${Math.round(finalPoint.windKmh)} km/h.`;
  } else if (finalPoint.windKmh < cur - 10) {
    trendSummary = `Projected decay trend down to ${Math.round(finalPoint.windKmh)} km/h (${Math.round(finalPoint.windKmh / 1.852)} kt).`;
  } else {
    trendSummary = `Projected to maintain near current intensity over the forecast period.`;
  }

  return {
    hasForecast: true,
    count: validPoints.length,
    peakKmh: Math.round(maxPoint.windKmh),
    peakKt: maxKt,
    finalKmh: Math.round(finalPoint.windKmh),
    finalKt: Math.round(finalPoint.windKmh / 1.852),
    trendSummary,
  };
}

/**
 * Derives understandable physical risk indicators based on verified intensity.
 * Aligned with WMO safety guidelines. Does NOT fabricate unsupported numerical surge heights.
 */
function computeRiskAssessment(windKmh, storm) {
  const w = Number(windKmh) || 0;

  // 1. Wind Hazard Tier
  let windHazard = {
    tier: 'Marginal Wind Threat',
    badge: 'bg-cyan-950/80 text-cyan-300 border-cyan-800',
    desc: 'Breeze to gusty squalls; localized turbulence in convective rainbands.',
  };
  if (w >= 185) {
    windHazard = {
      tier: 'Extreme / Catastrophic Wind Hazard',
      badge: 'bg-purple-950/90 text-purple-200 border-purple-600',
      desc: 'Violent eyewall destruction, major structural failures, and lethal airborne debris.',
    };
  } else if (w >= 118) {
    windHazard = {
      tier: 'High / Hurricane-Force Wind Threat',
      badge: 'bg-rose-950/90 text-rose-200 border-rose-700',
      desc: 'Destructive sustained winds causing roof damage, uprooted trees, and infrastructure disruption.',
    };
  } else if (w >= 89) {
    windHazard = {
      tier: 'Severe Gale / Storm-Force Threat',
      badge: 'bg-orange-950/90 text-orange-200 border-orange-700',
      desc: 'Storm-force winds hazardous to small structures, power cables, and open roadways.',
    };
  } else if (w >= 62) {
    windHazard = {
      tier: 'Moderate Gale Hazard',
      badge: 'bg-yellow-950/90 text-yellow-200 border-yellow-700',
      desc: 'Gale-force gusts; hazardous navigation for maritime craft and high-profile vehicles.',
    };
  }

  // 2. Heavy Rainfall Threat
  let rainHazard = {
    tier: 'Scattered Convective Showers',
    desc: 'Intermittent rainfall in outer bands with isolated squalls.',
  };
  if (w >= 118) {
    rainHazard = {
      tier: 'Torrential Convective Rainfall',
      desc: 'Intense eyewall downpours and spiral squalls; high risk of flash flooding within core radius.',
    };
  } else if (w >= 62) {
    rainHazard = {
      tier: 'Heavy Rain Squalls',
      desc: 'Frequent intense squall lines causing localized waterlogging and reduced visibility.',
    };
  }

  // 3. Marine & Storm Surge Threat
  let surgeHazard = {
    tier: 'Rough Seas (2-4m Swells)',
    desc: 'Hazardous small-craft maritime conditions. Navigation caution advised.',
  };
  if (w >= 185) {
    surgeHazard = {
      tier: 'Extreme Oceanic Swell (> 9m) & Severe Surge Risk',
      desc: 'Colossal open-sea waves. Catastrophic coastal inundation if approaching shoreline. *Exact surge depends on local bathymetry and astronomical tides (not fabricated).*',
    };
  } else if (w >= 118) {
    surgeHazard = {
      tier: 'High Seas (5-9m) & Elevated Surge Threat',
      desc: 'Dangerous sea swells and severe coastal surf. Significant coastal erosion and rip current hazard.',
    };
  }

  // 4. Coastal Proximity / Landfall Advisory
  let landfallNotice = 'Maritime System — Currently centered over open ocean waters. No immediate land impact reported.';
  const lf = storm.forecast_landfall ?? storm.forecastLandfall;
  if (lf && typeof lf === 'string' && lf.trim().length > 0) {
    landfallNotice = lf;
  }

  return {
    windHazard,
    rainHazard,
    surgeHazard,
    landfallNotice,
  };
}

/**
 * SelectedStormRightDrawer
 *
 * Dedicated Right-Side Drawer for in-depth storm metrics (Phase 5.6):
 * - Step 1: Reuses existing components (StormStrengthGraph, Leaflet controls).
 * - Step 2: Displays verified intensity in dual units (km/h and knots, 1 kt = 1.852 km/h),
 *           central pressure, observation timestamp, freshness, and basin-specific official scale.
 * - Step 3: Displays observed intensity trend (past 6-12h fixes) and official forecast progression,
 *           clearly distinguishing observed changes from predicted changes and ML point-displacement.
 * - Step 4: Presents understandable physical risk indicators (winds, rainfall, surge, coastal proximity)
 *           without fabricating unsupported numerical surge heights.
 */
const SelectedStormRightDrawer = ({
  storm = null,
  predictions = null,
  candidatePredictions = null,
  persistedHistory = null,
  loadingPredictions = false,
  onClose = () => {},
  onFocus = () => {},
  className = '',
}) => {
  const [showGraph, setShowGraph] = useState(false);

  const pastTrack = storm?.past_track || storm?.pastTrack || [];
  const forecastTrack = storm?.forecast_track || storm?.forecastTrack || [];

  const intensityProgression = useMemo(() => {
    const dbHist = persistedHistory?.intensityHistory;
    if (Array.isArray(dbHist) && dbHist.length > 0) {
      return dbHist;
    }
    const derived = [];
    let prev = null;
    for (const pt of pastTrack) {
      const ptCode = pt.normalized_category || pt.normalizedCategory || null;
      if (!ptCode || ptCode === 'UNKNOWN') continue;
      if (ptCode !== prev) {
        derived.push({
          timestamp: pt.timestamp,
          normalizedCategory: ptCode,
          officialClassification: pt.classification || storm?.category,
          windSpeed: pt.wind_speed ?? pt.windSpeed ?? null,
          previousCategory: prev,
          transitionType: prev ? 'CHANGED' : 'INITIAL',
        });
        prev = ptCode;
      }
    }
    return derived;
  }, [persistedHistory, pastTrack, storm?.category]);

  if (!storm) return null;

  const windKmh = storm.wind_speed ?? storm.windSpeed;
  const windKt = windKmh != null && !isNaN(windKmh) ? Math.round(Number(windKmh) / 1.852) : null;
  const norm1minKmh = storm.wind_speed_1min_kmh ?? storm.windSpeed1minKmh ?? null;
  const normMethod = storm.wind_normalization_method ?? storm.windNormalizationMethod ?? null;
  const origWindVal = storm.original_wind_value ?? storm.originalWindValue ?? null;
  const origWindUnit = storm.original_wind_unit ?? storm.originalWindUnit ?? null;
  const level = getStormLevel(windKmh, storm);

  const basinScale = getBasinClassificationScale(storm.basin);
  const observedPoints = normalizeObservedTrack(storm);
  const officialForecast = normalizeOfficialForecastTrack(storm);
  const mlForecast = normalizeMlForecastTrack(storm, predictions);
  const candForecast = normalizeCandidateForecastTrack(storm, candidatePredictions);
  const observedTrend = computeObservedTrend(pastTrack, windKmh);
  const forecastTrend = computeForecastTrend(forecastTrack, windKmh);
  const risk = computeRiskAssessment(windKmh, storm);
  const freshness = computeFreshness(storm.last_updated || storm.lastUpdated);

  const hasPreds = mlForecast.available;
  const hasCandPreds = candForecast.available;
  const envTimedOut = Boolean(
    mlForecast.environmentalSource &&
      (mlForecast.environmentalSource.toLowerCase().includes('timed out') ||
        mlForecast.environmentalSource.toLowerCase().includes('missing'))
  );

  return (
    <aside
      className={`absolute top-14 right-3 bottom-20 z-30 w-84 sm:w-92 md:w-98 max-w-[calc(100vw-24px)] pointer-events-auto flex flex-col bg-slate-900/95 backdrop-blur-md rounded-xl border border-slate-700/80 shadow-2xl overflow-hidden animate-in fade-in slide-in-from-right-4 duration-200 text-slate-200 select-none ${className}`}
      onClick={(e) => e.stopPropagation()}
      role="region"
      aria-label={`Detailed analysis for storm ${storm.name || storm.id}`}
    >
      {/* ══ HEADER ══ */}
      <div className="flex items-start justify-between p-3.5 pb-2.5 border-b border-slate-800 bg-slate-950/70 shrink-0">
        <div>
          <div className="flex items-center gap-2">
            <span
              className="w-2.5 h-2.5 rounded-full shrink-0"
              style={{ backgroundColor: level.color }}
            />
            <h2 className="text-base font-extrabold text-white tracking-wide uppercase font-sans">
              {storm.name || storm.id}
            </h2>
            <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700 font-bold">
              {storm.id}
            </span>
          </div>
          <div className="text-[11px] text-slate-400 mt-0.5 flex items-center gap-1.5 font-mono">
            <span>{storm.basin}</span>
            <span>•</span>
            <span className="text-sky-400 font-semibold">{storm.source || 'Operational Feed'}</span>
          </div>
        </div>

        <button
          onClick={onClose}
          className="text-slate-400 hover:text-white p-1 rounded-lg hover:bg-slate-800 transition-colors text-xs cursor-pointer focus:outline-none focus:ring-1 focus:ring-sky-500/40"
          title="Close details drawer"
          aria-label="Close"
        >
          <span className="material-symbols-outlined text-[18px]">close</span>
        </button>
      </div>

      {/* ══ SCROLLABLE SECTIONS BODY ══ */}
      <div className="overflow-y-auto custom-scrollbar p-3.5 space-y-3 flex-1">
        {/* ══ SECTION A: CLASSIFICATION & BASIN STANDARD ══ */}
        <section className="bg-slate-950/80 border border-slate-800/90 rounded-lg p-2.5 flex flex-col gap-1.5">
          <div className="flex items-center justify-between">
            <span className="text-[9px] font-bold text-slate-400 uppercase font-mono tracking-wider">
              SECTION A — OFFICIAL CLASSIFICATION
            </span>
            <span
              className={`px-2 py-0.5 rounded text-[10px] font-mono font-bold border ${level.bg} ${level.text} ${level.border}`}
            >
              {level.name} ({level.code})
            </span>
          </div>

          <div className="flex items-center justify-between text-xs">
            <div className="flex flex-col">
              <span className="text-[10px] text-slate-400">Official Provider Category:</span>
              <span className="text-xs font-bold text-white">
                {storm.category || 'Official Tropical System'}
              </span>
              <span className="text-[9px] font-mono text-slate-400 mt-0.5">
                Display Tier: <span className={level.text}>{level.code} ({level.label || level.name})</span>
              </span>
            </div>
            <div className="flex flex-col items-end">
              <span className="text-[10px] text-slate-400">Basin Standard:</span>
              <span className="text-[10px] font-mono text-slate-300 font-medium text-right">
                {basinScale}
              </span>
              {(storm.classification_source || storm.classificationSource) && (
                <span className="text-[9px] font-mono text-sky-300 mt-0.5">
                  By: {storm.classification_source || storm.classificationSource}
                </span>
              )}
            </div>
          </div>
        </section>

        {/* ══ SECTION B: VERIFIED INTENSITY & CONDITIONS ══ */}
        <section className="bg-slate-950/70 border border-slate-800/80 rounded-lg p-2.5 flex flex-col gap-2">
          <div className="flex items-center justify-between">
            <span className="text-[9px] font-bold text-slate-400 uppercase font-mono tracking-wider">
              SECTION B — CURRENT INTENSITY & TELEMETRY
            </span>
            <span className="text-[9px] font-mono text-emerald-400 font-semibold">
              {freshness}
            </span>
          </div>

          {/* Dual Wind Speed Units & Central Pressure */}
          <div className="grid grid-cols-2 gap-2 text-xs font-mono">
            <div className="bg-slate-900/80 border border-slate-800/70 rounded p-2 flex flex-col">
              <span className="text-[9px] text-slate-400 uppercase font-sans">
                Sustained Wind Speed
              </span>
              <div className="flex items-baseline gap-1 mt-0.5">
                <span
                  className="text-base font-extrabold"
                  style={{ color: level.color }}
                >
                  {windKmh ? `${Math.round(windKmh)}` : '—'}
                </span>
                <span className="text-[10px] text-slate-400 font-semibold">km/h</span>
                {windKt != null && (
                  <span className="text-[11px] text-slate-300 font-bold ml-1">
                    ({windKt} kt)
                  </span>
                )}
              </div>
              <span className="text-[8px] text-slate-500 font-mono mt-0.5">
                {formatWindAveragingLabel(storm)}
                {origWindVal != null && origWindUnit ? ` • Raw: ${origWindVal} ${origWindUnit}` : ''}
              </span>
              {norm1minKmh != null && (
                <span className="text-[8px] text-sky-400/90 font-mono mt-0.5">
                  1-min eq: {Math.round(norm1minKmh)} km/h ({normMethod || 'normalized'})
                </span>
              )}
            </div>

            <div className="bg-slate-900/80 border border-slate-800/70 rounded p-2 flex flex-col">
              <span className="text-[9px] text-slate-400 uppercase font-sans">
                Central Pressure
              </span>
              <div className="flex items-baseline gap-1 mt-0.5">
                <span className="text-base font-extrabold text-cyan-300">
                  {storm.pressure ? Math.round(storm.pressure) : '—'}
                </span>
                <span className="text-[10px] text-slate-400 font-semibold">
                  {storm.pressure ? 'hPa (mb)' : 'Not reported'}
                </span>
              </div>
              <span className="text-[8px] text-slate-500 font-mono mt-0.5">
                {storm.pressure ? 'Agency barometer fix' : 'Feed omitted pressure'}
              </span>
            </div>

            <div className="bg-slate-900/80 border border-slate-800/70 rounded p-2 flex flex-col">
              <span className="text-[9px] text-slate-400 uppercase font-sans">
                Center Coordinates
              </span>
              <span className="text-[11px] font-bold text-slate-200 mt-0.5">
                {formatCoords(storm.latitude, storm.longitude)}
              </span>
            </div>

            <div className="bg-slate-900/80 border border-slate-800/70 rounded p-2 flex flex-col">
              <span className="text-[9px] text-slate-400 uppercase font-sans">
                Forward Movement
              </span>
              <span className="text-[11px] font-bold text-slate-200 mt-0.5">
                {storm.movement_direction ?? storm.movementDirection ?? 'Unknown'}
                {storm.movement_speed_kmh
                  ? ` @ ${Math.round(storm.movement_speed_kmh)} km/h (${Math.round(storm.movement_speed_kmh / 1.852)} kt)`
                  : ''}
              </span>
            </div>
          </div>

          <div className="text-[10px] text-slate-400 font-mono bg-slate-900/50 p-2 rounded border border-slate-800/50 space-y-0.5">
            <div className="flex items-center justify-between">
              <span>Observation UTC:</span>
              <span className="text-slate-200 font-sans font-medium">
                {formatTimeUtc(storm.observation_time || storm.observationTime || storm.last_updated || storm.lastUpdated)}
              </span>
            </div>
            {(storm.advisory_issue_time || storm.advisoryIssueTime) && (
              <div className="flex items-center justify-between">
                <span>Advisory Issued UTC:</span>
                <span className="text-slate-300 font-sans font-medium">
                  {formatTimeUtc(storm.advisory_issue_time || storm.advisoryIssueTime)}
                </span>
              </div>
            )}
            {(storm.original_id || storm.originalId) && (storm.original_id || storm.originalId) !== storm.id && (
              <div className="flex items-center justify-between">
                <span>Agency ID / Tier:</span>
                <span className="text-slate-300 font-mono">
                  {storm.original_id || storm.originalId} • {storm.classification_tier || storm.classificationTier || 'official'}
                </span>
              </div>
            )}
            <div className="flex items-center justify-between">
              <span>Authoritative Feed:</span>
              <span className="text-sky-300 font-semibold font-sans">{storm.source || 'Warning Center'}</span>
            </div>
          </div>
        </section>

        {/* ══ SECTION C: INTENSITY TREND (OBSERVED VS PROJECTED) ══ */}
        <section className="bg-slate-950/70 border border-slate-800/80 rounded-lg p-2.5 flex flex-col gap-2">
          <div className="flex items-center justify-between">
            <span className="text-[9px] font-bold text-slate-400 uppercase font-mono tracking-wider">
              SECTION C — INTENSITY TREND ANALYSIS
            </span>
            <button
              type="button"
              onClick={() => setShowGraph(!showGraph)}
              className="text-[9px] font-mono font-bold text-sky-400 hover:text-sky-300 flex items-center gap-1 cursor-pointer"
            >
              <span className="material-symbols-outlined text-[12px]">
                {showGraph ? 'expand_less' : 'show_chart'}
              </span>
              <span>{showGraph ? 'Hide Graph' : 'Show Graph'}</span>
            </button>
          </div>

          {/* Observed Intensity Trend Card */}
          <div className="bg-slate-900/80 border border-slate-800 rounded p-2 flex flex-col gap-1">
            <div className="flex items-center justify-between">
              <span className="text-[9px] text-slate-400 font-sans uppercase font-semibold">
                Observed Trend (Historical Fixes)
              </span>
              <span
                className={`px-1.5 py-0.5 rounded text-[9px] font-mono font-bold border flex items-center gap-1 ${observedTrend.badgeClass}`}
              >
                <span className="material-symbols-outlined text-[11px]">
                  {observedTrend.icon}
                </span>
                <span>{observedTrend.label}</span>
              </span>
            </div>
            <div className="text-[10px] text-slate-300 font-sans">
              {observedTrend.description}
            </div>
          </div>

          {/* Official Forecast Trend Card */}
          <div className="bg-slate-900/80 border border-slate-800 rounded p-2 flex flex-col gap-1">
            <div className="flex items-center justify-between">
              <span className="text-[9px] text-slate-400 font-sans uppercase font-semibold">
                Official Agency Forecast Trend
              </span>
              <span
                className={`px-1.5 py-0.5 rounded text-[9px] font-mono font-bold border ${
                  forecastTrend.hasForecast
                    ? 'bg-purple-950/80 text-purple-200 border-purple-700/80'
                    : 'bg-slate-800 text-slate-400 border-slate-700'
                }`}
              >
                {forecastTrend.hasForecast ? `${forecastTrend.count} FIXES` : 'STANDBY'}
              </span>
            </div>
            <div className="text-[10px] text-slate-300 font-sans">
              {forecastTrend.hasForecast ? forecastTrend.trendSummary : forecastTrend.text}
            </div>
          </div>

          {/* Historical Intensity Classification Progression */}
          {intensityProgression.length > 0 && (
            <div className="bg-slate-900/80 border border-slate-800 rounded p-2 flex flex-col gap-1">
              <div className="flex items-center justify-between">
                <span className="text-[9px] text-slate-400 font-sans uppercase font-semibold">
                  Historical Intensity Progression
                </span>
                <span className="text-[9px] font-mono text-sky-300">
                  {intensityProgression.length} stage(s)
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-1 text-[9px] font-mono">
                {intensityProgression.map((step, idx) => (
                  <React.Fragment key={`${step.timestamp}-${step.normalizedCategory}-${idx}`}>
                    {idx > 0 && <span className="text-slate-500">→</span>}
                    <span
                      className="px-1.5 py-0.5 rounded bg-slate-950 border border-slate-700 text-slate-200"
                      title={`${formatTimeUtc(step.timestamp)} | ${step.officialClassification || step.normalizedCategory}${step.windSpeed != null ? ` (${Math.round(step.windSpeed)} km/h)` : ''}`}
                    >
                      <strong>{step.normalizedCategory}</strong>
                      {step.windSpeed != null ? ` ${Math.round(step.windSpeed)}km/h` : ''}
                    </span>
                  </React.Fragment>
                ))}
              </div>
            </div>
          )}

          {/* Embedded History Chart (When toggled) */}
          {showGraph && (
            <div className="pt-1 border-t border-slate-800/80">
              <StormStrengthGraph storm={storm} />
            </div>
          )}

          {/* Scientific Disambiguation Note */}
          <div className="text-[8.5px] text-slate-500 italic font-mono pt-0.5">
            * Observed changes calculated strictly from verified warning fixes. ML track model predicts spatial displacement only (intensity unmodeled).
          </div>
        </section>

        {/* ══ SECTION D: MULTI-HAZARD RISK ASSESSMENT ══ */}
        <section className="bg-slate-950/70 border border-slate-800/80 rounded-lg p-2.5 flex flex-col gap-2">
          <span className="text-[9px] font-bold text-slate-400 uppercase font-mono tracking-wider">
            SECTION D — PHYSICAL RISK ASSESSMENT
          </span>

          <div className="space-y-1.5 text-xs">
            {/* 1. Strong Winds */}
            <div className="bg-slate-900/80 border border-slate-800 rounded p-2 flex flex-col gap-0.5">
              <div className="flex items-center justify-between">
                <span className="text-[9px] text-slate-400 font-sans uppercase font-semibold flex items-center gap-1">
                  <span className="material-symbols-outlined text-[13px] text-amber-400">air</span>
                  <span>Strong Winds Hazard</span>
                </span>
                <span className={`px-1.5 py-0.5 rounded text-[8.5px] font-mono font-bold border ${risk.windHazard.badge}`}>
                  {risk.windHazard.tier}
                </span>
              </div>
              <div className="text-[10px] text-slate-300 font-sans leading-tight">
                {risk.windHazard.desc}
              </div>
            </div>

            {/* 2. Heavy Rainfall */}
            <div className="bg-slate-900/80 border border-slate-800 rounded p-2 flex flex-col gap-0.5">
              <div className="flex items-center justify-between">
                <span className="text-[9px] text-slate-400 font-sans uppercase font-semibold flex items-center gap-1">
                  <span className="material-symbols-outlined text-[13px] text-blue-400">rainy</span>
                  <span>Convective Rainfall</span>
                </span>
                <span className="text-[9px] font-mono font-bold text-blue-300">
                  {risk.rainHazard.tier}
                </span>
              </div>
              <div className="text-[10px] text-slate-300 font-sans leading-tight">
                {risk.rainHazard.desc}
              </div>
            </div>

            {/* 3. Marine & Storm Surge */}
            <div className="bg-slate-900/80 border border-slate-800 rounded p-2 flex flex-col gap-0.5">
              <div className="flex items-center justify-between">
                <span className="text-[9px] text-slate-400 font-sans uppercase font-semibold flex items-center gap-1">
                  <span className="material-symbols-outlined text-[13px] text-teal-400">tsunami</span>
                  <span>Marine & Storm Surge</span>
                </span>
                <span className="text-[9px] font-mono font-bold text-teal-300">
                  {risk.surgeHazard.tier.split('&')[0]}
                </span>
              </div>
              <div className="text-[10px] text-slate-300 font-sans leading-tight">
                {risk.surgeHazard.desc}
              </div>
            </div>

            {/* 4. Coastal Proximity / Landfall */}
            <div className="bg-slate-900/80 border border-slate-800 rounded p-2 flex flex-col gap-0.5">
              <div className="flex items-center justify-between">
                <span className="text-[9px] text-slate-400 font-sans uppercase font-semibold flex items-center gap-1">
                  <span className="material-symbols-outlined text-[13px] text-rose-400">near_me</span>
                  <span>Coastal Proximity / Landfall</span>
                </span>
              </div>
              <div className="text-[10px] text-slate-300 font-sans leading-tight">
                {risk.landfallNotice}
              </div>
            </div>
          </div>
        </section>

        {/* ══ SECTION E: OBSERVED & OFFICIAL AGENCY FORECAST TRACK ══ */}
        <section className="bg-slate-950/70 border border-slate-800/80 rounded-lg p-2.5 flex flex-col gap-2">
          <div className="flex items-center justify-between">
            <span className="text-[9px] font-bold text-slate-400 uppercase font-mono tracking-wider">
              SECTION E — OBSERVED & OFFICIAL TRACKS
            </span>
            <div className="flex items-center gap-1.5 text-[9px] font-mono font-bold">
              <span className="text-amber-300">{observedPoints.length} OBS</span>
              {persistedHistory?.totalFixes > 0 && (
                <>
                  <span>•</span>
                  <span className="text-emerald-400" title="Persisted historical fixes stored in SQLite WAL archive">
                    {persistedHistory.totalFixes} DB
                  </span>
                </>
              )}
              <span>•</span>
              <span className={officialForecast.waypoints.length > 0 ? 'text-rose-400' : 'text-slate-500'}>
                {officialForecast.waypoints.length} OFFICIAL FC
              </span>
            </div>
          </div>

          <div className="text-[10px] text-slate-300 font-sans leading-relaxed">
            Chronological observations verified from <span className="text-sky-300 font-semibold">{storm.source || 'Official Warning Center'}</span>.
          </div>

          <div className="text-[9.5px] text-slate-400 font-mono bg-slate-900/60 px-2 py-1.5 rounded border border-slate-800/50 space-y-0.5">
            <div className="flex items-center justify-between gap-2">
              <span className="text-slate-500">First Fix:</span>
              <span className="text-slate-200">{formatTimeUtc(observedPoints[0]?.timestamp)}</span>
            </div>
            <div className="flex items-center justify-between gap-2">
              <span className="text-slate-500">Latest Fix (t0):</span>
              <span className="text-slate-200">{formatTimeUtc(observedPoints[observedPoints.length - 1]?.timestamp || storm.last_updated || storm.lastUpdated)}</span>
            </div>
          </div>

          {/* Official Agency Forecast Waypoints */}
          <div className="pt-1 border-t border-slate-800/80 space-y-1.5">
            <div className="flex items-center justify-between text-[9px] font-mono">
              <span className="font-bold text-rose-300 uppercase">Official Agency Forecast</span>
              {officialForecast.issueTime && (
                <span className="text-slate-500">Issued: {formatTimeUtc(officialForecast.issueTime)}</span>
              )}
            </div>

            {officialForecast.waypoints.length > 0 ? (
              <div className="space-y-1 max-h-36 overflow-y-auto pr-0.5 custom-scrollbar font-mono text-[9.5px]">
                {officialForecast.waypoints.map((pt, idx) => (
                  <div
                    key={`${pt.classification}-${idx}`}
                    className="flex items-center justify-between bg-rose-950/20 border border-rose-900/40 rounded px-2 py-1 gap-2"
                  >
                    <div className="flex flex-col">
                      <span className="text-rose-300 font-bold">{pt.classification}</span>
                      <span className="text-slate-400 text-[8.5px]">{formatTimeUtc(pt.timestamp)}</span>
                    </div>
                    <div className="flex flex-col items-end">
                      <span className="text-slate-100 font-semibold">{formatCoords(pt.lat, pt.lon)}</span>
                      <span className="text-slate-400 text-[8.5px]">
                        {pt.windSpeed != null ? `${Math.round(pt.windSpeed)} km/h (${Math.round(pt.windSpeed / 1.852)} kt)` : 'Wind n/a'}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="text-[10px] text-slate-400 font-sans italic">
                Official forecast coordinates unavailable in current agency bulletin.
              </div>
            )}

            {officialForecast.coneCoords.length < 3 && (
              <div className="text-[8.5px] text-slate-500 font-mono italic">
                * Official uncertainty cone omitted (not supplied in feed)
              </div>
            )}
          </div>
        </section>

        {/* ══ SECTION F: CYCLOSENCE MODEL FORECAST ══ */}
        <section className="bg-purple-950/30 border border-purple-800/60 rounded-lg p-2.5 flex flex-col gap-2">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5">
              <span className={`w-2 h-2 rounded-full ${hasPreds ? 'bg-purple-400 animate-pulse' : 'bg-slate-500'}`}></span>
              <span className="text-[10px] font-bold text-purple-200 uppercase font-mono tracking-wider">
                SECTION F — CYCLOSENCE ML FORECAST
              </span>
            </div>
            <span
              className={`text-[9px] font-mono px-1.5 py-0.5 rounded font-bold border ${
                hasPreds
                  ? 'bg-purple-900/80 text-purple-200 border-purple-700'
                  : 'bg-slate-800 text-slate-400 border-slate-700'
              }`}
            >
              {loadingPredictions
                ? 'COMPUTING...'
                : hasPreds
                ? `${mlForecast.waypoints.length}/5 HORIZONS (${mlForecast.status})`
                : (predictions?.status || 'UNAVAILABLE')}
            </span>
          </div>

          {hasPreds ? (
            <div className="space-y-2">
              {/* ML Forecast Waypoint List with Coordinates, Horizons, and Target Valid Times */}
              <div className="space-y-1 font-mono text-[9.5px]">
                {mlForecast.waypoints.map((p) => (
                  <div
                    key={p.horizon}
                    className="flex items-center justify-between bg-slate-950/80 border border-purple-900/60 rounded px-2 py-1 gap-2"
                  >
                    <div className="flex flex-col">
                      <span className="text-purple-300 font-bold">+{p.horizon}</span>
                      <span className="text-slate-400 text-[8.5px]">{formatTimeUtc(p.targetTimestamp)}</span>
                    </div>
                    <div className="flex flex-col items-end">
                      <span className="text-white font-bold">{formatCoords(p.lat, p.lon)}</span>
                      {p.displacementLat != null && p.displacementLon != null && (
                        <span className="text-slate-400 text-[8.5px]">
                          ΔLat {p.displacementLat > 0 ? '+' : ''}{p.displacementLat}°, ΔLon {p.displacementLon > 0 ? '+' : ''}{p.displacementLon}°
                        </span>
                      )}
                    </div>
                  </div>
                ))}
              </div>

              {mlForecast.missingHorizons.length > 0 && (
                <div className="text-[9px] font-mono text-amber-300">
                  Unavailable horizons: {mlForecast.missingHorizons.map((h) => `+${h}`).join(', ')}
                </div>
              )}

              {/* Provenance, Origin, Generation Time & Separate Environmental Status */}
              <div className="text-[9px] text-slate-400 font-mono space-y-0.5 pt-1 border-t border-purple-900/50">
                <div className="flex items-center justify-between">
                  <span>Model: {predictions?.model?.name || 'CyclosenceTrackEnsemble'}</span>
                  <span>v{predictions?.model?.version || '3.2.0'} (211 feat)</span>
                </div>
                <div className="flex items-center justify-between">
                  <span>Origin (t0):</span>
                  <span className="text-slate-300">
                    {mlForecast.origin ? formatCoords(mlForecast.origin[0], mlForecast.origin[1]) : '—'} • {formatTimeUtc(mlForecast.forecastOrigin)}
                  </span>
                </div>
                {mlForecast.predictionGeneratedAt && (
                  <div className="flex items-center justify-between">
                    <span>Generated:</span>
                    <span className="text-slate-300">{formatTimeUtc(mlForecast.predictionGeneratedAt)}</span>
                  </div>
                )}
                <div className="flex items-center justify-between gap-2">
                  <span>Env Inputs:</span>
                  <span className={envTimedOut ? 'text-amber-300 font-semibold text-right' : 'text-emerald-300 text-right'}>
                    {envTimedOut
                      ? 'Timed Out (Inferred via learned historical split paths)'
                      : (mlForecast.environmentalSource || 'Open-Meteo GFS/IFS')}
                  </span>
                </div>
                <div className="text-amber-400/90 italic pt-0.5">
                  * Production v3.2.0 point displacement regression only
                </div>
              </div>
            </div>
          ) : (
            <div className="text-[10px] text-slate-400 font-sans italic py-1">
              {predictions?.reason || 'Model forecast standby or insufficient historical observations (< 5 sequential points).'}
            </div>
          )}

          {/* ── Candidate Phase 8 Track & Intensity Shadow Section (Explicitly Non-Production / Non-Official) ── */}
          <div className="mt-2 pt-2 border-t border-teal-800/50 space-y-2">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                <span className={`w-2 h-2 rounded-full ${hasCandPreds ? 'bg-teal-400' : 'bg-slate-600'}`}></span>
                <span className="text-[10px] font-bold text-teal-200 uppercase font-mono tracking-wider">
                  CANDIDATE AI TRACK &amp; INTENSITY ({candForecast.candidateModelVersion})
                </span>
              </div>
              <span className="text-[8.5px] font-mono px-1.5 py-0.5 rounded bg-teal-950 text-teal-300 border border-teal-700/70 font-bold">
                SHADOW CANDIDATE
              </span>
            </div>

            {hasCandPreds ? (
              <div className="space-y-1.5 font-mono text-[9px]">
                <div className="bg-slate-950/75 border border-teal-900/50 rounded p-1.5 text-slate-300 space-y-0.5">
                  <div className="flex justify-between">
                    <span className="text-slate-400">Observed Wind (t0):</span>
                    <span className="text-white font-semibold">
                      {candForecast.observedWindAtT0?.originalWindKmh != null
                        ? `${Math.round(candForecast.observedWindAtT0.originalWindKmh)} km/h (${candForecast.observedWindAtT0.originalAveragingPeriod})`
                        : 'N/A'}
                      {candForecast.observedWindAtT0?.normalized1minKmh != null &&
                        ` → ${Math.round(candForecast.observedWindAtT0.normalized1minKmh)} km/h 1-min (${candForecast.observedWindAtT0.normalizedCategory})`}
                    </span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-slate-400">Env &amp; OOD Monitor:</span>
                    <span className={candForecast.environmentalAssessment?.oodCount > 0 ? 'text-amber-300 font-bold' : 'text-teal-300'}>
                      {candForecast.environmentalAssessment?.status || candForecast.environmentalStatus || 'standby'}
                      {candForecast.environmentalAssessment?.oodCount > 0 ? ` (${candForecast.environmentalAssessment.oodCount} OOD var)` : ''}
                    </span>
                  </div>
                </div>

                {candForecast.waypoints.map((cw) => {
                  const isLimited = cw.historicalSkillLabel.includes('Limited');
                  const isModerate = cw.historicalSkillLabel.includes('Moderate');
                  const skillBadgeClass = isLimited
                    ? 'bg-amber-950/80 text-amber-300 border-amber-700/70'
                    : isModerate
                    ? 'bg-sky-950/80 text-sky-300 border-sky-700/70'
                    : 'bg-emerald-950/80 text-emerald-300 border-emerald-700/70';

                  const transBadgeClass =
                    cw.predictedTransition === 'STRENGTHENING'
                      ? 'text-rose-300'
                      : cw.predictedTransition === 'WEAKENING'
                      ? 'text-cyan-300'
                      : 'text-amber-200';

                  return (
                    <div
                      key={`cand-${cw.horizon}`}
                      className="bg-slate-950/85 border border-teal-900/60 rounded px-2 py-1.5 space-y-1"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-teal-300 font-bold">
                          +{cw.horizon} • {formatTimeUtc(cw.targetTimestamp)}
                        </span>
                        <span className={`px-1.5 py-0.5 rounded text-[8px] border font-semibold ${skillBadgeClass}`}>
                          {cw.historicalSkillLabel}
                        </span>
                      </div>
                      <div className="flex items-center justify-between text-slate-200">
                        <span>
                          Track: <strong>{formatCoords(cw.lat, cw.lon)}</strong>
                          {cw.trackDiffVsProdKm != null && (
                            <span className="text-slate-400 ml-1">(Δ{cw.trackDiffVsProdKm} km vs v3.2.0)</span>
                          )}
                        </span>
                        <span>
                          {cw.predictedPressureHpa != null ? `${cw.predictedPressureHpa} hPa` : 'P: N/A'}
                        </span>
                      </div>
                      {cw.predictedWind1minKmh != null && (
                        <div className="flex items-center justify-between text-[8.5px]">
                          <span className="text-amber-200">
                            Wind: <strong>{Math.round(cw.predictedWind1minKmh)} km/h</strong> ({Math.round(cw.predictedWind1minKmh / 1.852)} kt) •{' '}
                            <strong className={isLimited ? 'text-amber-300' : 'text-white'}>{cw.predictedCategory}</strong>{' '}
                            <span className={transBadgeClass}>({cw.predictedTransition || '—'})</span>
                          </span>
                          {cw.predictedWindQ10CalKmh != null && cw.predictedWindQ90CalKmh != null && (
                            <span className="text-slate-400" title="Conformal calibrated 80% prediction interval">
                              80% UI: [{Math.round(cw.predictedWindQ10CalKmh)}–{Math.round(cw.predictedWindQ90CalKmh)}]
                            </span>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}

                <div className="bg-slate-950/75 border border-teal-900/40 rounded p-1.5 text-[8.5px] text-slate-400 space-y-0.5">
                  <div className="flex items-center justify-between gap-2">
                    <span>Candidate Model:</span>
                    <span className="text-teal-300 font-semibold">{candForecast.candidateModelVersion}</span>
                  </div>
                  <div className="flex items-center justify-between gap-2">
                    <span>Feature Schema:</span>
                    <span className="text-slate-200">v{candForecast.schemaVersion} ({candForecast.featureCount} feat)</span>
                  </div>
                  <div className="flex items-center justify-between gap-2">
                    <span>Origin (t0):</span>
                    <span className="text-slate-200">{formatTimeUtc(candForecast.forecastOrigin)}</span>
                  </div>
                  <div className="flex items-center justify-between gap-2">
                    <span>Env Source:</span>
                    <span className="text-slate-200 text-right truncate max-w-[190px]" title={candForecast.environmentalSource || 'Open-Meteo GFS/IFS'}>
                      {candForecast.environmentalSource || 'Open-Meteo GFS/IFS'}
                    </span>
                  </div>
                  <div className="flex items-center justify-between gap-2">
                    <span>Env Cache Age:</span>
                    <span className="text-slate-200">
                      {candForecast.environmentalCacheAgeSeconds != null
                        ? `${Math.round(candForecast.environmentalCacheAgeSeconds)}s`
                        : 'Live fetch'}
                    </span>
                  </div>
                  <div className="flex items-center justify-between gap-2">
                    <span>Env Missingness:</span>
                    <span className={candForecast.environmentalAssessment?.missingCount > 0 ? 'text-amber-300' : 'text-emerald-300'}>
                      {candForecast.environmentalStatus || candForecast.environmentalAssessment?.status || 'standby'} (
                      {candForecast.environmentalAssessment?.missingCount ?? 0} missing /{' '}
                      {candForecast.environmentalAssessment?.availableCount ?? 0} avail)
                    </span>
                  </div>
                  <div className="flex items-center justify-between gap-2">
                    <span>OOD Warnings:</span>
                    <span className={candForecast.environmentalAssessment?.oodCount > 0 ? 'text-amber-300 font-bold' : 'text-emerald-300'}>
                      {candForecast.environmentalAssessment?.oodCount > 0
                        ? `${candForecast.environmentalAssessment.oodCount} (${(candForecast.environmentalAssessment.oodFlags || []).map((f) => f.variable).join(', ')})`
                        : 'None (In-Distribution)'}
                    </span>
                  </div>
                  <div className="flex items-center justify-between gap-2">
                    <span>Generated:</span>
                    <span className="text-slate-300">{formatTimeUtc(candForecast.predictionGeneratedAt)}</span>
                  </div>
                  <div className="text-amber-400/90 italic pt-0.5">
                    * Candidate shadow output (not official guidance). Standalone RI alerts disabled; +72h category carries Limited historical skill.
                  </div>
                </div>
              </div>
            ) : (
              <div className="text-[9.5px] text-slate-400 font-sans italic">
                {candForecast.reason || 'Candidate shadow forecast standby.'}
              </div>
            )}
          </div>
        </section>
      </div>

      {/* ══ SECTION G: ACTION ══ */}
      <div className="p-3 border-t border-slate-800 bg-slate-950/80 shrink-0">
        <button
          type="button"
          onClick={() => onFocus(storm)}
          className="w-full bg-rose-600 hover:bg-rose-500 active:bg-rose-700 text-white font-bold py-2 rounded-lg text-xs flex items-center justify-center gap-1.5 shadow-lg shadow-rose-950/50 transition-colors cursor-pointer focus:outline-none focus:ring-2 focus:ring-rose-500/50"
          title={`Center and focus map on ${storm.name || storm.id}`}
        >
          <span className="material-symbols-outlined text-[16px]">my_location</span>
          <span>Focus Map on {storm.name || storm.id}</span>
        </button>
      </div>
    </aside>
  );
};

export default SelectedStormRightDrawer;
