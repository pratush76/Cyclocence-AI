/**
 * WeatherLayerControl — Professional Meteorological Layer & Altitude Control
 *
 * Dynamically binds to Windy runtime capabilities:
 * - Displays ONLY overlays returned by `windyAPI.store.getAllowed('overlay')`
 * - Filters altitude levels based on the ACTIVE overlay's supported level types:
 *     • Wind / Temp / Humidity / Gust / Dewpoint → pressure levels (surface → 150h)
 *     • Rain / Clouds / CAPE / Pressure(MSLP) / Visibility → Surface only
 *     • Waves / Swell / Currents → Marine surface only (no atmospheric levels)
 * - Clearly marks overlays unavailable on the current API plan
 * - MSLP (pressure overlay) is correctly labeled — it is NOT a level-selectable variable
 */

// ── Overlay metadata ──────────────────────────────────────────────────────────
const OVERLAY_META = {
  wind:       { label: 'Wind',           emoji: '🌬️', group: 'atmo' },
  gust:       { label: 'Gusts',          emoji: '💨', group: 'atmo' },
  temp:       { label: 'Temperature',    emoji: '🌡️', group: 'atmo' },
  dewpoint:   { label: 'Dew Point',      emoji: '💧', group: 'atmo' },
  humidity:   { label: 'Humidity',       emoji: '💧', group: 'atmo' },
  rh:         { label: 'Humidity',       emoji: '💧', group: 'atmo' },
  rain:       { label: 'Rain',           emoji: '🌧️', group: 'precip' },
  rainAccu:   { label: 'Rain Accum.',    emoji: '🌧️', group: 'precip' },
  snowAccu:   { label: 'Snow Accum.',    emoji: '❄️',  group: 'precip' },
  ptype:      { label: 'Precip Type',    emoji: '🌨️', group: 'precip' },
  pressure:   { label: 'MSLP',          emoji: '◉',  group: 'surface' },
  clouds:     { label: 'Clouds',         emoji: '☁️',  group: 'surface' },
  lowClouds:  { label: 'Low Clouds',     emoji: '☁️',  group: 'surface' },
  cbase:      { label: 'Cloud Base',     emoji: '☁️',  group: 'surface' },
  visibility: { label: 'Visibility',     emoji: '👁️',  group: 'surface' },
  cape:       { label: 'CAPE',           emoji: '⚡',  group: 'surface' },
  waves:      { label: 'Waves',          emoji: '🌊',  group: 'marine' },
  swell1:     { label: 'Swell',          emoji: '🌊',  group: 'marine' },
  wwave:      { label: 'Wind Waves',     emoji: '🌊',  group: 'marine' },
  cosc:       { label: 'Currents',       emoji: '🌊',  group: 'marine' },
  satellite:  { label: 'Satellite',      emoji: '🛰️',  group: 'remote' },
  radar:      { label: 'Radar',          emoji: '📡',  group: 'remote' },
  airq:       { label: 'Air Quality',    emoji: '🍃',  group: 'air' },
  pm25:       { label: 'PM 2.5',         emoji: '🍃',  group: 'air' },
  ozone:      { label: 'Ozone',          emoji: '🍃',  group: 'air' },
  no2:        { label: 'NO₂',            emoji: '🍃',  group: 'air' },
};

// ── Level labels (altitude → description) ────────────────────────────────────
const LEVEL_LABELS = {
  surface: 'Surface (10m)',
  '975h':  '975 hPa (~100m)',
  '950h':  '950 hPa (~600m)',
  '925h':  '925 hPa (~750m)',
  '900h':  '900 hPa (~900m)',
  '850h':  '850 hPa (~1.5km)',
  '800h':  '800 hPa (~2.0km)',
  '700h':  '700 hPa (~3.0km)',
  '600h':  '600 hPa (~4.2km)',
  '500h':  '500 hPa (~5.5km)',
  '400h':  '400 hPa (~7.0km)',
  '300h':  '300 hPa (~9.0km)',
  '250h':  '250 hPa (~10.0km)',
  '200h':  '200 hPa (~11.7km)',
  '150h':  '150 hPa (~13.5km)',
};

// ── Per-overlay level type classification ─────────────────────────────────────
// These overlays support atmospheric pressure levels (surface + isobaric levels)
const PRESSURE_LEVEL_OVERLAYS = new Set([
  'wind', 'gust', 'temp', 'dewpoint', 'humidity', 'rh',
]);

// These overlays are surface-only — no altitude selector should appear
const SURFACE_ONLY_OVERLAYS = new Set([
  'rain', 'rainAccu', 'snowAccu', 'ptype',
  'clouds', 'lowClouds', 'cbase', 'visibility', 'cape',
  'satellite', 'radar', 'airq', 'pm25', 'ozone', 'no2',
]);

// MSLP overlay — surface only, but requires special labeling
const MSLP_OVERLAY = 'pressure';

// Marine overlays — no atmospheric levels
const MARINE_OVERLAYS = new Set(['waves', 'swell1', 'swell2', 'swell3', 'wwave', 'cosc']);

/**
 * Returns the level type for a given overlay key.
 * @returns 'pressure_levels' | 'surface_only' | 'mslp' | 'marine'
 */
function getOverlayLevelType(overlayKey) {
  if (overlayKey === MSLP_OVERLAY) return 'mslp';
  if (PRESSURE_LEVEL_OVERLAYS.has(overlayKey)) return 'pressure_levels';
  if (MARINE_OVERLAYS.has(overlayKey)) return 'marine';
  return 'surface_only';
}

// ── Default overlays shown before Windy store responds ───────────────────────
const DEFAULT_OVERLAYS = [
  'wind', 'gust', 'temp', 'dewpoint', 'humidity',
  'rain', 'rainAccu', 'pressure', 'clouds', 'cape',
  'waves',
];

// ── Component ─────────────────────────────────────────────────────────────────
const WeatherLayerControl = ({
  allowedOverlays = [],
  activeLayer = 'wind',
  onLayerChange = null,
  allowedLevels = ['surface'],
  activeLevel = 'surface',
  onLevelChange = null,
}) => {
  // Resolve which overlays to show
  const apiOverlays =
    Array.isArray(allowedOverlays) && allowedOverlays.length > 0
      ? allowedOverlays
      : null;

  // All overlay keys to display: use API list if available, else default
  const displayOverlayKeys = apiOverlays || DEFAULT_OVERLAYS;

  // Set of actually allowed overlay keys (for unsupported badge)
  const allowedSet = apiOverlays ? new Set(apiOverlays) : null;

  // Determine level type for current active overlay
  const levelType = getOverlayLevelType(activeLayer);

  // Build the level list for the current overlay
  const allLevels = Array.isArray(allowedLevels) && allowedLevels.length > 0
    ? allowedLevels
    : ['surface'];

  let levelList = [];
  let levelNote = null;

  if (levelType === 'pressure_levels') {
    // Show all available levels from Windy store
    levelList = allLevels;
  } else if (levelType === 'mslp') {
    // MSLP — surface data only, no level selection
    levelNote = 'MSLP — Mean Sea Level Pressure. Surface data only.';
  } else if (levelType === 'marine') {
    // Marine overlay — no atmospheric levels
    levelNote = 'Marine / Ocean surface layer.';
  } else {
    // surface_only
    levelNote = 'Surface data only.';
  }

  const showLevelPanel = levelType === 'pressure_levels' && levelList.length > 1;

  return (
    <div className="absolute right-3 top-1/2 -translate-y-1/2 z-20 flex items-start gap-2 font-sans select-none">

      {/* ── Altitude Level Selector ────────────────────────────────────── */}
      {showLevelPanel && (
        <div className="flex flex-col gap-1 bg-slate-900/92 backdrop-blur-md border border-slate-700/80 rounded-lg p-1.5 shadow-xl max-h-[400px] overflow-y-auto">
          <div className="px-1.5 py-0.5 text-center border-b border-slate-800 mb-0.5">
            <span className="text-[8px] font-bold text-amber-400 tracking-widest uppercase">ALTITUDE</span>
          </div>

          {levelList.map((lvl) => {
            const isActive = activeLevel === lvl;
            const label = LEVEL_LABELS[lvl] || lvl;
            const shortLabel = lvl === 'surface' ? 'Surface' : lvl;
            return (
              <button
                key={lvl}
                onClick={() => onLevelChange && onLevelChange(lvl)}
                className={`
                  px-2 py-1 rounded text-[10px] font-mono font-medium transition-all duration-150
                  cursor-pointer text-left whitespace-nowrap
                  ${isActive
                    ? 'bg-amber-600 text-white font-bold shadow-sm ring-1 ring-amber-400/30'
                    : 'text-slate-300 hover:text-white hover:bg-slate-800/80'
                  }
                `}
                title={label}
              >
                {shortLabel}
              </button>
            );
          })}
        </div>
      )}

      {/* ── Level Note (surface / marine / mslp) ───────────────────────── */}
      {levelNote && (
        <div className="flex flex-col bg-slate-900/92 backdrop-blur-md border border-slate-700/60 rounded-lg p-1.5 shadow-lg max-w-[120px]">
          <div className="px-1.5 py-0.5 text-center border-b border-slate-800 mb-0.5">
            <span className="text-[8px] font-bold text-amber-400 tracking-widest uppercase">LEVEL</span>
          </div>
          <div className="px-1.5 py-1 rounded bg-slate-800/60 text-[9px] text-slate-400 font-mono leading-tight">
            {levelType === 'mslp' && (
              <div>
                <span className="text-amber-300 font-bold block">MSLP</span>
                <span className="text-slate-500">Mean Sea Level</span>
                <span className="text-slate-500 block">Pressure</span>
                <span className="text-slate-600 block mt-0.5">No level selector</span>
              </div>
            )}
            {levelType === 'marine' && (
              <div>
                <span className="text-cyan-300 font-bold block">Marine</span>
                <span className="text-slate-500">Ocean / Coastal</span>
                <span className="text-slate-500 block">Surface</span>
              </div>
            )}
            {levelType === 'surface_only' && (
              <div>
                <span className="text-sky-300 font-bold block">Surface</span>
                <span className="text-slate-500">10m / near</span>
                <span className="text-slate-500 block">surface only</span>
              </div>
            )}
          </div>
        </div>
      )}

      {/* ── Meteorological Overlays Selector ───────────────────────────── */}
      <div className="flex flex-col gap-0.5 bg-slate-900/92 backdrop-blur-md border border-slate-700/80 rounded-lg p-1.5 shadow-xl max-h-[480px] overflow-y-auto">
        {/* Header */}
        <div className="px-1.5 py-0.5 text-center border-b border-slate-800 mb-0.5 flex items-center justify-between gap-2">
          <span className="text-[9px] font-bold text-slate-400 tracking-wider uppercase">LAYERS</span>
          <span className="text-[8px] text-emerald-400 font-mono">
            {apiOverlays ? apiOverlays.length : '~'}
          </span>
        </div>

        {/* Capability notice if using defaults */}
        {!apiOverlays && (
          <div className="px-2 py-1 mb-0.5 text-[8px] text-slate-500 font-mono text-center leading-tight border border-slate-800/60 rounded bg-slate-950/40">
            Detecting<br/>capabilities…
          </div>
        )}

        {displayOverlayKeys.map((key) => {
          const meta = OVERLAY_META[key] || {
            label: key.charAt(0).toUpperCase() + key.slice(1),
            emoji: '🌐',
            group: 'other',
          };

          const isActive =
            activeLayer === key ||
            (activeLayer === 'marine' && key === 'waves');

          // Determine support status
          const isSupported = allowedSet === null || allowedSet.has(key);

          if (!isSupported) {
            // Show as unavailable — do not expose as working button
            return (
              <div
                key={key}
                className="flex items-center gap-1.5 px-2 py-1 rounded text-[10px] opacity-40 cursor-not-allowed"
                title={`Unavailable with current Windy Map Forecast plan`}
              >
                <span className="text-[11px] w-4 text-center grayscale">{meta.emoji}</span>
                <span className="hidden md:inline text-[10px] text-slate-500 whitespace-nowrap line-through">
                  {meta.label}
                </span>
              </div>
            );
          }

          // Level type for this overlay (used for tooltip)
          const ovLevelType = getOverlayLevelType(key);
          const levelHint =
            ovLevelType === 'pressure_levels' ? 'Supports altitude levels' :
            ovLevelType === 'mslp'            ? 'MSLP — surface only' :
            ovLevelType === 'marine'          ? 'Marine surface' :
            'Surface only';

          return (
            <button
              key={key}
              onClick={() => onLayerChange && onLayerChange(key)}
              className={`
                flex items-center gap-1.5 px-2 py-1.5 rounded text-[11px] font-medium
                transition-all duration-150 cursor-pointer text-left
                ${isActive
                  ? 'bg-sky-600 text-white font-semibold shadow-sm ring-1 ring-sky-400/30'
                  : 'text-slate-300 hover:text-white hover:bg-slate-800/80'
                }
              `}
              title={`${meta.label} — ${levelHint}`}
            >
              <span className="text-[12px] w-4 text-center leading-none">{meta.emoji}</span>
              <span className="hidden md:inline text-[10px] whitespace-nowrap">{meta.label}</span>
              {/* Level type indicator dot */}
              {ovLevelType === 'pressure_levels' && (
                <span
                  className={`ml-auto w-1.5 h-1.5 rounded-full shrink-0 ${
                    isActive ? 'bg-amber-300' : 'bg-amber-600/50'
                  }`}
                  title="Supports altitude levels"
                />
              )}
            </button>
          );
        })}
      </div>
    </div>
  );
};

export default WeatherLayerControl;
