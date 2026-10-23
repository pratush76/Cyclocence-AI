import React, { useState, useEffect, useRef, useCallback } from 'react';
import { getActiveCyclones, getCyclonePrediction } from '../../services/api';
import ActiveStormsLeftPanel from './ActiveStormsLeftPanel';
import SelectedStormRightDrawer from './SelectedStormRightDrawer';

/**
 * Validates latitude [-90, 90] and longitude [-180, 180].
 */
function isValidCoord(lat, lon) {
  if (lat == null || lon == null) return false;
  const nLat = Number(lat);
  const nLon = Number(lon);
  if (!Number.isFinite(nLat) || !Number.isFinite(nLon)) return false;
  return nLat >= -90 && nLat <= 90 && nLon >= -180 && nLon <= 180;
}

/**
 * Returns color tokens based on cyclone category or sustained wind speed (km/h).
 */
function getCategoryColor(category, windKmh) {
  const cat = (category || '').toLowerCase();
  const wind = Number(windKmh) || 0;

  if (cat.includes('super') || cat.includes('category 5') || cat.includes('cat 5') || wind >= 250) {
    return {
      primary: '#9333ea', // Purple
      border: 'border-purple-500',
      bg: 'bg-purple-950/90',
      text: 'text-purple-300',
      badge: 'bg-purple-500/20 text-purple-300 border-purple-500/40',
      pulse: 'bg-purple-500',
      polyline: '#a855f7',
    };
  }
  if (cat.includes('hurricane') || cat.includes('typhoon') || cat.includes('severe') || cat.includes('cat') || wind >= 119) {
    return {
      primary: '#ef4444', // Red
      border: 'border-red-500',
      bg: 'bg-red-950/90',
      text: 'text-red-300',
      badge: 'bg-red-500/20 text-red-300 border-red-500/40',
      pulse: 'bg-red-500',
      polyline: '#f87171',
    };
  }
  if (cat.includes('tropical storm') || cat.includes('cyclonic storm') || wind >= 63) {
    return {
      primary: '#f59e0b', // Amber
      border: 'border-amber-500',
      bg: 'bg-amber-950/90',
      text: 'text-amber-300',
      badge: 'bg-amber-500/20 text-amber-300 border-amber-500/40',
      pulse: 'bg-amber-500',
      polyline: '#fbbf24',
    };
  }
  return {
    primary: '#06b6d4', // Cyan / Subtropical / Depression
    border: 'border-cyan-500',
    bg: 'bg-cyan-950/90',
    text: 'text-cyan-300',
    badge: 'bg-cyan-500/20 text-cyan-300 border-cyan-500/40',
    pulse: 'bg-cyan-400',
    polyline: '#38bdf8',
  };
}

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
 * Splits coordinates array across dateline (180° meridian) to avoid wrapping across the globe.
 */
function splitAcrossDateline(coords) {
  if (!coords || coords.length < 2) return [coords];
  const segments = [];
  let currentSegment = [];

  for (let i = 0; i < coords.length; i++) {
    const pt = coords[i];
    if (currentSegment.length > 0) {
      const prevPt = currentSegment[currentSegment.length - 1];
      if (Math.abs(pt[1] - prevPt[1]) > 180) {
        // Discontinuity detected: finish current segment and begin new
        segments.push(currentSegment);
        currentSegment = [];
      }
    }
    currentSegment.push(pt);
  }
  if (currentSegment.length > 0) {
    segments.push(currentSegment);
  }
  return segments;
}

/**
 * ActiveCycloneLayer
 *
 * Connects the real live operational cyclone telemetry directly to the Leaflet map.
 * Strictly uses real-time data from GET /api/cyclone/active and GET /api/cyclone/prediction.
 * Displays three distinct concepts:
 * 1. OBSERVED TRACK (real reported cyclone positions)
 * 2. OFFICIAL FORECAST (agency forecast track and cone if available)
 * 3. CYCLOSENCE MODEL FORECAST (trained multi-horizon ML track ensemble +6h to +72h)
 * NEVER loads static historical test dataset (model_tracked_cyclones.json).
 */
const ActiveCycloneLayer = ({
  leafletMap,
  defaultEnabled = false,
  onFocusLocation = null,
  onCyclonesChange = null,
}) => {
  // Layer visibility & UI state (Defaults to OFF)
  const [isEnabled, setIsEnabled] = useState(defaultEnabled);
  const [isModelForecastEnabled, setIsModelForecastEnabled] = useState(true);
  const [isOpenDrawer, setIsOpenDrawer] = useState(false);
  const [cyclones, setCyclones] = useState([]);
  const [predictionsByStorm, setPredictionsByStorm] = useState({});
  const [loading, setLoading] = useState(false);
  const [loadingPredictions, setLoadingPredictions] = useState(false);
  const [lastRefreshed, setLastRefreshed] = useState(null);
  const [apiError, setApiError] = useState(null);
  const [selectedStormId, setSelectedStormId] = useState(null);

  // Leaflet layer groups
  const layerGroupRef = useRef(null);
  const refreshTimerRef = useRef(null);
  const hasAutoFittedRef = useRef(false);

  // ── Fetch Cyclosence Model Predictions for active storms ──
  const fetchPredictionsForStorms = useCallback(async (stormList) => {
    if (!Array.isArray(stormList) || stormList.length === 0) {
      setPredictionsByStorm({});
      return;
    }
    setLoadingPredictions(true);
    try {
      const results = await Promise.allSettled(
        stormList.map((s) => getCyclonePrediction(s.id))
      );
      const newPreds = {};
      results.forEach((res, idx) => {
        const stormId = stormList[idx].id;
        if (res.status === 'fulfilled' && res.value) {
          newPreds[stormId] = res.value;
        }
      });
      setPredictionsByStorm(newPreds);
    } catch (err) {
      console.warn('[ActiveCycloneLayer] Prediction fetch error:', err);
    } finally {
      setLoadingPredictions(false);
    }
  }, []);

  // ── 1. Fetch Real Live Active Cyclones ──
  const fetchLiveCyclones = useCallback(async (isManual = false) => {
    setLoading(true);
    setApiError(null);

    try {
      const res = await getActiveCyclones();
      if (!res || res.status === 'UNAVAILABLE' || res.error) {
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

        // Trigger ML prediction fetch for all active storms
        fetchPredictionsForStorms(rawList);

        // If currently selected storm no longer exists, select first available
        if (rawList.length > 0) {
          setSelectedStormId((prev) => {
            const exists = rawList.some((c) => c.id === prev);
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
      setLoading(false);
    }
  }, [fetchPredictionsForStorms, onCyclonesChange]);

  // Active polling and refresh ONLY when isEnabled is true
  useEffect(() => {
    if (!isEnabled) {
      if (refreshTimerRef.current) {
        clearInterval(refreshTimerRef.current);
        refreshTimerRef.current = null;
      }
      return;
    }

    // Immediately fetch live cyclones upon activating layer
    fetchLiveCyclones();

    const intervalMs = 5 * 60 * 1000; // 5 minutes
    refreshTimerRef.current = setInterval(() => {
      fetchLiveCyclones();
    }, intervalMs);

    return () => {
      if (refreshTimerRef.current) {
        clearInterval(refreshTimerRef.current);
        refreshTimerRef.current = null;
      }
    };
  }, [isEnabled, fetchLiveCyclones]);

  // Clean up layer group, selected storm, and drawer when disabled
  useEffect(() => {
    if (!isEnabled) {
      setSelectedStormId(null);
      setIsOpenDrawer(false);
      if (layerGroupRef.current) {
        layerGroupRef.current.clearLayers();
      }
    }
  }, [isEnabled]);

  // Selected storm object (null when disabled or no storm selected)
  const selectedStorm = isEnabled ? cyclones.find((c) => c.id === selectedStormId) || null : null;

  // ── 2. Focus Storm Action ──
  const handleFocusStorm = useCallback(
    (storm) => {
      if (!storm || !leafletMap) return;
      const lat = Number(storm.latitude);
      const lon = Number(storm.longitude);
      if (!isValidCoord(lat, lon)) return;

      setSelectedStormId(storm.id);
      try {
        if (typeof leafletMap.flyTo === 'function') {
          leafletMap.flyTo([lat, lon], 6, {
            animate: true,
            duration: 1.2,
          });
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

  // ── 2b. Show Active Cyclones Action (Fit bounds to all active storms or fly to single) ──
  const handleShowActiveCyclones = useCallback(() => {
    if (!isEnabled) {
      setIsEnabled(true);
    }
    if (!leafletMap || !Array.isArray(cyclones) || cyclones.length === 0) return;
    const validCoords = cyclones
      .map((c) => [Number(c.latitude), Number(c.longitude)])
      .filter(([lat, lon]) => isValidCoord(lat, lon));

    if (validCoords.length === 1) {
      leafletMap.flyTo(validCoords[0], 6, { animate: true, duration: 1.2 });
    } else if (validCoords.length > 1 && window.L) {
      const bounds = window.L.latLngBounds(validCoords);
      leafletMap.fitBounds(bounds, { padding: [60, 60], maxZoom: 6, animate: true });
    }
  }, [cyclones, leafletMap, isEnabled]);

  // ── 2c. First-Load Auto-Discovery: Fit bounds to active storms ONCE on initial load (only when enabled) ──
  useEffect(() => {
    if (!isEnabled) {
      hasAutoFittedRef.current = false;
      return;
    }
    if (hasAutoFittedRef.current) return;
    if (!leafletMap || !Array.isArray(cyclones) || cyclones.length === 0) return;

    hasAutoFittedRef.current = true;
    const validCoords = cyclones
      .map((c) => [Number(c.latitude), Number(c.longitude)])
      .filter(([lat, lon]) => isValidCoord(lat, lon));

    if (validCoords.length === 1) {
      leafletMap.flyTo(validCoords[0], 6, { animate: true, duration: 1.2 });
    } else if (validCoords.length > 1 && window.L) {
      const bounds = window.L.latLngBounds(validCoords);
      leafletMap.fitBounds(bounds, { padding: [60, 60], maxZoom: 6, animate: true });
    }
  }, [cyclones, leafletMap, isEnabled]);

  // ── 2d. Return to India View Action ──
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

  // Feed status resolution
  const feedStatus = apiError ? 'OFFLINE' : loading ? 'SYNCING' : 'LIVE';

  // ── 3. Render Leaflet Map Layers ──
  useEffect(() => {
    if (!leafletMap || !window.L) return;
    const L = window.L;

    // Ensure custom panes exist for clear z-ordering above Windy weather canvas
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

    // Initialize or clear layer group, ensuring it is attached to active Leaflet map
    if (!layerGroupRef.current) {
      layerGroupRef.current = L.layerGroup().addTo(leafletMap);
    } else if (!leafletMap.hasLayer(layerGroupRef.current)) {
      layerGroupRef.current.addTo(leafletMap);
    }
    layerGroupRef.current.clearLayers();

    const layerGroup = layerGroupRef.current;

    // If layer is disabled, leave map clear and return
    if (!isEnabled) {
      return;
    }

    // Iterate through all live cyclones
    cyclones.forEach((storm) => {
      const stormLat = Number(storm.latitude);
      const stormLon = Number(storm.longitude);
      if (!isValidCoord(stormLat, stormLon)) return;

      const style = getCategoryColor(storm.category, storm.wind_speed ?? storm.windSpeed);
      const stormName = (storm.name || storm.id || 'ACTIVE SYSTEM').toUpperCase();
      const windKmh = storm.wind_speed ?? storm.windSpeed;
      const pressureHpa = storm.pressure;
      const isSelected = selectedStormId === storm.id;

      // ── A. DRAW REAL OBSERVED PAST TRACK (Solid Line + Waypoint Dots) ──
      const rawPast = storm.past_track || storm.pastTrack || [];
      const validPastPoints = [];

      // Deduplicate consecutive identical points
      for (const pt of rawPast) {
        const lat = Number(pt.latitude ?? pt.lat);
        const lon = Number(pt.longitude ?? pt.lon);
        if (!isValidCoord(lat, lon)) continue;

        if (validPastPoints.length > 0) {
          const last = validPastPoints[validPastPoints.length - 1];
          if (Math.abs(last.lat - lat) < 0.0001 && Math.abs(last.lon - lon) < 0.0001) {
            continue;
          }
        }
        validPastPoints.push({
          lat,
          lon,
          timestamp: pt.timestamp || pt.time || '',
          windSpeed: pt.wind_speed ?? pt.windSpeed,
          pressure: pt.pressure,
          classification: pt.classification,
        });
      }

      // Ensure the current live position is the final anchor of the observed track
      if (validPastPoints.length > 0) {
        const last = validPastPoints[validPastPoints.length - 1];
        if (Math.abs(last.lat - stormLat) > 0.001 || Math.abs(last.lon - stormLon) > 0.001) {
          validPastPoints.push({
            lat: stormLat,
            lon: stormLon,
            timestamp: storm.last_updated || storm.lastUpdated || 'Current Observation',
            windSpeed: windKmh,
            pressure: pressureHpa,
            classification: storm.category,
          });
        }
      }

      // Draw polyline segments (with dateline crossing protection)
      if (validPastPoints.length >= 2) {
        const coordPairs = validPastPoints.map((p) => [p.lat, p.lon]);
        const segments = splitAcrossDateline(coordPairs);

        segments.forEach((seg) => {
          if (seg.length >= 2) {
            const trackLine = L.polyline(seg, {
              color: style.polyline,
              weight: isSelected ? 4 : 3,
              opacity: isSelected ? 0.95 : 0.8,
              dashArray: null, // Strictly solid line for verified observations
              pane: 'cycloneTrackPane',
            });
            layerGroup.addLayer(trackLine);
          }
        });

        // Add waypoint circle markers along the observed track
        validPastPoints.forEach((pt, idx) => {
          // Skip the very last point since the large center eye marker sits there
          if (idx === validPastPoints.length - 1) return;

          const dot = L.circleMarker([pt.lat, pt.lon], {
            radius: isSelected ? 4.5 : 3.5,
            fillColor: style.primary,
            color: '#ffffff',
            weight: 1.5,
            fillOpacity: 0.9,
            pane: 'cycloneTrackPane',
          });

          // Rich tooltip on waypoint hover
          const lines = [
            `<strong>${stormName} Observation</strong>`,
            pt.timestamp ? `Time: ${pt.timestamp}` : null,
            pt.windSpeed != null ? `Wind: ${pt.windSpeed} km/h` : null,
            pt.pressure != null ? `Pressure: ${pt.pressure} hPa` : null,
            pt.classification ? `Status: ${pt.classification}` : null,
          ].filter(Boolean);

          dot.bindTooltip(
            `<div class="text-[11px] font-mono leading-tight">${lines.join('<br/>')}</div>`,
            {
              direction: 'top',
              offset: [0, -4],
              className: 'bg-slate-900 text-slate-100 border border-slate-700 rounded px-2 py-1 shadow-md',
            }
          );

          dot.on('click', () => {
            setSelectedStormId(storm.id);
          });

          layerGroup.addLayer(dot);
        });
      }

      // ── B. DRAW OFFICIAL FORECAST TRACK & CONE (If provided by backend) ──
      const rawForecast = storm.forecast_track || storm.forecastTrack || [];
      if (Array.isArray(rawForecast) && rawForecast.length >= 2) {
        const fPoints = rawForecast
          .map((pt) => {
            const lat = Number(pt.latitude ?? pt.lat);
            const lon = Number(pt.longitude ?? pt.lon);
            return isValidCoord(lat, lon) ? [lat, lon] : null;
          })
          .filter(Boolean);

        if (fPoints.length >= 2) {
          const fSegments = splitAcrossDateline(fPoints);
          fSegments.forEach((seg) => {
            if (seg.length >= 2) {
              const forecastLine = L.polyline(seg, {
                color: '#dc2626',
                weight: 2.5,
                opacity: 0.85,
                dashArray: '6, 6', // Strictly dashed for forecast
                pane: 'cycloneTrackPane',
              });
              layerGroup.addLayer(forecastLine);
            }
          });
        }
      }

      const rawCone = storm.cone || [];
      if (Array.isArray(rawCone) && rawCone.length >= 3) {
        const conePts = rawCone
          .map((pt) => {
            const lat = Number(pt.latitude ?? pt.lat);
            const lon = Number(pt.longitude ?? pt.lon);
            return isValidCoord(lat, lon) ? [lat, lon] : null;
          })
          .filter(Boolean);

        if (conePts.length >= 3) {
          const conePoly = L.polygon(conePts, {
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

      // ── C. DRAW CYCLOSENCE MODEL FORECAST (+6h, +12h, +24h, +48h, +72h) ──
      const predData = predictionsByStorm[storm.id];
      if (
        isModelForecastEnabled &&
        predData &&
        predData.available &&
        Array.isArray(predData.predictions) &&
        predData.predictions.length > 0
      ) {
        // Connect current position t0 to all forecast milestones
        const forecastWaypoints = [
          [stormLat, stormLon],
          ...predData.predictions
            .filter((p) => isValidCoord(p.latitude, p.longitude))
            .map((p) => [Number(p.latitude), Number(p.longitude)]),
        ];

        if (forecastWaypoints.length >= 2) {
          const fSegments = splitAcrossDateline(forecastWaypoints);
          fSegments.forEach((seg) => {
            if (seg.length >= 2) {
              const modelTrackLine = L.polyline(seg, {
                color: '#a855f7', // Distinct purple/violet
                weight: isSelected ? 3.5 : 2.5,
                opacity: isSelected ? 0.95 : 0.8,
                dashArray: '5, 5', // Distinct dashed style
                pane: 'cycloneTrackPane',
              });
              layerGroup.addLayer(modelTrackLine);
            }
          });

          // Add waypoint markers for each milestone (+6h, +12h, +24h, +48h, +72h)
          predData.predictions.forEach((pt) => {
            const pLat = Number(pt.latitude);
            const pLon = Number(pt.longitude);
            if (!isValidCoord(pLat, pLon)) return;

            const predDot = L.circleMarker([pLat, pLon], {
              radius: isSelected ? 5.5 : 4.5,
              fillColor: '#c084fc', // Light purple
              color: '#581c87', // Dark purple border
              weight: 2,
              fillOpacity: 0.95,
              pane: 'cycloneTrackPane',
            });

            const originCoordsStr = predData.forecastOriginCoords
              ? `${predData.forecastOriginCoords.latitude}°N, ${predData.forecastOriginCoords.longitude}°E`
              : `${stormLat.toFixed(2)}°N, ${stormLon.toFixed(2)}°E`;

            const dispStr =
              pt.displacementLat != null && pt.displacementLon != null
                ? `ΔLat: ${pt.displacementLat > 0 ? '+' : ''}${pt.displacementLat}°, ΔLon: ${pt.displacementLon > 0 ? '+' : ''}${pt.displacementLon}°`
                : null;

            const tooltipHtml = `
              <div class="text-[11px] font-mono leading-tight space-y-1 p-1">
                <div class="font-bold text-purple-300 flex items-center justify-between gap-2 border-b border-purple-800/60 pb-1">
                  <span>Cyclosence Model Forecast</span>
                  <span class="text-[10px] font-extrabold text-white px-1.5 py-0.5 bg-purple-900 rounded">+${pt.horizon || pt.horizonHours + 'h'}</span>
                </div>
                <div class="text-slate-300 font-sans">${stormName} (${storm.id})</div>
                <div class="text-slate-200"><strong>Target Time:</strong> ${pt.timestamp || pt.targetTimestamp || 'Forecast'}</div>
                <div class="text-emerald-300 font-bold"><strong>Predicted:</strong> ${pLat.toFixed(2)}°N, ${pLon.toFixed(2)}°E</div>
                ${dispStr ? `<div class="text-slate-400"><strong>Displacement:</strong> ${dispStr}</div>` : ''}
                <div class="text-[10px] text-slate-400 border-t border-slate-700/80 pt-1 mt-1 space-y-0.5">
                  <div><strong>Origin (t0):</strong> ${originCoordsStr}</div>
                  <div><strong>Model:</strong> Cyclosence Track Ensemble v${pt.modelVersion || '3.2.0'}</div>
                  <div class="text-amber-400/90 italic">Uncertainty cone unavailable</div>
                </div>
              </div>
            `;

            predDot.bindTooltip(tooltipHtml, {
              direction: 'top',
              offset: [0, -6],
              className: 'bg-slate-950 text-slate-100 border border-purple-500/70 rounded-lg shadow-xl backdrop-blur-md',
            });

            predDot.on('click', () => {
              setSelectedStormId(storm.id);
            });

            layerGroup.addLayer(predDot);
          });
        }
      }

      // ── D. CURRENT POSITION MARKER (Pulsing Animated Eye Icon) ──
      const pulseColorClass = isSelected ? 'ring-4 ring-white shadow-2xl scale-110' : '';
      const markerHtml = `
        <div class="relative cursor-pointer group flex flex-col items-center" style="transform: translate(-50%, -50%);">
          <!-- Radar Pulse Effect -->
          <div class="absolute -inset-2.5 rounded-full ${style.pulse} opacity-40 animate-ping pointer-events-none"></div>
          
          <!-- Outer Eye Shell -->
          <div class="relative w-11 h-11 rounded-full ${style.bg} border-2 ${style.border} flex items-center justify-center shadow-lg transition-transform hover:scale-125 ${pulseColorClass}">
            <span class="material-symbols-outlined text-[26px] ${style.text} animate-spin-slow">cyclone</span>
          </div>

          <!-- Label Tag -->
          <div class="mt-1 px-2 py-0.5 rounded shadow-md border ${style.border} ${style.bg} flex items-center gap-1.5 whitespace-nowrap backdrop-blur-md">
            <span class="w-1.5 h-1.5 rounded-full ${style.pulse} animate-pulse"></span>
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

      // Hover Tooltip
      centerMarker.bindTooltip(
        `<div class="p-1 text-xs font-mono">
          <div class="font-bold text-white uppercase text-sm">${stormName}</div>
          <div class="text-sky-300">${storm.category || 'Active System'}</div>
          <div>Coords: ${stormLat.toFixed(2)}°, ${stormLon.toFixed(2)}°</div>
          ${windKmh ? `<div>Wind: ${Math.round(windKmh)} km/h</div>` : ''}
          ${pressureHpa ? `<div>Pressure: ${Math.round(pressureHpa)} hPa</div>` : ''}
          <div class="text-[10px] text-slate-400 mt-0.5">Click for full telemetry</div>
        </div>`,
        {
          direction: 'top',
          offset: [0, -22],
          className: 'bg-slate-900 text-slate-100 border border-slate-700 rounded-lg shadow-xl',
        }
      );

      centerMarker.on('click', (e) => {
        if (e.originalEvent) {
          e.originalEvent.stopPropagation();
        }
        setSelectedStormId(storm.id);
        setIsOpenDrawer(true);
      });

      layerGroup.addLayer(centerMarker);
    });
  }, [cyclones, isEnabled, isModelForecastEnabled, predictionsByStorm, leafletMap, selectedStormId]);

  // Clean up layer group on unmount
  useEffect(() => {
    return () => {
      if (layerGroupRef.current && leafletMap) {
        try {
          leafletMap.removeLayer(layerGroupRef.current);
        } catch (_) {}
        layerGroupRef.current = null;
      }
    };
  }, [leafletMap]);

  return (
    <>
      {/* ── 1. MAP FLOATING CONTROL BUTTON (Top-Right Toolbar, aligned with Model Tracks & Fullscreen) ── */}
      <div
        className="absolute top-3 right-48 z-30 flex flex-col items-end gap-1 pointer-events-auto"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-1">
          {/* Quick Fit / Show Active Cyclones button */}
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
            onClick={() => {
              setIsEnabled((prev) => !prev);
            }}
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

          {/* Quick options menu toggle */}
          <button
            onClick={() => setIsOpenDrawer((prev) => !prev)}
            className={`px-1.5 py-1.5 rounded-lg text-xs backdrop-blur-md shadow-lg border transition-all duration-200 cursor-pointer ${
              isOpenDrawer
                ? 'bg-slate-800 text-white border-slate-600'
                : 'bg-slate-900/80 text-slate-400 border-slate-700/80 hover:bg-slate-800 hover:text-white'
            }`}
            title="Cyclone Layer Settings & Track Legend"
          >
            <span className="material-symbols-outlined text-[15px]">tune</span>
          </button>
        </div>

        {/* ── 2. QUICK SETTINGS & TRACK LEGEND POPOVER ── */}
        {isOpenDrawer && (
          <div
            className="w-72 bg-slate-900/95 backdrop-blur-md rounded-xl border border-slate-700/90 shadow-2xl p-3 flex flex-col gap-2.5 animate-in fade-in slide-in-from-top-2 duration-150 text-slate-200 text-left"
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
                <span className="text-xs font-semibold text-slate-300">LIVE CYCLONES</span>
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

            {/* Cyclosence Model Forecast Layer Toggle */}
            <div className="flex items-center justify-between bg-purple-950/40 border border-purple-800/60 px-2.5 py-2 rounded-lg">
              <div className="flex flex-col">
                <span className="text-xs font-bold text-purple-200">Model Forecast Tracks</span>
                <span className="text-[9px] text-purple-300/70 font-mono">+6h to +72h ML Ensemble</span>
              </div>
              <button
                onClick={() => setIsModelForecastEnabled((prev) => !prev)}
                className={`relative inline-flex h-5 w-10 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none ${
                  isModelForecastEnabled ? 'bg-purple-600' : 'bg-slate-700'
                }`}
                title={isModelForecastEnabled ? 'Turn Model Forecast OFF' : 'Turn Model Forecast ON'}
              >
                <span
                  className={`pointer-events-none inline-block h-4 w-4 transform rounded-full bg-white shadow ring-0 transition duration-200 ease-in-out ${
                    isModelForecastEnabled ? 'translate-x-5' : 'translate-x-0'
                  }`}
                />
              </button>
            </div>

            {/* Track Legend */}
            <div className="bg-slate-950/80 border border-slate-800 rounded-lg p-2 flex flex-col gap-1.5 text-[10px] font-mono">
              <span className="text-slate-400 font-bold uppercase tracking-wider text-[9px]">Map Track Legend</span>
              <div className="flex items-center gap-2">
                <span className="w-4 h-0.5 bg-amber-400 rounded"></span>
                <span className="text-slate-200 font-sans"><strong>Observed Track:</strong> Real reported fixes</span>
              </div>
              <div className="flex items-center gap-2">
                <span className="w-4 h-0 border-t-2 border-dashed border-rose-500"></span>
                <span className="text-slate-200 font-sans"><strong>Official Forecast:</strong> Agency track</span>
              </div>
              <div className="flex items-center gap-2">
                <span className="w-4 h-0 border-t-2 border-dashed border-purple-400"></span>
                <span className="text-slate-200 font-sans"><strong>Model Forecast:</strong> +6h to +72h ML track</span>
              </div>
              <div className="text-[9px] text-slate-500 italic mt-0.5">
                * Uncertainty cone unavailable (point displacement model)
              </div>
            </div>
          </div>
        )}
      </div>

      {/* ── 3. LEFT-SIDE STORM PANEL (Active Storm Overview & Observed Strength Graph) ── */}
      <ActiveStormsLeftPanel
        cyclones={cyclones}
        selectedStormId={selectedStormId}
        onSelectStorm={(id) => setSelectedStormId(id)}
        onFocusStorm={handleFocusStorm}
        onShowActiveCyclones={handleShowActiveCyclones}
        onReturnToIndia={handleReturnToIndia}
        feedStatus={feedStatus}
        lastRefreshed={lastRefreshed}
        onRefresh={fetchLiveCyclones}
        loading={loading}
        apiError={apiError}
        isLayerEnabled={isEnabled}
        onToggleLayer={() => setIsEnabled((prev) => !prev)}
      />

      {/* ── 4. RIGHT-SIDE STORM DETAILS DRAWER (When a storm is selected) ── */}
      {isEnabled && selectedStorm && (
        <SelectedStormRightDrawer
          storm={selectedStorm}
          predictions={predictionsByStorm[selectedStorm.id]}
          loadingPredictions={loadingPredictions}
          onClose={() => setSelectedStormId(null)}
          onFocus={handleFocusStorm}
        />
      )}
    </>
  );
};

export default ActiveCycloneLayer;
