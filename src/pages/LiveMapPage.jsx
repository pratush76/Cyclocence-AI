import { useState, useRef, useEffect, useCallback } from 'react';
import WindyMap from '../components/WindyMap';
import CameraLayer from '../components/CameraLayer';
import CameraViewer from '../components/CameraViewer';
import WeatherLayerControl from '../components/WeatherLayerControl';
import WeatherLegend from '../components/WeatherLegend';
import WindyForecastTimeline from '../components/WindyForecastTimeline';
import LocationWeatherPanel from '../components/LocationWeatherPanel';
import WeatherForecastPanel from '../components/WeatherForecastPanel';
import DataVerificationModal from '../components/DataVerificationModal';
import MetDataInventoryPanel from '../components/MetDataInventoryPanel';
import HistoricalModelTracksControl from '../components/HistoricalModelTracksControl';
import ActiveCycloneLayer from '../components/map/ActiveCycloneLayer';
import CycloneWindLegend from '../components/CycloneWindLegend';
import { getCameras, getCameraProviders } from '../services/api';

// ── Overlay level type constants (must match WeatherLayerControl) ─────────────
const PRESSURE_LEVEL_OVERLAYS = new Set([
  'wind', 'gust', 'temp', 'dewpoint', 'humidity', 'rh',
]);

const MARINE_OVERLAYS = new Set(['waves', 'swell1', 'swell2', 'swell3', 'wwave', 'cosc']);

/**
 * Returns true if the overlay supports atmospheric pressure levels.
 * Surface-only, marine, and MSLP overlays return false.
 */
function overlaySupportsLevels(overlayKey) {
  return PRESSURE_LEVEL_OVERLAYS.has(overlayKey);
}

/**
 * LiveMapPage — Cyclone AI Real Live Meteorological Map Capabilities (Step 1)
 *
 * Map Visualization Engine: Official Windy Map Forecast API
 * Meteorological Overlays & Levels: Dynamically resolved from `windyAPI.store.getAllowed(...)`
 * Native Meteorological Picker: Official Windy forecast picker on map click
 * Forecast Timeline: Official Windy forecast timestamps
 * Coastal Cameras: Real global webcam network (Windy webcams, Mapillary, YouTube)
 */
const LiveMapPage = () => {
  // Fullscreen
  const [isFullscreen, setIsFullscreen] = useState(false);
  const mapContainerRef = useRef(null);

  // Map & API instances
  const [leafletMap, setLeafletMap] = useState(null);
  const [windyAPI, setWindyAPI] = useState(null);

  // Windy runtime capabilities
  const [allowedOverlays, setAllowedOverlays] = useState([]);
  const [allowedLevels, setAllowedLevels] = useState(['surface']);
  const [activeLayer, setActiveLayer] = useState('wind');
  const [activeLevel, setActiveLevel] = useState('surface');
  const [timestamps, setTimestamps] = useState([]);
  const [activeTimestamp, setActiveTimestamp] = useState(null);

  // Selected Location & Inspectors
  const [selectedLocation, setSelectedLocation] = useState({ lat: 19.076, lon: 72.8777 });
  const [weatherData, setWeatherData] = useState(null);
  const [showLocationPanel, setShowLocationPanel] = useState(false);
  const [showDataModal, setShowDataModal] = useState(false);
  const [showMetInventory, setShowMetInventory] = useState(false);
  const [showBottomForecast, setShowBottomForecast] = useState(false);
  const [activeCyclones, setActiveCyclones] = useState([]);

  // Cameras
  const [showCameras, setShowCameras] = useState(false);
  const [cameras, setCameras] = useState([]);
  const [selectedCamera, setSelectedCamera] = useState(null);
  const [camerasLoading, setCamerasLoading] = useState(false);
  const [cameraProvider, setCameraProvider] = useState('all');
  const [cameraStatus, setCameraStatus] = useState('all');
  const [providersStatus, setProvidersStatus] = useState({
    windy: false,
    mapillary: false,
    youtube: false,
    windy_configured: false,
  });

  const debounceTimerRef = useRef(null);

  // ── Fullscreen Toggle ──
  const handleToggleFullscreen = useCallback(() => {
    if (!isFullscreen) {
      if (mapContainerRef.current?.requestFullscreen) {
        mapContainerRef.current.requestFullscreen().catch(() => setIsFullscreen(true));
      } else {
        setIsFullscreen(true);
      }
    } else {
      if (document.fullscreenElement) {
        document.exitFullscreen().catch(() => {});
      }
      setIsFullscreen(false);
    }
  }, [isFullscreen]);

  useEffect(() => {
    const onFullscreenChange = () => setIsFullscreen(Boolean(document.fullscreenElement));
    document.addEventListener('fullscreenchange', onFullscreenChange);
    return () => document.removeEventListener('fullscreenchange', onFullscreenChange);
  }, []);

  useEffect(() => {
    if (leafletMap) {
      const t1 = setTimeout(() => {
        try {
          leafletMap.invalidateSize();
        } catch (_) {}
      }, 100);
      const t2 = setTimeout(() => {
        try {
          leafletMap.invalidateSize();
        } catch (_) {}
      }, 350);
      return () => {
        clearTimeout(t1);
        clearTimeout(t2);
      };
    }
  }, [isFullscreen, leafletMap]);

  // ── Check Camera Providers ──
  useEffect(() => {
    let isCancelled = false;
    const checkProviders = async () => {
      try {
        const status = await getCameraProviders();
        if (!isCancelled && status) {
          setProvidersStatus((prev) => ({ ...prev, ...status }));
        }
      } catch (_) {}
    };
    checkProviders();
    return () => {
      isCancelled = true;
    };
  }, []);

  // ── Camera Viewport Loader ──
  const fetchViewportCameras = useCallback(async () => {
    if (!leafletMap) return;
    setCamerasLoading(true);
    try {
      const bounds = leafletMap.getBounds();
      const north = Math.min(Math.max(bounds.getNorth(), -89.9), 89.9);
      const south = Math.min(Math.max(bounds.getSouth(), -89.9), 89.9);
      let east = bounds.getEast();
      let west = bounds.getWest();
      if (east - west >= 360) {
        east = 180.0;
        west = -180.0;
      } else {
        const wrapLon = (l) => ((((l + 180) % 360) + 360) % 360) - 180;
        east = Math.min(180.0, Math.max(-180.0, wrapLon(east)));
        west = Math.min(180.0, Math.max(-180.0, wrapLon(west)));
        if (west > east) {
          west = -180.0;
          east = 180.0;
        }
      }
      const bboxStr = `${north.toFixed(4)},${east.toFixed(4)},${south.toFixed(4)},${west.toFixed(4)}`;
      const res = await getCameras({
        bbox: bboxStr,
        provider: cameraProvider !== 'all' ? cameraProvider : null,
        status: cameraStatus !== 'all' ? cameraStatus : null,
        limit: 60,
      });

      if (res && Array.isArray(res.cameras)) setCameras(res.cameras);
      if (res?.providers_status) {
        setProvidersStatus((prev) => ({ ...prev, ...res.providers_status }));
      }
    } catch (err) {
      console.error('[CAMERA] API error:', err.message);
    } finally {
      setCamerasLoading(false);
    }
  }, [leafletMap, cameraProvider, cameraStatus]);

  useEffect(() => {
    if (!showCameras || !leafletMap) {
      setCameras([]);
      setSelectedCamera(null);
      return;
    }
    fetchViewportCameras();
    const handleMapChange = () => {
      if (debounceTimerRef.current) clearTimeout(debounceTimerRef.current);
      debounceTimerRef.current = setTimeout(() => fetchViewportCameras(), 400);
    };
    leafletMap.on('moveend', handleMapChange);
    leafletMap.on('zoomend', handleMapChange);
    return () => {
      if (debounceTimerRef.current) clearTimeout(debounceTimerRef.current);
      leafletMap.off('moveend', handleMapChange);
      leafletMap.off('zoomend', handleMapChange);
    };
  }, [showCameras, leafletMap, fetchViewportCameras]);

  // ── Windy Map Ready Callback ──
  const handleWindyMapReady = useCallback((map, api) => {
    setLeafletMap(map);
    setWindyAPI(api);
  }, []);

  // ── Runtime Capabilities Callback ──
  const handleCapabilitiesChange = useCallback((caps) => {
    if (!caps) return;
    if (Array.isArray(caps.allowedOverlays) && caps.allowedOverlays.length > 0) {
      setAllowedOverlays(caps.allowedOverlays);
    }
    if (Array.isArray(caps.allowedLevels) && caps.allowedLevels.length > 0) {
      setAllowedLevels(caps.allowedLevels);
    }
    if (caps.activeOverlay) {
      setActiveLayer(caps.activeOverlay);
    }
    if (caps.activeLevel) {
      setActiveLevel(caps.activeLevel);
    }
    if (Array.isArray(caps.timestamps) && caps.timestamps.length > 0) {
      setTimestamps(caps.timestamps);
    }
    if (typeof caps.activeTimestamp === 'number') {
      setActiveTimestamp(caps.activeTimestamp);
    }
  }, []);

  // ── Weather Layer Selector Callback ──
  const handleLayerChange = useCallback(
    (layerId) => {
      setActiveLayer(layerId);

      // Auto-reset level to 'surface' when switching to an overlay that
      // does not support atmospheric pressure levels.
      // This prevents a silent failure in windyAPI.store.set('level', ...)
      const targetOverlay = layerId === 'marine' ? 'waves' : layerId;
      if (!overlaySupportsLevels(targetOverlay)) {
        setActiveLevel('surface');
        if (windyAPI && windyAPI.store) {
          try { windyAPI.store.set('level', 'surface'); } catch (_) {}
        }
      }

      if (windyAPI && windyAPI.store) {
        try {
          windyAPI.store.set('overlay', targetOverlay);
        } catch (err) {
          console.warn('[Windy] Overlay change notice:', err.message);
        }
      }
    },
    [windyAPI]
  );

  // ── Altitude Level Selector Callback ──
  const handleLevelChange = useCallback(
    (levelKey) => {
      setActiveLevel(levelKey);
      if (windyAPI && windyAPI.store) {
        try {
          windyAPI.store.set('level', levelKey);
        } catch (err) {
          console.warn('Windy level change notice:', err);
        }
      }
    },
    [windyAPI]
  );

  // ── Timestamp Selector Callback ──
  const handleTimestampChange = useCallback(
    (ts) => {
      setActiveTimestamp(ts);
      if (windyAPI && windyAPI.store) {
        try {
          windyAPI.store.set('timestamp', ts);
        } catch (err) {
          console.warn('Windy timestamp change notice:', err);
        }
      }
    },
    [windyAPI]
  );

  // ── Location Picker Callback from Map Click ──
  const handlePickerData = useCallback((data) => {
    if (data && typeof data.lat === 'number' && typeof data.lon === 'number') {
      setSelectedLocation({ lat: data.lat, lon: data.lon });
    }
  }, []);

  const handleSelectCamera = useCallback((cam) => setSelectedCamera(cam), []);

  const handleWeatherData = useCallback((data) => {
    setWeatherData(data);
  }, []);

  return (
    <div
      ref={mapContainerRef}
      className={`w-full h-full relative overflow-hidden flex flex-col bg-slate-950 font-sans ${
        isFullscreen ? 'fixed inset-0 z-50 w-screen h-screen' : 'flex-1'
      }`}
    >
      <main className="flex-1 w-full h-full relative overflow-hidden">
        {/* 1. Official Windy Map Forecast API Engine */}
        <WindyMap
          initialLat={selectedLocation.lat}
          initialLon={selectedLocation.lon}
          initialZoom={5}
          activeLayer={activeLayer}
          activeLevel={activeLevel}
          activeTimestamp={activeTimestamp}
          onMapReady={handleWindyMapReady}
          onCapabilitiesChange={handleCapabilitiesChange}
          onOverlayChange={(ov) => setActiveLayer(ov)}
          onLevelChange={(lvl) => setActiveLevel(lvl)}
          onTimestampChange={(ts) => setActiveTimestamp(ts)}
          onPickerData={handlePickerData}
        />

        {/* 2. Coastal Camera Network (Attached to Map) */}
        <CameraLayer
          map={leafletMap}
          cameras={cameras}
          visible={showCameras}
          onSelectCamera={handleSelectCamera}
          selectedCamera={selectedCamera}
        />

        {/* 2.4 Real-Time Operational Active Cyclone Layer (Global Agencies + ML Forecasts) */}
        <ActiveCycloneLayer
          leafletMap={leafletMap}
          defaultEnabled={true}
          onFocusLocation={(loc) => {
            setSelectedLocation(loc);
          }}
          onCyclonesChange={setActiveCyclones}
        />

        {/* 2.5 Historical Offline Model Track Evaluation Layer */}
        <HistoricalModelTracksControl leafletMap={leafletMap} />

        {/* 3. Selected Location Weather Inspector Panel */}
        <LocationWeatherPanel
          location={selectedLocation}
          isOpen={showLocationPanel}
          onClose={() => setShowLocationPanel(false)}
        />

        {/* 4. Data Sources & Provenance Verification Modal */}
        <DataVerificationModal
          weatherData={weatherData}
          selectedLocation={selectedLocation}
          isOpen={showDataModal}
          onClose={() => setShowDataModal(false)}
        />

        {/* 5. Meteorological Data Inventory Diagnostic Panel */}
        <MetDataInventoryPanel
          isOpen={showMetInventory}
          onClose={() => setShowMetInventory(false)}
          windyAPI={windyAPI}
          allowedOverlays={allowedOverlays}
          allowedLevels={allowedLevels}
          activeLayer={activeLayer}
          activeLevel={activeLevel}
          activeTimestamp={activeTimestamp}
          weatherData={weatherData}
          selectedLocation={selectedLocation}
        />

        {/* ── Top-Left: Workstation Status & Action Controls ── */}
        <div className="absolute top-3 left-3 z-20 flex flex-col gap-1.5 pointer-events-none">
          {/* Workstation Badge */}
          <div className="pointer-events-auto bg-slate-900/90 backdrop-blur-md border border-slate-700/80 rounded-lg px-3 py-2 shadow-lg flex items-center gap-2.5">
            <div className="flex items-center justify-center w-8 h-8 rounded-lg bg-gradient-to-br from-sky-600 to-cyan-500 text-white font-bold text-sm shadow-md">
              <span className="material-symbols-outlined text-[20px]">cyclone</span>
            </div>
            <div>
              <div className="flex items-center gap-1.5">
                <span className="text-sm font-extrabold text-white tracking-wide">CYCLONE AI</span>
                <span className="text-[9px] px-1.5 py-0.5 rounded-full bg-emerald-950 text-emerald-300 font-semibold border border-emerald-700/50">LIVE</span>
              </div>
              <div className="flex items-center gap-1.5 mt-0.5">
                <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse"></span>
                <span className="text-[10px] text-slate-400 font-medium">
                  Live Weather Intelligence
                </span>
              </div>
            </div>
          </div>

          {/* Quick Action Buttons */}
          <div className="flex items-center gap-1.5 flex-wrap">
            {/* Data Verification Button */}
            <button
              onClick={() => setShowDataModal(true)}
              className="pointer-events-auto px-2.5 py-1 rounded-md shadow flex items-center gap-1 text-xs font-medium backdrop-blur-md border bg-slate-900/90 text-sky-300 border-sky-600/40 hover:bg-slate-800 hover:text-white transition-colors cursor-pointer"
              title="Inspect real data sources, models, timestamps, and cache status"
            >
              <span className="material-symbols-outlined text-[15px] text-sky-400">verified</span>
              <span>DATA</span>
            </button>

            {/* Inspect Point Toggle */}
            <button
              onClick={() => setShowLocationPanel((prev) => !prev)}
              className={`pointer-events-auto px-2 py-1 rounded-md shadow flex items-center gap-1 text-xs font-medium backdrop-blur-md border transition-colors cursor-pointer ${
                showLocationPanel
                  ? 'bg-sky-600 text-white border-sky-400'
                  : 'bg-slate-900/90 text-slate-300 border-slate-700 hover:bg-slate-800 hover:text-white'
              }`}
              title="Inspect detailed point weather metrics"
            >
              <span className="material-symbols-outlined text-[15px] text-sky-400">pin_drop</span>
              <span>Point Inspector</span>
            </button>

            {/* Bottom Forecast Strip Toggle */}
            <button
              onClick={() => setShowBottomForecast((prev) => !prev)}
              className={`pointer-events-auto px-2 py-1 rounded-md shadow flex items-center gap-1 text-xs font-medium backdrop-blur-md border transition-colors cursor-pointer ${
                showBottomForecast
                  ? 'bg-sky-600 text-white border-sky-400'
                  : 'bg-slate-900/90 text-slate-300 border-slate-700 hover:bg-slate-800 hover:text-white'
              }`}
              title="Toggle Detailed Meteorological Forecast Timeline"
            >
              <span className="material-symbols-outlined text-[15px] text-sky-400">schedule</span>
              <span>Forecast Strip</span>
            </button>

            {/* Met Data Inventory Panel Toggle */}
            <button
              onClick={() => setShowMetInventory((prev) => !prev)}
              className={`pointer-events-auto px-2 py-1 rounded-md shadow flex items-center gap-1 text-xs font-medium backdrop-blur-md border transition-colors cursor-pointer ${
                showMetInventory
                  ? 'bg-emerald-700 text-white border-emerald-500'
                  : 'bg-slate-900/90 text-slate-300 border-slate-700 hover:bg-slate-800 hover:text-white'
              }`}
              title="Meteorological Data Inventory — capability report"
            >
              <span className="material-symbols-outlined text-[15px] text-emerald-400">dataset</span>
              <span className="hidden sm:inline">Met Inventory</span>
            </button>

            {/* Live Cameras Toggle */}
            <button
              onClick={() => setShowCameras((prev) => !prev)}
              className={`pointer-events-auto px-2.5 py-1 rounded-md shadow flex items-center gap-1.5 text-xs font-medium backdrop-blur-md border transition-colors cursor-pointer ${
                showCameras
                  ? 'bg-sky-600 text-white border-sky-400'
                  : 'bg-slate-900/90 text-slate-300 border-slate-700 hover:bg-slate-800 hover:text-white'
              }`}
              title={showCameras ? 'Hide Live Cameras' : 'Show Live Coastal Cameras'}
            >
              <span>📷</span>
              <span>Live Cameras</span>
              {showCameras && cameras.length > 0 && (
                <span className="bg-sky-800 text-sky-200 px-1 rounded-sm text-[10px] font-mono">
                  {cameras.length}
                </span>
              )}
            </button>
          </div>

          {/* Camera Controls Bar (when cameras active) */}
          {showCameras && (
            <div className="pointer-events-auto flex items-center gap-1.5 bg-slate-900/95 backdrop-blur-md border border-slate-700 px-2 py-1 rounded-md shadow-lg text-xs font-mono text-slate-300">
              {camerasLoading && (
                <div className="w-3 h-3 border-2 border-sky-400/30 border-t-sky-400 rounded-full animate-spin"></div>
              )}
              <select
                value={cameraProvider}
                onChange={(e) => setCameraProvider(e.target.value)}
                className="bg-slate-950 border border-slate-800 rounded px-1.5 py-0.5 text-[11px] text-slate-200 outline-none cursor-pointer"
              >
                <option value="all">All Providers</option>
                <option value="windy">
                  Windy Webcams ({providersStatus.windy || providersStatus.windy_configured ? 'Active' : 'Standby'})
                </option>
                <option value="mapillary">Mapillary ({providersStatus.mapillary ? 'Active' : 'Standby'})</option>
                <option value="youtube">YouTube ({providersStatus.youtube ? 'Active' : 'Standby'})</option>
              </select>
              <button
                onClick={() => fetchViewportCameras()}
                className="text-sky-400 hover:text-sky-300 p-0.5 rounded transition-colors cursor-pointer"
                title="Refresh cameras in viewport"
              >
                <span className={`material-symbols-outlined text-[15px] ${camerasLoading ? 'animate-spin' : ''}`}>
                  refresh
                </span>
              </button>
            </div>
          )}
        </div>

        {/* ── Top-Right: Fullscreen ── */}
        <div className="absolute top-3 right-3 z-30 flex items-center gap-1.5 pointer-events-auto">
          <button
            onClick={handleToggleFullscreen}
            className={`px-2 py-1 rounded-md shadow flex items-center gap-1 transition-colors text-xs font-medium backdrop-blur-md border cursor-pointer ${
              isFullscreen
                ? 'bg-sky-600 text-white border-sky-400'
                : 'bg-slate-900/90 text-slate-300 border-slate-700 hover:bg-slate-800'
            }`}
            title={isFullscreen ? 'Exit Fullscreen' : 'Fullscreen Map'}
          >
            <span className="material-symbols-outlined text-[16px]">
              {isFullscreen ? 'fullscreen_exit' : 'fullscreen'}
            </span>
          </button>
        </div>

        {/* ── Right-Side Dynamic Meteorological Overlays & Altitude Levels Control ── */}
        <WeatherLayerControl
          allowedOverlays={allowedOverlays}
          activeLayer={activeLayer}
          onLayerChange={handleLayerChange}
          allowedLevels={allowedLevels}
          activeLevel={activeLevel}
          onLevelChange={handleLevelChange}
        />

        {/* ── Dynamic Legend (Bottom-Left) ── */}
        <WeatherLegend
          activeLayer={activeLayer}
          activeLevel={activeLevel}
        />

        {/* ── Cyclone Wind Levels Legend (Bottom-Right) ── */}
        <CycloneWindLegend
          activeCyclones={activeCyclones}
        />

        {/* ── In-Site Camera Viewer Modal ── */}
        {selectedCamera && (
          <CameraViewer
            camera={selectedCamera}
            onClose={() => setSelectedCamera(null)}
          />
        )}

        {/* ── Bottom Windy Forecast Timeline Bar ── */}
        {!showBottomForecast && (
          <WindyForecastTimeline
            timestamps={timestamps}
            activeTimestamp={activeTimestamp}
            onTimestampChange={handleTimestampChange}
          />
        )}

        {/* ── Detailed Bottom Forecast Panel (when toggled) ── */}
        {showBottomForecast && (
          <WeatherForecastPanel
            selectedLocation={selectedLocation}
            onWeatherData={handleWeatherData}
          />
        )}
      </main>
    </div>
  );
};

export default LiveMapPage;
