import React, { useState, useEffect, useRef, useMemo } from 'react';

/**
 * HistoricalModelTracksControl — Offline Historical Model Evaluation Layer
 *
 * Provides a compact, non-intrusive floating map control to visualize
 * ML track forecast predictions (6h, 12h, 24h, 48h, 72h) vs actual ground truth
 * on unseen historical test storms (2001-2008).
 *
 * Guaranteed:
 * - Default state is OFF
 * - Non-destructive: cleans up all Leaflet layers upon deactivation
 * - Clearly marked: "OFFLINE HISTORICAL MODEL EVALUATION"
 */
const HistoricalModelTracksControl = ({ leafletMap }) => {
  const [isOpen, setIsOpen] = useState(false);
  const [cyclonesData, setCyclonesData] = useState([]);
  const [loading, setLoading] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [selectedStormId, setSelectedStormId] = useState(null);
  const [selectedPointHorizon, setSelectedPointHorizon] = useState(null);

  // Leaflet LayerGroup ref to manage track lines and markers
  const layerGroupRef = useRef(null);

  // Load evaluation predictions once from static / API bundle
  useEffect(() => {
    let isMounted = true;
    const loadData = async () => {
      setLoading(true);
      try {
        // Try backend API first, fallback to static asset
        let data = null;
        try {
          const res = await fetch('/api/cyclone/historical-model-tracks');
          if (res.ok) {
            data = await res.json();
          }
        } catch (e) {
          // Fallback to static JSON
        }

        if (!data) {
          const res = await fetch('/data/model_tracked_cyclones.json');
          if (res.ok) {
            data = await res.json();
          }
        }

        if (isMounted && data && Array.isArray(data.cyclones)) {
          setCyclonesData(data.cyclones);
        }
      } catch (err) {
        console.warn('[HistoricalTracks] Error loading data:', err);
      } finally {
        if (isMounted) setLoading(false);
      }
    };

    loadData();
    return () => {
      isMounted = false;
    };
  }, []);

  // Filter storms
  const filteredStorms = useMemo(() => {
    if (!searchQuery.trim()) {
      return cyclonesData.slice(0, 25);
    }
    const q = searchQuery.toLowerCase().trim();
    return cyclonesData.filter(
      (c) =>
        c.name.toLowerCase().includes(q) ||
        String(c.year).includes(q) ||
        c.basin.toLowerCase().includes(q)
    );
  }, [cyclonesData, searchQuery]);

  const selectedStorm = useMemo(() => {
    if (!selectedStormId) return null;
    return cyclonesData.find((c) => c.storm_id === selectedStormId) || null;
  }, [cyclonesData, selectedStormId]);

  // Clean up Leaflet layers
  const clearMapLayers = () => {
    if (layerGroupRef.current && leafletMap) {
      try {
        leafletMap.removeLayer(layerGroupRef.current);
      } catch (e) {}
      layerGroupRef.current = null;
    }
  };

  // Draw selected storm on the map
  useEffect(() => {
    if (!leafletMap || !window.L) return;
    const L = window.L;

    // Clear previous layers
    clearMapLayers();

    if (!isOpen || !selectedStorm) return;

    const layerGroup = L.layerGroup();
    const bounds = [];

    // 1. Draw Actual Full Historical Track (Solid Emerald Green)
    if (selectedStorm.actual_full_track && selectedStorm.actual_full_track.length > 1) {
      const actCoords = selectedStorm.actual_full_track.map((pt) => {
        bounds.push([pt.latitude, pt.longitude]);
        return [pt.latitude, pt.longitude];
      });

      const actualPolyline = L.polyline(actCoords, {
        color: '#10b981',
        weight: 3,
        opacity: 0.85,
        smoothFactor: 1,
        dashArray: null,
      });
      actualPolyline.bindTooltip(`Actual Track: ${selectedStorm.name}`, {
        sticky: true,
        className: 'bg-slate-900/90 text-emerald-400 text-xs px-2 py-1 rounded shadow-lg border border-emerald-500/30 font-mono',
      });
      layerGroup.addLayer(actualPolyline);

      // Observation dots on actual path
      selectedStorm.actual_full_track.forEach((pt, idx) => {
        const isStart = idx === 0;
        const isEnd = idx === selectedStorm.actual_full_track.length - 1;
        const marker = L.circleMarker([pt.latitude, pt.longitude], {
          radius: isStart || isEnd ? 5 : 3,
          fillColor: isStart ? '#34d399' : isEnd ? '#ef4444' : '#10b981',
          color: '#0f172a',
          weight: 1.5,
          fillOpacity: 0.9,
        });
        marker.bindTooltip(
          `${pt.timestamp.replace('T', ' ').slice(0, 16)} UTC<br>Wind: ${pt.wind_kts} kts (${pt.wind_kmh.toFixed(0)} km/h)<br>Lat: ${pt.latitude.toFixed(2)}°, Lon: ${pt.longitude.toFixed(2)}°`,
          { className: 'bg-slate-900 text-slate-200 text-xs p-1.5 rounded shadow border border-slate-700' }
        );
        layerGroup.addLayer(marker);
      });
    }

    // 2. Draw Model Prediction Track (Dashed Electric Cyan)
    const validModelPts = (selectedStorm.model_track_points || []).filter((pt) => pt.is_available);
    if (validModelPts.length > 1) {
      const modelCoords = validModelPts.map((pt) => {
        bounds.push([pt.predicted_lat, pt.predicted_lon]);
        return [pt.predicted_lat, pt.predicted_lon];
      });

      const modelPolyline = L.polyline(modelCoords, {
        color: '#06b6d4',
        weight: 3.5,
        opacity: 0.95,
        dashArray: '6, 6',
      });
      modelPolyline.bindTooltip(`CycloSence AI Model Track: ${selectedStorm.name}`, {
        sticky: true,
        className: 'bg-slate-900/90 text-cyan-400 text-xs px-2 py-1 rounded shadow-lg border border-cyan-500/30 font-mono',
      });
      layerGroup.addLayer(modelPolyline);

      // Milestone horizon markers (0h, 6h, 12h, 24h, 48h, 72h)
      validModelPts.forEach((pt) => {
        const isAnchor = pt.horizon === '0h';
        const color = isAnchor ? '#fbbf24' : '#06b6d4';

        const customHtml = `
          <div style="
            display: flex;
            align-items: center;
            justify-content: center;
            width: ${isAnchor ? '24px' : '22px'};
            height: ${isAnchor ? '24px' : '22px'};
            border-radius: 50%;
            background: ${color};
            color: #0f172a;
            font-size: 10px;
            font-weight: 800;
            border: 2px solid #ffffff;
            box-shadow: 0 0 10px ${color}80;
            cursor: pointer;
            user-select: none;
          ">
            ${isAnchor ? 't₀' : pt.horizon.replace('h', '')}
          </div>
        `;

        const icon = L.divIcon({
          html: customHtml,
          className: 'model-horizon-node',
          iconSize: [24, 24],
          iconAnchor: [12, 12],
        });

        const marker = L.marker([pt.predicted_lat, pt.predicted_lon], { icon });

        marker.on('click', () => {
          setSelectedPointHorizon(pt.horizon === '0h' ? '6h' : pt.horizon);
        });

        const errorLabel = pt.error_km !== null && pt.error_km !== undefined && !isAnchor
          ? `<br><span style="color:#38bdf8; font-weight:bold;">Error: ${pt.error_km} km</span>`
          : '';

        marker.bindTooltip(
          `<strong>${isAnchor ? 'Evaluation Initial (t₀)' : `+${pt.horizon} ML Prediction`}</strong>${errorLabel}<br>Lat: ${pt.predicted_lat.toFixed(2)}°, Lon: ${pt.predicted_lon.toFixed(2)}°`,
          { className: 'bg-slate-900 text-white text-xs px-2 py-1.5 rounded shadow border border-cyan-500/40' }
        );

        layerGroup.addLayer(marker);

        // If actual target point differs from predicted, draw connection error line
        if (!isAnchor && pt.actual_lat !== null && pt.actual_lon !== null) {
          const errorLine = L.polyline(
            [
              [pt.predicted_lat, pt.predicted_lon],
              [pt.actual_lat, pt.actual_lon],
            ],
            {
              color: '#ef4444',
              weight: 1.5,
              opacity: 0.7,
              dashArray: '3, 3',
            }
          );
          layerGroup.addLayer(errorLine);
        }
      });
    }

    // Attach to map
    layerGroup.addTo(leafletMap);
    layerGroupRef.current = layerGroup;

    // Fit map bounds smoothly
    if (bounds.length > 0) {
      try {
        leafletMap.flyToBounds(bounds, { padding: [50, 50], maxZoom: 7, duration: 1.2 });
      } catch (e) {
        leafletMap.fitBounds(bounds, { padding: [50, 50], maxZoom: 7 });
      }
    }
  }, [isOpen, selectedStorm, leafletMap]);

  // Clean up when toggle turns OFF
  const handleToggle = () => {
    if (isOpen) {
      clearMapLayers();
      setSelectedStormId(null);
      setSelectedPointHorizon(null);
      setIsOpen(false);
    } else {
      setIsOpen(true);
      // Default to first prominent storm if none selected
      if (!selectedStormId && cyclonesData.length > 0) {
        setSelectedStormId(cyclonesData[0].storm_id);
      }
    }
  };

  const selectedPointData = useMemo(() => {
    if (!selectedStorm || !selectedPointHorizon) return null;
    return selectedStorm.horizons?.[selectedPointHorizon] || null;
  }, [selectedStorm, selectedPointHorizon]);

  return (
    <>
      {/* ── 1. Floating Toggle Button (Top-Right of Map) ── */}
      <div className="absolute top-3 right-14 z-30 flex flex-col items-end gap-2 pointer-events-auto">
        <button
          onClick={handleToggle}
          className={`flex items-center gap-2 px-3 py-1.5 rounded-lg text-xs font-semibold backdrop-blur-md shadow-lg border transition-all duration-200 ${
            isOpen
              ? 'bg-cyan-600/90 text-white border-cyan-400 shadow-cyan-500/20'
              : 'bg-slate-900/80 text-slate-300 border-slate-700/80 hover:bg-slate-800 hover:text-cyan-400 hover:border-cyan-500/40'
          }`}
          title="Toggle Offline Historical Model-Tracked Cyclones (Test Set 2001-2008)"
        >
          <span className="text-sm">🌀</span>
          <span>Model Tracks</span>
          <span
            className={`w-2 h-2 rounded-full ${
              isOpen ? 'bg-emerald-400 animate-pulse' : 'bg-slate-600'
            }`}
          />
        </button>

        {/* ── 2. Compact Storm Selector Popup (270px wide) ── */}
        {isOpen && (
          <div className="w-72 bg-slate-900/95 backdrop-blur-md rounded-xl border border-slate-700/80 shadow-2xl p-3 flex flex-col gap-2.5 animate-in fade-in slide-in-from-top-2 duration-150">
            {/* Header & Disclaimer */}
            <div className="flex items-center justify-between pb-1.5 border-b border-slate-800">
              <div className="flex flex-col">
                <span className="text-xs font-bold text-white tracking-wider flex items-center gap-1.5">
                  <span className="text-cyan-400 font-mono">AI</span> MODEL TRACKS
                </span>
                <span className="text-[10px] text-amber-400/90 font-medium tracking-tight">
                  OFFLINE HISTORICAL EVALUATION
                </span>
              </div>
              <button
                onClick={() => setIsOpen(false)}
                className="text-slate-400 hover:text-white text-xs p-1 rounded hover:bg-slate-800"
              >
                ✕
              </button>
            </div>

            {/* Search Input */}
            <div className="relative">
              <input
                type="text"
                placeholder="Search test cyclone..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="w-full bg-slate-950/80 border border-slate-700/70 rounded-lg px-2.5 py-1.5 text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-cyan-500 transition-colors"
              />
              {searchQuery && (
                <button
                  onClick={() => setSearchQuery('')}
                  className="absolute right-2 top-1.5 text-slate-400 hover:text-slate-200 text-xs"
                >
                  ✕
                </button>
              )}
            </div>

            {/* Storm List */}
            <div className="max-h-48 overflow-y-auto space-y-1 pr-1 custom-scrollbar">
              {loading ? (
                <div className="text-center py-4 text-xs text-slate-500">Loading historical test storms...</div>
              ) : filteredStorms.length === 0 ? (
                <div className="text-center py-3 text-xs text-slate-500">No test storms match search.</div>
              ) : (
                filteredStorms.map((storm) => {
                  const isSelected = selectedStormId === storm.storm_id;
                  return (
                    <button
                      key={storm.storm_id}
                      onClick={() => {
                        setSelectedStormId(storm.storm_id);
                        setSelectedPointHorizon(null);
                      }}
                      className={`w-full flex items-center justify-between px-2.5 py-1.5 rounded-lg text-left text-xs transition-all ${
                        isSelected
                          ? 'bg-cyan-500/20 text-cyan-300 border border-cyan-500/40 font-semibold'
                          : 'bg-slate-950/40 text-slate-300 border border-transparent hover:bg-slate-800 hover:text-white'
                      }`}
                    >
                      <div className="flex flex-col">
                        <span className="font-medium text-slate-200">{storm.name}</span>
                        <span className="text-[10px] text-slate-400 font-normal">
                          {storm.basin}
                        </span>
                      </div>
                      {storm.horizons?.['24h']?.error_km !== undefined && (
                        <span className="text-[10px] text-cyan-400 font-mono bg-cyan-950/60 px-1.5 py-0.5 rounded border border-cyan-800/40">
                          24h: {storm.horizons['24h'].error_km}km
                        </span>
                      )}
                    </button>
                  );
                })
              )}
            </div>
          </div>
        )}
      </div>

      {/* ── 3. Bottom-Left Information Card (Active Storm & Horizon Metrics) ── */}
      {isOpen && selectedStorm && (
        <div className="absolute bottom-6 left-6 z-[400] w-80 bg-slate-900/95 backdrop-blur-md rounded-xl border border-slate-700/90 shadow-2xl p-3.5 flex flex-col gap-2.5 animate-in fade-in slide-in-from-bottom-2 duration-150">
          {/* Card Header */}
          <div className="flex items-start justify-between border-b border-slate-800 pb-2">
            <div>
              <div className="flex items-center gap-2">
                <span className="text-sm font-bold text-white tracking-wide">
                  {selectedStorm.name}
                </span>
                <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-400 font-medium">
                  {selectedStorm.basin}
                </span>
              </div>
              <div className="text-[10px] text-amber-400/90 font-medium mt-0.5">
                OFFLINE HISTORICAL MODEL EVALUATION
              </div>
            </div>
            <button
              onClick={() => setSelectedStormId(null)}
              className="text-slate-400 hover:text-white text-xs p-0.5"
            >
              ✕
            </button>
          </div>

          {/* Map Legend */}
          <div className="flex items-center gap-4 text-[10px] bg-slate-950/60 p-1.5 rounded-lg border border-slate-800">
            <div className="flex items-center gap-1.5">
              <span className="w-3 h-1 bg-emerald-400 rounded-sm" />
              <span className="text-slate-300">Actual Track</span>
            </div>
            <div className="flex items-center gap-1.5">
              <span className="w-3 h-1 border-t-2 border-dashed border-cyan-400" />
              <span className="text-slate-300">ML Model Track</span>
            </div>
          </div>

          {/* Horizon Milestone Error Grid */}
          <div className="space-y-1">
            <div className="text-[10px] font-semibold text-slate-400 uppercase tracking-wider">
              Forecast Milestone Errors:
            </div>
            <div className="grid grid-cols-5 gap-1 text-center">
              {['6h', '12h', '24h', '48h', '72h'].map((h) => {
                const hData = selectedStorm.horizons?.[h];
                const isAvail = hData?.is_available && hData?.error_km !== null;
                const isSelected = selectedPointHorizon === h;

                return (
                  <button
                    key={h}
                    onClick={() => isAvail && setSelectedPointHorizon(h)}
                    disabled={!isAvail}
                    className={`flex flex-col items-center py-1.5 px-1 rounded border transition-all ${
                      !isAvail
                        ? 'bg-slate-950/30 text-slate-600 border-slate-800/40 opacity-50 cursor-not-allowed'
                        : isSelected
                        ? 'bg-cyan-500/20 text-cyan-300 border-cyan-400 shadow-sm shadow-cyan-500/20'
                        : 'bg-slate-950/60 text-slate-200 border-slate-800 hover:border-cyan-500/40 hover:text-cyan-300'
                    }`}
                  >
                    <span className="text-[10px] font-bold text-slate-400">+{h}</span>
                    <span className="text-[11px] font-mono font-semibold text-cyan-400">
                      {isAvail ? `${hData.error_km}` : '—'}
                    </span>
                    <span className="text-[9px] text-slate-500">km</span>
                  </button>
                );
              })}
            </div>
          </div>

          {/* ── 4. Detailed Prediction Point Breakdown (When clicked) ── */}
          {selectedPointData && selectedPointData.is_available && (
            <div className="bg-slate-950/90 rounded-lg p-2.5 border border-cyan-500/30 space-y-1.5 animate-in fade-in duration-100">
              <div className="flex items-center justify-between text-xs font-bold text-cyan-400 border-b border-slate-800 pb-1">
                <span>Forecast: +{selectedPointData.horizon} ({selectedPointData.hours_ahead}h)</span>
                <span className="text-[10px] text-slate-400 font-normal">
                  {selectedPointData.target_timestamp?.replace('T', ' ').slice(0, 16)} UTC
                </span>
              </div>

              <div className="grid grid-cols-2 gap-2 text-[11px]">
                <div className="space-y-0.5">
                  <span className="text-[10px] text-slate-400">Model Predicted:</span>
                  <div className="font-mono text-cyan-300 font-medium">
                    {selectedPointData.predicted_lat}°N, {selectedPointData.predicted_lon}°E
                  </div>
                </div>
                <div className="space-y-0.5">
                  <span className="text-[10px] text-slate-400">Actual Position:</span>
                  <div className="font-mono text-emerald-300 font-medium">
                    {selectedPointData.actual_lat}°N, {selectedPointData.actual_lon}°E
                  </div>
                </div>
              </div>

              <div className="grid grid-cols-3 gap-1.5 pt-1 border-t border-slate-800/80 text-center text-[10px]">
                <div className="bg-slate-900 p-1 rounded">
                  <span className="text-slate-400 block">Track Error</span>
                  <span className="font-mono font-bold text-cyan-400">{selectedPointData.error_km} km</span>
                </div>
                <div className="bg-slate-900 p-1 rounded">
                  <span className="text-slate-400 block">Persistence</span>
                  <span className="font-mono font-bold text-slate-400">{selectedPointData.persistence_error_km} km</span>
                </div>
                <div className="bg-slate-900 p-1 rounded">
                  <span className="text-slate-400 block">Improvement</span>
                  <span
                    className={`font-mono font-bold ${
                      selectedPointData.improvement_pct > 0 ? 'text-emerald-400' : 'text-rose-400'
                    }`}
                  >
                    {selectedPointData.improvement_pct > 0 ? `+${selectedPointData.improvement_pct}%` : `${selectedPointData.improvement_pct}%`}
                  </span>
                </div>
              </div>
            </div>
          )}
        </div>
      )}
    </>
  );
};

export default HistoricalModelTracksControl;
