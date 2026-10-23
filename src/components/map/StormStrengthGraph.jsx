import React, { useMemo } from 'react';

/**
 * 5-level cyclone wind speed thresholds and color tokens.
 * Aligns strictly with Cyclosence meteorological standards.
 */
const WIND_LEVELS = [
  { code: 'STY', name: 'SUPER TYPHOON', min: 185, color: '#a855f7', bg: 'bg-purple-500/20', text: 'text-purple-300', border: 'border-purple-500/40' },
  { code: 'TY',  name: 'TYPHOON',       min: 118, color: '#ef4444', bg: 'bg-red-500/20',    text: 'text-red-300',    border: 'border-red-500/40' },
  { code: 'STS', name: 'SEVERE TROPICAL STORM', min: 89, color: '#f97316', bg: 'bg-orange-500/20', text: 'text-orange-300', border: 'border-orange-500/40' },
  { code: 'TS',  name: 'TROPICAL STORM', min: 62, color: '#eab308', bg: 'bg-yellow-500/20', text: 'text-yellow-300', border: 'border-yellow-500/40' },
  { code: 'TD',  name: 'TROPICAL DEPRESSION', min: 0, color: '#06b6d4', bg: 'bg-cyan-500/20', text: 'text-cyan-300', border: 'border-cyan-500/40' },
];

export function getStormLevel(windKmh) {
  const w = Number(windKmh) || 0;
  if (w >= 185) return WIND_LEVELS[0];
  if (w >= 118) return WIND_LEVELS[1];
  if (w >= 89)  return WIND_LEVELS[2];
  if (w >= 62)  return WIND_LEVELS[3];
  return WIND_LEVELS[4];
}

/**
 * Formats a waypoint timestamp into a short display string.
 * Example inputs: "1200 UTC SEP 17", "2026-09-24T03:00:00Z"
 */
function formatShortTime(ts) {
  if (!ts) return '';
  const s = String(ts).trim();
  // If UTC string like "1200 UTC SEP 17"
  const utcMatch = s.match(/(\d{4})\s*UTC\s*([A-Za-z]+)\s*(\d+)/i);
  if (utcMatch) {
    return `${utcMatch[2]} ${utcMatch[3]} ${utcMatch[1].slice(0, 2)}h`;
  }
  // Try Date parse
  try {
    const d = new Date(s);
    if (!isNaN(d.getTime())) {
      return d.toLocaleDateString([], { month: 'short', day: 'numeric', hour: '2-digit' });
    }
  } catch (_) {}
  return s.slice(0, 10);
}

/**
 * StormStrengthGraph
 *
 * A compact, non-intrusive visualization of the selected storm's observed sustained wind history.
 * - Real observed track telemetry only (no synthetic / interpolated data)
 * - Chronological waypoints from past_track
 * - Threshold guidelines for the 5 cyclone wind levels
 * - Current / latest observation highlighted with animated pulse ring
 * - Explicit display of CURRENT LEVEL and CURRENT WIND below chart
 */
const StormStrengthGraph = ({ storm }) => {
  const pastPoints = useMemo(() => {
    if (!storm) return [];
    const pts = storm.past_track || storm.pastTrack || [];
    if (!Array.isArray(pts)) return [];

    // Filter points with valid observed wind speed
    return pts
      .map((pt, idx) => {
        const wind = pt.wind_speed ?? pt.windSpeed;
        const numWind = wind != null && Number.isFinite(Number(wind)) ? Number(wind) : null;
        return {
          idx,
          raw: pt,
          timestamp: pt.timestamp,
          timeLabel: formatShortTime(pt.timestamp),
          windKmh: numWind,
          pressure: pt.pressure,
        };
      })
      .filter((p) => p.windKmh !== null && p.windKmh >= 0);
  }, [storm]);

  const currentWind = useMemo(() => {
    if (!storm) return 0;
    const direct = storm.wind_speed ?? storm.windSpeed;
    if (direct != null && Number.isFinite(Number(direct))) return Number(direct);
    if (pastPoints.length > 0) return pastPoints[pastPoints.length - 1].windKmh;
    return 0;
  }, [storm, pastPoints]);

  const currentLevel = useMemo(() => getStormLevel(currentWind), [currentWind]);

  // Compute SVG coordinates
  const chart = useMemo(() => {
    if (pastPoints.length === 0) return null;

    const width = 280;
    const height = 90;
    const padTop = 12;
    const padBottom = 18;
    const padLeft = 24;
    const padRight = 16;

    const plotW = width - padLeft - padRight;
    const plotH = height - padTop - padBottom;

    const winds = pastPoints.map((p) => p.windKmh);
    const minW = Math.max(0, Math.min(...winds) - 15);
    const maxW = Math.max(minW + 40, Math.max(...winds) + 15, 120);

    const getX = (idx) => {
      if (pastPoints.length === 1) return padLeft + plotW / 2;
      return padLeft + (idx / (pastPoints.length - 1)) * plotW;
    };

    const getY = (w) => {
      const clamped = Math.max(minW, Math.min(maxW, w));
      return padTop + plotH - ((clamped - minW) / (maxW - minW)) * plotH;
    };

    const points = pastPoints.map((p, idx) => ({
      ...p,
      x: getX(idx),
      y: getY(p.windKmh),
    }));

    // SVG path string
    let pathD = `M ${points[0].x} ${points[0].y}`;
    for (let i = 1; i < points.length; i++) {
      pathD += ` L ${points[i].x} ${points[i].y}`;
    }

    const areaD = `${pathD} L ${points[points.length - 1].x} ${padTop + plotH} L ${points[0].x} ${padTop + plotH} Z`;

    // Threshold lines within [minW, maxW]
    const thresholds = [
      { wind: 62,  label: 'TS (62)',   color: '#eab308' },
      { wind: 89,  label: 'STS (89)',  color: '#f97316' },
      { wind: 118, label: 'TY (118)',  color: '#ef4444' },
      { wind: 185, label: 'STY (185)', color: '#a855f7' },
    ]
      .filter((t) => t.wind >= minW && t.wind <= maxW)
      .map((t) => ({ ...t, y: getY(t.wind) }));

    const latestPoint = points[points.length - 1];

    // X-axis milestone labels
    const timeLabels = [];
    if (points.length > 0) {
      timeLabels.push({ x: points[0].x, text: points[0].timeLabel, anchor: 'start' });
    }
    if (points.length > 3) {
      const mid = Math.floor(points.length / 2);
      timeLabels.push({ x: points[mid].x, text: points[mid].timeLabel, anchor: 'middle' });
    }
    if (points.length > 1) {
      timeLabels.push({ x: latestPoint.x, text: latestPoint.timeLabel, anchor: 'end' });
    }

    return {
      width,
      height,
      padTop,
      padBottom,
      padLeft,
      padRight,
      plotW,
      plotH,
      points,
      pathD,
      areaD,
      thresholds,
      latestPoint,
      timeLabels,
      minW,
      maxW,
    };
  }, [pastPoints]);

  if (!storm) {
    return (
      <div className="bg-slate-950/60 border border-slate-800/80 rounded-lg p-3 text-center">
        <span className="text-[10px] text-slate-500 font-mono">
          Select an active cyclone to view observed strength history
        </span>
      </div>
    );
  }

  return (
    <div className="bg-slate-950/70 border border-slate-800 rounded-lg p-2.5 flex flex-col gap-2">
      {/* Title Header */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-1.5">
          <span className="text-[11px] font-bold text-slate-300 tracking-wider uppercase font-mono">
            STORM STRENGTH
          </span>
          <span className="text-[9px] text-slate-500 font-mono">
            ({pastPoints.length} fixes)
          </span>
        </div>
        <span className="text-[9px] text-slate-400 font-mono">
          Observed Wind (km/h)
        </span>
      </div>

      {/* Graph Area */}
      {chart && pastPoints.length > 0 ? (
        <div className="relative w-full overflow-hidden select-none">
          <svg
            viewBox={`0 0 ${chart.width} ${chart.height}`}
            className="w-full h-auto block"
            style={{ maxHeight: '95px' }}
          >
            <defs>
              <linearGradient id="strength-grad" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor={currentLevel.color} stopOpacity="0.35" />
                <stop offset="100%" stopColor={currentLevel.color} stopOpacity="0.0" />
              </linearGradient>
            </defs>

            {/* Threshold Guideline Bands */}
            {chart.thresholds.map((t) => (
              <g key={t.wind}>
                <line
                  x1={chart.padLeft}
                  y1={t.y}
                  x2={chart.width - chart.padRight}
                  y2={t.y}
                  stroke={t.color}
                  strokeDasharray="2,3"
                  strokeWidth="0.8"
                  opacity="0.45"
                />
                <text
                  x={chart.padLeft - 2}
                  y={t.y + 3}
                  textAnchor="end"
                  fill={t.color}
                  fontSize="7"
                  fontFamily="monospace"
                  opacity="0.75"
                >
                  {t.wind}
                </text>
              </g>
            ))}

            {/* Area Fill */}
            <path d={chart.areaD} fill="url(#strength-grad)" />

            {/* Trend Polyline */}
            <path
              d={chart.pathD}
              fill="none"
              stroke={currentLevel.color}
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
            />

            {/* Historical Waypoint Dots */}
            {chart.points.map((p, i) => (
              <circle
                key={i}
                cx={p.x}
                cy={p.y}
                r="1.8"
                fill={currentLevel.color}
                opacity="0.7"
              />
            ))}

            {/* Latest Point Ring / Indicator */}
            {chart.latestPoint && (
              <g>
                <circle
                  cx={chart.latestPoint.x}
                  cy={chart.latestPoint.y}
                  r="5"
                  fill="none"
                  stroke={currentLevel.color}
                  strokeWidth="1.5"
                  className="animate-pulse"
                />
                <circle
                  cx={chart.latestPoint.x}
                  cy={chart.latestPoint.y}
                  r="2.5"
                  fill="#ffffff"
                />
              </g>
            )}

            {/* X-axis Timestamp Labels */}
            {chart.timeLabels.map((lbl, idx) => (
              <text
                key={idx}
                x={lbl.x}
                y={chart.height - 3}
                textAnchor={lbl.anchor}
                fill="#64748b"
                fontSize="7.5"
                fontFamily="sans-serif"
              >
                {lbl.text}
              </text>
            ))}
          </svg>
        </div>
      ) : (
        <div className="py-4 text-center text-[10px] text-slate-500 font-mono bg-slate-900/40 rounded border border-slate-800/60">
          No observed sustained wind data points reported for this system
        </div>
      )}

      {/* Level and Wind Readout Below Graph */}
      <div className="grid grid-cols-2 gap-2 pt-1 border-t border-slate-800/70 font-mono text-[10px]">
        <div className="flex flex-col">
          <span className="text-[9px] text-slate-400 uppercase font-sans font-semibold">
            CURRENT LEVEL
          </span>
          <div className="flex items-center gap-1.5 mt-0.5">
            <span
              className="w-2 h-2 rounded-full shrink-0"
              style={{ backgroundColor: currentLevel.color }}
            />
            <span
              className={`font-bold tracking-tight text-[10px] truncate ${currentLevel.text}`}
              title={currentLevel.name}
            >
              {currentLevel.name}
            </span>
          </div>
        </div>

        <div className="flex flex-col text-right">
          <span className="text-[9px] text-slate-400 uppercase font-sans font-semibold">
            CURRENT WIND
          </span>
          <span
            className="text-xs font-extrabold mt-0.5"
            style={{ color: currentLevel.color }}
          >
            {currentWind ? `${Math.round(currentWind)} km/h` : '—'}
          </span>
        </div>
      </div>
    </div>
  );
};

export default StormStrengthGraph;
