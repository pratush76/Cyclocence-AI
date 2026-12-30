import React, { useMemo, useState } from 'react';
import StormStrengthGraph, { getStormLevel } from './StormStrengthGraph';
import { classifyStormIntensity, INTENSITY_LEVELS } from '../../utils/cycloneTrackUtils';

/**
 * ActiveStormsLeftPanel
 *
 * Dedicated Left-Side Floating Panel for Active Storm Overview (Phase 5.4).
 * - Compact width (280–340px)
 * - Collapsible into a small pill button
 * - Scrollable list of live active cyclones with 5-level categorization
 * - Small observed storm strength history graph for selected system
 * - Quick focus action to inspect location on map
 */
const ActiveStormsLeftPanel = ({
  cyclones = [],
  allCyclones = null,
  disturbances = [],
  aiCandidates = [],
  providerStatuses = {},
  storageStatus = null,
  intensitySummary = null,
  selectedIntensity = null,
  onSelectIntensity = () => {},
  showDisturbances = false,
  onToggleDisturbances = () => {},
  showAiCandidates = false,
  onToggleAiCandidates = () => {},
  selectedStormId = null,
  selectedAiCandidateId = null,
  onSelectStorm = () => {},
  onSelectAiCandidate = () => {},
  onFocusStorm = () => {},
  onShowActiveCyclones = () => {},
  onReturnToIndia = () => {},
  feedStatus = 'LIVE',
  lastRefreshed = null,
  lastAttempted = null,
  nextRefreshAt = null,
  onRefresh = () => {},
  loading = false,
  apiError = null,
  isLayerEnabled = true,
  onToggleLayer = () => {},
  className = '',
}) => {
  const [isCollapsed, setIsCollapsed] = useState(false);

  const inventoryCyclones = Array.isArray(allCyclones) ? allCyclones : cyclones;

  const countsByTier = useMemo(() => {
    const counts = { STY: 0, TY: 0, STS: 0, TS: 0, TD: 0, UNKNOWN: 0 };
    if (inventoryCyclones.length > 0) {
      inventoryCyclones.forEach((storm) => {
        const code = classifyStormIntensity(storm).code;
        counts[code in counts ? code : 'UNKNOWN'] += 1;
      });
      return counts;
    }
    const apiCounts = intensitySummary?.countsByIntensity || intensitySummary?.counts_by_intensity;
    if (apiCounts && typeof apiCounts === 'object') {
      Object.keys(counts).forEach((k) => {
        counts[k] = Number(apiCounts[k] || 0);
      });
    }
    return counts;
  }, [inventoryCyclones, intensitySummary]);

  // Find currently selected storm object or default to first
  const selectedStorm =
    cyclones.find((c) => c.id === selectedStormId) ||
    inventoryCyclones.find((c) => c.id === selectedStormId) ||
    disturbances.find((d) => d.id === selectedStormId) ||
    cyclones[0] ||
    inventoryCyclones[0] ||
    null;

  const providerEntries = Object.values(providerStatuses || {});
  const schedulerRunning = Boolean(storageStatus?.scheduler?.running);
  const storedObsCount = storageStatus?.counts?.observedFixes ?? null;
  const pollLookup = useMemo(() => {
    const map = {};
    const list = storageStatus?.providers;
    if (Array.isArray(list)) {
      list.forEach((p) => {
        if (p?.provider) map[p.provider] = p;
      });
    }
    return map;
  }, [storageStatus]);

  return (
    <div
      className={`absolute top-16 left-3 z-30 pointer-events-auto select-none transition-all duration-200 ${className}`}
      onClick={(e) => e.stopPropagation()}
    >
      {/* ── COLLAPSED PILL STATE ── */}
      {isCollapsed ? (
        <button
          onClick={() => setIsCollapsed(false)}
          className="flex items-center gap-2 px-3 py-2 bg-slate-900/90 hover:bg-slate-800/90 text-slate-200 hover:text-white backdrop-blur-md rounded-xl border border-slate-700/80 shadow-2xl transition-all cursor-pointer group focus:outline-none focus:ring-2 focus:ring-sky-500/50"
          title="Expand Active Cyclones Panel"
          aria-expanded="false"
        >
          <span className="material-symbols-outlined text-[18px] text-rose-400 group-hover:scale-110 transition-transform animate-spin-slow">
            cyclone
          </span>
          <span className="text-xs font-bold tracking-wider uppercase font-sans">
            ACTIVE CYCLONES
          </span>
          <span
            className={`px-1.5 py-0.2 rounded-full text-[10px] font-mono font-bold ${
              cyclones.length > 0 && isLayerEnabled
                ? 'bg-rose-500 text-white animate-pulse'
                : 'bg-slate-800 text-slate-400'
            }`}
          >
            {isLayerEnabled ? `${cyclones.length} ON` : 'OFF'}
          </span>
          <span
            className={`w-2 h-2 rounded-full ${
              feedStatus === 'LIVE'
                ? 'bg-emerald-400 animate-pulse'
                : feedStatus === 'OFFLINE'
                  ? 'bg-rose-400'
                  : 'bg-amber-400'
            }`}
            title={`Feed Status: ${feedStatus}`}
          />
          <span className="material-symbols-outlined text-[16px] text-slate-400 group-hover:text-slate-200">
            chevron_right
          </span>
        </button>
      ) : (
        /* ── EXPANDED FLOATING PANEL ── */
        <div className="w-72 sm:w-80 md:w-84 max-w-[calc(100vw-24px)] bg-slate-900/95 backdrop-blur-md rounded-xl border border-slate-700/80 shadow-2xl p-3 flex flex-col gap-2 text-slate-200 max-h-[calc(100vh-80px)] overflow-hidden">
          {/* Header */}
          <div className="flex items-center justify-between pb-2 border-b border-slate-800 shrink-0">
            <div className="flex items-center gap-2">
              <span className="material-symbols-outlined text-[18px] text-rose-400 animate-spin-slow">
                cyclone
              </span>
              <div className="flex items-center gap-1.5">
                <h2 className="text-xs font-bold text-white tracking-wider uppercase font-sans">
                  ACTIVE CYCLONES
                </h2>
                <span
                  className={`px-1.5 py-0.2 rounded-full text-[10px] font-mono font-bold ${
                    isLayerEnabled
                      ? 'bg-rose-500/20 text-rose-300 border border-rose-500/40'
                      : 'bg-slate-800 text-slate-400'
                  }`}
                >
                  {isLayerEnabled ? 'ON' : 'OFF'}
                </span>

                {/* Feed Status Badge */}
                <span
                  className={`px-1.5 py-0.2 rounded text-[9px] font-mono font-bold flex items-center gap-1 border ${
                    feedStatus === 'LIVE'
                      ? 'bg-emerald-950/80 text-emerald-300 border-emerald-700/60'
                      : feedStatus === 'OFFLINE'
                        ? 'bg-rose-950/80 text-rose-300 border-rose-700/60'
                        : 'bg-amber-950/80 text-amber-300 border-amber-700/60'
                  }`}
                  title={lastRefreshed ? `Updated: ${lastRefreshed.toLocaleTimeString()}` : `Feed: ${feedStatus}`}
                >
                  <span
                    className={`w-1.5 h-1.5 rounded-full ${
                      feedStatus === 'LIVE'
                        ? 'bg-emerald-400 animate-pulse'
                        : feedStatus === 'OFFLINE'
                          ? 'bg-rose-400'
                          : 'bg-amber-400'
                    }`}
                  />
                  <span>{feedStatus}</span>
                </span>
              </div>
            </div>

            <div className="flex items-center gap-1">
              {/* Manual refresh button */}
              <button
                type="button"
                onClick={() => onRefresh(true)}
                disabled={loading || !isLayerEnabled}
                className="w-6 h-6 flex items-center justify-center rounded hover:bg-slate-800 text-slate-400 hover:text-sky-300 transition-colors cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                title={isLayerEnabled ? 'Refresh active cyclone feeds' : 'Turn layer ON to refresh'}
              >
                <span
                  className={`material-symbols-outlined text-[15px] ${loading ? 'animate-spin text-sky-400' : ''}`}
                >
                  refresh
                </span>
              </button>

              {/* Collapse button */}
              <button
                type="button"
                onClick={() => setIsCollapsed(true)}
                className="w-6 h-6 flex items-center justify-center rounded hover:bg-slate-800 text-slate-400 hover:text-white transition-colors cursor-pointer"
                title="Collapse Panel"
              >
                <span className="material-symbols-outlined text-[18px]">
                  chevron_left
                </span>
              </button>
            </div>
          </div>

          {/* Discoverability Actions: SHOW ACTIVE CYCLONES & RETURN TO INDIA */}
          <div className="flex items-center gap-1.5 pt-0.5 shrink-0">
            <button
              type="button"
              onClick={onShowActiveCyclones}
              className={`flex-1 py-1.5 px-2 rounded-lg text-[11px] font-bold flex items-center justify-center gap-1.5 transition-all cursor-pointer shadow-sm ${
                !isLayerEnabled
                  ? 'bg-slate-800/80 hover:bg-slate-700/80 text-slate-300 hover:text-white border border-slate-700'
                  : 'bg-rose-950/70 hover:bg-rose-900/80 text-rose-200 hover:text-white border border-rose-600/50'
              }`}
              title={
                !isLayerEnabled
                  ? 'Turn ON LIVE CYCLONES layer and fit active cyclones'
                  : 'Fit map viewport to include all currently monitored active cyclones'
              }
            >
              <span className="material-symbols-outlined text-[14px] text-rose-400">travel_explore</span>
              <span>SHOW ACTIVE CYCLONES</span>
              {cyclones.length > 0 && isLayerEnabled && (
                <span className="bg-rose-800/80 text-rose-100 px-1 rounded text-[10px] font-mono">{cyclones.length}</span>
              )}
            </button>

            <button
              type="button"
              onClick={onReturnToIndia}
              className="py-1.5 px-2.5 bg-slate-800/80 hover:bg-slate-700/80 text-slate-300 hover:text-white border border-slate-700 rounded-lg text-[11px] font-semibold flex items-center justify-center gap-1 transition-all cursor-pointer shadow-sm"
              title="Return map viewport to India / Arabian Sea"
            >
              <span className="material-symbols-outlined text-[14px] text-sky-400">home_pin</span>
              <span>India</span>
            </button>
          </div>

          {/* ── 5-LEVEL CYCLONE INTENSITY DASHBOARD & FILTER ── */}
          {isLayerEnabled && !apiError && (
            <div className="bg-slate-950/75 border border-slate-800/90 rounded-lg p-2 flex flex-col gap-1 shrink-0">
              <div className="flex items-center justify-between text-[9px] font-mono text-slate-400 px-0.5">
                <span className="font-bold uppercase tracking-wider text-slate-300">
                  INTENSITY TIERS (1-MIN EQ.)
                </span>
                <button
                  type="button"
                  onClick={() => onSelectIntensity(null)}
                  className={`px-1.5 py-0.5 rounded text-[9px] font-bold border cursor-pointer transition-colors ${
                    !selectedIntensity
                      ? 'bg-sky-600/30 text-sky-200 border-sky-500/60'
                      : 'bg-slate-900 text-slate-400 border-slate-700 hover:text-white'
                  }`}
                  title="Show all intensity categories"
                >
                  ALL ({inventoryCyclones.length})
                </button>
              </div>
              <div className="space-y-0.5">
                {INTENSITY_LEVELS.map((tier) => {
                  const cnt = countsByTier[tier.code] || 0;
                  const isActiveFilter = selectedIntensity === tier.code;
                  return (
                    <button
                      key={tier.code}
                      type="button"
                      onClick={() => onSelectIntensity(tier.code)}
                      aria-pressed={isActiveFilter}
                      className={`w-full px-1.5 py-1 rounded flex items-center justify-between text-left transition-all cursor-pointer border ${
                        isActiveFilter
                          ? `${tier.bg} ${tier.border} ring-1 ring-white/40`
                          : 'bg-slate-900/50 border-transparent hover:bg-slate-800/70 hover:border-slate-700/80'
                      }`}
                      title={`Filter ${tier.label} (${tier.rangeLabel})`}
                    >
                      <div className="flex items-center gap-1.5 min-w-0">
                        <span
                          className="w-2 h-2 rounded-full shrink-0"
                          style={{ backgroundColor: tier.color }}
                        />
                        <span className={`text-[9px] font-mono font-extrabold w-7 shrink-0 ${tier.text}`}>
                          {tier.code}
                        </span>
                        <span className="text-[10px] text-slate-200 truncate font-medium">
                          {tier.label}
                        </span>
                      </div>
                      <div className="flex items-center gap-1.5 shrink-0">
                        <span className="text-[9px] font-mono text-slate-400">
                          {tier.rangeLabel}
                        </span>
                        <span
                          className={`min-w-[18px] text-center px-1 rounded text-[9px] font-mono font-bold ${
                            cnt > 0 ? `${tier.bg} ${tier.text} border ${tier.border}` : 'bg-slate-900 text-slate-500'
                          }`}
                        >
                          {cnt}
                        </span>
                      </div>
                    </button>
                  );
                })}
                {countsByTier.UNKNOWN > 0 && (
                  <button
                    type="button"
                    onClick={() => onSelectIntensity('UNKNOWN')}
                    aria-pressed={selectedIntensity === 'UNKNOWN'}
                    className={`w-full px-1.5 py-0.5 rounded flex items-center justify-between text-left transition-all cursor-pointer border ${
                      selectedIntensity === 'UNKNOWN'
                        ? 'bg-slate-700/60 border-slate-400'
                        : 'bg-slate-900/40 border-transparent hover:bg-slate-800/60'
                    }`}
                  >
                    <span className="text-[9px] font-mono text-slate-300">UNKNOWN • Wind missing</span>
                    <span className="text-[9px] font-mono font-bold text-slate-300 px-1 rounded bg-slate-800">
                      {countsByTier.UNKNOWN}
                    </span>
                  </button>
                )}
              </div>
            </div>
          )}

          {/* Active Storms Scrollable List or Clean Offline / Disabled State */}
          <div className="flex flex-col gap-1.5 overflow-hidden shrink-0">
            <div className="flex items-center justify-between text-[10px] text-slate-400 px-0.5">
              <span className="font-semibold uppercase tracking-wider font-mono">
                {selectedIntensity ? `SYSTEMS (${selectedIntensity})` : 'MONITORED SYSTEMS'}
              </span>
              <span className="font-mono text-slate-500">
                {isLayerEnabled
                  ? selectedIntensity
                    ? `${cyclones.length} of ${inventoryCyclones.length}`
                    : `${cyclones.length} active`
                  : 'LAYER OFF'}
              </span>
            </div>

            {!isLayerEnabled ? (
              <div className="text-center py-4 px-3 bg-slate-950/60 border border-slate-800/80 rounded-lg flex flex-col items-center gap-2">
                <span className="material-symbols-outlined text-slate-400 text-2xl">visibility_off</span>
                <div className="text-xs font-bold text-slate-300 uppercase tracking-wide">LIVE CYCLONES: OFF</div>
                <div className="text-[10px] text-slate-400 leading-tight">
                  Live cyclone markers and tracks are currently hidden. Turn ON to stream operational telemetry and forecasts.
                </div>
                <button
                  type="button"
                  onClick={onToggleLayer}
                  className="mt-1 px-3 py-1.5 bg-rose-600/30 hover:bg-rose-600/50 text-rose-200 border border-rose-500/50 rounded text-xs font-semibold cursor-pointer flex items-center gap-1.5 transition-all"
                >
                  <span className="material-symbols-outlined text-[14px]">toggle_on</span>
                  <span>Turn LIVE CYCLONES ON</span>
                </button>
              </div>
            ) : apiError ? (
              <div className="text-center py-4 px-2 bg-amber-950/30 border border-amber-700/60 rounded-lg flex flex-col items-center gap-1.5">
                <span className="material-symbols-outlined text-amber-400 text-2xl">cloud_off</span>
                <div className="text-xs font-bold text-amber-200 uppercase tracking-wide">LIVE DATA OFFLINE</div>
                <div className="text-[10px] text-slate-400 max-w-[220px] leading-tight">
                  Backend connection unavailable ({apiError}).
                </div>
                <button
                  type="button"
                  onClick={() => onRefresh(true)}
                  disabled={loading}
                  className="mt-1 px-3 py-1 bg-amber-600/30 hover:bg-amber-600/50 text-amber-200 border border-amber-500/50 rounded text-xs font-semibold cursor-pointer flex items-center gap-1"
                >
                  <span className={`material-symbols-outlined text-[13px] ${loading ? 'animate-spin' : ''}`}>refresh</span>
                  <span>Retry Feed</span>
                </button>
              </div>
            ) : cyclones.length === 0 ? (
              <div className="text-center py-4 px-2 bg-slate-950/50 border border-slate-800/80 rounded-lg">
                <div className="text-xl mb-1">🌊</div>
                <div className="text-xs font-bold text-slate-300">
                  {selectedIntensity ? `0 Active ${selectedIntensity} Systems` : '0 Active Tropical Storms'}
                </div>
                <div className="text-[10px] text-slate-500 mt-0.5">
                  {selectedIntensity
                    ? `No currently active systems match the ${selectedIntensity} tier.`
                    : 'Global warning centers report clear conditions in monitored basins.'}
                </div>
                {selectedIntensity && (
                  <button
                    type="button"
                    onClick={() => onSelectIntensity(null)}
                    className="mt-2 px-2.5 py-1 rounded text-[10px] font-mono font-bold bg-sky-900/60 text-sky-200 border border-sky-600/60 hover:bg-sky-800 cursor-pointer"
                  >
                    Show All Categories ({inventoryCyclones.length})
                  </button>
                )}
              </div>
            ) : (
              <div className="max-h-40 sm:max-h-44 overflow-y-auto space-y-1.5 pr-1 custom-scrollbar">
                {cyclones.map((storm) => {
                  const isSel = selectedStormId === storm.id;
                  const windKmh = storm.wind_speed ?? storm.windSpeed;
                  const level = getStormLevel(windKmh, storm);
                  const pastPointsCount = (storm.past_track || storm.pastTrack || []).length;

                  return (
                    <div
                      key={storm.id}
                      onClick={() => {
                        onSelectStorm(storm.id);
                        onFocusStorm(storm);
                      }}
                      className={`p-2 rounded-lg border transition-all cursor-pointer flex flex-col gap-1 ${
                        isSel
                          ? 'bg-slate-800/95 border-sky-500 shadow-md ring-1 ring-sky-500/40'
                          : 'bg-slate-950/70 border-slate-800 hover:border-slate-700 hover:bg-slate-800/50'
                      }`}
                    >
                      {/* Top Row: Storm Name, ID, Level Badge */}
                      <div className="flex items-center justify-between">
                        <div className="flex items-center gap-1.5 min-w-0">
                          <span
                            className="w-2 h-2 rounded-full shrink-0"
                            style={{ backgroundColor: level.color }}
                          />
                          <span className="text-xs font-bold text-white tracking-wide uppercase truncate">
                            {storm.name || storm.id}
                          </span>
                          <span className="text-[9px] font-mono text-slate-400">
                            {storm.id}
                          </span>
                        </div>

                        <div className="flex items-center gap-1 shrink-0">
                          <span
                            className={`px-1.5 py-0.2 rounded text-[9px] font-mono font-bold border ${level.bg} ${level.text} ${level.border}`}
                            title={level.name}
                          >
                            {level.code}
                          </span>
                        </div>
                      </div>

                      {/* Middle Row: Basin, Wind, Focus button */}
                      <div className="flex items-center justify-between text-[10px] font-mono text-slate-400 pt-0.5">
                        <div className="flex items-center gap-2">
                          <span className="text-slate-300 truncate max-w-[100px]">
                            {storm.basin}
                          </span>
                          <span>•</span>
                          <span className="font-bold" style={{ color: level.color }}>
                            {windKmh ? `${Math.round(windKmh)} km/h` : '—'}
                          </span>
                        </div>

                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            onSelectStorm(storm.id);
                            onFocusStorm(storm);
                          }}
                          className="text-sky-400 hover:text-sky-300 font-sans font-semibold flex items-center gap-0.5 cursor-pointer px-1 py-0.5 rounded hover:bg-slate-800 transition-colors"
                          title={`Center map on ${storm.name || storm.id}`}
                        >
                          <span className="material-symbols-outlined text-[13px]">
                            my_location
                          </span>
                          <span className="text-[9px]">Focus</span>
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* ── DEVELOPING DISTURBANCES (SEPARATE FROM NAMED CYCLONES) ── */}
          {isLayerEnabled && disturbances.length > 0 && (
            <div className="pt-1.5 border-t border-slate-800/90 flex flex-col gap-1 shrink-0">
              <div className="flex items-center justify-between text-[10px] px-0.5">
                <span className="font-mono font-semibold uppercase text-amber-300/90">
                  DEVELOPING DISTURBANCES ({disturbances.length})
                </span>
                <button
                  type="button"
                  onClick={onToggleDisturbances}
                  className={`px-1.5 py-0.5 rounded text-[9px] font-mono font-bold border cursor-pointer ${
                    showDisturbances
                      ? 'bg-amber-950/70 text-amber-200 border-amber-600/60'
                      : 'bg-slate-800 text-slate-400 border-slate-700 hover:text-white'
                  }`}
                >
                  {showDisturbances ? 'SHOWN' : 'HIDDEN'}
                </button>
              </div>
              <div className="max-h-24 overflow-y-auto space-y-1 pr-0.5 custom-scrollbar">
                {disturbances.map((dist) => (
                  <div
                    key={dist.id}
                    onClick={() => {
                      if (!showDisturbances) onToggleDisturbances();
                      onSelectStorm(dist.id);
                      onFocusStorm(dist);
                    }}
                    className="px-2 py-1 rounded border border-amber-900/50 bg-slate-950/60 hover:bg-slate-800/60 cursor-pointer flex items-center justify-between text-[10px]"
                  >
                    <span className="font-bold text-amber-200 truncate">{dist.name || dist.id}</span>
                    <span className="font-mono text-slate-400 truncate max-w-[115px]">{dist.basin}</span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* ── UNCONFIRMED AI VORTEX CANDIDATES (INDEPENDENT RESEARCH LAYER) ── */}
          {isLayerEnabled && (
            <div className="pt-1.5 border-t border-slate-800/90 flex flex-col gap-1 shrink-0">
              <div className="flex items-center justify-between text-[10px] px-0.5">
                <span className="font-mono font-semibold uppercase text-cyan-300/90">
                  AI POTENTIAL VORTICES ({aiCandidates.length})
                </span>
                <button
                  type="button"
                  onClick={onToggleAiCandidates}
                  className={`px-1.5 py-0.5 rounded text-[9px] font-mono font-bold border cursor-pointer ${
                    showAiCandidates
                      ? 'bg-cyan-950/70 text-cyan-200 border-cyan-500/60'
                      : 'bg-slate-800 text-slate-400 border-slate-700 hover:text-white'
                  }`}
                >
                  {showAiCandidates ? 'SHOWN' : 'HIDDEN'}
                </button>
              </div>
              {aiCandidates.length > 0 ? (
                <div className="max-h-24 overflow-y-auto space-y-1 pr-0.5 custom-scrollbar">
                  {aiCandidates.map((cand) => {
                    const confPct = Math.round(Number(cand.detectionConfidence || 0) * 100);
                    return (
                      <div
                        key={cand.candidateId}
                        onClick={() => {
                          if (!showAiCandidates) onToggleAiCandidates();
                          onSelectAiCandidate(cand.candidateId);
                        }}
                        className={`px-2 py-1 rounded border cursor-pointer flex items-center justify-between text-[10px] ${
                          selectedAiCandidateId === cand.candidateId
                            ? 'border-cyan-400 bg-cyan-950/60'
                            : 'border-cyan-900/50 bg-slate-950/60 hover:bg-slate-800/60'
                        }`}
                      >
                        <div className="min-w-0">
                          <span className="font-bold font-mono text-cyan-200 truncate block">{cand.candidateId}</span>
                          <span className="text-[9px] text-slate-400">{cand.lifecycleStatus} • {cand.basin}</span>
                        </div>
                        <span className="font-mono text-cyan-300 font-bold shrink-0">{confPct}%</span>
                      </div>
                    );
                  })}
                </div>
              ) : (
                <p className="text-[9px] font-mono text-slate-500 px-0.5">
                  No active unconfirmed AI circulations outside official basins.
                </p>
              )}
            </div>
          )}

          {/* ── GLOBAL PROVIDER COVERAGE & CONTINUOUS MONITORING TELEMETRY ── */}
          {isLayerEnabled && (providerEntries.length > 0 || storageStatus) && (
            <div className="pt-1.5 border-t border-slate-800/80 flex flex-col gap-1.5 shrink-0">
              <div className="flex items-center justify-between text-[9px] font-mono text-slate-400">
                <span className={schedulerRunning ? 'text-emerald-400 font-bold' : 'text-slate-400'}>
                  {schedulerRunning ? '● SCHEDULER ACTIVE' : '○ SCHEDULER STANDBY'}
                </span>
                <span>
                  {storedObsCount != null ? `${storedObsCount} DB fixes` : ''}
                  {nextRefreshAt ? ` • Next ${nextRefreshAt.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}` : ''}
                </span>
              </div>
              {lastRefreshed || lastAttempted ? (
                <div className="flex items-center justify-between text-[8.5px] font-mono text-slate-500">
                  <span>Last OK: {lastRefreshed ? lastRefreshed.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }) : '—'}</span>
                  <span>Tried: {lastAttempted ? lastAttempted.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }) : '—'}</span>
                </div>
              ) : null}
              {providerEntries.length > 0 && (
                <div className="flex flex-wrap gap-1">
                  {providerEntries.map((ps) => {
                    const st = String(ps.status || '').toLowerCase();
                    const isOp = st.startsWith('operational');
                    const pollInfo = pollLookup[ps.provider];
                    const shortName = (ps.provider || '')
                      .replace('NOAA NHC', 'NHC')
                      .replace('US Navy JTWC', 'JTWC')
                      .replace('IMD RSMC New Delhi', 'IMD')
                      .replace('JMA RSMC Tokyo', 'JMA')
                      .replace('Australian BoM', 'BoM')
                      .replace('Météo-France RSMC La Réunion', 'MFR')
                      .replace('RSMC Nadi / Fiji', 'Nadi')
                      .replace('GDACS (Supplementary)', 'GDACS')
                      .replace('CIRA RAMMB (Supplementary)', 'CIRA');
                    const timingNote = pollInfo
                      ? ` | LastOK: ${pollInfo.lastSuccessAt || 'never'} | LastTry: ${pollInfo.lastAttemptAt || '—'}`
                      : '';
                    return (
                      <span
                        key={ps.provider}
                        title={`${ps.provider}: ${ps.status}${ps.detail ? ` — ${ps.detail}` : ''}${timingNote}`}
                        className={`px-1.5 py-0.5 rounded text-[9px] font-mono border ${
                          isOp
                            ? 'bg-emerald-950/60 text-emerald-300 border-emerald-800/60'
                            : st === 'blocked'
                            ? 'bg-rose-950/60 text-rose-300 border-rose-800/60'
                            : 'bg-slate-900 text-amber-300/90 border-slate-700'
                        }`}
                      >
                        {shortName}:{isOp ? 'OK' : st === 'blocked' ? '403' : 'UNAVAIL'}
                      </span>
                    );
                  })}
                </div>
              )}
            </div>
          )}

          {/* ── SECTION 4: STORM STRENGTH GRAPH (Only when layer is active) ── */}
          {isLayerEnabled && selectedStorm && (
            <div className="pt-2 border-t border-slate-800 shrink-0">
              <StormStrengthGraph storm={selectedStorm} />
            </div>
          )}
        </div>
      )}
    </div>
  );
};

export default ActiveStormsLeftPanel;
