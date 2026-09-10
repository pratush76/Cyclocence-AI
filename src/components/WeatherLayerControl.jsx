/**
 * WeatherLayerControl — Professional Meteorological Layer & Altitude Control
 *
 * Dynamically binds to Windy runtime capabilities:
 * - Displays ONLY overlays returned by `windyAPI.store.getAllowed('overlay')`
 * - Displays real vertical altitude levels from `windyAPI.store.getAllowed('level')`
 */

const OVERLAY_META = {
  wind: { label: 'Wind', emoji: '🌬️' },
  gust: { label: 'Wind Gusts', emoji: '💨' },
  rain: { label: 'Rain', emoji: '🌧️' },
  rainAccu: { label: 'Rain Accu.', emoji: '🌧️' },
  snowAccu: { label: 'Snow Accu.', emoji: '❄️' },
  ptype: { label: 'Precip Type', emoji: '🌨️' },
  temp: { label: 'Temperature', emoji: '🌡️' },
  dewpoint: { label: 'Dew Point', emoji: '💧' },
  humidity: { label: 'Humidity', emoji: '💧' },
  rh: { label: 'Humidity', emoji: '💧' },
  pressure: { label: 'Pressure', emoji: '◉' },
  clouds: { label: 'Clouds', emoji: '☁️' },
  lowClouds: { label: 'Low Clouds', emoji: '☁️' },
  cbase: { label: 'Cloud Base', emoji: '☁️' },
  visibility: { label: 'Visibility', emoji: '👁️' },
  cape: { label: 'CAPE Index', emoji: '⚡' },
  waves: { label: 'Waves', emoji: '🌊' },
  swell1: { label: 'Swell', emoji: '🌊' },
  wwave: { label: 'Wind Waves', emoji: '🌊' },
  cosc: { label: 'Currents', emoji: '🌊' },
  satellite: { label: 'Satellite', emoji: '🛰️' },
  radar: { label: 'Radar', emoji: '📡' },
  airq: { label: 'Air Quality', emoji: '🍃' },
  pm25: { label: 'PM 2.5', emoji: '🍃' },
  ozone: { label: 'Ozone', emoji: '🍃' },
  no2: { label: 'NO2', emoji: '🍃' },
};

const LEVEL_LABELS = {
  surface: 'Surface (10m)',
  '975h': '975 hPa (~100m)',
  '950h': '950 hPa (~600m)',
  '925h': '925 hPa (~750m)',
  '900h': '900 hPa (~900m)',
  '850h': '850 hPa (~1.5km)',
  '700h': '700 hPa (~3.0km)',
  '600h': '600 hPa (~4.2km)',
  '500h': '500 hPa (~5.5km)',
  '400h': '400 hPa (~7.0km)',
  '300h': '300 hPa (~9.0km)',
  '250h': '250 hPa (~10.0km)',
  '200h': '200 hPa (~11.7km)',
  '150h': '150 hPa (~13.5km)',
};

const DEFAULT_OVERLAYS = ['wind', 'gust', 'rain', 'temp', 'pressure', 'clouds', 'waves'];

const WeatherLayerControl = ({
  allowedOverlays = [],
  activeLayer = 'wind',
  onLayerChange = null,
  allowedLevels = ['surface'],
  activeLevel = 'surface',
  onLevelChange = null,
}) => {
  // Use allowed overlays from store.getAllowed('overlay') when available
  const availableOverlayKeys =
    Array.isArray(allowedOverlays) && allowedOverlays.length > 0
      ? allowedOverlays
      : DEFAULT_OVERLAYS;

  const validLevels = Array.isArray(allowedLevels) ? allowedLevels : ['surface'];
  const hasMultipleLevels = validLevels.length > 1;

  return (
    <div className="absolute right-3 top-1/2 -translate-y-1/2 z-20 flex items-start gap-2 font-sans select-none">
      {/* ── Altitude Level Selector (Shown when overlay supports multiple pressure levels) ── */}
      {hasMultipleLevels && (
        <div className="flex flex-col gap-1 bg-slate-900/90 backdrop-blur-md border border-slate-700/80 rounded-lg p-1.5 shadow-xl max-h-[360px] overflow-y-auto">
          <div className="px-1.5 py-0.5 text-center border-b border-slate-800 mb-0.5">
            <span className="text-[8px] font-bold text-slate-400 tracking-wider uppercase">ALTITUDE</span>
          </div>
          {validLevels.map((lvl) => {
            const isLvlActive = activeLevel === lvl;
            const label = LEVEL_LABELS[lvl] || lvl;
            return (
              <button
                key={lvl}
                onClick={() => onLevelChange && onLevelChange(lvl)}
                className={`
                  px-2 py-1 rounded text-[10px] font-mono font-medium transition-colors cursor-pointer text-left whitespace-nowrap
                  ${
                    isLvlActive
                      ? 'bg-amber-600 text-white font-semibold shadow-sm'
                      : 'text-slate-300 hover:text-white hover:bg-slate-800'
                  }
                `}
                title={`Switch altitude level to ${label}`}
              >
                {label}
              </button>
            );
          })}
        </div>
      )}

      {/* ── Meteorological Overlays Selector ── */}
      <div className="flex flex-col gap-1 bg-slate-900/90 backdrop-blur-md border border-slate-700/80 rounded-lg p-1.5 shadow-xl max-h-[460px] overflow-y-auto">
        <div className="px-1.5 py-0.5 text-center border-b border-slate-800 mb-0.5 flex items-center justify-between gap-2">
          <span className="text-[9px] font-bold text-slate-400 tracking-wider uppercase">LAYERS</span>
          <span className="text-[8px] text-emerald-400 font-mono">{availableOverlayKeys.length}</span>
        </div>

        {availableOverlayKeys.map((key) => {
          const meta = OVERLAY_META[key] || {
            label: key.charAt(0).toUpperCase() + key.slice(1),
            emoji: '🌐',
          };
          const isActive = activeLayer === key || (activeLayer === 'marine' && key === 'waves');

          return (
            <button
              key={key}
              onClick={() => onLayerChange && onLayerChange(key)}
              className={`
                flex items-center gap-2 px-2.5 py-1.5 rounded text-xs font-medium transition-colors cursor-pointer text-left
                ${
                  isActive
                    ? 'bg-sky-600 text-white font-semibold shadow-sm'
                    : 'text-slate-300 hover:text-white hover:bg-slate-800'
                }
              `}
              title={meta.label}
            >
              <span className="text-xs w-4 text-center">{meta.emoji}</span>
              <span className="hidden md:inline text-[11px] whitespace-nowrap">{meta.label}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
};

export default WeatherLayerControl;
