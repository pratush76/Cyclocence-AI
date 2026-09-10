import { useState, useEffect, useMemo, useCallback } from 'react';
import { getWeatherForecast } from '../services/api';

/**
 * WeatherForecastPanel — Professional meteorological forecast timeline
 * Phase 1: Real Meteorological Foundation (Open-Meteo)
 *
 * Default: collapsed / compact summary bar
 * Expanded: scrollable 168-hour timeline + 7-day daily forecast
 * Display: TIME | WEATHER | TEMP | FEELS LIKE | RAIN | PRECIP | WIND | GUST | DIRECTION | PRESSURE | CLOUDS
 */

function weatherCodeIcon(code) {
  if (code == null) return '—';
  if (code === 0) return '☀️';
  if (code === 1) return '🌤️';
  if (code === 2) return '⛅';
  if (code === 3) return '☁️';
  if (code <= 49) return '🌫️';
  if (code <= 55) return '🌧️';
  if (code <= 65) return '🌧️';
  if (code <= 75) return '🌨️';
  if (code <= 82) return '🌧️';
  if (code <= 99) return '⛈️';
  return '🌪️';
}

function windDirCardinal(deg) {
  if (deg == null) return '—';
  const directions = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'];
  return directions[Math.round(deg / 45) % 8];
}

function formatHour(isoStr) {
  try {
    const d = new Date(isoStr);
    return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false });
  } catch {
    return '—';
  }
}

function formatDayName(dateStr) {
  try {
    const d = new Date(dateStr);
    return d.toLocaleDateString([], { weekday: 'short', month: 'short', day: 'numeric' });
  } catch {
    return dateStr;
  }
}

const WeatherForecastPanel = ({
  selectedLocation = { lat: 16.5, lon: 86.5 },
  onWeatherData = null,
}) => {
  const [isExpanded, setIsExpanded] = useState(false);
  const [forecastData, setForecastData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);

  const fetchForecast = useCallback(async (lat, lon) => {
    if (lat == null || lon == null) return;
    setLoading(true);
    setError(null);

    try {
      const data = await getWeatherForecast(lat, lon);
      if (data && data.status === 'ok') {
        setForecastData(data);
        if (onWeatherData) onWeatherData(data);
      } else {
        setError(data?.error || 'Weather data unavailable');
      }
    } catch (err) {
      setError('Weather data unavailable');
    } finally {
      setLoading(false);
    }
  }, [onWeatherData]);

  useEffect(() => {
    const lat = selectedLocation?.lat;
    const lon = selectedLocation?.lon;
    if (lat != null && lon != null) {
      fetchForecast(lat, lon);
    }
  }, [selectedLocation?.lat, selectedLocation?.lon, fetchForecast]);

  const cur = forecastData?.current;
  const src = forecastData?.source;
  const hourly = forecastData?.hourly || [];
  const daily = forecastData?.daily || [];

  const visibleHourly = useMemo(() => {
    if (!hourly.length) return [];
    const now = new Date();
    return hourly.filter(h => {
      try { return new Date(h.time) >= new Date(now.getTime() - 3600000); } catch { return false; }
    }).slice(0, 48);
  }, [hourly]);

  const latStr = typeof selectedLocation?.lat === 'number' ? selectedLocation.lat.toFixed(4) : '—';
  const lonStr = typeof selectedLocation?.lon === 'number' ? selectedLocation.lon.toFixed(4) : '—';

  return (
    <div
      className={`absolute bottom-0 left-0 right-0 z-20 transition-all duration-200 ease-in-out bg-slate-900/95 backdrop-blur-md border-t border-slate-700/80 shadow-2xl flex flex-col font-sans ${
        isExpanded ? 'max-h-[55vh]' : 'h-[44px]'
      }`}
    >
      {/* ── Compact Bar (Always Visible) ── */}
      <div
        className="flex items-center justify-between px-3 md:px-4 h-[44px] shrink-0 cursor-pointer select-none"
        onClick={() => setIsExpanded(prev => !prev)}
      >
        {/* Left: Location Coordinates & Real Conditions */}
        <div className="flex items-center gap-3 overflow-hidden">
          <div className="flex items-center gap-1.5 text-xs text-slate-300 font-mono shrink-0">
            <span className="material-symbols-outlined text-sky-400 text-[16px]">location_on</span>
            <span>{latStr}°N, {lonStr}°E</span>
          </div>

          {cur && !loading && (
            <div className="flex items-center gap-3 text-xs font-mono text-slate-200 overflow-x-auto scrollbar-none">
              <span className="text-base">{weatherCodeIcon(cur.weather_code)}</span>
              <span className="text-white font-bold text-sm">
                {cur.temperature != null ? `${cur.temperature} °C` : 'Unavailable'}
              </span>
              <span className="text-slate-400 hidden sm:inline">
                Feels: {cur.apparent_temperature != null ? `${cur.apparent_temperature} °C` : '—'}
              </span>
              <span className="text-slate-400 hidden md:inline">
                Wind: {cur.wind_speed != null ? `${cur.wind_speed} km/h ${windDirCardinal(cur.wind_direction)}` : '—'}
              </span>
              <span className="text-slate-400 hidden lg:inline">
                Pressure: {cur.pressure_msl != null ? `${cur.pressure_msl} hPa` : (cur.surface_pressure != null ? `${cur.surface_pressure} hPa` : '—')}
              </span>
              <span className="text-slate-400 hidden xl:inline">
                Rain: {cur.rain != null ? `${cur.rain} mm` : '0 mm'}
              </span>
              <span className="text-slate-400 hidden xl:inline">
                Clouds: {cur.cloud_cover != null ? `${cur.cloud_cover} %` : '—'}
              </span>
            </div>
          )}

          {loading && (
            <div className="flex items-center gap-1.5 text-xs text-sky-400 font-mono">
              <div className="w-3 h-3 border-2 border-sky-400/30 border-t-sky-400 rounded-full animate-spin"></div>
              <span>Fetching real forecast...</span>
            </div>
          )}

          {error && !loading && (
            <span className="text-xs text-amber-400 font-mono">{error}</span>
          )}
        </div>

        {/* Right: Expand / Minimize toggle */}
        <div className="flex items-center gap-2">
          {src && (
            <span className="hidden md:inline text-[10px] font-mono text-slate-400 bg-slate-950 px-2 py-0.5 rounded border border-slate-800">
              Source: {src.provider} ({src.cache_status.toUpperCase()})
            </span>
          )}
          <button
            onClick={(e) => { e.stopPropagation(); setIsExpanded(prev => !prev); }}
            className="flex items-center gap-1 px-2.5 py-1 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded text-xs font-medium border border-slate-700 transition-colors shrink-0 cursor-pointer"
          >
            <span>{isExpanded ? 'Hide Forecast' : 'Hourly & 7-Day Forecast'}</span>
            <span className="material-symbols-outlined text-[16px]">
              {isExpanded ? 'expand_more' : 'expand_less'}
            </span>
          </button>
        </div>
      </div>

      {/* ── Expanded Content (Hourly & 7-Day Outlook) ── */}
      {isExpanded && (
        <div className="flex-1 overflow-y-auto px-3 md:px-4 pb-3 pt-1 flex flex-col gap-3 font-mono">
          {/* Hourly Timeline */}
          {visibleHourly.length > 0 && (
            <div>
              <div className="flex items-center justify-between text-[10px] font-bold text-slate-400 uppercase tracking-wider mb-1.5 font-mono">
                <span>HOURLY FORECAST (TIME | WEATHER | TEMP | FEELS | RAIN | WIND | GUST | DIR | PRESSURE | CLOUDS)</span>
                <span className="text-slate-500 font-normal">Provider: {src?.provider || 'Open-Meteo'}</span>
              </div>
              <div className="overflow-x-auto scrollbar-none pb-1">
                <div className="flex gap-1" style={{ minWidth: 'max-content' }}>
                  {visibleHourly.map((h, idx) => (
                    <div
                      key={idx}
                      className={`flex flex-col items-center px-2.5 py-2 rounded border min-w-[78px] text-center text-[10px] ${
                        idx === 0
                          ? 'bg-sky-950/40 border-sky-600/50 text-white'
                          : 'bg-slate-900/80 border-slate-800 text-slate-300'
                      }`}
                    >
                      <span className="text-[10px] text-slate-400 font-bold">{formatHour(h.time)}</span>
                      <span className="text-base my-0.5">{weatherCodeIcon(h.weather_code)}</span>
                      <span className="text-xs font-bold text-white">
                        {h.temperature != null ? `${h.temperature}°` : '—'}
                      </span>
                      <span className="text-[9px] text-slate-400">
                        {h.apparent_temperature != null ? `(${h.apparent_temperature}°)` : ''}
                      </span>
                      <span className="text-[9px] text-sky-300 mt-1">
                        💧 {h.precipitation != null ? `${h.precipitation}m` : '0m'}
                      </span>
                      <span className="text-[9px] text-slate-300">
                        💨 {h.wind_speed != null ? `${h.wind_speed}k` : '—'}
                      </span>
                      <span className="text-[8px] text-slate-400 font-semibold">
                        {windDirCardinal(h.wind_direction)}
                      </span>
                      <span className="text-[8px] text-slate-500 mt-0.5">
                        {h.pressure_msl != null ? `${Math.round(h.pressure_msl)}hPa` : (h.surface_pressure != null ? `${Math.round(h.surface_pressure)}hPa` : '')}
                      </span>
                      <span className="text-[8px] text-slate-400 mt-0.5">
                        ☁️ {h.cloud_cover != null ? `${h.cloud_cover}%` : '—'}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}

          {/* 7-Day Outlook */}
          {daily.length > 0 && (
            <div>
              <div className="text-[10px] font-bold text-slate-400 uppercase tracking-wider mb-1.5 font-mono">
                7-DAY METEOROLOGICAL OUTLOOK (DAILY HIGH / LOW, WIND, RAIN, SUNRISE/SUNSET)
              </div>
              <div className="overflow-x-auto scrollbar-none">
                <div className="flex gap-1.5" style={{ minWidth: 'max-content' }}>
                  {daily.map((d, idx) => (
                    <div
                      key={idx}
                      className={`flex flex-col items-center px-3 py-2 rounded border min-w-[110px] text-center ${
                        idx === 0
                          ? 'bg-sky-950/30 border-sky-700/40 text-white'
                          : 'bg-slate-900/80 border-slate-800 text-slate-300'
                      }`}
                    >
                      <span className="text-[10px] font-semibold text-slate-300 mb-0.5">
                        {idx === 0 ? 'Today' : formatDayName(d.date)}
                      </span>
                      <span className="text-lg my-0.5">{weatherCodeIcon(d.weather_code)}</span>
                      <div className="text-xs font-bold text-white">
                        {d.temperature_max != null ? `${d.temperature_max}°` : '—'}
                        <span className="text-slate-500 font-normal"> / </span>
                        <span className="text-slate-400 font-normal">
                          {d.temperature_min != null ? `${d.temperature_min}°` : '—'}
                        </span>
                      </div>
                      <div className="text-[9px] text-sky-300 mt-1">
                        🌧 {d.precipitation_sum != null ? `${d.precipitation_sum} mm` : '0 mm'}
                      </div>
                      <div className="text-[9px] text-slate-400">
                        💨 {d.wind_speed_max != null ? `${d.wind_speed_max} km/h` : '—'}
                      </div>
                      <div className="text-[8px] text-slate-500 mt-1">
                        🌅 {d.sunrise ? new Date(d.sunrise).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '—'}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};

export default WeatherForecastPanel;
