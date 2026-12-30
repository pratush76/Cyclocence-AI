import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  formatLat,
  formatLon,
  formatCoords,
  formatTimeUtc,
  formatWindAveragingLabel,
  isValidCoord,
  splitAcrossDateline,
  normalizeObservedTrack,
  normalizeOfficialForecastTrack,
  normalizeMlForecastTrack,
  normalizeCandidateForecastTrack,
  renderActiveCyclonesOnMap,
  classifyStormIntensity,
  INTENSITY_LEVELS,
} from './cycloneTrackUtils.js';

function createMockLeaflet() {
  const createLayerRecorder = (kind, coordsOrLatLng, options = {}) => {
    const rec = {
      kind,
      coords: coordsOrLatLng,
      options,
      tooltips: [],
      handlers: {},
      bindTooltip(html, opts) {
        this.tooltips.push({ html, opts });
        return this;
      },
      on(evt, fn) {
        this.handlers[evt] = fn;
        return this;
      },
    };
    return rec;
  };

  return {
    polyline: (coords, opts) => createLayerRecorder('polyline', coords, opts),
    circleMarker: (latlng, opts) => createLayerRecorder('circleMarker', latlng, opts),
    marker: (latlng, opts) => createLayerRecorder('marker', latlng, opts),
    polygon: (coords, opts) => createLayerRecorder('polygon', coords, opts),
    divIcon: (opts) => ({ ...opts }),
    createMockLayerGroup() {
      const layers = [];
      let clearCalls = 0;
      return {
        layers,
        get clearCalls() {
          return clearCalls;
        },
        clearLayers() {
          clearCalls += 1;
          layers.length = 0;
        },
        addLayer(layer) {
          layers.push(layer);
        },
      };
    },
  };
}

function makeBertrandFixture() {
  return {
    storm: {
      id: 'SH052026',
      name: 'Bertrand',
      basin: 'South Indian Ocean',
      latitude: -20.4,
      longitude: 67.7,
      windSpeed: 120.4,
      pressure: null,
      lastUpdated: '2026-12-15T12:00:00+00:00',
      source: 'US Navy JTWC',
      category: 'Tropical Cyclone',
      pastTrack: [
        { latitude: -19.0, longitude: 67.5, timestamp: '2026-12-15T00:00:00+00:00', windSpeed: 166.7, classification: '26121500Z' },
        { latitude: -19.9, longitude: 67.6, timestamp: '2026-12-15T06:00:00+00:00', windSpeed: 148.2, classification: '26121506Z' },
        { latitude: -20.4, longitude: 67.7, timestamp: '2026-12-15T12:00:00+00:00', windSpeed: 120.4, classification: '15/12Z' },
      ],
      forecastTrack: [
        { latitude: -21.1, longitude: 67.9, timestamp: '2026-12-16T00:00:00+00:00', windSpeed: 83.3, classification: '+12h Official Forecast' },
        { latitude: -21.6, longitude: 68.5, timestamp: '2026-12-16T12:00:00+00:00', windSpeed: 64.8, classification: '+24h Official Forecast' },
        { latitude: -21.6, longitude: 69.4, timestamp: '2026-12-17T00:00:00+00:00', windSpeed: 55.6, classification: '+36h Official Forecast' },
      ],
      cone: [],
    },
    pred: {
      status: 'OK',
      available: true,
      cycloneId: 'SH052026',
      cycloneName: 'Bertrand',
      forecastOrigin: '2026-12-15T12:00:00+00:00',
      forecastOriginCoords: { latitude: -20.4, longitude: 67.7 },
      predictionGeneratedAt: '2026-12-15T14:40:00+00:00',
      environmentalSource: 'Environmental Data Fetch Timed Out (Handled via learned split paths)',
      predictions: [
        { horizon: '6h', horizonHours: 6, targetTimestamp: '2026-12-15T18:00:00+00:00', latitude: -20.823, longitude: 67.835, displacementLat: -0.423, displacementLon: 0.135 },
        { horizon: '12h', horizonHours: 12, targetTimestamp: '2026-12-16T00:00:00+00:00', latitude: -21.310, longitude: 68.010, displacementLat: -0.910, displacementLon: 0.310 },
        { horizon: '24h', horizonHours: 24, targetTimestamp: '2026-12-16T12:00:00+00:00', latitude: -22.431, longitude: 68.477, displacementLat: -2.031, displacementLon: 0.777 },
        { horizon: '48h', horizonHours: 48, targetTimestamp: '2026-12-17T12:00:00+00:00', latitude: -24.563, longitude: 69.584, displacementLat: -4.163, displacementLon: 1.884 },
        { horizon: '72h', horizonHours: 72, targetTimestamp: '2026-12-18T12:00:00+00:00', latitude: -26.671, longitude: 71.000, displacementLat: -6.271, displacementLon: 3.300 },
      ],
    },
  };
}

test('1. Observed track sorts chronologically and excludes future points (> lastUpdated)', () => {
  const storm = {
    latitude: -20.4,
    longitude: 67.7,
    lastUpdated: '2026-12-15T12:00:00+00:00',
    pastTrack: [
      { latitude: -19.9, longitude: 67.6, timestamp: '2026-12-15T06:00:00+00:00', windSpeed: 148.2 },
      { latitude: -21.1, longitude: 67.9, timestamp: '2026-12-16T00:00:00+00:00', windSpeed: 83.3 }, // Future leak!
      { latitude: -19.0, longitude: 67.5, timestamp: '2026-12-15T00:00:00+00:00', windSpeed: 166.7 },
    ],
  };

  const obs = normalizeObservedTrack(storm);
  assert.equal(obs.length, 3);
  assert.deepEqual(
    obs.map((p) => p.timestamp),
    ['2026-12-15T00:00:00+00:00', '2026-12-15T06:00:00+00:00', '2026-12-15T12:00:00+00:00']
  );
  assert.equal(obs.some((p) => p.lat === -21.1), false);
});

test('2 & 3. Official forecast anchors at t0, handles 1-point forecast, and adds markers/tooltips', () => {
  const L = createMockLeaflet();
  const group = L.createMockLayerGroup();
  const { storm } = makeBertrandFixture();

  const fc = normalizeOfficialForecastTrack(storm);
  assert.equal(fc.polylineCoords.length, 4);
  assert.deepEqual(fc.polylineCoords[0], [-20.4, 67.7]); // Genuine t0 origin
  assert.deepEqual(fc.polylineCoords[1], [-21.1, 67.9]); // +12h

  // Single-fix official forecast must also connect t0 -> +12h
  const singleStorm = {
    ...storm,
    forecastTrack: [storm.forecastTrack[0]],
  };
  const singleFc = normalizeOfficialForecastTrack(singleStorm);
  assert.equal(singleFc.polylineCoords.length, 2);
  assert.deepEqual(singleFc.polylineCoords[0], [-20.4, 67.7]);

  const counts = renderActiveCyclonesOnMap(L, group, { cyclones: [storm], visibility: { observed: true, officialForecast: true, mlForecast: false } });
  assert.equal(counts.officialMarkers, 3);
  const fcLines = group.layers.filter((l) => l.kind === 'polyline' && l.options.dashArray === '8, 6');
  assert.equal(fcLines.length, 1);
  assert.deepEqual(fcLines[0].coords[0], [-20.4, 67.7]);
  const fcMarkers = group.layers.filter((l) => l.kind === 'circleMarker' && l.options.fillColor === '#fb7185');
  assert.equal(fcMarkers.length, 3);
  assert.match(fcMarkers[0].tooltips[0].html, /\+12h Official Forecast/);
  assert.match(fcMarkers[0].tooltips[0].html, /21\.10°S, 67\.90°E/);
  assert.match(fcMarkers[0].tooltips[0].html, /Issued:/);
  assert.match(fcMarkers[0].tooltips[0].html, /83 km\/h/);
  // No fake cone drawn when cone=[]
  assert.equal(group.layers.filter((l) => l.kind === 'polygon').length, 0);
});

test('4. Cyclosence ML forecast renders dotted track + all 5 horizons with metadata', () => {
  const L = createMockLeaflet();
  const group = L.createMockLayerGroup();
  const { storm, pred } = makeBertrandFixture();

  const counts = renderActiveCyclonesOnMap(L, group, {
    cyclones: [storm],
    predictionsByStorm: { [storm.id]: pred },
    visibility: { observed: false, officialForecast: false, mlForecast: true },
  });

  assert.equal(counts.mlMarkers, 5);
  const mlLines = group.layers.filter((l) => l.kind === 'polyline' && l.options.dashArray === '2, 6');
  assert.equal(mlLines.length, 1);
  assert.equal(mlLines[0].coords.length, 6); // t0 + 5 horizons
  assert.deepEqual(mlLines[0].coords[0], [-20.4, 67.7]);

  const mlDots = group.layers.filter((l) => l.kind === 'circleMarker' && l.options.fillColor === '#c084fc');
  assert.equal(mlDots.length, 5);
  assert.match(mlDots[0].tooltips[0].html, /\+6h/);
  assert.match(mlDots[0].tooltips[0].html, /20\.82°S, 67\.83°E/);
  assert.match(mlDots[0].tooltips[0].html, /Generated:/);
  assert.match(mlDots[0].tooltips[0].html, /Status: OK/);
});

test('5. Independent visibility controls leave other layers and center marker intact', () => {
  const L = createMockLeaflet();
  const group = L.createMockLayerGroup();
  const { storm, pred } = makeBertrandFixture();

  // Disable Official only -> Observed + ML + Center stay
  const c1 = renderActiveCyclonesOnMap(L, group, {
    cyclones: [storm],
    predictionsByStorm: { [storm.id]: pred },
    visibility: { observed: true, officialForecast: false, mlForecast: true },
  });
  assert.equal(c1.observedMarkers, 2);
  assert.equal(c1.officialMarkers, 0);
  assert.equal(c1.mlMarkers, 5);
  assert.equal(group.layers.filter((l) => l.kind === 'marker').length, 1);

  // Disable ML & Observed -> Official + Center stay
  const c2 = renderActiveCyclonesOnMap(L, group, {
    cyclones: [storm],
    predictionsByStorm: { [storm.id]: pred },
    visibility: { observed: false, officialForecast: true, mlForecast: false },
  });
  assert.equal(c2.observedMarkers, 0);
  assert.equal(c2.officialMarkers, 3);
  assert.equal(c2.mlMarkers, 0);
  assert.equal(group.layers.filter((l) => l.kind === 'marker').length, 1);
});

test('6. Southern & Western hemisphere coordinate formatting (Bertrand and Yani)', () => {
  assert.equal(formatLat(-20.4), '20.40°S');
  assert.equal(formatLon(-165.8), '165.80°W');
  assert.equal(formatCoords(-11.3, -165.8), '11.30°S, 165.80°W');
  assert.equal(formatCoords(19.08, 72.88), '19.08°N, 72.88°E');
  assert.equal(formatTimeUtc('2026-12-15T12:00:00+00:00'), '2026-12-15 12:00 UTC');
});

test('7. Missing / INSUFFICIENT_HISTORY / UNAVAILABLE forecasts and missing horizons handled safely', () => {
  const { storm, pred } = makeBertrandFixture();

  const insuff = normalizeMlForecastTrack(storm, { status: 'INSUFFICIENT_HISTORY', available: false, predictions: [] });
  assert.equal(insuff.available, false);
  assert.equal(insuff.status, 'INSUFFICIENT_HISTORY');
  assert.equal(insuff.polylineCoords.length, 0);

  // Missing +48h and +72h
  const partialPred = {
    ...pred,
    predictions: pred.predictions.slice(0, 3),
  };
  const partial = normalizeMlForecastTrack(storm, partialPred);
  assert.equal(partial.available, true);
  assert.equal(partial.waypoints.length, 3);
  assert.deepEqual(partial.missingHorizons, ['48h', '72h']);
});

test('8. Invalid coordinates are rejected across all normalizers', () => {
  assert.equal(isValidCoord(NaN, 10), false);
  assert.equal(isValidCoord(95, 10), false);
  assert.equal(isValidCoord(10, -185), false);
  assert.equal(isValidCoord(-20.4, 67.7), true);

  const storm = {
    id: 'BAD01',
    name: 'Test',
    latitude: -20.4,
    longitude: 67.7,
    lastUpdated: '2026-12-15T12:00:00+00:00',
    pastTrack: [{ latitude: 99, longitude: 67.5, timestamp: '2026-12-15T06:00:00+00:00' }],
    forecastTrack: [{ latitude: -21.0, longitude: NaN, timestamp: '2026-12-16T00:00:00+00:00' }],
  };
  assert.equal(normalizeObservedTrack(storm).length, 1); // Only genuine storm center
  assert.equal(normalizeOfficialForecastTrack(storm).waypoints.length, 0);
});

test('9. Antimeridian (±180°) crossing splits polyline segments without globe-wrapping', () => {
  const segs = splitAcrossDateline([
    [-11.0, 179.2],
    [-11.3, 179.8],
    [-11.6, -179.6],
    [-12.0, -178.9],
  ]);
  assert.equal(segs.length, 2);
  assert.deepEqual(segs[0], [[-11.0, 179.2], [-11.3, 179.8]]);
  assert.deepEqual(segs[1], [[-11.6, -179.6], [-12.0, -178.9]]);
});

test('10. Leaflet layerGroup cleanup removes stale layers before re-rendering', () => {
  const L = createMockLeaflet();
  const group = L.createMockLayerGroup();
  const { storm, pred } = makeBertrandFixture();

  renderActiveCyclonesOnMap(L, group, { cyclones: [storm], predictionsByStorm: { [storm.id]: pred } });
  const firstCount = group.layers.length;
  assert.ok(firstCount > 0);

  renderActiveCyclonesOnMap(L, group, { cyclones: [] });
  assert.equal(group.clearCalls, 2);
  assert.equal(group.layers.length, 0);
});

test('11. Developing disturbances remain separate from active cyclones and format wind averaging period', () => {
  assert.equal(formatWindAveragingLabel({ windAveragingPeriod: '10min' }), '10-min sustained avg (WMO/JMA)');
  assert.equal(formatWindAveragingLabel({ wind_averaging_period: '3min' }), '3-min sustained avg (IMD)');
  assert.equal(formatWindAveragingLabel({ windAveragingPeriod: '1min' }), '1-min sustained avg');

  const L = createMockLeaflet();
  const group = L.createMockLayerGroup();
  const { storm } = makeBertrandFixture();
  const invest = { id: 'SH932027', name: 'Invest 93P', latitude: -9.8, longitude: 169.8, windSpeed: 47.2 };

  const hiddenCounts = renderActiveCyclonesOnMap(L, group, {
    cyclones: [storm],
    disturbances: [invest],
    visibility: { observed: true, officialForecast: true, mlForecast: true, disturbances: false },
  });
  assert.equal(hiddenCounts.renderedStorms, 1);
  assert.equal(hiddenCounts.renderedDisturbances, 0);

  const shownCounts = renderActiveCyclonesOnMap(L, group, {
    cyclones: [storm],
    disturbances: [invest],
    visibility: { observed: true, officialForecast: true, mlForecast: true, disturbances: true },
  });
  assert.equal(shownCounts.renderedStorms, 1);
  assert.equal(shownCounts.renderedDisturbances, 1);
});

test('12. LiveMapPage and ActiveCycloneLayer enable active cyclones by default', () => {
  const dir = path.dirname(fileURLToPath(import.meta.url));
  const liveMapSrc = fs.readFileSync(path.resolve(dir, '../pages/LiveMapPage.jsx'), 'utf8');
  const layerSrc = fs.readFileSync(path.resolve(dir, '../components/map/ActiveCycloneLayer.jsx'), 'utf8');

  assert.match(liveMapSrc, /<ActiveCycloneLayer[\s\S]*defaultEnabled=\{true\}/);
  assert.match(layerSrc, /defaultEnabled\s*=\s*true/);
});

test('13. All 5 intensity tiers, WMO wind conversion, and missing-wind UNKNOWN guard', () => {
  assert.deepEqual(INTENSITY_LEVELS.map((l) => l.code), ['STY', 'TY', 'STS', 'TS', 'TD']);

  assert.equal(classifyStormIntensity({ windSpeed: 55, windAveragingPeriod: '1min' }).code, 'TD');
  assert.equal(classifyStormIntensity({ windSpeed: 74, windAveragingPeriod: '1min' }).code, 'TS');
  assert.equal(classifyStormIntensity({ windSpeed: 102, windAveragingPeriod: '1min' }).code, 'STS');
  assert.equal(classifyStormIntensity({ windSpeed: 130, windAveragingPeriod: '1min' }).code, 'TY');
  assert.equal(classifyStormIntensity({ windSpeed: 215, windAveragingPeriod: '1min' }).code, 'STY');

  // 10-min 105 km/h -> 119.3 km/h 1-min equivalent (TY, not STS!)
  assert.equal(classifyStormIntensity({ windSpeed: 105, windAveragingPeriod: '10min' }).code, 'TY');

  // Missing wind with no explicit category MUST return UNKNOWN, never TD
  assert.equal(classifyStormIntensity({ windSpeed: null, category: '' }).code, 'UNKNOWN');
  // Missing wind with explicit agency category uses official agency classification
  assert.equal(classifyStormIntensity({ windSpeed: null, category: 'Tropical Depression' }).code, 'TD');
});

test('14. Live 5-tier intensity dashboard and detail drawer wire filtering and normalization fields', () => {
  const dir = path.dirname(fileURLToPath(import.meta.url));
  const panelSrc = fs.readFileSync(path.resolve(dir, '../components/map/ActiveStormsLeftPanel.jsx'), 'utf8');
  const drawerSrc = fs.readFileSync(path.resolve(dir, '../components/map/SelectedStormRightDrawer.jsx'), 'utf8');
  assert.match(panelSrc, /INTENSITY TIERS \(1-MIN EQ\.\)/);
  assert.match(panelSrc, /onSelectIntensity/);
  assert.match(drawerSrc, /Historical Intensity Progression/);
  assert.match(drawerSrc, /1-min eq:/);
});

test('15. Candidate AI track and intensity normalizer preserves 4-layer separation and honest uncertainty', () => {
  const { storm, pred } = makeBertrandFixture();
  const candData = {
    available: true,
    status: 'SHADOW_OK',
    isCandidate: true,
    officialEndorsement: false,
    candidateModelVersion: '8.0.0-candidate',
    productionModelVersion: '3.2.0',
    schemaVersion: '8.0.0',
    featureCount: 244,
    environmentalAssessment: { status: 'IN_DISTRIBUTION', oodCount: 0 },
    observedWindAtT0: { originalWindKmh: 74, originalAveragingPeriod: '1min', normalized1minKmh: 74, normalizedCategory: 'TS' },
    predictions: [
      {
        horizon: '6h',
        horizonHours: 6,
        targetTimestamp: '2026-12-16T18:00:00+00:00',
        predictedLat: -21.3,
        predictedLon: 68.1,
        trackDiffVsProdKm: 3.1,
        predictedWind1minKmh: 74.9,
        predictedWindQ10CalKmh: 69.9,
        predictedWindQ90CalKmh: 85.3,
        predictedCategory: 'TS',
        predictedTransition: 'STABLE',
        predictedPressureHpa: null,
        pressureUnavailableReason: 'Initial t0 central pressure missing',
        historicalSkillLabel: 'Higher historical skill',
      },
      {
        horizon: '72h',
        horizonHours: 72,
        targetTimestamp: '2026-12-19T12:00:00+00:00',
        predictedLat: -24.7,
        predictedLon: 69.2,
        trackDiffVsProdKm: 18.4,
        predictedWind1minKmh: 55.2,
        predictedWindQ10CalKmh: 43.4,
        predictedWindQ90CalKmh: 80.2,
        predictedCategory: 'TD',
        predictedTransition: 'WEAKENING',
        predictedPressureHpa: null,
        pressureUnavailableReason: 'Initial t0 central pressure missing',
        historicalSkillLabel: 'Limited historical skill',
      },
    ],
  };

  const cand = normalizeCandidateForecastTrack(storm, candData);
  assert.equal(cand.available, true);
  assert.equal(cand.waypoints.length, 2);
  assert.equal(cand.waypoints[0].predictedPressureHpa, null);
  assert.equal(cand.waypoints[1].historicalSkillLabel, 'Limited historical skill');

  // Render default (candidateForecast=false -> 0 candidate markers) vs enabled (true -> 2 candidate markers)
  const L = createMockLeaflet();
  const group = L.createMockLayerGroup();
  const offCounts = renderActiveCyclonesOnMap(L, group, {
    cyclones: [storm],
    predictionsByStorm: { [storm.id]: pred },
    candidatePredictionsByStorm: { [storm.id]: candData },
    visibility: { observed: true, officialForecast: true, mlForecast: true, candidateForecast: false },
  });
  assert.equal(offCounts.mlMarkers, 5);
  assert.equal(offCounts.candidateMarkers, 0);

  const onCounts = renderActiveCyclonesOnMap(L, group, {
    cyclones: [storm],
    predictionsByStorm: { [storm.id]: pred },
    candidatePredictionsByStorm: { [storm.id]: candData },
    visibility: { observed: true, officialForecast: true, mlForecast: true, candidateForecast: true },
  });
  assert.equal(onCounts.mlMarkers, 5);
  assert.equal(onCounts.candidateMarkers, 2);
});

test('16. Frontend layer & drawer expose Candidate AI track, intensity, Q10/Q90 & non-official attribution', () => {
  const dir = path.dirname(fileURLToPath(import.meta.url));
  const layerSrc = fs.readFileSync(path.resolve(dir, '../components/map/ActiveCycloneLayer.jsx'), 'utf8');
  const drawerSrc = fs.readFileSync(path.resolve(dir, '../components/map/SelectedStormRightDrawer.jsx'), 'utf8');
  assert.match(layerSrc, /getCandidateCyclonePrediction/);
  assert.match(layerSrc, /showCandidateForecast/);
  assert.match(drawerSrc, /CANDIDATE AI TRACK &amp; INTENSITY/);
  assert.match(drawerSrc, /Standalone RI alerts disabled/);
  assert.match(drawerSrc, /Candidate Model:/);
  assert.match(drawerSrc, /Feature Schema:/);
  assert.match(drawerSrc, /Env Source:/);
  assert.match(drawerSrc, /Env Cache Age:/);
  assert.match(drawerSrc, /Env Missingness:/);
  assert.match(drawerSrc, /OOD Warnings:/);
});

test('17. AI Potential Vortices render separately from official cyclones & show non-official disclaimer', () => {
  const L = createMockLeaflet();
  const group = L.createMockLayerGroup();
  const aiCand = {
    candidateId: 'AIC_2026121612_12N_086E',
    latitude: 12.0,
    longitude: 86.0,
    basin: 'North Indian Ocean',
    detectionConfidence: 0.78,
    lifecycleStatus: 'UNDER_OBSERVATION',
    lastObservedAt: '2026-12-16T12:00:00Z',
    trackingHistory: [
      { latitude: 11.4, longitude: 87.2, timestamp: '2026-12-16T06:00:00Z', confidence: 0.71 },
      { latitude: 12.0, longitude: 86.0, timestamp: '2026-12-16T12:00:00Z', confidence: 0.78 },
    ],
  };

  const offAi = renderActiveCyclonesOnMap(L, group, {
    cyclones: [],
    disturbances: [],
    aiCandidates: [aiCand],
    visibility: { aiCandidates: false },
  });
  assert.equal(offAi.renderedAiCandidates, 0);

  const onAi = renderActiveCyclonesOnMap(L, group, {
    cyclones: [],
    disturbances: [],
    aiCandidates: [aiCand],
    visibility: { aiCandidates: true },
  });
  assert.equal(onAi.renderedAiCandidates, 1);

  const dir = path.dirname(fileURLToPath(import.meta.url));
  const aiDrawerSrc = fs.readFileSync(path.resolve(dir, '../components/map/AiCandidateRightDrawer.jsx'), 'utf8');
  assert.match(aiDrawerSrc, /Unconfirmed AI Candidate Circulation/);
  assert.match(aiDrawerSrc, /not<\/strong> an official tropical cyclone advisory/);
});

import {
  deriveCycloneFeedState,
  mapHealthToDataFeedStatus,
} from './cycloneTrackUtils.js';

test('18. Phase 11 DataFeedStatus maps LIVE, Stale, Unavailable and not_monitored states and polls every 30s', () => {
  const down = mapHealthToDataFeedStatus(null);
  assert.deepEqual(
    { weather: down.weather, cyclone: down.cyclone, cameras: down.cameras, ai_model: down.ai_model },
    { weather: 'Unavailable', cyclone: 'Unavailable', cameras: 'Unavailable', ai_model: 'Unavailable' }
  );

  const stale = mapHealthToDataFeedStatus({
    status: 'ok',
    ml_service_status: 'model_active',
    weather_service_status: 'not_monitored',
    cyclone_service_status: 'stale',
    camera_service_status: 'not_monitored',
    worker_alive: false,
    cyclone_feed_health: 'STALE',
    poll_age_seconds: 2600,
  });
  assert.equal(stale.cyclone, 'Stale');
  assert.equal(stale.weather, 'not_monitored');
  assert.equal(stale.cameras, 'not_monitored');
  assert.equal(stale.ai_model, 'Active');

  const live = mapHealthToDataFeedStatus({
    status: 'ok',
    ml_service_status: 'model_active',
    weather_service_status: 'available',
    cyclone_service_status: 'available',
    camera_service_status: 'available',
    worker_alive: true,
    cyclone_feed_health: 'LIVE',
    poll_age_seconds: 42,
  });
  assert.equal(live.cyclone, 'available');
  assert.equal(live.weather, 'available');
  assert.equal(live.cameras, 'available');

  const dir = path.dirname(fileURLToPath(import.meta.url));
  const statusSrc = fs.readFileSync(path.resolve(dir, '../components/DataFeedStatus.jsx'), 'utf8');
  assert.match(statusSrc, /30000/);
  assert.match(statusSrc, /bg-amber-400/);
  assert.match(statusSrc, /getDataFeedStatus\(\{ force \}\)/);
});

test('19. Phase 11 ActiveCycloneLayer & ActiveStormsLeftPanel distinguish STALE, OFFLINE and LIVE', () => {
  assert.equal(deriveCycloneFeedState({ apiError: 'Backend connection unavailable', loading: false, storageStatus: null }), 'OFFLINE');
  assert.equal(
    deriveCycloneFeedState({
      apiError: null,
      loading: false,
      storageStatus: { worker_alive: false, cyclone_feed_health: 'STALE', scheduler: { running: false, feedHealth: 'STALE' } },
    }),
    'STALE'
  );
  assert.equal(
    deriveCycloneFeedState({
      apiError: null,
      loading: false,
      storageStatus: { worker_alive: true, cyclone_feed_health: 'LIVE', scheduler: { running: true, feedHealth: 'LIVE' } },
    }),
    'LIVE'
  );
  assert.equal(
    deriveCycloneFeedState({
      apiError: null,
      loading: true,
      storageStatus: { worker_alive: true, cyclone_feed_health: 'LIVE', scheduler: { running: true, feedHealth: 'LIVE' } },
    }),
    'SYNCING'
  );

  const dir = path.dirname(fileURLToPath(import.meta.url));
  const layerSrc = fs.readFileSync(path.resolve(dir, '../components/map/ActiveCycloneLayer.jsx'), 'utf8');
  const panelSrc = fs.readFileSync(path.resolve(dir, '../components/map/ActiveStormsLeftPanel.jsx'), 'utf8');
  assert.match(layerSrc, /deriveCycloneFeedState/);
  assert.match(panelSrc, /feedStatus === 'OFFLINE'/);
  assert.match(panelSrc, /bg-rose-950\/80 text-rose-300/);
  assert.match(panelSrc, /bg-amber-950\/80 text-amber-300/);
});
