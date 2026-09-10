import { useState, useEffect, useCallback } from 'react';
import { getWeatherForecast } from '../services/api';

/**
 * LocationWeatherPanel — Professional Selected Location Inspector
 * Phase 1: Real Meteorological Foundation (Open-Meteo)
 *
 * Displays complete atmospheric, marine, and data provenance telemetry:
 * - Coordinates & Timezone
 * - Atmospheric: Temp, Feels Like, Humidity, Wind, Wind Gust, Direction, Pressure MSL, Surface Pressure, Rain, Precip, Cloud Cover
 * - Marine (when available): Sea Surface Temp, Wave Height, Wave Direction, Wave Period
 * - Source Metadata: Provider, Model, Valid Time, Retrieved Time, Freshness Status
 */

function windDirCardinal(deg) {
  if (deg == null) return '—';
  const directions = ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE', 'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW'];
  return directions[Math.round(deg / 22.5) % 16];
}

function weatherCodeIcon(code) {
  if (code == null) return '—';
  if (code === 0) return '☀️';
  if (code <= 3) return '🌤️';
  if (code <= 49) return '🌫️';
  if (code <= 55) return '🌧️';
  if (code <= 65) return '🌧️';
  if (code <= 75) return '🌨️';
  if (code <= 82) return '🌧️';
  if (code <= 99) return '⛈️';
  return '🌪️';
}

function formatIsoTime(isoStr) {
  if (!isoStr) return '—';
  try {
    const d = new Date(isoStr);
    return isNaN(d.getTime()) ? isoStr : d.toLocaleString([], {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      hour12: true,
    });
  } catch {
    return isoStr;
  }
}

const LocationWeatherPanel = ({
  location = null,
  isOpen = false,
  onClose = null,
}) => {
  const [weatherData, setWeatherData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);

  const fetchWeather = useCallback(async (lat, lon) => {
    if (lat == null || lon == null) return;
    setLoading(true);
    setError(null);

    try {
      const data = await getWeatherForecast(lat, lon);
      if (data && data.status === 'ok') {
        setWeatherData(data);
        // Safe development debug log (zero secrets)
        if (import.meta.env.DEV) {
          console.log(
            `[Weather] provider=${data.source?.provider || 'Open-Meteo'} lat=${Number(lat).toFixed(4)} lon=${Number(lon).toFixed(4)} ` +
            `valid=${data.source?.valid_time || 'N/A'} retrieved=${data.source?.retrieved_at || 'N/A'} cache=${data.source?.cache_status || 'fresh'}`
          );
        }
      } else {
        setError(data?.error || 'Weather data temporarily unavailable.');
      }
    } catch (err) {
      setError('Weather data temporarily unavailable.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (isOpen && location?.lat != null && location?.lon != null) {
      fetchWeather(location.lat, location.lon);
    }
  }, [isOpen, location?.lat, location?.lon, fetchWeather]);

  if (!isOpen) return null;

  const lat = location?.lat != null ? Number(location.lat).toFixed(4) : '—';
  const lon = location?.lon != null ? Number(location.lon).toFixed(4) : '—';
  const cur = weatherData?.current;
  const marine = weatherData?.marine;
  const src = weatherData?.source;
  const loc = weatherData?.location;

  const hasMarine = Boolean(
    marine &&
    (marine.sea_surface_temperature != null ||
     marine.wave_height != null ||
     marine.wave_period != null)
  );

  const statusBadgeColor =
    src?.cache_status === 'fresh' ? 'bg-emerald-950 text-emerald-300 border-emerald-700/50' :
    src?.cache_status === 'cached' ? 'bg-sky-950 text-sky-300 border-sky-700/50' :
    src?.cache_status === 'stale' ? 'bg-amber-950 text-amber-300 border-amber-700/50' :
    'bg-slate-800 text-slate-400 border-slate-700';

  return (
    <div
      className="absolute top-14 left-3 z-30 w-80 max-h-[85vh] bg-slate-900/95 backdrop-blur-md border border-slate-700/80 rounded-lg shadow-2xl overflow-y-auto font-sans"
    >
      {/* Header */}
      <div className="flex items-center justify-between px-3 py-2 bg-slate-950 border-b border-slate-800 sticky top-0 z-10">
        <div className="flex items-center gap-1.5">
          <span className="material-symbols-outlined text-sky-400 text-[16px]">location_on</span>
          <span className="text-xs font-bold text-white tracking-wide uppercase">SELECTED LOCATION</span>
        </div>
        <button
          onClick={onClose}
          className="text-slate-400 hover:text-white p-0.5 rounded transition-colors cursor-pointer"
          title="Close Inspector"
        >
          <span className="material-symbols-outlined text-[16px]">close</span>
        </button>
      </div>

      <div className="p-3 space-y-2.5 text-xs font-mono">
        {/* Coordinates & Location Metadata */}
        <div className="bg-slate-950/80 rounded p-2 border border-slate-800/80">
          <div className="text-[9px] font-bold text-slate-400 uppercase tracking-wider mb-1">COORDINATES & TIMEZONE</div>
          <div className="flex justify-between text-slate-300">
            <span>Latitude</span>
            <span className="text-white font-semibold">{lat}°</span>
          </div>
          <div className="flex justify-between text-slate-300 mt-0.5">
            <span>Longitude</span>
            <span className="text-white font-semibold">{lon}°</span>
          </div>
          <div className="flex justify-between text-slate-300 mt-0.5">
            <span>Timezone</span>
            <span className="text-sky-300 font-sans">{loc?.timezone || 'auto'}</span>
          </div>
        </div>

        {/* Loading state */}
        {loading && (
          <div className="flex items-center justify-center gap-2 py-4 text-sky-400">
            <div className="w-4 h-4 border-2 border-sky-400/30 border-t-sky-400 rounded-full animate-spin"></div>
            <span className="text-xs">Querying Open-Meteo API...</span>
          </div>
        )}

        {/* Error state */}
        {error && !loading && (
          <div className="bg-red-950/40 border border-red-800/60 rounded p-2.5 text-center">
            <p className="text-red-300 text-xs mb-2">{error}</p>
            <button
              onClick={() => fetchWeather(location?.lat, location?.lon)}
              className="bg-red-700 hover:bg-red-600 text-white px-3 py-1 rounded text-xs font-semibold cursor-pointer"
            >
              Retry
            </button>
          </div>
        )}

        {/* Real Meteorological Data */}
        {!loading && !error && cur && (
          <>
            {/* Atmospheric Observations */}
            <div className="bg-slate-950/80 rounded p-2.5 border border-slate-800/80 space-y-2">
              <div className="flex items-center justify-between border-b border-slate-800 pb-1">
                <span className="text-[9px] font-bold text-slate-400 uppercase tracking-wider">ATMOSPHERIC DATA</span>
                <span className="text-sm">{weatherCodeIcon(cur.weather_code)}</span>
              </div>

              <div className="grid grid-cols-2 gap-y-1.5 gap-x-2 text-[11px]">
                <div className="flex flex-col">
                  <span className="text-slate-400 text-[10px]">Temperature</span>
                  <span className="text-white font-bold text-sm">
                    {cur.temperature != null ? `${cur.temperature} °C` : 'Unavailable'}
                  </span>
                </div>
                <div className="flex flex-col">
                  <span className="text-slate-400 text-[10px]">Feels Like</span>
                  <span className="text-slate-200 font-medium">
                    {cur.apparent_temperature != null ? `${cur.apparent_temperature} °C` : 'Unavailable'}
                  </span>
                </div>

                <div className="flex flex-col">
                  <span className="text-slate-400 text-[10px]">Humidity</span>
                  <span className="text-slate-200">
                    {cur.humidity != null ? `${cur.humidity} %` : 'Unavailable'}
                  </span>
                </div>
                <div className="flex flex-col">
                  <span className="text-slate-400 text-[10px]">Cloud Cover</span>
                  <span className="text-slate-200">
                    {cur.cloud_cover != null ? `${cur.cloud_cover} %` : 'Unavailable'}
                  </span>
                </div>

                <div className="flex flex-col">
                  <span className="text-slate-400 text-[10px]">Wind Speed (10m)</span>
                  <span className="text-slate-200 font-semibold">
                    {cur.wind_speed != null ? `${cur.wind_speed} km/h` : 'Unavailable'}
                  </span>
                </div>
                <div className="flex flex-col">
                  <span className="text-slate-400 text-[10px]">Wind Gusts</span>
                  <span className="text-slate-200">
                    {cur.wind_gust != null ? `${cur.wind_gust} km/h` : 'Unavailable'}
                  </span>
                </div>

                <div className="flex flex-col col-span-2">
                  <span className="text-slate-400 text-[10px]">Wind Direction</span>
                  <span className="text-slate-200">
                    {cur.wind_direction != null ? `${windDirCardinal(cur.wind_direction)} (${cur.wind_direction}°)` : 'Unavailable'}
                  </span>
                </div>

                <div className="flex flex-col">
                  <span className="text-slate-400 text-[10px]">Pressure (MSL)</span>
                  <span className="text-slate-200">
                    {cur.pressure_msl != null ? `${cur.pressure_msl} hPa` : 'Unavailable'}
                  </span>
                </div>
                <div className="flex flex-col">
                  <span className="text-slate-400 text-[10px]">Surface Pressure</span>
                  <span className="text-slate-200">
                    {cur.surface_pressure != null ? `${cur.surface_pressure} hPa` : 'Unavailable'}
                  </span>
                </div>

                <div className="flex flex-col">
                  <span className="text-slate-400 text-[10px]">Precipitation</span>
                  <span className="text-sky-300">
                    {cur.precipitation != null ? `${cur.precipitation} mm` : 'Unavailable'}
                  </span>
                </div>
                <div className="flex flex-col">
                  <span className="text-slate-400 text-[10px]">Rain Rate</span>
                  <span className="text-sky-300">
                    {cur.rain != null ? `${cur.rain} mm` : 'Unavailable'}
                  </span>
                </div>
              </div>
            </div>

            {/* Marine Data (Ocean / Coastline) */}
            <div className="bg-slate-950/80 rounded p-2.5 border border-slate-800/80 space-y-1.5">
              <div className="text-[9px] font-bold text-slate-400 uppercase tracking-wider border-b border-slate-800 pb-1">
                MARINE METEOROLOGICAL DATA
              </div>
              {hasMarine ? (
                <div className="grid grid-cols-2 gap-y-1 text-[11px]">
                  <div>
                    <span className="text-slate-400 text-[10px]">Sea Surface Temp:</span>
                    <div className="text-cyan-300 font-medium">{marine.sea_surface_temperature != null ? `${marine.sea_surface_temperature} °C` : 'Unavailable'}</div>
                  </div>
                  <div>
                    <span className="text-slate-400 text-[10px]">Wave Height:</span>
                    <div className="text-cyan-300 font-medium">{marine.wave_height != null ? `${marine.wave_height} m` : 'Unavailable'}</div>
                  </div>
                  <div>
                    <span className="text-slate-400 text-[10px]">Wave Period:</span>
                    <div className="text-slate-200">{marine.wave_period != null ? `${marine.wave_period} s` : 'Unavailable'}</div>
                  </div>
                  <div>
                    <span className="text-slate-400 text-[10px]">Wave Direction:</span>
                    <div className="text-slate-200">{marine.wave_direction != null ? `${marine.wave_direction}°` : 'Unavailable'}</div>
                  </div>
                </div>
              ) : (
                <div className="text-slate-500 text-[10px] italic">
                  Marine wave/sea data unavailable for inland coordinates.
                </div>
              )}
            </div>

            {/* Provenance & Data Verification */}
            <div className="bg-slate-950/80 rounded p-2.5 border border-slate-800/80 space-y-1">
              <div className="flex items-center justify-between text-[9px] font-bold text-slate-400 uppercase tracking-wider border-b border-slate-800 pb-1">
                <span>DATA PROVENANCE</span>
                <span className={`px-1.5 py-0.2 rounded border text-[8px] uppercase font-bold ${statusBadgeColor}`}>
                  {src?.cache_status || 'FRESH'}
                </span>
              </div>
              <div className="flex justify-between text-[10px]">
                <span className="text-slate-400">Provider:</span>
                <span className="text-white font-semibold">{src?.provider || 'Open-Meteo'}</span>
              </div>
              <div className="flex justify-between text-[10px]">
                <span className="text-slate-400">Model:</span>
                <span className="text-slate-200">{src?.model || 'best_match'}</span>
              </div>
              <div className="flex justify-between text-[10px]">
                <span className="text-slate-400">Valid Time:</span>
                <span className="text-slate-200">{cur.time || src?.valid_time || '—'}</span>
              </div>
              <div className="flex justify-between text-[10px]">
                <span className="text-slate-400">Retrieved:</span>
                <span className="text-slate-400">{formatIsoTime(src?.retrieved_at)}</span>
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  );
};

export default LocationWeatherPanel;
