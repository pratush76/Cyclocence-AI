import { useEffect, useRef, useCallback } from 'react';

/**
 * CameraLayer
 *
 * Renders real geographic live camera markers & clusters onto Leaflet / Windy map.
 * Markers remain strictly locked to geographic coordinates during pan and zoom.
 *
 * Features:
 * 1. Exact coordinate positioning (camera.latitude, camera.longitude) with -90..90 and -180..180 bounds validation.
 * 2. Visual design: 📷 circular badge with status indicator dot (🟢 LIVE, 🟡 LATEST IMAGE, ⚫ OFFLINE).
 * 3. Dynamic pixel-distance clustering when zoomed out to prevent icon overlap.
 * 4. Cluster click: automatically fits bounds to zoom in and expand individual cameras.
 * 5. High z-index overlay (1500+) so markers stay cleanly above Windy canvas.
 */
const CameraLayer = ({
  map = null,
  cameras = [],
  visible = true,
  onSelectCamera = null,
  selectedCamera = null,
}) => {
  const layerGroupRef = useRef(null);

  // Cluster & render markers onto the Leaflet map instance
  const renderMarkers = useCallback(() => {
    if (!map || !visible) {
      if (layerGroupRef.current) {
        layerGroupRef.current.clearLayers();
      }
      return;
    }

    const L = window.L;
    if (!L) return;

    // Ensure dedicated Leaflet cameraPane exists above Windy weather canvas
    try {
      if (!map.getPane('cameraPane')) {
        const pane = map.createPane('cameraPane');
        pane.style.zIndex = '650';
      }
    } catch (_) {}

    if (!layerGroupRef.current) {
      layerGroupRef.current = L.layerGroup().addTo(map);
    } else {
      layerGroupRef.current.clearLayers();
    }

    const layerGroup = layerGroupRef.current;

    // Filter cameras with strict finite numeric coordinate validation
    const validCameras = (Array.isArray(cameras) ? cameras : [])
      .filter((cam) => {
        const lat = Number(cam.latitude ?? cam.lat);
        const lon = Number(cam.longitude ?? cam.lon ?? cam.lng);
        return (
          Number.isFinite(lat) &&
          Number.isFinite(lon) &&
          lat >= -90 &&
          lat <= 90 &&
          lon >= -180 &&
          lon <= 180
        );
      })
      .map((cam) => ({
        ...cam,
        latitude: Number(cam.latitude ?? cam.lat),
        longitude: Number(cam.longitude ?? cam.lon ?? cam.lng),
      }));

    // Exact requested diagnostic logging
    console.log('[CAMERA LAYER] CAMERALAYER CAMERAS PROP:', (cameras || []).length);
    if ((cameras || []).length > 0) {
      console.log('[CAMERA LAYER] FIRST CAMERA:', cameras[0]?.name || cameras[0]?.id);
      console.log('[CAMERA LAYER] FIRST CAMERA LATITUDE:', cameras[0]?.latitude);
      console.log('[CAMERA LAYER] FIRST CAMERA LONGITUDE:', cameras[0]?.longitude);
    }
    console.log('[CAMERA LAYER] VALID CAMERA COUNT:', validCameras.length);

    if (validCameras.length === 0) {
      console.log('[CAMERA LAYER] MARKERS CREATED: 0');
      console.log('[CAMERA LAYER] CAMERA LAYER CHILD COUNT: 0');
      console.log('[CAMERA LAYER] MAP HAS CAMERA LAYER:', map.hasLayer(layerGroup));
      return;
    }

    // Cluster cameras based on pixel distance at the current zoom level
    const currentZoom = map.getZoom();
    const clusterRadiusPx = currentZoom >= 8 ? 20 : 42; // Tighter clustering when zoomed in
    const clusters = [];

    validCameras.forEach((cam) => {
      const lat = cam.latitude;
      const lon = cam.longitude;
      let pt = null;
      try {
        pt = map.latLngToLayerPoint([lat, lon]);
      } catch (_) {
        pt = null;
      }

      if (!pt) {
        clusters.push({
          cameras: [cam],
          centroidLat: lat,
          centroidLon: lon,
          point: null,
        });
        return;
      }

      // Check if camera can be merged into an existing cluster
      let merged = false;
      for (const cl of clusters) {
        if (!cl.point) continue;
        const dx = cl.point.x - pt.x;
        const dy = cl.point.y - pt.y;
        const dist = Math.sqrt(dx * dx + dy * dy);

        if (dist <= clusterRadiusPx) {
          cl.cameras.push(cam);
          // Update cluster centroid and center point
          const n = cl.cameras.length;
          cl.centroidLat = cl.cameras.reduce((sum, c) => sum + c.latitude, 0) / n;
          cl.centroidLon = cl.cameras.reduce((sum, c) => sum + c.longitude, 0) / n;
          cl.point = map.latLngToLayerPoint([cl.centroidLat, cl.centroidLon]);
          merged = true;
          break;
        }
      }

      if (!merged) {
        clusters.push({
          cameras: [cam],
          centroidLat: lat,
          centroidLon: lon,
          point: pt,
        });
      }
    });

    console.log('[CAMERA LAYER] markers added:', clusters.length);

    // Render clusters and individual markers
    clusters.forEach((cluster) => {
      const isCluster = cluster.cameras.length > 1;

      if (isCluster) {
        // ── Render Cluster Marker ──
        const count = cluster.cameras.length;
        const hasLive = cluster.cameras.some((c) => c.status === 'live');
        const liveCount = cluster.cameras.filter((c) => c.status === 'live').length;
        const latestCount = count - liveCount;

        const clusterTheme = hasLive
          ? { border: '#22c55e', text: '#4ade80', glow: 'rgba(34, 197, 94, 0.45)' }
          : { border: '#f59e0b', text: '#fbbf24', glow: 'rgba(245, 158, 11, 0.45)' };

        const clusterHtml = `
          <div style="position: relative; display: flex; align-items: center; justify-content: center; cursor: pointer; pointer-events: auto; user-select: none;">
            ${
              hasLive
                ? `<div style="position: absolute; inset: -4px; border-radius: 9999px; background: ${clusterTheme.glow}; animation: ping 2s cubic-bezier(0, 0, 0.2, 1) infinite;"></div>`
                : ''
            }
            <div style="
              position: relative;
              min-width: 40px;
              height: 36px;
              padding: 0 8px;
              border-radius: 18px;
              background: #09121f;
              border: 2px solid ${clusterTheme.border};
              box-shadow: 0 4px 14px rgba(0, 0, 0, 0.8), 0 0 10px ${clusterTheme.glow};
              display: flex;
              align-items: center;
              justify-content: center;
              gap: 4px;
              transition: transform 0.15s ease;
            ">
              <span style="font-size: 14px; line-height: 1;">📷</span>
              <span style="font-size: 12px; font-weight: 800; font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; color: ${clusterTheme.text};">
                ${count}
              </span>
            </div>
          </div>
        `;

        const clusterDivIcon = L.divIcon({
          className: 'camera-custom-div-icon !bg-transparent !border-0 !p-0',
          html: clusterHtml,
          iconSize: [44, 36],
          iconAnchor: [22, 18],
        });

        const clusterMarker = L.marker([cluster.centroidLat, cluster.centroidLon], {
          icon: clusterDivIcon,
          pane: 'cameraPane',
          zIndexOffset: 1400,
        });

        // Hover tooltip for cluster
        const tooltipHtml = `
          <div style="font-family: system-ui, sans-serif; font-size: 11px; padding: 2px 4px;">
            <div style="font-weight: 700; color: #f8fafc; margin-bottom: 2px;">📷 ${count} Cameras in this area</div>
            <div style="display: flex; align-items: center; gap: 8px; font-size: 10px; color: #cbd5e1;">
              ${liveCount > 0 ? `<span style="color: #4ade80; font-weight: 600;">● ${liveCount} Live</span>` : ''}
              ${latestCount > 0 ? `<span style="color: #fbbf24;">● ${latestCount} Latest Image</span>` : ''}
            </div>
            <div style="margin-top: 4px; font-size: 9px; color: #94a3b8; font-style: italic;">Click to zoom into cameras</div>
          </div>
        `;

        clusterMarker.bindTooltip(tooltipHtml, {
          direction: 'top',
          offset: [0, -14],
          opacity: 0.96,
          className: 'leaflet-camera-tooltip',
        });

        // Clicking a cluster zooms into the group bounds
        clusterMarker.on('click', () => {
          try {
            const bounds = L.latLngBounds(cluster.cameras.map((c) => [c.latitude, c.longitude]));
            map.fitBounds(bounds, {
              padding: [60, 60],
              maxZoom: Math.min(map.getZoom() + 3, 14),
              animate: true,
            });
          } catch (err) {
            console.warn('[CameraLayer] Cluster zoom error:', err);
          }
        });

        layerGroup.addLayer(clusterMarker);
      } else {
        // ── Render Individual Camera Marker ──
        const cam = cluster.cameras[0];
        const lat = cam.latitude;
        const lon = cam.longitude;
        const isSelected = selectedCamera && selectedCamera.id === cam.id;
        const isLive = cam.status === 'live';

        let statusColor = '#f59e0b'; // Amber for latest image
        let statusLabel = 'Latest Image';

        if (isLive) {
          statusColor = '#22c55e'; // Green for Live
          statusLabel = 'LIVE';
        } else if (cam.status === 'offline' || cam.status === 'unavailable') {
          statusColor = '#64748b'; // Gray for offline
          statusLabel = 'Offline';
        }

        const markerHtml = `
          <div style="position: relative; width: 34px; height: 34px; display: flex; align-items: center; justify-content: center; cursor: pointer; pointer-events: auto; user-select: none;">
            ${
              isLive
                ? `<div style="position: absolute; inset: -2px; border-radius: 9999px; background: rgba(34, 197, 94, 0.4); animation: ping 1.8s cubic-bezier(0, 0, 0.2, 1) infinite;"></div>`
                : ''
            }
            <div style="
              position: relative;
              width: 32px;
              height: 32px;
              border-radius: 50%;
              background: #09121f;
              border: 2px solid ${isSelected ? '#38bdf8' : statusColor};
              box-shadow: 0 4px 12px rgba(0, 0, 0, 0.8), 0 0 ${isSelected ? '10px #38bdf8' : '6px ' + statusColor};
              display: flex;
              align-items: center;
              justify-content: center;
              transform: ${isSelected ? 'scale(1.2)' : 'scale(1)'};
              transition: transform 0.15s ease;
            ">
              <span style="font-size: 15px; line-height: 1;">📷</span>
              <span style="
                position: absolute;
                top: -1px;
                right: -1px;
                width: 9px;
                height: 9px;
                border-radius: 50%;
                background: ${statusColor};
                border: 1.5px solid #ffffff;
                box-shadow: 0 1px 3px rgba(0,0,0,0.6);
              "></span>
            </div>
          </div>
        `;

        const divIcon = L.divIcon({
          className: 'camera-custom-div-icon !bg-transparent !border-0 !p-0',
          html: markerHtml,
          iconSize: [34, 34],
          iconAnchor: [17, 17],
        });

        const marker = L.marker([lat, lon], {
          icon: divIcon,
          pane: 'cameraPane',
          zIndexOffset: isSelected ? 2500 : 1500,
        });

        // Professional tooltip
        const statusBadge = isLive
          ? `<span style="color:#4ade80;font-weight:700;">🟢 LIVE</span>`
          : `<span style="color:#fbbf24;font-weight:600;">🟡 ${statusLabel}</span>`;

        const tooltipContent = `
          <div style="font-family: system-ui, sans-serif; font-size: 11px; padding: 2px 4px; min-width: 140px;">
            <div style="font-weight: 700; color: #f8fafc; line-height: 1.3;">${cam.name || 'Weather Camera'}</div>
            <div style="display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-top: 4px; font-size: 10px;">
              <span style="text-transform: uppercase; font-family: ui-monospace, monospace; background: #1e293b; color: #94a3b8; padding: 1px 4px; border-radius: 3px; border: 1px solid #334155;">
                ${cam.provider || 'Windy'}
              </span>
              <span>${statusBadge}</span>
            </div>
            ${
              cam.city || cam.country
                ? `<div style="margin-top: 3px; font-size: 10px; color: #94a3b8;">📍 ${[cam.city, cam.country].filter(Boolean).join(', ')}</div>`
                : ''
            }
            ${
              cam.distance_km != null
                ? `<div style="margin-top: 2px; font-size: 10px; color: #38bdf8; font-weight: 600;">📏 ${cam.distance_km} km away</div>`
                : ''
            }
          </div>
        `;

        marker.bindTooltip(tooltipContent, {
          direction: 'top',
          offset: [0, -14],
          opacity: 0.96,
          className: 'leaflet-camera-tooltip',
        });

        marker.on('click', () => {
          try {
            map.panTo([lat, lon], { animate: true, duration: 0.5 });
          } catch (_) {}
          if (onSelectCamera) {
            onSelectCamera(cam);
          }
        });

        layerGroup.addLayer(marker);
      }
    });

    console.log('[CAMERA LAYER] MARKERS CREATED:', clusters.length);
    console.log('[CAMERA LAYER] CAMERA LAYER CHILD COUNT:', layerGroup.getLayers().length);
    console.log('[CAMERA LAYER] MAP HAS CAMERA LAYER:', map.hasLayer(layerGroup));
    console.log('[CAMERA LAYER] VISIBLE CAMERA MARKERS:', layerGroup.getLayers().length);
  }, [map, cameras, visible, onSelectCamera, selectedCamera]);

  // Initial and reactive render on camera / map state change
  useEffect(() => {
    renderMarkers();
  }, [renderMarkers]);

  // Re-cluster on map zoom and pan events
  useEffect(() => {
    if (!map) return;

    const handleMapMovement = () => {
      renderMarkers();
    };

    map.on('zoomend', handleMapMovement);
    map.on('moveend', handleMapMovement);

    return () => {
      map.off('zoomend', handleMapMovement);
      map.off('moveend', handleMapMovement);
    };
  }, [map, renderMarkers]);

  // Cleanup on unmount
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

  return null;
};

export default CameraLayer;
