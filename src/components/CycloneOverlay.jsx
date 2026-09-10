import { useEffect, useRef } from 'react';

/**
 * CycloneOverlay
 *
 * Geographically anchors the active cyclone, past track, forecast track,
 * and cone of uncertainty directly onto the Leaflet/Windy coordinate space.
 *
 * Supports both:
 * - pastTrack: [ { latitude, longitude, timestamp } ]
 * - forecastTrack: [ { latitude, longitude, timestamp } ]
 * - cone: [ { latitude, longitude } ] or [ [lat, lon], ... ]
 *
 * All positions are real geographic lat/lon points that automatically transform
 * and update during user pan, zoom, and window resize.
 */
const CycloneOverlay = ({
  map = null,
  cyclone = null,
  aiPrediction = null,
  onSelectCyclone = null,
  visible = true,
}) => {
  const layerGroupRef = useRef(null);

  useEffect(() => {
    // Requires an initialized Leaflet map instance and valid coordinates
    if (
      !map ||
      !cyclone ||
      !visible ||
      typeof cyclone.latitude !== 'number' ||
      typeof cyclone.longitude !== 'number'
    ) {
      return;
    }

    const L = window.L;
    if (!L) return;

    // Create or clear layer group
    if (layerGroupRef.current) {
      layerGroupRef.current.clearLayers();
    } else {
      layerGroupRef.current = L.layerGroup().addTo(map);
    }

    const layerGroup = layerGroupRef.current;

    try {
      // Helper to extract and validate [lat, lon] within physical geographic limits
      const extractCoords = (pt) => {
        if (!pt) return null;
        if (Array.isArray(pt) && pt.length >= 2) {
          const lat = pt[0];
          const lon = pt[1];
          if (typeof lat === 'number' && typeof lon === 'number' && lat >= -90 && lat <= 90 && lon >= -180 && lon <= 180) {
            return [lat, lon];
          }
          return null;
        }
        const lat = pt.latitude ?? pt.lat;
        const lon = pt.longitude ?? pt.lon;
        if (typeof lat === 'number' && typeof lon === 'number' && lat >= -90 && lat <= 90 && lon >= -180 && lon <= 180) {
          return [lat, lon];
        }
        return null;
      };

      // ── 1. Cone of Uncertainty (Translucent Polygon) ──
      const rawCone = cyclone.cone || [];
      if (Array.isArray(rawCone) && rawCone.length >= 3) {
        const conePolygonPoints = rawCone.map(extractCoords).filter(Boolean);
        if (conePolygonPoints.length >= 3) {
          const conePolygon = L.polygon(conePolygonPoints, {
            color: '#ef4444',
            weight: 1.5,
            dashArray: '4, 4',
            fillColor: '#ef4444',
            fillOpacity: 0.14,
            interactive: false,
          });
          layerGroup.addLayer(conePolygon);
        }
      }

      // ── 2. Past Observed Track (SOLID LINE with Waypoint Dots) ──
      const rawPast = cyclone.pastTrack || cyclone.track || [];
      if (Array.isArray(rawPast) && rawPast.length >= 2) {
        const pastPoints = rawPast.map(extractCoords).filter(Boolean);

        if (pastPoints.length >= 2) {
          // Solid path representing recorded trajectory
          const pastLine = L.polyline(pastPoints, {
            color: '#041b39',
            weight: 3.5,
            opacity: 0.9,
            dashArray: null, // STRICTLY SOLID LINE
            interactive: false,
          });
          layerGroup.addLayer(pastLine);

          // Solid past observation dots
          rawPast.forEach((pt) => {
            const coords = extractCoords(pt);
            if (!coords) return;

            const dot = L.circleMarker(coords, {
              radius: 4.5,
              fillColor: '#041b39',
              color: '#ffffff',
              weight: 2,
              fillOpacity: 1,
              interactive: true,
            });

            const timeLabel = pt.timestamp || pt.time;
            if (timeLabel) {
              dot.bindTooltip(`Observed: ${timeLabel}`, {
                direction: 'top',
                offset: [0, -6],
                className: 'leaflet-cyclone-tooltip',
              });
            }

            layerGroup.addLayer(dot);
          });
        }
      }

      // ── 3. Agency Meteorological Forecast Track (DASHED RED LINE) ──
      const rawForecast = cyclone.forecastTrack || [];
      if (Array.isArray(rawForecast) && rawForecast.length >= 2) {
        const forecastPoints = rawForecast.map(extractCoords).filter(Boolean);

        if (forecastPoints.length >= 2) {
          const forecastLine = L.polyline(forecastPoints, {
            color: '#dc2626',
            weight: 2.5,
            opacity: 0.85,
            dashArray: '6, 6', // STRICTLY DASHED LINE
            interactive: false,
          });
          layerGroup.addLayer(forecastLine);

          // Forecast waypoints
          rawForecast.forEach((pt, idx) => {
            if (idx === 0) return; // Skip center anchor
            const coords = extractCoords(pt);
            if (!coords) return;

            const fDot = L.circleMarker(coords, {
              radius: 4.5,
              fillColor: '#dc2626',
              color: '#ffffff',
              weight: 1.5,
              fillOpacity: 0.85,
              interactive: true,
            });

            const timeLabel = pt.timestamp || pt.time;
            if (timeLabel) {
              fDot.bindTooltip(`Agency Forecast: ${timeLabel}`, {
                direction: 'top',
                offset: [0, -6],
                className: 'leaflet-cyclone-tooltip',
              });
            }

            layerGroup.addLayer(fDot);
          });
        }
      }

      // ── 4. AI PREDICTED TRACK (DASHED PURPLE LINE — ONLY WHEN REAL MODEL IS TRAINED) ──
      if (aiPrediction && aiPrediction.available === true && Array.isArray(aiPrediction.predictions)) {
        // Validate each prediction point strictly: -90 <= lat <= 90, -180 <= lon <= 180
        const validAiPoints = [];
        aiPrediction.predictions.forEach((pt) => {
          const coords = extractCoords(pt);
          if (coords) {
            validAiPoints.push({
              coords,
              timestamp: pt.timestamp || '',
              windSpeed: pt.wind_speed ?? pt.windSpeed,
              pressure: pt.pressure,
            });
          }
        });

        // Only draw if at least 2 valid coordinates exist
        if (validAiPoints.length >= 2) {
          const latLngList = validAiPoints.map((p) => p.coords);

          // Distinct dashed purple line for real AI ML predictions
          const aiPolyline = L.polyline(latLngList, {
            color: '#a855f7',
            weight: 3,
            opacity: 0.9,
            dashArray: '8, 6', // DISTINCT DASHED STYLE
            interactive: false,
          });
          layerGroup.addLayer(aiPolyline);

          // AI Prediction waypoints with model details
          validAiPoints.forEach((pt) => {
            const aiDot = L.circleMarker(pt.coords, {
              radius: 5,
              fillColor: '#a855f7',
              color: '#ffffff',
              weight: 2,
              fillOpacity: 1,
              interactive: true,
            });

            let tooltipText = `AI Predicted: ${pt.timestamp}`;
            if (pt.windSpeed != null) tooltipText += ` | Wind: ${pt.windSpeed} km/h`;
            if (pt.pressure != null) tooltipText += ` | Pressure: ${pt.pressure} hPa`;

            aiDot.bindTooltip(tooltipText, {
              direction: 'top',
              offset: [0, -6],
              className: 'leaflet-cyclone-tooltip',
            });

            layerGroup.addLayer(aiDot);
          });
        }
      }

      // ── 5. Current Position (High-Visibility Cyclone Center Marker) ──
      const centerDivIcon = L.divIcon({
        className: 'cyclone-geographical-anchor',
        html: `
          <div class="flex flex-col items-center cursor-pointer group pointer-events-auto" style="transform: translate(-50%, -50%);">
            <div class="relative w-12 h-12 flex items-center justify-center cyclone-marker transition-transform hover:scale-110">
              <span class="material-symbols-outlined text-error text-[42px] animate-spin-slow drop-shadow-md">cyclone</span>
            </div>
            <div class="bg-surface px-2.5 py-0.5 border border-outline-variant rounded shadow-md whitespace-nowrap mt-1 flex items-center gap-1.5">
              <span class="w-2 h-2 rounded-full bg-error animate-pulse"></span>
              <span class="text-label-bold font-label-bold text-on-surface text-xs tracking-wider uppercase">${cyclone.name || 'ACTIVE SYSTEM'}</span>
            </div>
          </div>
        `,
        iconSize: [0, 0],
        iconAnchor: [0, 0],
      });

      const centerMarker = L.marker([cyclone.latitude, cyclone.longitude], {
        icon: centerDivIcon,
        zIndexOffset: 1200,
      });

      centerMarker.on('click', () => {
        try {
          map.panTo([cyclone.latitude, cyclone.longitude], { animate: true, duration: 0.6 });
        } catch (_) {}

        if (onSelectCyclone) {
          onSelectCyclone(cyclone);
        }
      });

      layerGroup.addLayer(centerMarker);
    } catch (err) {
      console.warn('CycloneOverlay render exception:', err);
    }

    return () => {
      if (layerGroupRef.current) {
        layerGroupRef.current.clearLayers();
      }
    };
  }, [map, cyclone, aiPrediction, visible, onSelectCyclone]);


  // Clean up layer group on unmount
  useEffect(() => {
    return () => {
      if (layerGroupRef.current && map) {
        try {
          map.removeLayer(layerGroupRef.current);
        } catch (_) {}
        layerGroupRef.current = null;
      }
    };
  }, [map]);

  // Fallback HUD pill if Windy is in embed iframe mode (no Leaflet map object exposed)
  if (!map && cyclone && visible) {
    return (
      <div className="absolute top-16 left-4 z-20 bg-surface/95 backdrop-blur-md border border-outline-variant rounded-lg p-3 shadow-lg flex items-center gap-3 max-w-sm">
        <div className="w-10 h-10 flex items-center justify-center cyclone-marker shrink-0">
          <span className="material-symbols-outlined text-error text-[32px] animate-spin-slow">cyclone</span>
        </div>
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <span className="text-label-bold font-label-bold text-on-surface truncate">{cyclone.name}</span>
            <span className="text-[10px] font-label-mono bg-error-container text-on-error-container border border-error px-1.5 py-0.5 rounded uppercase">
              {cyclone.category || 'Monitored'}
            </span>
          </div>
          <p className="text-label-mono font-label-mono text-xs text-on-surface-variant truncate">
            {cyclone.latitude}°N, {cyclone.longitude}°E
          </p>
        </div>
        <button
          onClick={() => onSelectCyclone && onSelectCyclone(cyclone)}
          className="bg-primary-container text-on-primary px-3 py-1.5 rounded text-xs text-label-bold font-label-bold hover:opacity-90 transition-opacity whitespace-nowrap"
        >
          Details
        </button>
      </div>
    );
  }

  return null;
};

export default CycloneOverlay;
