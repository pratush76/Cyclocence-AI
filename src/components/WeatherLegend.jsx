/**
 * WeatherLegend — Professional Dynamic Meteorological Legend
 *
 * Displays color-coded scale with units for the active Windy overlay and altitude level.
 */
const LEGEND_CONFIG = {
  wind: {
    title: 'WIND SPEED',
    unit: 'km/h',
    stops: [
      { color: '#3b82f6', label: '0' },
      { color: '#06b6d4', label: '15' },
      { color: '#22c55e', label: '30' },
      { color: '#eab308', label: '50' },
      { color: '#f97316', label: '70' },
      { color: '#ef4444', label: '90+' },
    ],
  },
  gust: {
    title: 'WIND GUSTS',
    unit: 'km/h',
    stops: [
      { color: '#3b82f6', label: '0' },
      { color: '#06b6d4', label: '25' },
      { color: '#22c55e', label: '50' },
      { color: '#eab308', label: '75' },
      { color: '#f97316', label: '100' },
      { color: '#ef4444', label: '130+' },
    ],
  },
  temp: {
    title: 'TEMPERATURE',
    unit: '°C',
    stops: [
      { color: '#3b82f6', label: '10°' },
      { color: '#06b6d4', label: '15°' },
      { color: '#22c55e', label: '20°' },
      { color: '#eab308', label: '25°' },
      { color: '#f97316', label: '30°' },
      { color: '#ef4444', label: '35°' },
      { color: '#dc2626', label: '40°+' },
    ],
  },
  dewpoint: {
    title: 'DEW POINT',
    unit: '°C',
    stops: [
      { color: '#1e3a8a', label: '0°' },
      { color: '#0284c7', label: '10°' },
      { color: '#10b981', label: '18°' },
      { color: '#eab308', label: '22°' },
      { color: '#ef4444', label: '26°+' },
    ],
  },
  humidity: {
    title: 'HUMIDITY',
    unit: '%',
    stops: [
      { color: '#e2e8f0', label: '20%' },
      { color: '#93c5fd', label: '40%' },
      { color: '#3b82f6', label: '60%' },
      { color: '#1d4ed8', label: '80%' },
      { color: '#1e1b4b', label: '100%' },
    ],
  },
  rh: {
    title: 'HUMIDITY',
    unit: '%',
    stops: [
      { color: '#e2e8f0', label: '20%' },
      { color: '#93c5fd', label: '40%' },
      { color: '#3b82f6', label: '60%' },
      { color: '#1d4ed8', label: '80%' },
      { color: '#1e1b4b', label: '100%' },
    ],
  },
  rain: {
    title: 'PRECIPITATION',
    unit: 'mm/h',
    stops: [
      { color: '#1e293b', label: '0' },
      { color: '#38bdf8', label: '1' },
      { color: '#3b82f6', label: '5' },
      { color: '#22c55e', label: '15' },
      { color: '#eab308', label: '30' },
      { color: '#ef4444', label: '50+' },
    ],
  },
  rainAccu: {
    title: 'ACCUMULATED RAIN',
    unit: 'mm',
    stops: [
      { color: '#0f172a', label: '0' },
      { color: '#38bdf8', label: '10' },
      { color: '#22c55e', label: '30' },
      { color: '#eab308', label: '70' },
      { color: '#ef4444', label: '150+' },
    ],
  },
  pressure: {
    title: 'PRESSURE',
    unit: 'hPa',
    stops: [
      { color: '#7c3aed', label: '980' },
      { color: '#3b82f6', label: '1000' },
      { color: '#06b6d4', label: '1008' },
      { color: '#22c55e', label: '1013' },
      { color: '#eab308', label: '1020' },
      { color: '#f97316', label: '1030+' },
    ],
  },
  clouds: {
    title: 'CLOUD COVER',
    unit: '%',
    stops: [
      { color: '#0f172a', label: '0%' },
      { color: '#334155', label: '25%' },
      { color: '#64748b', label: '50%' },
      { color: '#94a3b8', label: '75%' },
      { color: '#e2e8f0', label: '100%' },
    ],
  },
  lowClouds: {
    title: 'LOW CLOUDS',
    unit: '%',
    stops: [
      { color: '#0f172a', label: '0%' },
      { color: '#334155', label: '25%' },
      { color: '#64748b', label: '50%' },
      { color: '#94a3b8', label: '75%' },
      { color: '#e2e8f0', label: '100%' },
    ],
  },
  cbase: {
    title: 'CLOUD BASE',
    unit: 'm',
    stops: [
      { color: '#ef4444', label: '200m' },
      { color: '#f97316', label: '500m' },
      { color: '#eab308', label: '1000m' },
      { color: '#22c55e', label: '2000m' },
      { color: '#3b82f6', label: '3000m+' },
    ],
  },
  visibility: {
    title: 'VISIBILITY',
    unit: 'km',
    stops: [
      { color: '#ef4444', label: '1' },
      { color: '#f97316', label: '4' },
      { color: '#eab308', label: '10' },
      { color: '#22c55e', label: '20' },
      { color: '#3b82f6', label: '40+' },
    ],
  },
  cape: {
    title: 'CAPE INDEX',
    unit: 'J/kg',
    stops: [
      { color: '#0f172a', label: '0' },
      { color: '#22c55e', label: '500' },
      { color: '#eab308', label: '1000' },
      { color: '#f97316', label: '2000' },
      { color: '#ef4444', label: '3000+' },
    ],
  },
  waves: {
    title: 'WAVE HEIGHT',
    unit: 'm',
    stops: [
      { color: '#0f172a', label: '0' },
      { color: '#0284c7', label: '1' },
      { color: '#06b6d4', label: '2' },
      { color: '#eab308', label: '4' },
      { color: '#ef4444', label: '6+' },
    ],
  },
  swell1: {
    title: 'SWELL',
    unit: 'm',
    stops: [
      { color: '#0f172a', label: '0' },
      { color: '#0284c7', label: '1' },
      { color: '#06b6d4', label: '2' },
      { color: '#eab308', label: '4' },
      { color: '#ef4444', label: '6+' },
    ],
  },
  marine: {
    title: 'WAVE HEIGHT',
    unit: 'm',
    stops: [
      { color: '#0f172a', label: '0' },
      { color: '#0284c7', label: '1' },
      { color: '#06b6d4', label: '2' },
      { color: '#eab308', label: '4' },
      { color: '#ef4444', label: '6+' },
    ],
  },
};

const WeatherLegend = ({ activeLayer = 'wind', activeLevel = 'surface' }) => {
  const overlayKey = activeLayer === 'marine' ? 'waves' : activeLayer;
  const config = LEGEND_CONFIG[overlayKey] || LEGEND_CONFIG.wind;

  const gradientCSS = `linear-gradient(to right, ${config.stops.map(s => s.color).join(', ')})`;

  return (
    <div className="absolute bottom-20 left-3 z-20 bg-slate-900/90 backdrop-blur-md border border-slate-700/80 rounded-lg p-2.5 shadow-lg hidden sm:block font-sans min-w-[190px]">
      <div className="flex items-center justify-between text-[9px] font-bold text-slate-400 uppercase tracking-wider mb-1.5 border-b border-slate-800 pb-1">
        <div className="flex items-center gap-1.5">
          <span>{config.title}</span>
          {activeLevel && activeLevel !== 'surface' && (
            <span className="text-[8px] px-1 py-0.2 rounded bg-amber-950 text-amber-300 font-mono">
              {activeLevel}
            </span>
          )}
        </div>
        <span className="text-slate-500 font-mono lowercase">{config.unit}</span>
      </div>

      {/* Discrete scale bar */}
      <div
        className="w-full h-2 rounded-sm mb-1"
        style={{ background: gradientCSS }}
      />

      {/* Value ticks */}
      <div className="flex justify-between text-[8px] text-slate-400 font-mono">
        {config.stops.map((stop, idx) => (
          <span key={idx}>{stop.label}</span>
        ))}
      </div>
    </div>
  );
};

export default WeatherLegend;
