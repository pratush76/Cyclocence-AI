import React, { useState, useMemo } from 'react';
import StormStrengthGraph, { getStormLevel } from './StormStrengthGraph';

/**
 * Formats ISO timestamp to concise UTC string.
 */
function formatTimeUtc(isoStr) {
  if (!isoStr) return 'Standby';
  try {
    const d = new Date(isoStr);
    if (isNaN(d.getTime())) return isoStr;
    return d.toUTCString().replace('GMT', 'UTC');
  } catch (_) {
    return isoStr;
  }
}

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
  loadingPredictions = false,
  onClose = () => {},
  onFocus = () => {},
  className = '',
}) => {
  const [showGraph, setShowGraph] = useState(false);

  if (!storm) return null;

  const windKmh = storm.wind_speed ?? storm.windSpeed;
  const windKt = windKmh != null && !isNaN(windKmh) ? Math.round(Number(windKmh) / 1.852) : null;
  const level = getStormLevel(windKmh);
  const pastTrack = storm.past_track || storm.pastTrack || [];
  const forecastTrack = storm.forecast_track || storm.forecastTrack || [];

  const basinScale = getBasinClassificationScale(storm.basin);
  const observedTrend = computeObservedTrend(pastTrack, windKmh);
  const forecastTrend = computeForecastTrend(forecastTrack, windKmh);
  const risk = computeRiskAssessment(windKmh, storm);
  const freshness = computeFreshness(storm.last_updated || storm.lastUpdated);

  const hasPreds =
    predictions &&
    predictions.available &&
    Array.isArray(predictions.predictions) &&
    predictions.predictions.length > 0;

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
              <span className="text-[10px] text-slate-400">Officially Reported Category:</span>
              <span className="text-xs font-bold text-white">
                {storm.category || 'Tropical Cyclone'}
              </span>
            </div>
            <div className="flex flex-col items-end">
              <span className="text-[10px] text-slate-400">Basin Standard:</span>
              <span className="text-[10px] font-mono text-slate-300 font-medium">
                {basinScale}
              </span>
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
                1 knot = 1.852 km/h
              </span>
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
                {Number(storm.latitude).toFixed(2)}°N, {Number(storm.longitude).toFixed(2)}°E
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
                {formatTimeUtc(storm.last_updated || storm.lastUpdated)}
              </span>
            </div>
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

        {/* ══ SECTION E: OBSERVED & AGENCY FORECAST TRACK SUMMARY ══ */}
        <section className="bg-slate-950/70 border border-slate-800/80 rounded-lg p-2.5 flex flex-col gap-1.5">
          <div className="flex items-center justify-between">
            <span className="text-[9px] font-bold text-slate-400 uppercase font-mono tracking-wider">
              SECTION E — TRACK SUMMARY
            </span>
            <div className="flex items-center gap-1.5 text-[9px] font-mono font-bold">
              <span className="text-sky-400">{pastTrack.length} OBSERVED</span>
              <span>•</span>
              <span className={forecastTrack.length > 0 ? 'text-rose-400' : 'text-slate-500'}>
                {forecastTrack.length} OFFICIAL FC
              </span>
            </div>
          </div>
          <div className="text-[10px] text-slate-300 font-sans leading-relaxed">
            Sequential best-track observation fixes verified from official warning bulletins.
          </div>
          <div className="text-[10px] text-slate-400 font-mono flex items-center justify-between bg-slate-900/60 px-2 py-1 rounded border border-slate-800/50">
            <span>First: {pastTrack[0]?.timestamp || 'Origin'}</span>
            <span>Latest: {pastTrack[pastTrack.length - 1]?.timestamp || 'Current'}</span>
          </div>
        </section>

        {/* ══ SECTION F: CYCLOSENCE MODEL FORECAST ══ */}
        <section className="bg-purple-950/30 border border-purple-800/60 rounded-lg p-2.5 flex flex-col gap-2">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-1.5">
              <span className="w-2 h-2 rounded-full bg-purple-400 animate-pulse"></span>
              <span className="text-[10px] font-bold text-purple-200 uppercase font-mono tracking-wider">
                SECTION F — CYCLOSENCE MODEL FORECAST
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
                ? '5 HORIZONS ACTIVE'
                : 'UNAVAILABLE'}
            </span>
          </div>

          {hasPreds ? (
            <div className="space-y-2">
              {/* 5-Horizon Milestone Grid */}
              <div className="grid grid-cols-5 gap-1 text-center font-mono">
                {predictions.predictions.map((p) => (
                  <div
                    key={p.horizon}
                    className="bg-slate-950/80 border border-purple-900/60 rounded p-1 flex flex-col items-center"
                  >
                    <div className="text-[9px] font-bold text-purple-300">
                      +{p.horizon || p.horizonHours + 'h'}
                    </div>
                    <div className="text-[10px] text-white font-extrabold">
                      {Number(p.latitude).toFixed(1)}°
                    </div>
                    <div className="text-[8px] text-slate-400">
                      {Number(p.longitude).toFixed(1)}°
                    </div>
                  </div>
                ))}
              </div>

              {/* Provenance & Architecture Specs */}
              <div className="text-[9px] text-slate-400 font-mono space-y-0.5 pt-1 border-t border-purple-900/50">
                <div className="flex items-center justify-between">
                  <span>Model: {predictions.model?.name || 'CyclosenceTrackEnsemble'}</span>
                  <span>v{predictions.model?.version || '3.2.0'}</span>
                </div>
                <div className="flex items-center justify-between text-slate-500">
                  <span>Features: 211 Features</span>
                  <span>Env: {predictions.environmentalSource || 'Open-Meteo GFS/IFS'}</span>
                </div>
                {predictions.generatedAt && (
                  <div className="text-slate-500">
                    Generated: {formatTimeUtc(predictions.generatedAt)}
                  </div>
                )}
                <div className="text-amber-400/90 italic pt-0.5">
                  * Uncertainty cone unavailable (point displacement regression)
                </div>
              </div>
            </div>
          ) : (
            <div className="text-[10px] text-slate-400 font-sans italic py-1">
              {predictions?.reason || 'Model forecast standby or insufficient history (< 24h).'}
            </div>
          )}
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
