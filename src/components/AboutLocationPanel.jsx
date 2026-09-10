import { useState, useEffect } from 'react';

/**
 * AboutLocationPanel
 *
 * Cyclone AI custom location intelligence card.
 * Fetches real geographic and astronomical data (elevation, timezone, sunrise, sunset)
 * for the selected map coordinates from Open-Meteo API.
 *
 * Clearly labeled as Cyclone AI's own feature — not presented as native Windy chrome.
 */
const AboutLocationPanel = ({
  location = { lat: 16.5, lon: 86.5 },
  pickerInfo = null,
  isOpen = true,
  onClose = null,
}) => {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [isMinimized, setIsMinimized] = useState(false);

  const lat = location?.lat;
  const lon = location?.lon;

  useEffect(() => {
    if (lat == null || lon == null || isNaN(lat) || isNaN(lon)) return;

    let isMounted = true;
    const fetchLocationData = async () => {
      setLoading(true);
      setError(null);
      try {
        const response = await fetch(
          `https://api.open-meteo.com/v1/forecast?latitude=${Number(lat).toFixed(4)}&longitude=${Number(lon).toFixed(4)}&daily=sunrise,sunset&current=temperature_2m,relative_humidity_2m,surface_pressure,wind_speed_10m&timezone=auto`
        );
        if (!response.ok) {
          throw new Error(`HTTP ${response.status}`);
        }
        const json = await response.json();
        if (isMounted) {
          setData(json);
        }
      } catch (err) {
        if (isMounted) {
          console.warn('[AboutLocation] Open-Meteo fetch notice:', err.message);
          setError('Location telemetry unavailable');
        }
      } finally {
        if (isMounted) setLoading(false);
      }
    };

    fetchLocationData();
    return () => {
      isMounted = false;
    };
  }, [lat, lon]);

  if (!isOpen) return null;

  const latStr = lat != null ? `${Math.abs(lat).toFixed(2)}°${lat >= 0 ? 'N' : 'S'}` : '—';
  const lonStr = lon != null ? `${Math.abs(lon).toFixed(2)}°${lon >= 0 ? 'E' : 'W'}` : '—';
  const elevation = data?.elevation != null ? `${Math.round(data.elevation)} m` : '—';
  const timezone = data?.timezone || 'UTC';

  // Format sunrise / sunset times
  let sunriseStr = '—';
  let sunsetStr = '—';
  if (data?.daily?.sunrise?.[0]) {
    try {
      const d = new Date(data.daily.sunrise[0]);
      sunriseStr = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: true });
    } catch (_) {}
  }
  if (data?.daily?.sunset?.[0]) {
    try {
      const d = new Date(data.daily.sunset[0]);
      sunsetStr = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: true });
    } catch (_) {}
  }

  return (
    <div className="absolute top-14 left-3 z-20 w-72 bg-[#09121f]/95 backdrop-blur-md border border-slate-700/80 rounded-xl shadow-2xl overflow-hidden text-xs font-mono text-slate-200 transition-all">
      {/* ── Card Header ── */}
      <div className="flex items-center justify-between px-3 py-2 bg-[#050a14]/90 border-b border-slate-800">
        <div className="flex items-center gap-1.5">
          <span className="material-symbols-outlined text-sky-400 text-[16px]">pin_drop</span>
          <span className="font-bold text-sky-300 tracking-wide uppercase text-[11px]">
            Location Info
          </span>
        </div>
        <div className="flex items-center gap-1">
          <button
            onClick={() => setIsMinimized((prev) => !prev)}
            className="text-slate-400 hover:text-white p-1 rounded hover:bg-slate-800 transition-colors"
            title={isMinimized ? 'Expand card' : 'Minimize card'}
          >
            <span className="material-symbols-outlined text-[14px]">
              {isMinimized ? 'expand_more' : 'expand_less'}
            </span>
          </button>
          {onClose && (
            <button
              onClick={onClose}
              className="text-slate-400 hover:text-white p-1 rounded hover:bg-slate-800 transition-colors"
              title="Close panel"
            >
              <span className="material-symbols-outlined text-[14px]">close</span>
            </button>
          )}
        </div>
      </div>

      {/* ── Card Body ── */}
      {!isMinimized && (
        <div className="p-3 space-y-2.5">
          {/* Coordinates */}
          <div className="flex justify-between items-center bg-[#050a14] px-2.5 py-1.5 rounded border border-slate-800">
            <span className="text-slate-400 text-[11px]">Coordinates</span>
            <span className="font-bold text-white text-[11px]">
              {latStr}, {lonStr}
            </span>
          </div>

          {/* Elevation & Timezone */}
          <div className="grid grid-cols-2 gap-2">
            <div className="bg-[#050a14] px-2.5 py-1.5 rounded border border-slate-800">
              <div className="text-[10px] text-slate-400">Elevation</div>
              <div className="font-bold text-sky-400 text-[11px] mt-0.5">{elevation}</div>
            </div>
            <div className="bg-[#050a14] px-2.5 py-1.5 rounded border border-slate-800 truncate">
              <div className="text-[10px] text-slate-400">Timezone</div>
              <div className="font-bold text-slate-200 text-[10px] truncate mt-0.5">{timezone}</div>
            </div>
          </div>

          {/* Sunrise & Sunset */}
          <div className="grid grid-cols-2 gap-2">
            <div className="flex items-center gap-1.5 bg-[#050a14] px-2.5 py-1.5 rounded border border-slate-800">
              <span className="text-amber-400 text-[14px]">🌅</span>
              <div>
                <div className="text-[9px] text-slate-400 uppercase">Sunrise</div>
                <div className="font-bold text-white text-[10px]">{sunriseStr}</div>
              </div>
            </div>
            <div className="flex items-center gap-1.5 bg-[#050a14] px-2.5 py-1.5 rounded border border-slate-800">
              <span className="text-orange-400 text-[14px]">🌇</span>
              <div>
                <div className="text-[9px] text-slate-400 uppercase">Sunset</div>
                <div className="font-bold text-white text-[10px]">{sunsetStr}</div>
              </div>
            </div>
          </div>

          {/* Live telemetry snapshot from picker if available */}
          {pickerInfo && (
            <div className="border-t border-slate-800/80 pt-2 mt-1">
              <div className="text-[10px] text-slate-400 uppercase mb-1">Point Telemetry</div>
              <div className="flex flex-wrap gap-1.5">
                {pickerInfo.overlay && (
                  <span className="bg-sky-950/70 text-sky-300 border border-sky-800/60 px-1.5 py-0.5 rounded text-[10px]">
                    Layer: {pickerInfo.overlay}
                  </span>
                )}
                {pickerInfo.wind != null && (
                  <span className="bg-slate-800 text-slate-200 px-1.5 py-0.5 rounded text-[10px]">
                    Wind: {Math.round(pickerInfo.wind)} km/h
                  </span>
                )}
                {pickerInfo.temp != null && (
                  <span className="bg-slate-800 text-slate-200 px-1.5 py-0.5 rounded text-[10px]">
                    Temp: {Math.round(pickerInfo.temp)}°C
                  </span>
                )}
                {pickerInfo.pressure != null && (
                  <span className="bg-slate-800 text-slate-200 px-1.5 py-0.5 rounded text-[10px]">
                    Pres: {Math.round(pickerInfo.pressure)} hPa
                  </span>
                )}
              </div>
            </div>
          )}

          {/* Loading status indicator */}
          {loading && (
            <div className="text-[10px] text-sky-400 flex items-center gap-1.5">
              <div className="w-2.5 h-2.5 border-2 border-sky-400 border-t-transparent rounded-full animate-spin"></div>
              <span>Updating location intelligence...</span>
            </div>
          )}

          {/* Attribution badge */}
          <div className="text-[9px] text-slate-500 text-right pt-0.5">
            Cyclone AI Intelligence
          </div>
        </div>
      )}
    </div>
  );
};

export default AboutLocationPanel;
