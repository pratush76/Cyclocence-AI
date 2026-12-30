import React, { useState, useEffect, useRef, useCallback, useMemo } from 'react';
import { getActiveCyclones, getAiVortexCandidates, getCandidateCyclonePrediction, getCycloneHistory, getCyclonePrediction, getIntensitySummary, getStorageStatus } from '../../services/api';
import { classifyStormIntensity, deriveCycloneFeedState, isValidCoord, renderActiveCyclonesOnMap } from '../../utils/cycloneTrackUtils';
import ActiveStormsLeftPanel from './ActiveStormsLeftPanel';
import AiCandidateRightDrawer from './AiCandidateRightDrawer';
import SelectedStormRightDrawer from './SelectedStormRightDrawer';

/**
 * ActiveCycloneLayer
 *
 * Connects real operational cyclone telemetry directly to the existing Windy Leaflet map.
 * Displays three strictly independent tracks:
 *   A. Observed Track (solid line + chronological historical waypoints)
 *   B. Official Agency Forecast (dashed line starting from current t0 + forecast markers)
 *   C. Cyclosence ML Prediction (+6h..+72h dotted line + milestone markers)
 * Never loads offline historical evaluation datasets into live overlays.
 */
const ActiveCycloneLayer = ({
  leafletMap,
  defaultEnabled = true,
  onFocusLocation = null,
  onCyclonesChange = null,
}) => {
  const [isEnabled, setIsEnabled] = useState(defaultEnabled);
  const [showObservedTrack, setShowObservedTrack] = useState(true);
  const [showOfficialForecast, setShowOfficialForecast] = useState(true);
  const [isModelForecastEnabled, setIsModelForecastEnabled] = useState(true);
  const [showCandidateForecast, setShowCandidateForecast] = useState(false);
  const [showDisturbances, setShowDisturbances] = useState(false);
  const [showAiCandidates, setShowAiCandidates] = useState(false);
  const [isOpenDrawer, setIsOpenDrawer] = useState(false);

  const [cyclones, setCyclones] = useState([]);
  const [disturbances, setDisturbances] = useState([]);
  const [aiCandidates, setAiCandidates] = useState([]);
  const [selectedAiCandidateId, setSelectedAiCandidateId] = useState(null);
  const [providerStatuses, setProviderStatuses] = useState({});
  const [storageStatus, setStorageStatus] = useState(null);
  const [intensitySummary, setIntensitySummary] = useState(null);
  const [selectedIntensity, setSelectedIntensity] = useState(null);
  const [predictionsByStorm, setPredictionsByStorm] = useState({});
  const [candidatePredictionsByStorm, setCandidatePredictionsByStorm] = useState({});
  const [historyByStorm, setHistoryByStorm] = useState({});
  const [loading, setLoading] = useState(false);
  const [loadingPredictions, setLoadingPredictions] = useState(false);
  const [lastRefreshed, setLastRefreshed] = useState(null);
  const [lastAttempted, setLastAttempted] = useState(null);
  const [nextRefreshAt, setNextRefreshAt] = useState(null);
  const [apiError, setApiError] = useState(null);
  const [selectedStormId, setSelectedStormId] = useState(null);

  const layerGroupRef = useRef(null);
  const refreshTimerRef = useRef(null);
  const hasAutoFittedRef = useRef(false);
  const lastPredSignatureRef = useRef('');

  const trackVisibility = useMemo(
    () => ({
      observed: showObservedTrack,
      officialForecast: showOfficialForecast,
      mlForecast: isModelForecastEnabled,
      candidateForecast: showCandidateForecast,
      disturbances: showDisturbances,
      aiCandidates: showAiCandidates,
    }),
    [showObservedTrack, showOfficialForecast, isModelForecastEnabled, showCandidateForecast, showDisturbances, showAiCandidates]
  );

  // ── Fetch Cyclosence ML Predictions without duplicate bursts ──
  const fetchPredictionsForStorms = useCallback(async (stormList, force = false) => {
    if (!Array.isArray(stormList) || stormList.length === 0) {
      lastPredSignatureRef.current = '';
      setPredictionsByStorm({});
      setCandidatePredictionsByStorm({});
      return;
    }

    const signature = stormList
      .map((s) => `${s.id}:${s.last_updated || s.lastUpdated || ''}:${(s.past_track || s.pastTrack || []).length}`)
      .sort()
      .join('|');

    if (!force && signature === lastPredSignatureRef.current) {
      return;
    }

    setLoadingPredictions(true);
    try {
      const [prodResults, candResults] = await Promise.all([
        Promise.allSettled(stormList.map((s) => getCyclonePrediction(s.id, { force }))),
        Promise.allSettled(stormList.map((s) => getCandidateCyclonePrediction(s.id, { force }))),
      ]);
      const newPreds = {};
      prodResults.forEach((res, idx) => {
        const stormId = stormList[idx].id;
        if (res.status === 'fulfilled' && res.value) {
          newPreds[stormId] = res.value;
        }
      });
      const newCands = {};
      candResults.forEach((res, idx) => {
        const stormId = stormList[idx].id;
        if (res.status === 'fulfilled' && res.value) {
          newCands[stormId] = res.value;
        }
      });
      lastPredSignatureRef.current = signature;
      setPredictionsByStorm(newPreds);
      setCandidatePredictionsByStorm(newCands);
    } catch (err) {
      console.warn('[ActiveCycloneLayer] Prediction fetch error:', err);
    } finally {
      setLoadingPredictions(false);
    }
  }, []);

  // ── Fetch Live Active Cyclones & Storage/Scheduler Telemetry ──
  const fetchLiveCyclones = useCallback(async (isManual = false) => {
    setLoading(true);
    setApiError(null);
    setLastAttempted(new Date());

    try {
      const [res, storeRes, summaryRes, aiCandRes] = await Promise.all([
        getActiveCyclones({ force: Boolean(isManual) }),
        getStorageStatus().catch(() => null),
        getIntensitySummary({ force: Boolean(isManual) }).catch(() => null),
        getAiVortexCandidates({ force: Boolean(isManual) }).catch(() => null),
      ]);
      if (storeRes) {
        setStorageStatus(storeRes);
      }
      if (summaryRes) {
        setIntensitySummary(summaryRes);
      }
      if (aiCandRes && Array.isArray(aiCandRes.candidates)) {
        setAiCandidates(aiCandRes.candidates);
      }

      const rawDisturbances = Array.isArray(res?.disturbances) ? res.disturbances : [];
      const rawStatuses = res?.provider_statuses || res?.providerStatuses || {};
      setDisturbances(rawDisturbances);
      setProviderStatuses(rawStatuses);

      if (!res || res.status === 'UNAVAILABLE' || !res.available) {
        setApiError(res?.error || 'Backend connection unavailable');
        const emptyList = Array.isArray(res?.cyclones) ? res.cyclones : [];
        setCyclones(emptyList);
        onCyclonesChange?.(emptyList);
      } else {
        setApiError(null);
        const rawList = Array.isArray(res.cyclones) ? res.cyclones : [];
        setCyclones(rawList);
        onCyclonesChange?.(rawList);
        setLastRefreshed(new Date());

        fetchPredictionsForStorms(rawList, Boolean(isManual));

        if (rawList.length > 0) {
          setSelectedStormId((prev) => {
            const exists = rawList.some((c) => c.id === prev) || rawDisturbances.some((d) => d.id === prev);
            return exists ? prev : rawList[0].id;
          });
        } else {
          setSelectedStormId(null);
        }
      }
    } catch (err) {
      console.warn('[ActiveCycloneLayer] Live cyclone fetch exception:', err);
      setApiError(err.message || 'Network error fetching live cyclones');
    } finally {
      setNextRefreshAt(new Date(Date.now() + 60000));
      setLoading(false);
    }
  }, [fetchPredictionsForStorms, onCyclonesChange]);

  // Active 60-second automatic refresh when layer is ON
  useEffect(() => {
    if (!isEnabled) {
      if (refreshTimerRef.current) {
        clearInterval(refreshTimerRef.current);
        refreshTimerRef.current = null;
      }
      setNextRefreshAt(null);
      return;
    }

    fetchLiveCyclones(false);
    const intervalMs = 60 * 1000;
    refreshTimerRef.current = setInterval(() => {
      fetchLiveCyclones(false);
    }, intervalMs);

    return () => {
      if (refreshTimerRef.current) {
        clearInterval(refreshTimerRef.current);
        refreshTimerRef.current = null;
      }
    };
  }, [isEnabled, fetchLiveCyclones]);

  // Clear selection and map overlays immediately when turned OFF
  useEffect(() => {
    if (!isEnabled) {
      setSelectedStormId(null);
      setIsOpenDrawer(false);
      if (layerGroupRef.current) {
        layerGroupRef.current.clearLayers();
      }
    }
  }, [isEnabled]);

  const filteredCyclones = useMemo(() => {
    if (!selectedIntensity) return cyclones;
    return cyclones.filter((c) => classifyStormIntensity(c).code === selectedIntensity);
  }, [cyclones, selectedIntensity]);

  const handleToggleIntensityFilter = useCallback((code) => {
    setSelectedIntensity((prev) => (prev === code || !code ? null : code));
  }, []);

  const selectedStorm = isEnabled && !selectedAiCandidateId
    ? cyclones.find((c) => c.id === selectedStormId) || disturbances.find((d) => d.id === selectedStormId) || null
    : null;
  const selectedAiCandidate = isEnabled && selectedAiCandidateId
    ? aiCandidates.find((a) => a.candidateId === selectedAiCandidateId) || null
    : null;

  // ── Hydrate bounded persistent track archive metadata when storm is selected ──
  useEffect(() => {
    if (!isEnabled || !selectedStormId) return;
    if (historyByStorm[selectedStormId]) return;
    let cancelled = false;
    getCycloneHistory(selectedStormId, { limit: 200 }).then((hist) => {
      if (!cancelled && hist) {
        setHistoryByStorm((prev) => ({ ...prev, [selectedStormId]: hist }));
      }
    });
    return () => {
      cancelled = true;
    };
  }, [isEnabled, selectedStormId, historyByStorm]);

  const handleFocusStorm = useCallback(
    (storm) => {
      if (!storm || !leafletMap) return;
      const lat = Number(storm.latitude);
      const lon = Number(storm.longitude);
      if (!isValidCoord(lat, lon)) return;

      setSelectedStormId(storm.id);
      try {
        if (typeof leafletMap.flyTo === 'function') {
          leafletMap.flyTo([lat, lon], 6, { animate: true, duration: 1.2 });
        } else {
          leafletMap.setView([lat, lon], 6);
        }
      } catch (err) {
        console.warn('[ActiveCycloneLayer] Focus map error:', err);
      }

      if (typeof onFocusLocation === 'function') {
        onFocusLocation({ lat, lon });
      }
    },
    [leafletMap, onFocusLocation]
  );

  const fitActiveCycloneBounds = useCallback((map, stormList) => {
    if (!map || !Array.isArray(stormList) || stormList.length === 0) return;
    const validCoords = stormList
      .map((c) => [Number(c.latitude), Number(c.longitude)])
      .filter(([lat, lon]) => isValidCoord(lat, lon));

    if (validCoords.length === 1) {
      map.flyTo(validCoords[0], 6, { animate: true, duration: 1.2 });
    } else if (validCoords.length > 1 && window.L) {
      const bounds = window.L.latLngBounds(validCoords);
      const isWideViewport = typeof window !== 'undefined' && window.innerWidth >= 1100;
      const fitOpts = isWideViewport
        ? { paddingTopLeft: [340, 80], paddingBottomRight: [390, 90], maxZoom: 6, animate: true }
        : { padding: [60, 60], maxZoom: 6, animate: true };
      map.fitBounds(bounds, fitOpts);
    }
  }, []);

  const handleShowActiveCyclones = useCallback(() => {
    if (!isEnabled) {
      setIsEnabled(true);
    }
    fitActiveCycloneBounds(leafletMap, filteredCyclones.length > 0 ? filteredCyclones : cyclones);
  }, [cyclones, filteredCyclones, leafletMap, isEnabled, fitActiveCycloneBounds]);

  useEffect(() => {
    if (!isEnabled) {
      hasAutoFittedRef.current = false;
      return;
    }
    if (hasAutoFittedRef.current) return;
    if (!leafletMap || !Array.isArray(cyclones) || cyclones.length === 0) return;

    hasAutoFittedRef.current = true;
    fitActiveCycloneBounds(leafletMap, cyclones);
  }, [cyclones, leafletMap, isEnabled, fitActiveCycloneBounds]);

  const handleReturnToIndia = useCallback(() => {
    if (!leafletMap) return;
    try {
      leafletMap.flyTo([19.076, 72.8777], 5, { animate: true, duration: 1.2 });
      if (typeof onFocusLocation === 'function') {
        onFocusLocation({ lat: 19.076, lon: 72.8777 });
      }
    } catch (err) {
      console.warn('[ActiveCycloneLayer] Return to India error:', err);
    }
  }, [leafletMap, onFocusLocation]);

  const feedStatus = deriveCycloneFeedState({ apiError, loading, storageStatus });

  // ── Render Independent Track Layers onto Existing Windy Leaflet Map ──
  useEffect(() => {
    if (!leafletMap || !window.L) return;
    const L = window.L;

    try {
      if (!leafletMap.getPane('cycloneTrackPane')) {
        const trackPane = leafletMap.createPane('cycloneTrackPane');
        trackPane.style.zIndex = '652';
        trackPane.style.pointerEvents = 'none';
      }
      if (!leafletMap.getPane('cycloneMarkerPane')) {
        const markerPane = leafletMap.createPane('cycloneMarkerPane');
        markerPane.style.zIndex = '658';
        markerPane.style.pointerEvents = 'auto';
      }
    } catch (_) {}

    if (!layerGroupRef.current) {
      layerGroupRef.current = L.layerGroup().addTo(leafletMap);
    } else if (!leafletMap.hasLayer(layerGroupRef.current)) {
      layerGroupRef.current.addTo(leafletMap);
    }

    if (!isEnabled) {
      layerGroupRef.current.clearLayers();
      return;
    }

    renderActiveCyclonesOnMap(L, layerGroupRef.current, {
      cyclones: filteredCyclones,
      disturbances,
      aiCandidates,
      predictionsByStorm,
      candidatePredictionsByStorm,
      visibility: trackVisibility,
      selectedStormId,
      selectedAiCandidateId,
      onSelectStorm: (id) => { setSelectedAiCandidateId(null); setSelectedStormId(id); },
      onSelectAiCandidate: (cid) => { setSelectedStormId(null); setSelectedAiCandidateId(cid); },
      onOpenDrawer: () => setIsOpenDrawer(true),
    });
  }, [filteredCyclones, disturbances, aiCandidates, isEnabled, trackVisibility, predictionsByStorm, candidatePredictionsByStorm, leafletMap, selectedStormId, selectedAiCandidateId]);

  useEffect(() => {
    return () => {
      if (layerGroupRef.current && leafletMap) {
        try {
          layerGroupRef.current.clearLayers();
          leafletMap.removeLayer(layerGroupRef.current);
        } catch (_) {}
        layerGroupRef.current = null;
      }
    };
  }, [leafletMap]);

  return (
    <>
      {/* ── 1. MAP FLOATING CONTROL BUTTON ── */}
      <div
        className="absolute top-3 right-48 z-30 flex flex-col items-end gap-1 pointer-events-auto"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-1">
          {cyclones.length > 0 && isEnabled && (
            <button
              onClick={handleShowActiveCyclones}
              className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-semibold backdrop-blur-md shadow-lg border transition-all duration-200 cursor-pointer bg-slate-900/90 text-rose-300 border-rose-600/50 hover:bg-rose-950/80 hover:text-white"
              title="Fit map viewport to include all active cyclones"
            >
              <span className="material-symbols-outlined text-[15px] text-rose-400">travel_explore</span>
              <span className="hidden sm:inline">Show All</span>
            </button>
          )}

          <button
            id="live-cyclones-toggle-btn"
            onClick={() => setIsEnabled((prev) => !prev)}
            className={`flex items-center gap-2 px-3 py-1.5 rounded-lg text-xs font-semibold backdrop-blur-md shadow-lg border transition-all duration-200 cursor-pointer ${
              isEnabled && cyclones.length > 0
                ? 'bg-rose-950/85 text-white border-rose-500/80 shadow-rose-900/30 hover:bg-rose-900'
                : isEnabled
                ? 'bg-slate-900/90 text-slate-200 border-sky-500/50 hover:bg-slate-800'
                : 'bg-slate-900/80 text-slate-400 border-slate-700/80 hover:bg-slate-800 hover:text-white'
            }`}
            title={isEnabled ? 'Turn Live Cyclones OFF' : 'Turn Live Cyclones ON'}
          >
            <span
              className={`material-symbols-outlined text-[16px] ${
                isEnabled ? 'text-rose-400 animate-spin-slow' : 'text-slate-400'
              }`}
            >
              cyclone
            </span>
            <span className="font-bold tracking-wider uppercase font-sans">LIVE CYCLONES</span>
            {loading ? (
              <div className="w-2.5 h-2.5 border-2 border-rose-400/30 border-t-rose-400 rounded-full animate-spin"></div>
            ) : (
              <span
                className={`px-1.5 py-0.5 rounded text-[10px] font-mono font-extrabold tracking-wider uppercase ${
                  isEnabled
                    ? 'bg-rose-500 text-white shadow-sm'
                    : 'bg-slate-800 text-slate-400 border border-slate-700'
                }`}
              >
                {isEnabled ? 'ON' : 'OFF'}
              </span>
            )}
            {isEnabled && cyclones.length > 0 && (
              <span className="text-[10px] font-mono font-bold text-rose-300">
                ({cyclones.length})
              </span>
            )}
          </button>

          <button
            onClick={() => setIsOpenDrawer((prev) => !prev)}
            className={`px-1.5 py-1.5 rounded-lg text-xs backdrop-blur-md shadow-lg border transition-all duration-200 cursor-pointer ${
              isOpenDrawer
                ? 'bg-slate-800 text-white border-slate-600'
                : 'bg-slate-900/80 text-slate-400 border-slate-700/80 hover:bg-slate-800 hover:text-white'
            }`}
            title="Cyclone Layer Settings & Independent Track Toggles"
          >
            <span className="material-symbols-outlined text-[15px]">tune</span>
          </button>
        </div>

        {/* ── 2. QUICK SETTINGS & INDEPENDENT TRACK TOGGLES POPOVER ── */}
        {isOpenDrawer && (
          <div
            className="w-80 bg-slate-900/95 backdrop-blur-md rounded-xl border border-slate-700/90 shadow-2xl p-3 flex flex-col gap-2 animate-in fade-in slide-in-from-top-2 duration-150 text-slate-200 text-left"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between pb-1.5 border-b border-slate-800">
              <span className="text-xs font-bold text-white tracking-wider flex items-center gap-1.5 font-sans">
                <span className="w-2 h-2 rounded-full bg-rose-500 animate-pulse"></span>
                CYCLONE LAYER SETTINGS
              </span>
              <button
                onClick={() => setIsOpenDrawer(false)}
                className="text-slate-400 hover:text-white text-xs p-0.5 rounded hover:bg-slate-800 cursor-pointer"
              >
                ✕
              </button>
            </div>

            {/* Master Toggle */}
            <div className="flex items-center justify-between bg-slate-950/70 border border-slate-800 px-2.5 py-2 rounded-lg">
              <div className="flex flex-col">
                <span className="text-xs font-semibold text-slate-200">LIVE CYCLONES</span>
                <span className="text-[10px] font-mono font-bold text-slate-400">
                  {isEnabled ? 'ON' : 'OFF'}
                </span>
              </div>
              <button
                onClick={() => setIsEnabled((prev) => !prev)}
                className={`relative inline-flex h-5 w-10 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none ${
                  isEnabled ? 'bg-rose-600' : 'bg-slate-700'
                }`}
                title={isEnabled ? 'Turn Live Cyclones OFF' : 'Turn Live Cyclones ON'}
              >
                <span
                  className={`pointer-events-none inline-block h-4 w-4 transform rounded-full bg-white shadow ring-0 transition duration-200 ease-in-out ${
                    isEnabled ? 'translate-x-5' : 'translate-x-0'
                  }`}
                />
              </button>
            </div>

            {/* Layer A: Observed Track Toggle */}
            <div className="flex items-center justify-between bg-amber-950/25 border border-amber-800/50 px-2.5 py-1.5 rounded-lg">
              <div className="flex flex-col">
                <span className="text-xs font-bold text-amber-200">Observed Track</span>
                <span className="text-[9px] text-amber-300/70 font-mono">Solid line • Official past fixes</span>
              </div>
              <button
                onClick={() => setShowObservedTrack((prev) => !prev)}
                className={`relative inline-flex h-5 w-10 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none ${
                  showObservedTrack ? 'bg-amber-500' : 'bg-slate-700'
                }`}
                title="Toggle Observed Track Layer"
              >
                <span
                  className={`pointer-events-none inline-block h-4 w-4 transform rounded-full bg-white shadow ring-0 transition duration-200 ease-in-out ${
                    showObservedTrack ? 'translate-x-5' : 'translate-x-0'
                  }`}
                />
              </button>
            </div>

            {/* Layer B: Official Agency Forecast Toggle */}
            <div className="flex items-center justify-between bg-rose-950/35 border border-rose-800/60 px-2.5 py-1.5 rounded-lg">
              <div className="flex flex-col">
                <span className="text-xs font-bold text-rose-200">Official Agency Forecast</span>
                <span className="text-[9px] text-rose-300/70 font-mono">Dashed line • t0 → Agency track</span>
              </div>
              <button
                onClick={() => setShowOfficialForecast((prev) => !prev)}
                className={`relative inline-flex h-5 w-10 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none ${
                  showOfficialForecast ? 'bg-rose-500' : 'bg-slate-700'
                }`}
                title="Toggle Official Agency Forecast Layer"
              >
                <span
                  className={`pointer-events-none inline-block h-4 w-4 transform rounded-full bg-white shadow ring-0 transition duration-200 ease-in-out ${
                    showOfficialForecast ? 'translate-x-5' : 'translate-x-0'
                  }`}
                />
              </button>
            </div>

            {/* Layer C: Production ML Forecast Toggle */}
            <div className="flex items-center justify-between bg-purple-950/40 border border-purple-800/60 px-2.5 py-1.5 rounded-lg">
              <div className="flex flex-col">
                <span className="text-xs font-bold text-purple-200">Production ML Forecast (v3.2.0)</span>
                <span className="text-[9px] text-purple-300/70 font-mono">Dotted line • +6h–+72h track</span>
              </div>
              <button
                onClick={() => setIsModelForecastEnabled((prev) => !prev)}
                className={`relative inline-flex h-5 w-10 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none ${
                  isModelForecastEnabled ? 'bg-purple-600' : 'bg-slate-700'
                }`}
                title="Toggle Production ML Forecast Layer"
              >
                <span
                  className={`pointer-events-none inline-block h-4 w-4 transform rounded-full bg-white shadow ring-0 transition duration-200 ease-in-out ${
                    isModelForecastEnabled ? 'translate-x-5' : 'translate-x-0'
                  }`}
                />
              </button>
            </div>

            {/* Layer C2: Phase 8 Candidate AI Track + Intensity Toggle (Shadow / Opt-In) */}
            <div className="flex items-center justify-between bg-teal-950/35 border border-teal-800/60 px-2.5 py-1.5 rounded-lg">
              <div className="flex flex-col">
                <span className="text-xs font-bold text-teal-200">Candidate AI Track &amp; Intensity (v8.0)</span>
                <span className="text-[9px] text-teal-300/70 font-mono">Dash-dot • Shadow Track + Wind/Q10-Q90</span>
              </div>
              <button
                onClick={() => setShowCandidateForecast((prev) => !prev)}
                className={`relative inline-flex h-5 w-10 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none ${
                  showCandidateForecast ? 'bg-teal-500' : 'bg-slate-700'
                }`}
                title="Toggle Phase 8 Candidate AI Forecast Overlay"
              >
                <span
                  className={`pointer-events-none inline-block h-4 w-4 transform rounded-full bg-white shadow ring-0 transition duration-200 ease-in-out ${
                    showCandidateForecast ? 'translate-x-5' : 'translate-x-0'
                  }`}
                />
              </button>
            </div>

            {/* Layer D: Developing Disturbances / Invests (Separate from Named Cyclones) */}
            <div className="flex items-center justify-between bg-amber-950/20 border border-amber-700/50 px-2.5 py-1.5 rounded-lg">
              <div className="flex flex-col">
                <span className="text-xs font-bold text-amber-200">
                  Developing Disturbances ({disturbances.length})
                </span>
                <span className="text-[9px] text-amber-300/70 font-mono">Dashed circle • JTWC Invests &amp; Outlooks</span>
              </div>
              <button
                onClick={() => setShowDisturbances((prev) => !prev)}
                className={`relative inline-flex h-5 w-10 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none ${
                  showDisturbances ? 'bg-amber-500' : 'bg-slate-700'
                }`}
                title="Toggle Developing Disturbances / Invests Layer"
              >
                <span
                  className={`pointer-events-none inline-block h-4 w-4 transform rounded-full bg-white shadow ring-0 transition duration-200 ease-in-out ${
                    showDisturbances ? 'translate-x-5' : 'translate-x-0'
                  }`}
                />
              </button>
            </div>

            {/* Layer F: AI-Detected Potential Vortices (Strictly Unconfirmed) */}
            <div className="flex items-center justify-between bg-cyan-950/25 border border-cyan-700/50 px-2.5 py-1.5 rounded-lg">
              <div className="flex flex-col">
                <span className="text-xs font-bold text-cyan-200">
                  AI Potential Vortices ({aiCandidates.length})
                </span>
                <span className="text-[9px] text-cyan-300/70 font-mono">Cyan dashed • Unconfirmed AI detections</span>
              </div>
              <button
                onClick={() => setShowAiCandidates((prev) => !prev)}
                className={`relative inline-flex h-5 w-10 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none ${
                  showAiCandidates ? 'bg-cyan-500' : 'bg-slate-700'
                }`}
                title="Toggle Unconfirmed AI Vortex Candidates Overlay"
              >
                <span
                  className={`pointer-events-none inline-block h-4 w-4 transform rounded-full bg-white shadow ring-0 transition duration-200 ease-in-out ${
                    showAiCandidates ? 'translate-x-5' : 'translate-x-0'
                  }`}
                />
              </button>
            </div>

            {/* Track Legend */}
            <div className="bg-slate-950/80 border border-slate-800 rounded-lg p-2 flex flex-col gap-1.5 text-[10px] font-mono">
              <span className="text-slate-400 font-bold uppercase tracking-wider text-[9px]">Map Track Legend</span>
              <div className="flex items-center gap-2">
                <span className="w-5 h-0.5 bg-amber-400 rounded"></span>
                <span className="text-slate-200 font-sans"><strong>Observed Track:</strong> Verified fixes (Solid)</span>
              </div>
              <div className="flex items-center gap-2">
                <span className="w-5 h-0 border-t-2 border-dashed border-rose-500"></span>
                <span className="text-slate-200 font-sans"><strong>Official Forecast:</strong> Agency guidance (Dashed)</span>
              </div>
              <div className="flex items-center gap-2">
                <span className="w-5 h-0 border-t-2 border-dotted border-purple-400"></span>
                <span className="text-slate-200 font-sans"><strong>Production AI:</strong> v3.2.0 track (Dotted)</span>
              </div>
              <div className="flex items-center gap-2">
                <span className="w-5 h-0 border-t-2 border-dashed border-teal-400"></span>
                <span className="text-slate-200 font-sans"><strong>Candidate AI:</strong> v8.0.0 track + wind (Dash-dot)</span>
              </div>
              <div className="text-[9px] text-slate-500 italic mt-0.5">
                * Uncertainty cone shown only when provided by warning center
              </div>
            </div>
          </div>
        )}
      </div>

      {/* ── 3. LEFT-SIDE STORM PANEL ── */}
      <ActiveStormsLeftPanel
        cyclones={filteredCyclones}
        allCyclones={cyclones}
        disturbances={disturbances}
        aiCandidates={aiCandidates}
        providerStatuses={providerStatuses}
        storageStatus={storageStatus}
        intensitySummary={intensitySummary}
        selectedIntensity={selectedIntensity}
        onSelectIntensity={handleToggleIntensityFilter}
        showDisturbances={showDisturbances}
        onToggleDisturbances={() => setShowDisturbances((prev) => !prev)}
        showAiCandidates={showAiCandidates}
        onToggleAiCandidates={() => setShowAiCandidates((prev) => !prev)}
        selectedStormId={selectedStormId}
        selectedAiCandidateId={selectedAiCandidateId}
        onSelectStorm={(id) => { setSelectedAiCandidateId(null); setSelectedStormId(id); }}
        onSelectAiCandidate={(cid) => {
          setSelectedStormId(null);
          setSelectedAiCandidateId(cid);
          const target = aiCandidates.find((a) => a.candidateId === cid);
          if (target && leafletMap && isValidCoord(Number(target.latitude), Number(target.longitude))) {
            leafletMap.flyTo([Number(target.latitude), Number(target.longitude)], 6, { animate: true, duration: 1.0 });
          }
        }}
        onFocusStorm={handleFocusStorm}
        onShowActiveCyclones={handleShowActiveCyclones}
        onReturnToIndia={handleReturnToIndia}
        feedStatus={feedStatus}
        lastRefreshed={lastRefreshed}
        lastAttempted={lastAttempted}
        nextRefreshAt={nextRefreshAt}
        onRefresh={fetchLiveCyclones}
        loading={loading}
        apiError={apiError}
        isLayerEnabled={isEnabled}
        onToggleLayer={() => setIsEnabled((prev) => !prev)}
      />

      {/* ── 4. RIGHT-SIDE STORM OR AI CANDIDATE DETAILS DRAWER ── */}
      {isEnabled && selectedStorm && (
        <SelectedStormRightDrawer
          storm={selectedStorm}
          predictions={predictionsByStorm[selectedStorm.id]}
          candidatePredictions={candidatePredictionsByStorm[selectedStorm.id]}
          persistedHistory={historyByStorm[selectedStorm.id]}
          loadingPredictions={loadingPredictions}
          onClose={() => setSelectedStormId(null)}
          onFocus={handleFocusStorm}
        />
      )}
      {isEnabled && selectedAiCandidate && (
        <AiCandidateRightDrawer
          candidate={selectedAiCandidate}
          onClose={() => setSelectedAiCandidateId(null)}
          onFocus={(cand) => {
            if (leafletMap && isValidCoord(Number(cand.latitude), Number(cand.longitude))) {
              leafletMap.flyTo([Number(cand.latitude), Number(cand.longitude)], 6, { animate: true, duration: 1.0 });
            }
          }}
        />
      )}
    </>
  );
};

export default ActiveCycloneLayer;
