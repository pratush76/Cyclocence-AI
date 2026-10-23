import { useState, useEffect, useCallback } from 'react';
import { getWeatherForecast } from '../services/api';

/**
 * MetDataInventoryPanel — Meteorological Data Availability Diagnostic Panel
 *
 * Shows a complete capability inventory of all data sources:
 * - Windy Map Forecast: runtime allowed overlays + levels (from store.getAllowed)
 * - Open-Meteo: atmospheric variables (from /api/weather/forecast)
 * - Open-Meteo Marine: wave/sea variables
 *
 * This is a CAPABILITY REPORT — not a fake visualization.
 * Each entry has a real STATUS: AVAILABLE | UNAVAILABLE | NOT SUPPORTED
 *
 * Intended as a meteorological data transparency panel, not for cyclone tracking yet.
 * Designed to support future cyclone tracking data architecture.
 */

// ── Overlay level type classification ─────────────────────────────────────────
const PRESSURE_LEVEL_OVERLAYS = new Set([
  'wind', 'gust', 'temp', 'dewpoint', 'humidity', 'rh',
]);
const MARINE_OVERLAYS = new Set(['waves', 'swell1', 'swell2', 'swell3', 'wwave', 'cosc']);
const SURFACE_ONLY_OVERLAYS = new Set([
  'rain', 'rainAccu', 'snowAccu', 'ptype',
  'clouds', 'lowClouds', 'cbase', 'visibility', 'cape',
  'satellite', 'radar', 'airq', 'pm25', 'ozone', 'no2',
]);

function getOverlayLevelLabel(key) {
  if (key === 'pressure') return 'MSLP (surface)';
  if (PRESSURE_LEVEL_OVERLAYS.has(key)) return 'surface + isobaric';
  if (MARINE_OVERLAYS.has(key)) return 'marine / surface';
  return 'surface only';
}

// ── All known Windy overlays for audit ────────────────────────────────────────
const ALL_KNOWN_OVERLAYS = [
  { key: 'wind',       label: 'Wind',            src: 'Windy GFS/ECMWF' },
  { key: 'gust',       label: 'Wind Gusts',       src: 'Windy GFS/ECMWF' },
  { key: 'temp',       label: 'Temperature',      src: 'Windy GFS/ECMWF' },
  { key: 'dewpoint',   label: 'Dew Point',        src: 'Windy GFS/ECMWF' },
  { key: 'humidity',   label: 'Humidity',         src: 'Windy GFS/ECMWF' },
  { key: 'rain',       label: 'Rain',             src: 'Windy GFS/ECMWF' },
  { key: 'rainAccu',   label: 'Rain Accumulation',src: 'Windy GFS/ECMWF' },
  { key: 'snowAccu',   label: 'Snow Accumulation',src: 'Windy GFS/ECMWF' },
  { key: 'pressure',   label: 'MSLP',             src: 'Windy GFS/ECMWF' },
  { key: 'clouds',     label: 'Cloud Cover',      src: 'Windy GFS/ECMWF' },
  { key: 'lowClouds',  label: 'Low Clouds',       src: 'Windy GFS/ECMWF' },
  { key: 'cape',       label: 'CAPE Index',       src: 'Windy GFS/ECMWF' },
  { key: 'waves',      label: 'Wave Height',      src: 'Windy ECMWF Wave' },
  { key: 'swell1',     label: 'Swell Height',     src: 'Windy ECMWF Wave' },
  { key: 'wwave',      label: 'Wind Waves',       src: 'Windy ECMWF Wave' },
  { key: 'cosc',       label: 'Ocean Currents',   src: 'Windy CMEMS' },
  { key: 'satellite',  label: 'Satellite IR',     src: 'Windy Satellite' },
  { key: 'radar',      label: 'Radar',            src: 'Windy Radar' },
  { key: 'visibility', label: 'Visibility',       src: 'Windy GFS/ECMWF' },
  { key: 'cbase',      label: 'Cloud Base',       src: 'Windy GFS/ECMWF' },
  { key: 'airq',       label: 'Air Quality',      src: 'Windy CAMS' },
  { key: 'pm25',       label: 'PM2.5',            src: 'Windy CAMS' },
  { key: 'ozone',      label: 'Ozone',            src: 'Windy CAMS' },
  { key: 'no2',        label: 'NO₂',              src: 'Windy CAMS' },
  { key: 'ptype',      label: 'Precip Type',      src: 'Windy GFS/ECMWF' },
];

// ── Open-Meteo variable inventory ─────────────────────────────────────────────
const OPEN_METEO_VARS = [
  { key: 'temperature',          label: 'Temperature (2m)',        unit: '°C',    varName: 'temperature' },
  { key: 'apparent_temperature', label: 'Apparent Temperature',    unit: '°C',    varName: 'apparent_temperature' },
  { key: 'humidity',             label: 'Relative Humidity',       unit: '%',     varName: 'humidity' },
  { key: 'pressure_msl',        label: 'Pressure MSL',            unit: 'hPa',   varName: 'pressure_msl' },
  { key: 'surface_pressure',    label: 'Surface Pressure',        unit: 'hPa',   varName: 'surface_pressure' },
  { key: 'wind_speed',          label: 'Wind Speed (10m)',         unit: 'km/h',  varName: 'wind_speed' },
  { key: 'wind_direction',      label: 'Wind Direction (10m)',     unit: '°',     varName: 'wind_direction' },
  { key: 'wind_gust',           label: 'Wind Gusts (10m)',         unit: 'km/h',  varName: 'wind_gust' },
  { key: 'precipitation',       label: 'Precipitation',           unit: 'mm',    varName: 'precipitation' },
  { key: 'rain',                label: 'Rain Rate',               unit: 'mm',    varName: 'rain' },
  { key: 'cloud_cover',         label: 'Cloud Cover',             unit: '%',     varName: 'cloud_cover' },
  { key: 'weather_code',        label: 'Weather Code',            unit: 'WMO',   varName: 'weather_code' },
];

const MARINE_VARS = [
  { key: 'wave_height',          label: 'Wave Height',             unit: 'm',     varName: 'wave_height' },
  { key: 'wave_direction',       label: 'Wave Direction',          unit: '°',     varName: 'wave_direction' },
  { key: 'wave_period',          label: 'Wave Period',             unit: 's',     varName: 'wave_period' },
  { key: 'sea_surface_temperature', label: 'Sea Surface Temperature', unit: '°C', varName: 'sea_surface_temperature' },
];

// ── Future cyclone tracking data architecture ─────────────────────────────────
const CYCLONE_TRACKING_FIELDS = [
  { field: 'timestamp',             available: true,  source: 'Open-Meteo current.time' },
  { field: 'latitude',              available: true,  source: 'Map click / picker' },
  { field: 'longitude',             available: true,  source: 'Map click / picker' },
  { field: 'pressure_msl',         available: true,  source: 'Open-Meteo pressure_msl' },
  { field: 'wind_speed',           available: true,  source: 'Open-Meteo wind_speed_10m' },
  { field: 'wind_gust',            available: true,  source: 'Open-Meteo wind_gusts_10m' },
  { field: 'temperature',          available: true,  source: 'Open-Meteo temperature_2m' },
  { field: 'humidity',             available: true,  source: 'Open-Meteo relative_humidity_2m' },
  { field: 'dewpoint',             available: false, source: 'Not in current Open-Meteo fetch' },
  { field: 'precipitation',        available: true,  source: 'Open-Meteo precipitation' },
  { field: 'cloud_cover',          available: true,  source: 'Open-Meteo cloud_cover' },
  { field: 'sea_surface_temperature', available: false, source: 'Marine — coastal only' },
  { field: 'wave_height',          available: false, source: 'Marine — coastal only' },
  { field: 'wind_u / wind_v',      available: false, source: 'Not yet computed from speed+direction' },
  { field: 'vertical_wind_shear',  available: false, source: 'Requires multi-level data' },
  { field: 'vorticity',            available: false, source: 'Requires gridded fields' },
  { field: 'geopotential_height',  available: false, source: 'Requires pressure-level data' },
  { field: 'satellite reference',  available: false, source: 'Windy satellite overlay (visual only)' },
];

function StatusBadge({ status }) {
  const styles = {
    AVAILABLE:    'bg-emerald-950 text-emerald-300 border-emerald-700/60',
    UNAVAILABLE:  'bg-slate-800 text-slate-500 border-slate-700/50',
    'NOT SUPPORTED': 'bg-red-950 text-red-400 border-red-800/50',
    'PLAN LIMITED': 'bg-amber-950 text-amber-300 border-amber-700/60',
  };
  return (
    <span className={`px-1.5 py-0.5 rounded border text-[8px] font-bold uppercase tracking-wide whitespace-nowrap ${styles[status] || styles.UNAVAILABLE}`}>
      {status}
    </span>
  );
}

const MetDataInventoryPanel = ({
  isOpen = false,
  onClose = null,
  windyAPI = null,
  allowedOverlays = [],
  allowedLevels = ['surface'],
  activeLayer = 'wind',
  activeLevel = 'surface',
  activeTimestamp = null,
  weatherData = null,
  selectedLocation = null,
}) => {
  const [openMeteoData, setOpenMeteoData] = useState(null);
  const [omLoading, setOmLoading] = useState(false);

  const fetchOpenMeteo = useCallback(async () => {
    const lat = selectedLocation?.lat;
    const lon = selectedLocation?.lon;
    if (lat == null || lon == null) return;
    setOmLoading(true);
    try {
      const data = await getWeatherForecast(lat, lon);
      if (data?.status === 'ok') setOpenMeteoData(data);
    } catch (_) {}
    finally { setOmLoading(false); }
  }, [selectedLocation?.lat, selectedLocation?.lon]);

  useEffect(() => {
    if (isOpen) {
      // Use already-fetched weatherData if available, else fetch fresh
      if (weatherData?.status === 'ok') {
        setOpenMeteoData(weatherData);
      } else {
        fetchOpenMeteo();
      }
    }
  }, [isOpen, weatherData, fetchOpenMeteo]);

  if (!isOpen) return null;

  // Windy runtime state
  const windyAllowedSet = new Set(
    Array.isArray(allowedOverlays) && allowedOverlays.length > 0
      ? allowedOverlays
      : []
  );
  const hasWindyCapabilities = windyAllowedSet.size > 0;

  // Open-Meteo current data
  const cur = openMeteoData?.current;
  const marine = openMeteoData?.marine;
  const src = openMeteoData?.source;
  const hasMarine = Boolean(
    marine && (marine.wave_height != null || marine.sea_surface_temperature != null)
  );

  // Active timestamp formatting
  const formatTs = (ts) => {
    if (!ts) return 'Live';
    try { return new Date(ts).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }); }
    catch { return String(ts); }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-sm font-sans">
      <div className="bg-slate-900 border border-slate-700 rounded-xl max-w-3xl w-full shadow-2xl overflow-hidden flex flex-col max-h-[90vh]">

        {/* Header */}
        <div className="flex items-center justify-between px-4 py-3 bg-slate-950 border-b border-slate-800 shrink-0">
          <div className="flex items-center gap-2">
            <span className="material-symbols-outlined text-emerald-400 text-lg">dataset</span>
            <h3 className="text-sm font-bold text-white uppercase tracking-wider">
              METEOROLOGICAL DATA AVAILABILITY
            </h3>
            <span className="text-[9px] px-1.5 py-0.5 rounded border bg-slate-800 text-slate-400 border-slate-700 font-mono">
              CAPABILITY REPORT
            </span>
          </div>
          <button
            onClick={onClose}
            className="text-slate-400 hover:text-white p-1 rounded hover:bg-slate-800 transition-colors cursor-pointer"
          >
            <span className="material-symbols-outlined text-base">close</span>
          </button>
        </div>

        {/* Scrollable content */}
        <div className="overflow-y-auto flex-1 p-4 space-y-5 text-xs font-mono text-slate-300">

          {/* ── Section 1: Windy Active State ── */}
          <div className="bg-slate-950 rounded-lg p-3 border border-slate-800">
            <div className="text-[10px] font-bold text-slate-400 uppercase tracking-wider border-b border-slate-800 pb-1.5 mb-2 font-sans">
              WINDY MAP FORECAST — ACTIVE STATE
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
              <div>
                <span className="text-slate-500 text-[9px] block mb-0.5">Active Overlay</span>
                <span className="text-sky-300 font-bold">{activeLayer || '—'}</span>
              </div>
              <div>
                <span className="text-slate-500 text-[9px] block mb-0.5">Active Level</span>
                <span className="text-amber-300 font-bold">{activeLevel || 'surface'}</span>
              </div>
              <div>
                <span className="text-slate-500 text-[9px] block mb-0.5">Forecast Time</span>
                <span className="text-slate-200">{formatTs(activeTimestamp)}</span>
              </div>
              <div>
                <span className="text-slate-500 text-[9px] block mb-0.5">Allowed Overlays</span>
                <span className={hasWindyCapabilities ? 'text-emerald-300' : 'text-amber-300'}>
                  {hasWindyCapabilities ? `${windyAllowedSet.size} loaded` : 'Detecting…'}
                </span>
              </div>
            </div>
            {Array.isArray(allowedLevels) && allowedLevels.length > 1 && (
              <div className="mt-2">
                <span className="text-slate-500 text-[9px] block mb-1">Allowed Levels from store.getAllowed()</span>
                <div className="flex flex-wrap gap-1">
                  {allowedLevels.map(lvl => (
                    <span key={lvl} className={`px-1.5 py-0.5 rounded text-[8px] font-bold border ${
                      activeLevel === lvl
                        ? 'bg-amber-900/60 text-amber-300 border-amber-700/60'
                        : 'bg-slate-800/60 text-slate-400 border-slate-700/40'
                    }`}>
                      {lvl}
                    </span>
                  ))}
                </div>
              </div>
            )}
          </div>

          {/* ── Section 2: Windy Overlay Audit ── */}
          <div className="bg-slate-950 rounded-lg p-3 border border-slate-800">
            <div className="text-[10px] font-bold text-slate-400 uppercase tracking-wider border-b border-slate-800 pb-1.5 mb-2 font-sans">
              WINDY MAP FORECAST — LAYER CAPABILITY AUDIT
            </div>
            {!hasWindyCapabilities && (
              <div className="text-[10px] text-amber-400 mb-2 font-sans">
                ⚠ Windy API capabilities not yet detected. Open the Live Map and wait for initialization.
              </div>
            )}
            <div className="overflow-x-auto">
              <table className="w-full text-[10px] border-collapse">
                <thead>
                  <tr className="border-b border-slate-800 text-slate-500 text-[9px] uppercase tracking-wider">
                    <th className="text-left py-1 pr-3 font-semibold">Layer</th>
                    <th className="text-left py-1 pr-3 font-semibold">Source</th>
                    <th className="text-left py-1 pr-3 font-semibold">Level Type</th>
                    <th className="text-left py-1 font-semibold">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {ALL_KNOWN_OVERLAYS.map(({ key, label, src: ovSrc }) => {
                    let status;
                    if (!hasWindyCapabilities) {
                      status = 'UNAVAILABLE';
                    } else if (windyAllowedSet.has(key)) {
                      status = 'AVAILABLE';
                    } else {
                      status = 'PLAN LIMITED';
                    }
                    return (
                      <tr key={key} className={`border-b border-slate-800/50 ${key === activeLayer ? 'bg-sky-950/30' : ''}`}>
                        <td className="py-1 pr-3">
                          <span className="text-white font-semibold">{label}</span>
                          <span className="text-slate-600 ml-1">({key})</span>
                        </td>
                        <td className="py-1 pr-3 text-slate-400">{ovSrc}</td>
                        <td className="py-1 pr-3 text-slate-500">{getOverlayLevelLabel(key)}</td>
                        <td className="py-1"><StatusBadge status={status} /></td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>

          {/* ── Section 3: Open-Meteo Variables ── */}
          <div className="bg-slate-950 rounded-lg p-3 border border-slate-800">
            <div className="flex items-center justify-between border-b border-slate-800 pb-1.5 mb-2">
              <div className="text-[10px] font-bold text-slate-400 uppercase tracking-wider font-sans">
                OPEN-METEO — ATMOSPHERIC VARIABLES
              </div>
              {src && (
                <div className="text-[9px] text-slate-500 font-sans">
                  Model: <span className="text-slate-300">{src.model || 'best_match'}</span>
                  {' · '}
                  Cache: <span className={src.cache_status === 'fresh' ? 'text-emerald-400' : 'text-amber-400'}>
                    {src.cache_status?.toUpperCase() || '—'}
                  </span>
                </div>
              )}
            </div>
            {omLoading && (
              <div className="flex items-center gap-2 py-2 text-sky-400">
                <div className="w-3 h-3 border-2 border-sky-400/30 border-t-sky-400 rounded-full animate-spin" />
                <span>Fetching Open-Meteo data…</span>
              </div>
            )}
            {!omLoading && (
              <table className="w-full text-[10px] border-collapse">
                <thead>
                  <tr className="border-b border-slate-800 text-slate-500 text-[9px] uppercase tracking-wider">
                    <th className="text-left py-1 pr-3 font-semibold">Variable</th>
                    <th className="text-left py-1 pr-3 font-semibold">Source</th>
                    <th className="text-left py-1 pr-3 font-semibold">Level</th>
                    <th className="text-left py-1 pr-3 font-semibold">Current Value</th>
                    <th className="text-left py-1 font-semibold">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {OPEN_METEO_VARS.map(({ key, label, unit, varName }) => {
                    const val = cur?.[varName];
                    const hasData = val != null;
                    return (
                      <tr key={key} className="border-b border-slate-800/50">
                        <td className="py-1 pr-3 text-white font-semibold">{label}</td>
                        <td className="py-1 pr-3 text-slate-400">Open-Meteo</td>
                        <td className="py-1 pr-3 text-slate-500">surface/point</td>
                        <td className="py-1 pr-3">
                          {hasData
                            ? <span className="text-emerald-300">{typeof val === 'number' ? val.toFixed(1) : val} {unit}</span>
                            : <span className="text-slate-600">—</span>
                          }
                        </td>
                        <td className="py-1">
                          <StatusBadge status={cur ? (hasData ? 'AVAILABLE' : 'UNAVAILABLE') : 'UNAVAILABLE'} />
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
          </div>

          {/* ── Section 4: Marine Variables ── */}
          <div className="bg-slate-950 rounded-lg p-3 border border-slate-800">
            <div className="text-[10px] font-bold text-slate-400 uppercase tracking-wider border-b border-slate-800 pb-1.5 mb-2 font-sans">
              OPEN-METEO MARINE — OCEAN / COASTAL VARIABLES
            </div>
            {!hasMarine && !omLoading && (
              <div className="text-[10px] text-slate-500 mb-2 font-sans italic">
                Marine data unavailable for this location (inland coordinate or API not reached).
              </div>
            )}
            <table className="w-full text-[10px] border-collapse">
              <thead>
                <tr className="border-b border-slate-800 text-slate-500 text-[9px] uppercase tracking-wider">
                  <th className="text-left py-1 pr-3 font-semibold">Variable</th>
                  <th className="text-left py-1 pr-3 font-semibold">Source</th>
                  <th className="text-left py-1 pr-3 font-semibold">Level</th>
                  <th className="text-left py-1 pr-3 font-semibold">Current Value</th>
                  <th className="text-left py-1 font-semibold">Status</th>
                </tr>
              </thead>
              <tbody>
                {MARINE_VARS.map(({ key, label, unit, varName }) => {
                  const val = marine?.[varName];
                  const hasData = val != null;
                  return (
                    <tr key={key} className="border-b border-slate-800/50">
                      <td className="py-1 pr-3 text-white font-semibold">{label}</td>
                      <td className="py-1 pr-3 text-slate-400">Open-Meteo Marine</td>
                      <td className="py-1 pr-3 text-slate-500">marine surface</td>
                      <td className="py-1 pr-3">
                        {hasData
                          ? <span className="text-cyan-300">{typeof val === 'number' ? val.toFixed(2) : val} {unit}</span>
                          : <span className="text-slate-600">—</span>
                        }
                      </td>
                      <td className="py-1">
                        <StatusBadge status={hasData ? 'AVAILABLE' : 'UNAVAILABLE'} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {/* ── Section 5: Future Cyclone Tracking Architecture ── */}
          <div className="bg-slate-950 rounded-lg p-3 border border-slate-800">
            <div className="text-[10px] font-bold text-slate-400 uppercase tracking-wider border-b border-slate-800 pb-1.5 mb-2 font-sans">
              FUTURE CYCLONE TRACKING DATA ARCHITECTURE
            </div>
            <div className="text-[9px] text-slate-500 mb-2 font-sans italic">
              Prepared data fields for future cyclone tracking. No ML or tracking is computed yet.
            </div>
            <table className="w-full text-[10px] border-collapse">
              <thead>
                <tr className="border-b border-slate-800 text-slate-500 text-[9px] uppercase tracking-wider">
                  <th className="text-left py-1 pr-3 font-semibold">Field</th>
                  <th className="text-left py-1 pr-3 font-semibold">Data Source</th>
                  <th className="text-left py-1 font-semibold">Status</th>
                </tr>
              </thead>
              <tbody>
                {CYCLONE_TRACKING_FIELDS.map(({ field, available, source }) => (
                  <tr key={field} className="border-b border-slate-800/50">
                    <td className="py-1 pr-3 text-white font-mono">{field}</td>
                    <td className="py-1 pr-3 text-slate-400">{source}</td>
                    <td className="py-1">
                      <StatusBadge status={available ? 'AVAILABLE' : 'UNAVAILABLE'} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {/* ── Section 6: API Plan Note ── */}
          <div className="bg-amber-950/20 border border-amber-800/40 rounded-lg p-3">
            <div className="text-[10px] font-bold text-amber-400 uppercase tracking-wider mb-1 font-sans">
              API PLAN NOTE — WINDY MAP FORECAST (TESTING TIER)
            </div>
            <p className="text-[10px] text-slate-400 leading-relaxed font-sans">
              The current Windy API key uses the <strong className="text-amber-300">Map Forecast Testing plan</strong>.
              Overlays marked <span className="text-amber-300 font-bold">PLAN LIMITED</span> are not available under this tier.
              Satellite, Radar, Air Quality, Ocean Currents, and some marine overlays require a higher plan.
              Do not attempt to use unavailable overlays — they will silently fail.
            </p>
          </div>

        </div>

        {/* Footer */}
        <div className="px-4 py-2.5 bg-slate-950 border-t border-slate-800 flex items-center justify-between shrink-0">
          <button
            onClick={fetchOpenMeteo}
            disabled={omLoading}
            className="px-2.5 py-1 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded text-[10px] font-semibold transition-colors cursor-pointer border border-slate-700 disabled:opacity-50 flex items-center gap-1"
          >
            <span className={`material-symbols-outlined text-[13px] ${omLoading ? 'animate-spin' : ''}`}>refresh</span>
            Refresh Data
          </button>
          <button
            onClick={onClose}
            className="px-3 py-1 bg-slate-800 hover:bg-slate-700 text-white rounded text-xs font-semibold transition-colors cursor-pointer"
          >
            Close
          </button>
        </div>
      </div>
    </div>
  );
};

export default MetDataInventoryPanel;
