/**
 * Centralized Meteorological Registry — Single Source of Truth
 *
 * Every meteorological parameter, overlay, level classification, and legend config
 * lives HERE. All components import from this file instead of maintaining their own copies.
 *
 * Architecture:
 *   Windy  → interactive weather-map visualization (overlays)
 *   Open-Meteo → numerical weather data (point values, forecasts, marine, pressure-levels)
 */

// ═══════════════════════════════════════════════════════════════
// LEVEL TYPE CLASSIFICATIONS
// ═══════════════════════════════════════════════════════════════

/** Level types for overlay context-sensitive level control */
export const LEVEL_TYPES = {
  PRESSURE_LEVELS: 'pressure_levels',
  SURFACE_ONLY: 'surface_only',
  MSLP: 'mslp',
  MARINE: 'marine',
};

/** All available pressure level labels */
export const LEVEL_LABELS = {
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

// ═══════════════════════════════════════════════════════════════
// METEOROLOGICAL PARAMETER REGISTRY
// ═══════════════════════════════════════════════════════════════

/**
 * Each entry defines a canonical meteorological parameter.
 * Fields:
 *   id              — unique key (used as Windy overlay key where applicable)
 *   label           — display name
 *   emoji           — icon for compact UI
 *   category        — atmosphere | precipitation | surface | marine | remote_sensing | air_quality
 *   windyOverlay    — Windy overlay key, or null if no map visualization
 *   openMeteoVars   — Open-Meteo variable names this maps to
 *   unit            — display unit
 *   pointData       — whether Open-Meteo can provide numerical point values
 *   mapVisualization — whether Windy can provide map visualization
 *   levelType       — one of LEVEL_TYPES values
 *   legendConfig    — color scale stops for the legend
 */
export const MET_REGISTRY = [
  // ── Atmosphere ──
  {
    id: 'wind',
    label: 'Wind',
    emoji: '🌬️',
    category: 'atmosphere',
    windyOverlay: 'wind',
    openMeteoVars: ['wind_speed_10m', 'wind_direction_10m', 'wind_gusts_10m'],
    unit: 'km/h',
    pointData: true,
    mapVisualization: true,
    levelType: LEVEL_TYPES.PRESSURE_LEVELS,
    legendConfig: {
      title: 'WIND SPEED', unit: 'km/h',
      stops: [
        { color: '#3b82f6', label: '0' },
        { color: '#06b6d4', label: '15' },
        { color: '#22c55e', label: '30' },
        { color: '#eab308', label: '50' },
        { color: '#f97316', label: '70' },
        { color: '#ef4444', label: '90+' },
      ],
    },
  },
  {
    id: 'gust',
    label: 'Gusts',
    emoji: '💨',
    category: 'atmosphere',
    windyOverlay: 'gust',
    openMeteoVars: ['wind_gusts_10m'],
    unit: 'km/h',
    pointData: true,
    mapVisualization: true,
    levelType: LEVEL_TYPES.PRESSURE_LEVELS,
    legendConfig: {
      title: 'WIND GUSTS', unit: 'km/h',
      stops: [
        { color: '#3b82f6', label: '0' },
        { color: '#06b6d4', label: '25' },
        { color: '#22c55e', label: '50' },
        { color: '#eab308', label: '75' },
        { color: '#f97316', label: '100' },
        { color: '#ef4444', label: '130+' },
      ],
    },
  },
  {
    id: 'temp',
    label: 'Temperature',
    emoji: '🌡️',
    category: 'atmosphere',
    windyOverlay: 'temp',
    openMeteoVars: ['temperature_2m', 'apparent_temperature'],
    unit: '°C',
    pointData: true,
    mapVisualization: true,
    levelType: LEVEL_TYPES.PRESSURE_LEVELS,
    legendConfig: {
      title: 'TEMPERATURE', unit: '°C',
      stops: [
        { color: '#3b82f6', label: '-10°' },
        { color: '#06b6d4', label: '0°' },
        { color: '#22c55e', label: '15°' },
        { color: '#eab308', label: '25°' },
        { color: '#f97316', label: '35°' },
        { color: '#ef4444', label: '45°+' },
      ],
    },
  },
  {
    id: 'dewpoint',
    label: 'Dew Point',
    emoji: '💧',
    category: 'atmosphere',
    windyOverlay: 'dewpoint',
    openMeteoVars: ['dew_point_2m'],
    unit: '°C',
    pointData: true,
    mapVisualization: true,
    levelType: LEVEL_TYPES.PRESSURE_LEVELS,
    legendConfig: {
      title: 'DEW POINT', unit: '°C',
      stops: [
        { color: '#1e3a8a', label: '0°' },
        { color: '#0284c7', label: '10°' },
        { color: '#10b981', label: '18°' },
        { color: '#eab308', label: '22°' },
        { color: '#ef4444', label: '26°+' },
      ],
    },
  },
  {
    id: 'rh',
    label: 'Humidity',
    emoji: '💧',
    category: 'atmosphere',
    windyOverlay: 'rh',
    openMeteoVars: ['relative_humidity_2m'],
    unit: '%',
    pointData: true,
    mapVisualization: true,
    levelType: LEVEL_TYPES.PRESSURE_LEVELS,
    legendConfig: {
      title: 'HUMIDITY', unit: '%',
      stops: [
        { color: '#e2e8f0', label: '20%' },
        { color: '#93c5fd', label: '40%' },
        { color: '#3b82f6', label: '60%' },
        { color: '#1d4ed8', label: '80%' },
        { color: '#1e1b4b', label: '100%' },
      ],
    },
  },

  // ── Precipitation ──
  {
    id: 'rain',
    label: 'Rain',
    emoji: '🌧️',
    category: 'precipitation',
    windyOverlay: 'rain',
    openMeteoVars: ['precipitation', 'rain'],
    unit: 'mm/h',
    pointData: true,
    mapVisualization: true,
    levelType: LEVEL_TYPES.SURFACE_ONLY,
    legendConfig: {
      title: 'PRECIPITATION', unit: 'mm/h',
      stops: [
        { color: '#1e293b', label: '0' },
        { color: '#38bdf8', label: '1' },
        { color: '#3b82f6', label: '5' },
        { color: '#22c55e', label: '15' },
        { color: '#eab308', label: '30' },
        { color: '#ef4444', label: '50+' },
      ],
    },
  },
  {
    id: 'rainAccu',
    label: 'Rain Accum.',
    emoji: '🌧️',
    category: 'precipitation',
    windyOverlay: 'rainAccu',
    openMeteoVars: [],
    unit: 'mm',
    pointData: false,
    mapVisualization: true,
    levelType: LEVEL_TYPES.SURFACE_ONLY,
    legendConfig: {
      title: 'ACCUMULATED RAIN', unit: 'mm',
      stops: [
        { color: '#0f172a', label: '0' },
        { color: '#38bdf8', label: '10' },
        { color: '#22c55e', label: '30' },
        { color: '#eab308', label: '70' },
        { color: '#ef4444', label: '150+' },
      ],
    },
  },
  {
    id: 'snowAccu',
    label: 'Snow Accum.',
    emoji: '❄️',
    category: 'precipitation',
    windyOverlay: 'snowAccu',
    openMeteoVars: [],
    unit: 'cm',
    pointData: false,
    mapVisualization: true,
    levelType: LEVEL_TYPES.SURFACE_ONLY,
    legendConfig: {
      title: 'ACCUMULATED SNOW', unit: 'cm',
      stops: [
        { color: '#0f172a', label: '0' },
        { color: '#bfdbfe', label: '10' },
        { color: '#93c5fd', label: '30' },
        { color: '#60a5fa', label: '60' },
        { color: '#2563eb', label: '100+' },
      ],
    },
  },
  {
    id: 'ptype',
    label: 'Precip Type',
    emoji: '🌨️',
    category: 'precipitation',
    windyOverlay: 'ptype',
    openMeteoVars: [],
    unit: '',
    pointData: false,
    mapVisualization: true,
    levelType: LEVEL_TYPES.SURFACE_ONLY,
    legendConfig: null,
  },

  // ── Surface ──
  {
    id: 'pressure',
    label: 'MSLP',
    emoji: '◉',
    category: 'surface',
    windyOverlay: 'pressure',
    openMeteoVars: ['pressure_msl', 'surface_pressure'],
    unit: 'hPa',
    pointData: true,
    mapVisualization: true,
    levelType: LEVEL_TYPES.MSLP,
    legendConfig: {
      title: 'MSLP', subtitle: 'Mean Sea Level Pressure', unit: 'hPa',
      stops: [
        { color: '#7c3aed', label: '975' },
        { color: '#3b82f6', label: '990' },
        { color: '#06b6d4', label: '1000' },
        { color: '#22c55e', label: '1013' },
        { color: '#eab308', label: '1022' },
        { color: '#f97316', label: '1035+' },
      ],
    },
  },
  {
    id: 'clouds',
    label: 'Clouds',
    emoji: '☁️',
    category: 'surface',
    windyOverlay: 'clouds',
    openMeteoVars: ['cloud_cover'],
    unit: '%',
    pointData: true,
    mapVisualization: true,
    levelType: LEVEL_TYPES.SURFACE_ONLY,
    legendConfig: {
      title: 'CLOUD COVER', unit: '%',
      stops: [
        { color: '#0f172a', label: '0%' },
        { color: '#334155', label: '25%' },
        { color: '#64748b', label: '50%' },
        { color: '#94a3b8', label: '75%' },
        { color: '#e2e8f0', label: '100%' },
      ],
    },
  },
  {
    id: 'cape',
    label: 'CAPE',
    emoji: '⚡',
    category: 'surface',
    windyOverlay: 'cape',
    openMeteoVars: ['cape'],
    unit: 'J/kg',
    pointData: true,
    mapVisualization: true,
    levelType: LEVEL_TYPES.SURFACE_ONLY,
    legendConfig: {
      title: 'CAPE INDEX', unit: 'J/kg',
      stops: [
        { color: '#0f172a', label: '0' },
        { color: '#22c55e', label: '500' },
        { color: '#eab308', label: '1k' },
        { color: '#f97316', label: '2k' },
        { color: '#ef4444', label: '3k+' },
      ],
    },
  },
  {
    id: 'visibility',
    label: 'Visibility',
    emoji: '👁️',
    category: 'surface',
    windyOverlay: 'visibility',
    openMeteoVars: ['visibility'],
    unit: 'km',
    pointData: true,
    mapVisualization: true,
    levelType: LEVEL_TYPES.SURFACE_ONLY,
    legendConfig: {
      title: 'VISIBILITY', unit: 'km',
      stops: [
        { color: '#ef4444', label: '1' },
        { color: '#f97316', label: '4' },
        { color: '#eab308', label: '10' },
        { color: '#22c55e', label: '20' },
        { color: '#3b82f6', label: '40+' },
      ],
    },
  },
  {
    id: 'lowClouds',
    label: 'Low Clouds',
    emoji: '☁️',
    category: 'surface',
    windyOverlay: 'lowClouds',
    openMeteoVars: [],
    unit: '%',
    pointData: false,
    mapVisualization: true,
    levelType: LEVEL_TYPES.SURFACE_ONLY,
    legendConfig: {
      title: 'LOW CLOUDS', unit: '%',
      stops: [
        { color: '#0f172a', label: '0%' },
        { color: '#334155', label: '25%' },
        { color: '#64748b', label: '50%' },
        { color: '#94a3b8', label: '75%' },
        { color: '#e2e8f0', label: '100%' },
      ],
    },
  },
  {
    id: 'cbase',
    label: 'Cloud Base',
    emoji: '☁️',
    category: 'surface',
    windyOverlay: 'cbase',
    openMeteoVars: [],
    unit: 'm',
    pointData: false,
    mapVisualization: true,
    levelType: LEVEL_TYPES.SURFACE_ONLY,
    legendConfig: {
      title: 'CLOUD BASE', unit: 'm',
      stops: [
        { color: '#ef4444', label: '200m' },
        { color: '#f97316', label: '500m' },
        { color: '#eab308', label: '1km' },
        { color: '#22c55e', label: '2km' },
        { color: '#3b82f6', label: '3km+' },
      ],
    },
  },

  // ── Marine ──
  {
    id: 'waves',
    label: 'Waves',
    emoji: '🌊',
    category: 'marine',
    windyOverlay: 'waves',
    openMeteoVars: ['wave_height', 'wave_direction', 'wave_period'],
    unit: 'm',
    pointData: true,
    mapVisualization: true,
    levelType: LEVEL_TYPES.MARINE,
    legendConfig: {
      title: 'WAVE HEIGHT', unit: 'm',
      stops: [
        { color: '#0f172a', label: '0' },
        { color: '#0284c7', label: '1' },
        { color: '#06b6d4', label: '2' },
        { color: '#eab308', label: '4' },
        { color: '#ef4444', label: '6+' },
      ],
    },
  },
  {
    id: 'swell1',
    label: 'Swell',
    emoji: '🌊',
    category: 'marine',
    windyOverlay: 'swell1',
    openMeteoVars: ['swell_wave_height', 'swell_wave_direction', 'swell_wave_period'],
    unit: 'm',
    pointData: true,
    mapVisualization: true,
    levelType: LEVEL_TYPES.MARINE,
    legendConfig: {
      title: 'SWELL HEIGHT', unit: 'm',
      stops: [
        { color: '#0f172a', label: '0' },
        { color: '#0284c7', label: '1' },
        { color: '#06b6d4', label: '2' },
        { color: '#eab308', label: '4' },
        { color: '#ef4444', label: '6+' },
      ],
    },
  },
  {
    id: 'wwave',
    label: 'Wind Waves',
    emoji: '🌊',
    category: 'marine',
    windyOverlay: 'wwave',
    openMeteoVars: ['wind_wave_height', 'wind_wave_direction', 'wind_wave_period'],
    unit: 'm',
    pointData: true,
    mapVisualization: true,
    levelType: LEVEL_TYPES.MARINE,
    legendConfig: {
      title: 'WIND WAVES', unit: 'm',
      stops: [
        { color: '#0f172a', label: '0' },
        { color: '#0284c7', label: '1' },
        { color: '#06b6d4', label: '2' },
        { color: '#eab308', label: '3' },
        { color: '#ef4444', label: '4+' },
      ],
    },
  },
  {
    id: 'cosc',
    label: 'Currents',
    emoji: '🌊',
    category: 'marine',
    windyOverlay: 'cosc',
    openMeteoVars: ['ocean_current_velocity', 'ocean_current_direction'],
    unit: 'm/s',
    pointData: true,
    mapVisualization: true,
    levelType: LEVEL_TYPES.MARINE,
    legendConfig: {
      title: 'CURRENTS', unit: 'm/s',
      stops: [
        { color: '#0f172a', label: '0' },
        { color: '#0284c7', label: '0.5' },
        { color: '#06b6d4', label: '1' },
        { color: '#eab308', label: '2' },
        { color: '#ef4444', label: '3+' },
      ],
    },
  },

  // ── Remote Sensing ──
  {
    id: 'satellite',
    label: 'Satellite',
    emoji: '🛰️',
    category: 'remote_sensing',
    windyOverlay: 'satellite',
    openMeteoVars: [],
    unit: '',
    pointData: false,
    mapVisualization: true,
    levelType: LEVEL_TYPES.SURFACE_ONLY,
    legendConfig: null,
  },
  {
    id: 'radar',
    label: 'Radar',
    emoji: '📡',
    category: 'remote_sensing',
    windyOverlay: 'radar',
    openMeteoVars: [],
    unit: '',
    pointData: false,
    mapVisualization: true,
    levelType: LEVEL_TYPES.SURFACE_ONLY,
    legendConfig: null,
  },

  // ── Air Quality ──
  {
    id: 'airq',
    label: 'Air Quality',
    emoji: '🍃',
    category: 'air_quality',
    windyOverlay: 'airq',
    openMeteoVars: [],
    unit: 'AQI',
    pointData: false,
    mapVisualization: true,
    levelType: LEVEL_TYPES.SURFACE_ONLY,
    legendConfig: null,
  },
  {
    id: 'pm25',
    label: 'PM 2.5',
    emoji: '🍃',
    category: 'air_quality',
    windyOverlay: 'pm25',
    openMeteoVars: [],
    unit: 'µg/m³',
    pointData: false,
    mapVisualization: true,
    levelType: LEVEL_TYPES.SURFACE_ONLY,
    legendConfig: null,
  },
  {
    id: 'ozone',
    label: 'Ozone',
    emoji: '🍃',
    category: 'air_quality',
    windyOverlay: 'ozone',
    openMeteoVars: [],
    unit: 'DU',
    pointData: false,
    mapVisualization: true,
    levelType: LEVEL_TYPES.SURFACE_ONLY,
    legendConfig: null,
  },
  {
    id: 'no2',
    label: 'NO₂',
    emoji: '🍃',
    category: 'air_quality',
    windyOverlay: 'no2',
    openMeteoVars: [],
    unit: 'µg/m³',
    pointData: false,
    mapVisualization: true,
    levelType: LEVEL_TYPES.SURFACE_ONLY,
    legendConfig: null,
  },
];

// ═══════════════════════════════════════════════════════════════
// LOOKUP HELPERS
// ═══════════════════════════════════════════════════════════════

/** Map from overlay id → registry entry */
export const REGISTRY_BY_ID = Object.fromEntries(
  MET_REGISTRY.map((entry) => [entry.id, entry])
);

/** Get the level type for a given overlay key */
export function getOverlayLevelType(overlayKey) {
  const entry = REGISTRY_BY_ID[overlayKey];
  if (entry) return entry.levelType;
  return LEVEL_TYPES.SURFACE_ONLY;
}

/** Check if an overlay supports atmospheric pressure levels */
export function overlaySupportsLevels(overlayKey) {
  return getOverlayLevelType(overlayKey) === LEVEL_TYPES.PRESSURE_LEVELS;
}

/** Get the legend config for a given overlay key */
export function getLegendConfig(overlayKey) {
  const resolved = overlayKey === 'marine' ? 'waves' : overlayKey;
  const entry = REGISTRY_BY_ID[resolved];
  return entry?.legendConfig || REGISTRY_BY_ID.wind.legendConfig;
}

/** Get all registry entries that have Windy map visualization */
export function getWindyOverlayEntries() {
  return MET_REGISTRY.filter((e) => e.windyOverlay != null);
}

/** Get registry entries by category */
export function getEntriesByCategory(category) {
  return MET_REGISTRY.filter((e) => e.category === category);
}

/** Default overlays to show before Windy reports capabilities */
export const DEFAULT_OVERLAYS = [
  'wind', 'gust', 'temp', 'dewpoint', 'rh',
  'rain', 'rainAccu', 'pressure', 'clouds', 'cape',
  'waves',
];

// ═══════════════════════════════════════════════════════════════
// OPEN-METEO VARIABLE INVENTORY (for MetDataInventoryPanel)
// ═══════════════════════════════════════════════════════════════

export const OPEN_METEO_SURFACE_VARS = [
  { key: 'temperature',          label: 'Temperature (2m)',        unit: '°C',    varName: 'temperature',          source: 'Open-Meteo' },
  { key: 'apparent_temperature', label: 'Apparent Temperature',    unit: '°C',    varName: 'apparent_temperature', source: 'Open-Meteo' },
  { key: 'dew_point',            label: 'Dew Point (2m)',          unit: '°C',    varName: 'dew_point',            source: 'Open-Meteo' },
  { key: 'humidity',             label: 'Relative Humidity',       unit: '%',     varName: 'humidity',             source: 'Open-Meteo' },
  { key: 'pressure_msl',        label: 'Pressure MSL',            unit: 'hPa',   varName: 'pressure_msl',         source: 'Open-Meteo' },
  { key: 'surface_pressure',    label: 'Surface Pressure',        unit: 'hPa',   varName: 'surface_pressure',     source: 'Open-Meteo' },
  { key: 'wind_speed',          label: 'Wind Speed (10m)',         unit: 'km/h',  varName: 'wind_speed',           source: 'Open-Meteo' },
  { key: 'wind_direction',      label: 'Wind Direction (10m)',     unit: '°',     varName: 'wind_direction',       source: 'Open-Meteo' },
  { key: 'wind_gust',           label: 'Wind Gusts (10m)',         unit: 'km/h',  varName: 'wind_gust',            source: 'Open-Meteo' },
  { key: 'wind_u',              label: 'Wind U-Component',         unit: 'km/h',  varName: 'wind_u',              source: 'Open-Meteo (derived)', derived: true },
  { key: 'wind_v',              label: 'Wind V-Component',         unit: 'km/h',  varName: 'wind_v',              source: 'Open-Meteo (derived)', derived: true },
  { key: 'precipitation',       label: 'Precipitation',           unit: 'mm',    varName: 'precipitation',        source: 'Open-Meteo' },
  { key: 'rain',                label: 'Rain Rate',               unit: 'mm',    varName: 'rain',                 source: 'Open-Meteo' },
  { key: 'cloud_cover',         label: 'Cloud Cover',             unit: '%',     varName: 'cloud_cover',          source: 'Open-Meteo' },
  { key: 'weather_code',        label: 'Weather Code',            unit: 'WMO',   varName: 'weather_code',         source: 'Open-Meteo' },
];

export const OPEN_METEO_MARINE_VARS = [
  { key: 'wave_height',             label: 'Wave Height',             unit: 'm',   varName: 'wave_height',             source: 'Open-Meteo Marine' },
  { key: 'wave_direction',          label: 'Wave Direction',          unit: '°',   varName: 'wave_direction',          source: 'Open-Meteo Marine' },
  { key: 'wave_period',             label: 'Wave Period',             unit: 's',   varName: 'wave_period',             source: 'Open-Meteo Marine' },
  { key: 'wind_wave_height',        label: 'Wind Wave Height',        unit: 'm',   varName: 'wind_wave_height',        source: 'Open-Meteo Marine' },
  { key: 'wind_wave_direction',     label: 'Wind Wave Direction',     unit: '°',   varName: 'wind_wave_direction',     source: 'Open-Meteo Marine' },
  { key: 'wind_wave_period',        label: 'Wind Wave Period',        unit: 's',   varName: 'wind_wave_period',        source: 'Open-Meteo Marine' },
  { key: 'swell_wave_height',       label: 'Swell Height',            unit: 'm',   varName: 'swell_wave_height',       source: 'Open-Meteo Marine' },
  { key: 'swell_wave_direction',    label: 'Swell Direction',         unit: '°',   varName: 'swell_wave_direction',    source: 'Open-Meteo Marine' },
  { key: 'swell_wave_period',       label: 'Swell Period',            unit: 's',   varName: 'swell_wave_period',       source: 'Open-Meteo Marine' },
  { key: 'sea_surface_temperature', label: 'Sea Surface Temperature', unit: '°C',  varName: 'sea_surface_temperature', source: 'Open-Meteo Marine' },
  { key: 'ocean_current_velocity',  label: 'Ocean Current Velocity',  unit: 'm/s', varName: 'ocean_current_velocity',  source: 'Open-Meteo Marine' },
  { key: 'ocean_current_direction', label: 'Ocean Current Direction', unit: '°',   varName: 'ocean_current_direction', source: 'Open-Meteo Marine' },
];

// ═══════════════════════════════════════════════════════════════
// WINDY CAPABILITY STATES
// ═══════════════════════════════════════════════════════════════

export const WINDY_STATUS = {
  INITIALIZING: 'INITIALIZING',
  DETECTING: 'DETECTING',
  READY: 'READY',
  ERROR: 'ERROR',
};

export const DATA_FRESHNESS = {
  FRESH: 'FRESH',
  CACHED: 'CACHED',
  STALE: 'STALE',
  UNAVAILABLE: 'UNAVAILABLE',
};
