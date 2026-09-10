import { useState, useEffect, useMemo, useCallback } from 'react';
import { getPointWeatherForecast } from '../services/api';

const PARAMETERS = [
  {
    id: 'wind',
    label: 'Wind',
    title: 'Wind Speed Forecast',
    paramName: 'WIND SPEED',
    unit: 'km/h',
    icon: 'air',
    color: '#0ea5e9',
    strokeColor: '#38bdf8',
    gradientId: 'grad-wind',
    fillColor: 'rgba(14, 165, 233, 0.25)',
  },
  {
    id: 'rain',
    label: 'Rain',
    title: 'Rainfall Forecast',
    paramName: 'RAINFALL',
    unit: 'mm',
    icon: 'rainy',
    color: '#3b82f6',
    strokeColor: '#60a5fa',
    gradientId: 'grad-rain',
    fillColor: 'rgba(59, 130, 246, 0.25)',
  },
  {
    id: 'temp',
    label: 'Temperature',
    title: 'Temperature Forecast',
    paramName: 'TEMPERATURE',
    unit: '°C',
    icon: 'thermostat',
    color: '#f97316',
    strokeColor: '#fb923c',
    gradientId: 'grad-temp',
    fillColor: 'rgba(249, 115, 22, 0.25)',
  },
  {
    id: 'pressure',
    label: 'Pressure',
    title: 'Atmospheric Pressure Forecast',
    paramName: 'PRESSURE',
    unit: 'hPa',
    icon: 'compress',
    color: '#a855f7',
    strokeColor: '#c084fc',
    gradientId: 'grad-pressure',
    fillColor: 'rgba(168, 85, 247, 0.25)',
  },
  {
    id: 'humidity',
    label: 'Humidity',
    title: 'Relative Humidity Forecast',
    paramName: 'HUMIDITY',
    unit: '%',
    icon: 'humidity_percentage',
    color: '#06b6d4',
    strokeColor: '#22d3ee',
    gradientId: 'grad-humidity',
    fillColor: 'rgba(6, 182, 212, 0.25)',
  },
  {
    id: 'waves',
    label: 'Waves',
    title: 'Wave Height Forecast',
    paramName: 'WAVE HEIGHT',
    unit: 'm',
    icon: 'tsunami',
    color: '#14b8a6',
    strokeColor: '#2dd4bf',
    gradientId: 'grad-waves',
    fillColor: 'rgba(20, 184, 166, 0.25)',
  },
];

/**
 * Format ISO datetime string to 12-hour format e.g. "09 AM", "12 PM"
 */
function formatHourLabel(isoString, index) {
  if (!isoString) {
    const d = new Date();
    d.setHours(d.getHours() + index);
    return d.toLocaleTimeString([], { hour: '2-digit', hour12: true });
  }
  try {
    const d = new Date(isoString);
    if (isNaN(d.getTime())) return `+${index}h`;
    return d.toLocaleTimeString([], { hour: '2-digit', hour12: true });
  } catch (_) {
    return `+${index}h`;
  }
}

/**
 * WeatherGraphPanel
 *
 * Collapsible bottom panel providing:
 * - Real meteorological timeseries telemetry (Windy Point Forecast API v2 / ECMWF / GFS)
 * - Parameter-specific graphs (Wind, Rain, Temperature, Pressure, Humidity, Waves)
 * - Dynamic titles and clear metric units
 * - Map-click coordinate updates
 * - Cyclone context banner
 * - Zero fake/hardcoded values & non-crashing error handling
 */
const WeatherGraphPanel = ({
  selectedLocation = { lat: 16.5, lon: 86.5 },
  activeLayer = 'wind',
  onLayerChange = null,
  cyclone = null,
  pickerInfo = null,
}) => {
  const [isExpanded, setIsExpanded] = useState(false);
  const [forecastData, setForecastData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [hoveredIndex, setHoveredIndex] = useState(null);

  const activeParam = useMemo(() => {
    return PARAMETERS.find((p) => p.id === activeLayer) || PARAMETERS[0];
  }, [activeLayer]);

  // Fetch forecast data whenever selected location coordinates change
  const fetchForecast = useCallback(async (lat, lon) => {
    if (lat == null || lon == null) return;
    setLoading(true);
    setError(null);

    try {
      const data = await getPointWeatherForecast(lat, lon);
      if (data && data.hourly && Array.isArray(data.hourly.time) && data.hourly.time.length > 0) {
        setForecastData(data);
      } else {
        setError('Weather data unavailable for this location');
      }
    } catch (err) {
      console.warn('WeatherGraphPanel fetch notice:', err);
      setError('Weather data unavailable for this location');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const lat = selectedLocation?.lat;
    const lon = selectedLocation?.lon;
    if (lat != null && lon != null) {
      fetchForecast(lat, lon);
    }
  }, [selectedLocation?.lat, selectedLocation?.lon, fetchForecast]);

  // Extract relevant timeseries for the currently selected parameter (first 16 hours)
  const seriesData = useMemo(() => {
    if (!forecastData || !forecastData.hourly) {
      return { times: [], values: [], currentVal: null, minVal: null, maxVal: null };
    }

    const hourly = forecastData.hourly;
    const rawTimes = hourly.time || [];
    
    // Support parameter aliases (e.g. humidity/rh, rain/precip)
    let rawValues = hourly[activeParam.id];
    if (rawValues == null) {
      if (activeParam.id === 'humidity') rawValues = hourly.rh || [];
      else if (activeParam.id === 'rain') rawValues = hourly.precip || [];
    }
    if (!Array.isArray(rawValues)) rawValues = [];

    // Slice first 16 hours for a crisp, readable forecast
    const sliceCount = Math.min(16, Math.max(rawTimes.length, rawValues.length));
    const times = rawTimes.slice(0, sliceCount).map((t, idx) => formatHourLabel(t, idx));
    
    // Preserve genuine nulls — do NOT invent fake numbers or fill with arbitrary numbers
    const values = rawValues.slice(0, sliceCount).map((v) => (v != null && !isNaN(v) ? Number(v) : null));

    let currentVal = forecastData.current?.[activeParam.id];
    if (currentVal == null && activeParam.id === 'humidity') {
      currentVal = forecastData.current?.rh;
    }
    if (currentVal == null) {
      const firstValid = values.find((v) => v != null);
      if (firstValid != null) currentVal = firstValid;
    }

    // If Windy picker has live telemetry for this parameter at this exact instant, blend it
    if (pickerInfo && pickerInfo.overlay === activeParam.id && pickerInfo.displayValue != null) {
      const parsed = parseFloat(pickerInfo.displayValue);
      if (!isNaN(parsed)) currentVal = parsed;
    }

    const validVals = values.filter((v) => v != null);
    const minVal = validVals.length > 0 ? Math.min(...validVals) : (currentVal ?? null);
    const maxVal = validVals.length > 0 ? Math.max(...validVals) : (currentVal ?? null);

    return { times, values, currentVal, minVal, maxVal };
  }, [forecastData, activeParam.id, pickerInfo]);

  const handleSelectParam = (paramId) => {
    if (onLayerChange) {
      onLayerChange(paramId);
    }
  };

  // SVG Chart Dimensions & Calculations
  const chartWidth = 720;
  const chartHeight = 110;
  const paddingX = 35;
  const paddingY = 16;

  const points = useMemo(() => {
    const { values, minVal, maxVal } = seriesData;
    if (!values || values.length === 0) return [];

    const effectiveMin = (minVal != null && maxVal != null && minVal === maxVal)
      ? minVal - 1
      : (minVal ?? 0);
    const effectiveMax = (minVal != null && maxVal != null && minVal === maxVal)
      ? maxVal + 1
      : (maxVal ?? 10);
    const range = (effectiveMax - effectiveMin) || 1;
    const stepX = (chartWidth - paddingX * 2) / Math.max(1, values.length - 1);

    return values.map((val, idx) => {
      const x = paddingX + idx * stepX;
      if (val == null) {
        return { x, y: null, val: '—', time: seriesData.times[idx], isNull: true };
      }
      const normalizedY = (val - effectiveMin) / range;
      // Invert Y for SVG coordinates
      const y = chartHeight - paddingY - normalizedY * (chartHeight - paddingY * 2);
      return { x, y, val, time: seriesData.times[idx], isNull: false };
    });
  }, [seriesData, chartWidth, chartHeight, paddingX, paddingY]);

  // Construct SVG Polyline and Area path
  const { linePath, areaPath } = useMemo(() => {
    const validPoints = points.filter((p) => p.y != null);
    if (validPoints.length < 2) return { linePath: '', areaPath: '' };

    let lPath = `M ${validPoints[0].x} ${validPoints[0].y}`;
    for (let i = 1; i < validPoints.length; i++) {
      lPath += ` L ${validPoints[i].x} ${validPoints[i].y}`;
    }

    const aPath = `${lPath} L ${validPoints[validPoints.length - 1].x} ${chartHeight} L ${validPoints[0].x} ${chartHeight} Z`;

    return { linePath: lPath, areaPath: aPath };
  }, [points, chartHeight]);

  const currentLat = selectedLocation?.lat != null ? Number(selectedLocation.lat).toFixed(2) : '16.50';
  const currentLon = selectedLocation?.lon != null ? Number(selectedLocation.lon).toFixed(2) : '86.50';

  return (
    <div
      className={`absolute bottom-0 left-0 right-0 z-20 transition-all duration-300 ease-in-out backdrop-blur-md border-t border-outline-variant/60 shadow-2xl flex flex-col ${
        isExpanded
          ? 'bg-[#041b39]/95 max-h-[42vh] md:max-h-[35vh] h-[340px] md:h-[280px]'
          : 'bg-[#041b39]/90 h-12'
      }`}
    >
      {/* ── 1. Compact Header / Minimizer Bar (Always visible) ── */}
      <div className="flex items-center justify-between px-3 md:px-5 h-12 shrink-0 select-none border-b border-white/5">
        {/* Left: Status & Telemetry Pill */}
        <div
          onClick={() => setIsExpanded((prev) => !prev)}
          className="flex items-center gap-2 md:gap-3 cursor-pointer overflow-hidden flex-1 py-1"
        >
          <div
            className="w-7 h-7 rounded-md flex items-center justify-center text-white shrink-0 shadow-sm"
            style={{ backgroundColor: activeParam.color }}
          >
            <span className="material-symbols-outlined text-[18px]">{activeParam.icon}</span>
          </div>

          <div className="flex items-center gap-2 text-xs font-label-mono truncate">
            <span className="font-label-bold font-bold text-primary uppercase tracking-wide">
              {activeParam.title}
            </span>

            {/* Current Value pill */}
            {seriesData.currentVal != null && (
              <span className="bg-surface-container-low px-2 py-0.5 rounded border border-outline-variant font-bold text-on-surface">
                {seriesData.currentVal} {activeParam.unit}
              </span>
            )}

            {/* Coordinates / Cyclone context */}
            <span className="hidden sm:inline text-on-surface-variant text-[11px] truncate">
              {cyclone ? (
                <span className="text-error font-semibold">
                  🌀 {cyclone.name} ({currentLat}°N, {currentLon}°E)
                </span>
              ) : (
                <span>
                  📍 Location: {currentLat}°N, {currentLon}°E
                </span>
              )}
            </span>
          </div>
        </div>

        {/* Right: Expand / Minimize Button */}
        <button
          onClick={() => setIsExpanded((prev) => !prev)}
          className="flex items-center gap-1.5 px-3 py-1 bg-surface-container-low hover:bg-surface-container border border-outline-variant rounded text-xs font-label-bold text-primary transition-all ml-2 shrink-0 cursor-pointer shadow-sm"
          title={isExpanded ? 'Minimize weather graph' : 'Expand detailed weather forecast graph'}
        >
          <span className="material-symbols-outlined text-[16px]">
            {isExpanded ? 'keyboard_arrow_down' : 'keyboard_arrow_up'}
          </span>
          <span className="font-semibold">{isExpanded ? 'Minimize' : 'Expand'}</span>
        </button>
      </div>

      {/* ── 2. Expanded Detail Panel Body ── */}
      {isExpanded && (
        <div className="flex-1 flex flex-col p-3 md:p-4 overflow-y-auto overflow-x-hidden gap-2">
          {/* Top Controls: Parameter Selector & Metadata Row */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/5 pb-2">
            {/* Parameter Buttons */}
            <div className="flex items-center gap-1 bg-surface-container-lowest/80 p-1 rounded-lg border border-outline-variant/40 max-w-full overflow-x-auto">
              {PARAMETERS.map((param) => {
                const isActive = activeParam.id === param.id;
                return (
                  <button
                    key={param.id}
                    onClick={() => handleSelectParam(param.id)}
                    className={`flex items-center gap-1.5 px-2.5 py-1 rounded text-xs font-label-bold transition-all whitespace-nowrap cursor-pointer ${
                      isActive
                        ? 'bg-primary text-on-primary shadow-md ring-1 ring-primary/40 font-bold'
                        : 'text-on-surface hover:bg-surface-container-low'
                    }`}
                  >
                    <span className="material-symbols-outlined text-[15px]">{param.icon}</span>
                    <span>{param.label}</span>
                  </button>
                );
              })}
            </div>

            {/* Cyclone & Location Context Pill */}
            <div className="flex items-center gap-2 text-xs font-label-mono text-on-surface-variant">
              {cyclone ? (
                <div className="flex items-center gap-1 bg-error/15 text-error px-2 py-0.5 rounded border border-error/30 font-semibold">
                  <span className="material-symbols-outlined text-[14px]">cyclone</span>
                  <span>Cyclone: {cyclone.name}</span>
                </div>
              ) : null}
              <div className="bg-surface-container-low px-2 py-0.5 rounded border border-outline-variant text-[11px]">
                Target: {currentLat}°N, {currentLon}°E
              </div>
            </div>
          </div>

          {/* Loading / Error States */}
          {loading && (
            <div className="flex-1 flex items-center justify-center gap-2 text-xs font-label-mono text-primary py-6">
              <div className="w-4 h-4 border-2 border-primary border-t-transparent rounded-full animate-spin"></div>
              <span>Fetching meteorological timeseries telemetry...</span>
            </div>
          )}

          {error && !loading && (
            <div className="flex-1 flex items-center justify-center gap-3 text-xs font-label-mono text-on-error-container bg-error-container/40 border border-error/40 p-3 rounded-lg my-auto">
              <span className="material-symbols-outlined text-error text-[18px]">info</span>
              <span>{error}</span>
              <button
                onClick={() => fetchForecast(selectedLocation?.lat, selectedLocation?.lon)}
                className="bg-error text-on-error px-2 py-0.5 rounded font-bold hover:opacity-90 transition-opacity ml-2 cursor-pointer"
              >
                Retry
              </button>
            </div>
          )}

          {/* Main Graph & Metrics Display (When data is ready) */}
          {!loading && !error && seriesData.values.length > 0 && (
            <div className="flex-1 flex flex-col md:flex-row gap-3 items-stretch justify-between min-h-0">
              {/* Metric Highlights Sidebar */}
              <div className="flex md:flex-col justify-around md:justify-center gap-2 shrink-0 bg-surface-container-lowest/60 border border-outline-variant/40 rounded-lg p-2.5 text-xs font-label-mono min-w-[140px]">
                <div>
                  <div className="text-[10px] text-on-surface-variant uppercase tracking-wider">
                    {activeParam.paramName}
                  </div>
                  <div className="text-base md:text-lg font-bold text-primary flex items-baseline gap-1">
                    <span>{seriesData.currentVal ?? '—'}</span>
                    <span className="text-[11px] text-secondary font-normal">{activeParam.unit}</span>
                  </div>
                </div>

                <div className="hidden md:block w-full h-[1px] bg-outline-variant/40"></div>

                <div className="flex gap-3 md:flex-col md:gap-1 text-[11px]">
                  <div>
                    <span className="text-secondary">Peak: </span>
                    <span className="font-bold text-on-surface">
                      {seriesData.maxVal} {activeParam.unit}
                    </span>
                  </div>
                  <div>
                    <span className="text-secondary">Min: </span>
                    <span className="font-bold text-on-surface">
                      {seriesData.minVal} {activeParam.unit}
                    </span>
                  </div>
                </div>
              </div>

              {/* Main SVG Area Chart & Timeline */}
              <div className="flex-1 flex flex-col justify-between bg-surface-container-lowest/40 border border-outline-variant/30 rounded-lg p-2 min-h-0 relative">
                {/* SVG Visual Canvas */}
                <div className="relative w-full h-[100px] md:h-[110px]">
                  <svg
                    viewBox={`0 0 ${chartWidth} ${chartHeight}`}
                    className="w-full h-full overflow-visible"
                    preserveAspectRatio="none"
                  >
                    <defs>
                      <linearGradient id={activeParam.gradientId} x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stopColor={activeParam.color} stopOpacity="0.45" />
                        <stop offset="100%" stopColor={activeParam.color} stopOpacity="0.0" />
                      </linearGradient>
                    </defs>

                    {/* Subtle Horizontal Grid lines */}
                    <line
                      x1={paddingX}
                      y1={paddingY}
                      x2={chartWidth - paddingX}
                      y2={paddingY}
                      stroke="rgba(255,255,255,0.08)"
                      strokeDasharray="3 3"
                    />
                    <line
                      x1={paddingX}
                      y1={chartHeight / 2}
                      x2={chartWidth - paddingX}
                      y2={chartHeight / 2}
                      stroke="rgba(255,255,255,0.08)"
                      strokeDasharray="3 3"
                    />
                    <line
                      x1={paddingX}
                      y1={chartHeight - paddingY}
                      x2={chartWidth - paddingX}
                      y2={chartHeight - paddingY}
                      stroke="rgba(255,255,255,0.08)"
                      strokeDasharray="3 3"
                    />

                    {/* Gradient Area Fill */}
                    {areaPath && (
                      <path d={areaPath} fill={`url(#${activeParam.gradientId})`} />
                    )}

                    {/* Main Curve Stroke */}
                    {linePath && (
                      <path
                        d={linePath}
                        fill="none"
                        stroke={activeParam.strokeColor}
                        strokeWidth="2.5"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      />
                    )}

                    {/* Data Points and Tooltip Circles */}
                    {points.map((pt, idx) => (
                      <g key={idx}>
                        <circle
                          cx={pt.x}
                          cy={pt.y}
                          r={hoveredIndex === idx ? 5 : 3}
                          fill={activeParam.strokeColor}
                          stroke="#041b39"
                          strokeWidth="1.5"
                          className="transition-all cursor-pointer"
                          onMouseEnter={() => setHoveredIndex(idx)}
                          onMouseLeave={() => setHoveredIndex(null)}
                        />
                      </g>
                    ))}
                  </svg>
                </div>

                {/* Hourly Telemetry Values Table / Ribbon */}
                <div className="flex items-center justify-between w-full pt-1 border-t border-white/5 overflow-x-auto text-[10px] md:text-[11px] font-label-mono text-on-surface-variant">
                  {points.map((pt, idx) => {
                    // Show a subset on small screens to prevent overlap
                    const isHovered = hoveredIndex === idx;
                    return (
                      <div
                        key={idx}
                        onMouseEnter={() => setHoveredIndex(idx)}
                        onMouseLeave={() => setHoveredIndex(null)}
                        className={`flex flex-col items-center min-w-[36px] md:min-w-[42px] px-0.5 py-0.5 rounded cursor-pointer transition-colors ${
                          isHovered ? 'bg-primary/20 text-primary font-bold' : ''
                        }`}
                      >
                        <span className="text-[9px] md:text-[10px] text-secondary">{pt.time}</span>
                        <span className="font-bold text-on-surface">{pt.val}</span>
                      </div>
                    );
                  })}
                </div>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};

export default WeatherGraphPanel;
