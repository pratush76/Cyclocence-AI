import React, { useState, useEffect, useMemo } from 'react';
import { getActiveCyclones } from '../services/api';

/**
 * Official Five-Level Cyclone Wind Classification
 * Thresholds and category naming strictly preserved according to meteorological standards.
 * Colors align with ActiveCycloneLayer.jsx.
 */
export const CYCLONE_WIND_LEVELS = [
  {
    code: 'STY',
    name: 'SUPER TYPHOON',
    range: '≥185 km/h',
    minWindKmh: 185,
    maxWindKmh: Infinity,
    color: '#a855f7', // purple/magenta
    borderColor: '#c084fc',
    bgBadge: 'rgba(168, 85, 247, 0.20)',
    badgeText: '#e9d5ff',
    indicatorColor: '#a855f7',
    description: 'Catastrophic destruction potential, sustained winds ≥185 km/h',
  },
  {
    code: 'TY',
    name: 'TYPHOON',
    range: '118–184 km/h',
    minWindKmh: 118,
    maxWindKmh: 184.9,
    color: '#ef4444', // red
    borderColor: '#f87171',
    bgBadge: 'rgba(239, 68, 68, 0.20)',
    badgeText: '#fca5a5',
    indicatorColor: '#ef4444',
    description: 'Violent winds, very high storm surge',
  },
  {
    code: 'STS',
    name: 'SEVERE TROPICAL STORM',
    range: '89–117 km/h',
    minWindKmh: 89,
    maxWindKmh: 117.9,
    color: '#f97316', // orange
    borderColor: '#fb923c',
    bgBadge: 'rgba(249, 115, 22, 0.20)',
    badgeText: '#fdba74',
    indicatorColor: '#f97316',
    description: 'High sea state, gale-to-storm force winds',
  },
  {
    code: 'TS',
    name: 'TROPICAL STORM',
    range: '62–88 km/h',
    minWindKmh: 62,
    maxWindKmh: 88.9,
    color: '#eab308', // yellow
    borderColor: '#facc15',
    bgBadge: 'rgba(234, 179, 8, 0.20)',
    badgeText: '#fef08a',
    indicatorColor: '#eab308',
    description: 'Organized cyclonic rotation, gale force gusts',
  },
  {
    code: 'TD',
    name: 'TROPICAL DEPRESSION',
    range: '≤61 km/h',
    minWindKmh: 0,
    maxWindKmh: 61.9,
    color: '#06b6d4', // cyan / blue
    borderColor: '#38bdf8',
    bgBadge: 'rgba(6, 182, 212, 0.20)',
    badgeText: '#a5f3fc',
    indicatorColor: '#06b6d4',
    description: 'Developing low pressure system, sustained winds up to 61 km/h',
  },
];

/**
 * Extracts sustained wind speed in km/h from a cyclone object.
 */
function getStormWindKmh(cyclone) {
  if (!cyclone) return null;
  const directKmh = cyclone.maxWindKmh ?? cyclone.intensity?.maxWindKmh ?? cyclone.wind_speed;
  if (directKmh != null && Number.isFinite(Number(directKmh))) {
    return Number(directKmh);
  }
  const knots = cyclone.maxWindKnots ?? cyclone.intensity?.maxWindKnots;
  if (knots != null && Number.isFinite(Number(knots))) {
    return Number(knots) * 1.852;
  }
  return null;
}

/**
 * Resolves a cyclone object into its corresponding 5-level classification code.
 */
function resolveCycloneLevelCode(cyclone) {
  const windKmh = getStormWindKmh(cyclone);
  if (windKmh != null) {
    if (windKmh >= 185) return 'STY';
    if (windKmh >= 118) return 'TY';
    if (windKmh >= 89) return 'STS';
    if (windKmh >= 62) return 'TS';
    return 'TD';
  }

  // Fallback to category text matching
  const cat = (cyclone.category || cyclone.intensity?.category || '').toLowerCase();
  if (cat.includes('super') || cat.includes('cat 5') || cat.includes('category 5')) return 'STY';
  if (
    cat.includes('typhoon') ||
    cat.includes('hurricane') ||
    cat.includes('severe cyclonic') ||
    cat.includes('cat 4') ||
    cat.includes('cat 3') ||
    cat.includes('cat 2') ||
    cat.includes('cat 1')
  ) {
    return 'TY';
  }
  if (cat.includes('severe tropical') || cat.includes('sts')) return 'STS';
  if (cat.includes('tropical storm') || cat.includes('cyclonic storm') || cat.includes('ts')) return 'TS';
  if (cat.includes('depression') || cat.includes('td')) return 'TD';
  return null;
}

/**
 * CycloneWindLegend
 *
 * Professional floating map control positioned in the bottom-right corner.
 * Glass-panel appearance with collapsible drawer, active-tier highlighting,
 * and high-contrast accessible typography.
 */
const CycloneWindLegend = ({ activeCyclones: propCyclones = null }) => {
  const [isExpanded, setIsExpanded] = useState(true);
  const [cyclones, setCyclones] = useState(Array.isArray(propCyclones) ? propCyclones : []);

  // Synchronize when prop changes
  useEffect(() => {
    if (Array.isArray(propCyclones)) {
      setCyclones(propCyclones);
    }
  }, [propCyclones]);

  // Optional self-refresh if no cyclones provided via props
  useEffect(() => {
    if (!propCyclones) {
      let isMounted = true;
      getActiveCyclones()
        .then((res) => {
          if (isMounted && res?.cyclones && Array.isArray(res.cyclones)) {
            setCyclones(res.cyclones);
          }
        })
        .catch(() => {});
      return () => {
        isMounted = false;
      };
    }
  }, [propCyclones]);

  // Map active cyclones to their matching level
  const activeLevelMap = useMemo(() => {
    const map = {};
    CYCLONE_WIND_LEVELS.forEach((lvl) => {
      map[lvl.code] = [];
    });

    cyclones.forEach((storm) => {
      const code = resolveCycloneLevelCode(storm);
      if (code && map[code]) {
        map[code].push(storm);
      }
    });

    return map;
  }, [cyclones]);

  const totalActiveSystems = cyclones.length;

  return (
    <aside
      className="absolute bottom-20 right-3 z-20 font-sans select-none pointer-events-auto"
      role="region"
      aria-label="Cyclone Wind Level Legend"
    >
      {/* ── Collapsed State Pill ── */}
      {!isExpanded ? (
        <button
          onClick={() => setIsExpanded(true)}
          className="cyclone-wind-legend flex items-center gap-2 px-3 py-1.5 bg-slate-900/90 dark:bg-slate-900/90 backdrop-blur-md border border-slate-700/70 hover:border-slate-500/80 rounded-xl shadow-xl hover:bg-slate-800/90 transition-all text-left cursor-pointer group focus:outline-none focus:ring-2 focus:ring-sky-500/50"
          aria-expanded="false"
          aria-label="Expand cyclone wind levels legend"
          title="Expand Cyclone Wind Levels Legend"
        >
          <span className="text-sm">🌀</span>
          <span className="text-[10px] sm:text-[11px] font-bold tracking-wider text-slate-200 uppercase group-hover:text-white transition-colors">
            CYCLONE LEVELS
          </span>
          {totalActiveSystems > 0 && (
            <span className="inline-flex items-center justify-center px-1.5 py-0.2 text-[9px] font-bold font-mono rounded-full bg-emerald-500/20 text-emerald-300 border border-emerald-500/40">
              {totalActiveSystems}
            </span>
          )}
          <span className="material-symbols-outlined text-[16px] text-slate-400 group-hover:text-white transition-colors">
            expand_less
          </span>
        </button>
      ) : (
        /* ── Expanded Card Panel ── */
        <div className="cyclone-wind-legend w-64 sm:w-72 max-w-[calc(100vw-24px)] bg-slate-900/92 dark:bg-slate-900/92 backdrop-blur-md border border-slate-700/70 rounded-xl p-2.5 shadow-2xl shadow-black/50 transition-all duration-200">
          {/* Header */}
          <div className="flex items-center justify-between pb-1.5 mb-1.5 border-b border-slate-800">
            <div className="flex items-center gap-1.5">
              <span className="text-xs">🌀</span>
              <h3 className="text-[10px] sm:text-[11px] font-bold tracking-wider text-slate-200 uppercase">
                CYCLONE WIND LEVELS
              </h3>
            </div>
            <div className="flex items-center gap-1">
              {totalActiveSystems > 0 && (
                <span
                  className="text-[8px] font-mono px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 font-semibold"
                  title={`${totalActiveSystems} active cyclone system(s) currently monitored`}
                >
                  {totalActiveSystems} ACTIVE
                </span>
              )}
              <button
                onClick={() => setIsExpanded(false)}
                className="w-5 h-5 flex items-center justify-center rounded hover:bg-slate-800 text-slate-400 hover:text-slate-200 transition-colors cursor-pointer focus:outline-none focus:ring-1 focus:ring-sky-500/40"
                aria-expanded="true"
                aria-label="Collapse cyclone wind levels legend"
                title="Collapse Legend"
              >
                <span className="material-symbols-outlined text-[15px]">expand_more</span>
              </button>
            </div>
          </div>

          {/* Level Rows */}
          <div className="space-y-1" role="list">
            {CYCLONE_WIND_LEVELS.map((lvl) => {
              const matchingStorms = activeLevelMap[lvl.code] || [];
              const isActive = matchingStorms.length > 0;

              return (
                <div
                  key={lvl.code}
                  role="listitem"
                  aria-label={`${lvl.name} (${lvl.code}): ${lvl.range}${
                    isActive ? `, ${matchingStorms.length} system active` : ''
                  }`}
                  className={`cyclone-wind-legend-row group relative flex items-center justify-between p-1.5 rounded-lg border transition-all duration-150 ${
                    isActive
                      ? 'bg-slate-800/80 border-slate-600/80 shadow-sm'
                      : 'bg-slate-950/40 border-slate-800/50 hover:bg-slate-800/40 hover:border-slate-700/60'
                  }`}
                  title={`${lvl.name} (${lvl.range}) — ${lvl.description}`}
                >
                  {/* Left: Indicator Bar + Abbreviation Badge + Full Name */}
                  <div className="flex items-center gap-2 min-w-0 pr-1">
                    {/* Color indicator bar */}
                    <span
                      className="w-1.5 h-6 rounded-full shrink-0 shadow-sm"
                      style={{ backgroundColor: lvl.color }}
                      aria-hidden="true"
                    />

                    {/* Abbreviation Badge */}
                    <span
                      className="text-[9px] font-mono font-bold px-1.5 py-0.5 rounded border shrink-0 tracking-wide"
                      style={{
                        backgroundColor: lvl.bgBadge,
                        color: lvl.badgeText,
                        borderColor: lvl.borderColor,
                      }}
                    >
                      {lvl.code}
                    </span>

                    {/* Full Name & Active Storm Badge */}
                    <div className="flex flex-col min-w-0">
                      <span className="text-[10px] font-bold text-slate-200 tracking-tight truncate leading-tight group-hover:text-white transition-colors">
                        {lvl.name}
                      </span>
                      {isActive && (
                        <div className="flex items-center gap-1 mt-0.5">
                          <span
                            className="inline-flex items-center gap-1 text-[7.5px] font-mono font-bold tracking-wider px-1 py-0.2 rounded bg-emerald-500/20 text-emerald-300 border border-emerald-500/40"
                            title={`Active: ${matchingStorms.map((s) => s.name || s.id).join(', ')}`}
                          >
                            <span className="w-1 h-1 rounded-full bg-emerald-400"></span>
                            ACTIVE
                            {matchingStorms.length > 0 && matchingStorms[0]?.name && (
                              <span className="text-emerald-200 font-sans truncate max-w-[70px]">
                                • {matchingStorms[0].name}
                              </span>
                            )}
                          </span>
                        </div>
                      )}
                    </div>
                  </div>

                  {/* Right: Wind Speed Range */}
                  <div className="text-right shrink-0 pl-1">
                    <span
                      className="text-[9.5px] font-mono font-semibold text-slate-300 tracking-tight leading-none block"
                      style={{ color: isActive ? lvl.badgeText : undefined }}
                    >
                      {lvl.range}
                    </span>
                  </div>
                </div>
              );
            })}
          </div>

          {/* Micro Footer Note */}
          <div className="mt-1.5 pt-1 border-t border-slate-800/80 flex items-center justify-between text-[8px] font-mono text-slate-400">
            <span>Sustained 1-min / 10-min winds</span>
            <span className="text-slate-400">IMD / JTWC / WMO</span>
          </div>
        </div>
      )}
    </aside>
  );
};

export default CycloneWindLegend;
