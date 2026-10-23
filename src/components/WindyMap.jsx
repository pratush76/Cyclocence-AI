import { useEffect, useRef, useState, useCallback } from 'react';
import { getOverlayLevelType, WINDY_STATUS } from '../config/meteorologicalRegistry';

/**
 * WindyMap — Official Windy Map Forecast API Integration Component
 *
 * Exposes runtime capabilities directly from official Windy store:
 * 1. Allowed Overlays: windyAPI.store.getAllowed('overlay')
 * 2. Allowed Altitude Levels: windyAPI.store.getAllowed('level')
 * 3. Forecast Timestamps: windyAPI.store.get('timestamps') / store.get('timestamp')
 * 4. Native Windy Picker: windyAPI.picker
 * 5. Leaflet Map Instance
 *
 * Capability detection states: INITIALIZING → DETECTING → READY | ERROR
 * If detection takes >8s after init, emits READY with whatever is available.
 */


// Helper to load a script dynamically with Promise
const loadScript = (src, checkGlobalName) => {
  return new Promise((resolve, reject) => {
    if (checkGlobalName && window[checkGlobalName]) {
      return resolve(window[checkGlobalName]);
    }

    const existing = document.querySelector(`script[src="${src}"]`);
    if (existing) {
      let attempts = 0;
      const interval = setInterval(() => {
        attempts++;
        if (checkGlobalName && window[checkGlobalName]) {
          clearInterval(interval);
          resolve(window[checkGlobalName]);
        } else if (attempts > 100) {
          clearInterval(interval);
          reject(new Error(`Timed out waiting for script: ${src}`));
        }
      }, 100);
      return;
    }

    const script = document.createElement('script');
    script.src = src;
    script.async = true;
    script.onload = () => {
      if (checkGlobalName) {
        let attempts = 0;
        const interval = setInterval(() => {
          attempts++;
          if (window[checkGlobalName]) {
            clearInterval(interval);
            resolve(window[checkGlobalName]);
          } else if (attempts > 50) {
            clearInterval(interval);
            reject(new Error(`Script loaded (${src}) but global "${checkGlobalName}" not found.`));
          }
        }, 100);
      } else {
        resolve();
      }
    };
    script.onerror = () => reject(new Error(`Failed to load script: ${src}`));
    document.head.appendChild(script);
  });
};

const WindyMap = ({
  apiKey = '',
  initialLat = 16.5,
  initialLon = 86.5,
  initialZoom = 5,
  activeLayer = 'wind',
  activeLevel = 'surface',
  activeTimestamp = null,
  onMapReady = null,
  onCapabilitiesChange = null,
  onOverlayChange = null,
  onLevelChange = null,
  onTimestampChange = null,
  onPickerData = null,
}) => {
  const containerRef = useRef(null);
  const windyAPIRef = useRef(null);
  const isInitializingRef = useRef(false);
  const isMountedRef = useRef(true);

  // States: 'INITIALIZING' | 'READY' | 'ERROR'
  const [status, setStatus] = useState('INITIALIZING');
  const [errorMessage, setErrorMessage] = useState(null);
  const [technicalDetails, setTechnicalDetails] = useState('');

  // Resolved API key
  const effectiveKey =
    apiKey ||
    import.meta.env.VITE_WINDY_MAP_FORECAST_KEY ||
    import.meta.env.VITE_WINDY_MAP_API_KEY ||
    '';

  // ── Sync Active Weather Layer to Windy Store ──
  useEffect(() => {
    const api = windyAPIRef.current;
    if (api && api.store && activeLayer) {
      try {
        const currentOverlay = api.store.get('overlay');
        const targetOverlay = activeLayer === 'marine' ? 'waves' : activeLayer;
        if (currentOverlay !== targetOverlay && targetOverlay !== 'cyclone') {
          api.store.set('overlay', targetOverlay);
        }
      } catch (err) {
        console.warn('[Windy] Store overlay sync notice:', err.message);
      }
    }
  }, [activeLayer]);

  // ── Sync Active Altitude Level to Windy Store ──
  useEffect(() => {
    const api = windyAPIRef.current;
    if (api && api.store && activeLevel) {
      try {
        const currentLevel = api.store.get('level');
        if (currentLevel !== activeLevel) {
          api.store.set('level', activeLevel);
        }
      } catch (err) {
        console.warn('[Windy] Store level sync notice:', err.message);
      }
    }
  }, [activeLevel]);

  // ── Sync Active Timestamp to Windy Store ──
  useEffect(() => {
    const api = windyAPIRef.current;
    if (api && api.store && typeof activeTimestamp === 'number') {
      try {
        const currentTs = api.store.get('timestamp');
        if (currentTs !== activeTimestamp) {
          api.store.set('timestamp', activeTimestamp);
        }
      } catch (err) {
        console.warn('[Windy] Store timestamp sync notice:', err.message);
      }
    }
  }, [activeTimestamp]);

  // ── Initialize Official Windy Map Forecast API ──
  useEffect(() => {
    isMountedRef.current = true;

    const keyPresent = Boolean(effectiveKey && effectiveKey.trim().length > 0);
    console.log(`[Windy] API key present: ${keyPresent} (length: ${effectiveKey ? effectiveKey.trim().length : 0})`);

    if (!keyPresent) {
      setStatus('ERROR');
      setErrorMessage('WINDY API KEY MISSING');
      setTechnicalDetails('VITE_WINDY_MAP_FORECAST_KEY is not configured in your root .env file.');
      return;
    }

    if (windyAPIRef.current) {
      setStatus('READY');
      return;
    }

    if (isInitializingRef.current) return;
    isInitializingRef.current = true;

    const initialize = async () => {
      try {
        // Step 1: Ensure Leaflet 1.4.0
        console.log('[Windy] Loading Leaflet...');
        await loadScript('https://unpkg.com/leaflet@1.4.0/dist/leaflet.js', 'L');
        console.log('[Windy] Leaflet loaded');

        // Step 2: Ensure libBoot.js
        console.log('[Windy] Loading libBoot.js...');
        await loadScript('https://api.windy.com/assets/map-forecast/libBoot.js', 'windyInit');
        console.log('[Windy] Windy library loaded');

        if (!isMountedRef.current) return;

        // Step 3: Verify Map Container & Geometry
        const container = containerRef.current;
        if (!container || !container.isConnected) {
          throw new Error('Windy map container DOM element not found or not connected.');
        }

        let rect = container.getBoundingClientRect();
        if (rect.width === 0 || rect.height === 0) {
          await new Promise((resolve) => setTimeout(resolve, 100));
          rect = container.getBoundingClientRect();
        }

        console.log(`[Windy] Container ready (width: ${Math.round(rect.width)}px, height: ${Math.round(rect.height)}px)`);
        console.log('[Windy] Initializing map...');

        const targetOverlay = activeLayer === 'marine' ? 'waves' : activeLayer === 'cyclone' ? 'wind' : activeLayer;

        const options = {
          key: effectiveKey.trim(),
          lat: initialLat,
          lon: initialLon,
          zoom: initialZoom,
          verbose: false,
          overlay: targetOverlay || 'wind',
        };

        // Step 4: Call official window.windyInit
        window.windyInit(options, (api) => {
          if (!isMountedRef.current) return;

          if (!api || !api.map) {
            console.error('[Windy] ERROR: Initialization callback did not return a valid map object.');
            setStatus('ERROR');
            setErrorMessage('WINDY MAP INITIALIZATION FAILED');
            setTechnicalDetails('Windy API initialization returned an invalid object without Leaflet map instance. Verify your Map Forecast API key authorizations.');
            isInitializingRef.current = false;
            return;
          }

          windyAPIRef.current = api;
          isInitializingRef.current = false;
          console.log('[Windy] Map initialized');

          const { map, store, picker } = api;

          // Helper to read and emit capabilities
          const emitCapabilities = () => {
            if (!store || !isMountedRef.current) return;
            try {
              const allowedOverlays = typeof store.getAllowed === 'function' ? store.getAllowed('overlay') || [] : [];
              const allowedLevels = typeof store.getAllowed === 'function' ? store.getAllowed('level') || ['surface'] : ['surface'];
              const currentOverlay = store.get('overlay') || 'wind';
              const curLevel = store.get('level') || 'surface';
              const curTimestamp = store.get('timestamp');
              const timestamps = store.get('timestamps') || [];
              const activeOverlayLevelType = getActiveLevelType(currentOverlay);

              if (import.meta.env.DEV) {
                console.log(
                  `[Windy] Capabilities | overlay=${currentOverlay} level=${curLevel} levelType=${activeOverlayLevelType}`,
                  `| allowedOverlays=${allowedOverlays.length} allowedLevels=${allowedLevels.length}`,
                  `| timestamps=${timestamps.length}`,
                );
              }

              if (onCapabilitiesChange) {
                onCapabilitiesChange({
                  allowedOverlays,
                  allowedLevels,
                  activeOverlay: currentOverlay,
                  activeLevel: curLevel,
                  activeTimestamp: curTimestamp,
                  timestamps,
                  activeOverlayLevelType,
                });
              }
            } catch (capErr) {
              console.warn('[Windy] Capability query warning:', capErr);
            }
          };

          emitCapabilities();

          // Sync store overlay changes
          if (store) {
            store.on('overlay', (overlay) => {
              if (isMountedRef.current) {
                if (onOverlayChange) onOverlayChange(overlay);
                emitCapabilities();
              }
            });

            // Sync store level changes
            store.on('level', (lvl) => {
              if (isMountedRef.current) {
                if (onLevelChange) onLevelChange(lvl);
                emitCapabilities();
              }
            });

            // Sync store timestamp changes
            store.on('timestamp', (ts) => {
              if (isMountedRef.current && onTimestampChange) {
                onTimestampChange(ts);
              }
            });
          }

          // Sync picker events
          if (picker) {
            picker.on('pickerOpened', (latLon) => {
              if (isMountedRef.current && onPickerData) {
                onPickerData(latLon);
              }
            });
          }

          // Map click: opens the official native Windy picker
          map.on('click', (e) => {
            if (e && e.latlng && picker) {
              try {
                picker.open({ lat: e.latlng.lat, lon: e.latlng.lng });
              } catch (_) {}
            }
          });

          // Forward map & api to parent
          if (onMapReady) {
            onMapReady(map, api);
          }

          // Invalidate map geometry
          setTimeout(() => {
            try {
              map.invalidateSize();
            } catch (_) {}
          }, 200);

          setStatus('READY');
        });
      } catch (err) {
        console.error('[Windy] ERROR:', err.message || err);
        if (isMountedRef.current) {
          setStatus('ERROR');
          setErrorMessage('WINDY MAP INITIALIZATION FAILED');
          setTechnicalDetails(err.message || 'Check Windy Map Forecast API key and browser console.');
          isInitializingRef.current = false;
        }
      }
    };

    initialize();

    return () => {
      isMountedRef.current = false;
    };
  }, [effectiveKey]);

  return (
    <div className="relative w-full h-full overflow-hidden bg-slate-950 flex-1 font-sans">
      {/* ── Status: INITIALIZING ── */}
      {status === 'INITIALIZING' && (
        <div className="absolute inset-0 z-20 flex flex-col items-center justify-center bg-slate-950/90 backdrop-blur-xs">
          <div className="flex items-center gap-3 mb-4">
            <div className="w-10 h-10 rounded-xl bg-gradient-to-br from-sky-600 to-cyan-500 flex items-center justify-center shadow-lg">
              <span className="material-symbols-outlined text-white text-[24px]">cyclone</span>
            </div>
            <span className="text-lg font-extrabold text-white tracking-wide">CYCLONE AI</span>
          </div>
          <div className="w-9 h-9 border-3 border-sky-500/30 border-t-sky-400 rounded-full animate-spin mb-3"></div>
          <p className="text-white text-xs font-semibold uppercase tracking-wider">
            Initializing Live Weather Map...
          </p>
          <p className="text-slate-400 text-[11px] mt-1 font-mono">
            Loading meteorological visualization engine
          </p>
        </div>
      )}

      {/* ── Status: ERROR ── */}
      {status === 'ERROR' && (
        <div className="absolute inset-0 z-30 flex items-center justify-center p-6 bg-slate-950/95">
          <div className="max-w-md bg-slate-900 border border-amber-500/50 rounded-xl p-6 shadow-2xl text-center">
            <span className="material-symbols-outlined text-amber-400 text-4xl mb-2">warning</span>
            <div className="flex items-center gap-2 justify-center mb-3">
              <div className="w-7 h-7 rounded-lg bg-gradient-to-br from-sky-600 to-cyan-500 flex items-center justify-center">
                <span className="material-symbols-outlined text-white text-[16px]">cyclone</span>
              </div>
              <span className="text-sm font-extrabold text-white">CYCLONE AI</span>
            </div>
            <h3 className="text-base font-bold text-white mb-2">{errorMessage}</h3>
            <p className="text-xs text-slate-300 mb-4 leading-relaxed font-mono">
              {technicalDetails}
            </p>
            <div className="bg-slate-950 border border-slate-800 rounded p-3 text-left font-mono text-[11px] text-slate-300 mb-4">
              <div className="text-slate-500 mb-1"># In your root .env file:</div>
              <div className="text-sky-400">VITE_WINDY_MAP_FORECAST_KEY=your_key_here</div>
            </div>
            <p className="text-[11px] text-slate-400 mb-4">
              Ensure you are using an official Windy Map Forecast API key from{' '}
              <a href="https://api.windy.com/" target="_blank" rel="noreferrer" className="text-sky-400 underline">
                api.windy.com
              </a>
            </p>
            <button
              onClick={() => window.location.reload()}
              className="bg-sky-600 hover:bg-sky-500 text-white px-4 py-2 rounded text-xs font-semibold transition-colors cursor-pointer"
            >
              Reload Page
            </button>
          </div>
        </div>
      )}

      {/* Official Windy DOM Container (id="windy" is strictly required by libBoot.js) */}
      <div
        id="windy"
        ref={containerRef}
        className="w-full h-full absolute inset-0 z-0"
        style={{ minHeight: '100%', minWidth: '100%' }}
      />
    </div>
  );
};

export default WindyMap;

