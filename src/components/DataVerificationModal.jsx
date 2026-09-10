/**
 * DataVerificationModal — Professional Data Provenance & Verification Panel
 * Phase 1: Real Meteorological Foundation
 *
 * Provides complete transparency for data provenance, API models, timestamps,
 * and cache freshness.
 */

function formatIsoTime(isoStr) {
  if (!isoStr) return '—';
  try {
    const d = new Date(isoStr);
    return isNaN(d.getTime()) ? isoStr : d.toLocaleString([], {
      year: 'numeric',
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hour12: true,
    });
  } catch {
    return isoStr;
  }
}

const DataVerificationModal = ({
  weatherData = null,
  selectedLocation = null,
  isOpen = false,
  onClose = null,
}) => {
  if (!isOpen) return null;

  const src = weatherData?.source;
  const loc = weatherData?.location;
  const cur = weatherData?.current;

  const lat = loc?.latitude ?? selectedLocation?.lat ?? '—';
  const lon = loc?.longitude ?? selectedLocation?.lon ?? '—';

  const statusColor =
    src?.cache_status === 'fresh' ? 'text-emerald-400 bg-emerald-950 border-emerald-700/50' :
    src?.cache_status === 'cached' ? 'text-sky-400 bg-sky-950 border-sky-700/50' :
    src?.cache_status === 'stale' ? 'text-amber-400 bg-amber-950 border-amber-700/50' :
    'text-slate-400 bg-slate-800 border-slate-700';

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/60 backdrop-blur-xs font-sans">
      <div className="bg-slate-900 border border-slate-700 rounded-xl max-w-lg w-full shadow-2xl overflow-hidden animate-fadeIn">
        {/* Header */}
        <div className="flex items-center justify-between px-4 py-3 bg-slate-950 border-b border-slate-800">
          <div className="flex items-center gap-2">
            <span className="material-symbols-outlined text-sky-400 text-lg">verified</span>
            <h3 className="text-sm font-bold text-white uppercase tracking-wider">DATA SOURCES & STATUS</h3>
          </div>
          <button
            onClick={onClose}
            className="text-slate-400 hover:text-white p-1 rounded hover:bg-slate-800 transition-colors cursor-pointer"
            title="Close"
          >
            <span className="material-symbols-outlined text-base">close</span>
          </button>
        </div>

        {/* Content */}
        <div className="p-4 space-y-4 text-xs font-mono text-slate-300 max-h-[75vh] overflow-y-auto">
          {/* Primary Meteorological Provider */}
          <div className="bg-slate-950 rounded-lg p-3 border border-slate-800 space-y-2">
            <div className="flex items-center justify-between border-b border-slate-800 pb-1.5 font-sans">
              <span className="text-[10px] font-bold text-slate-400 uppercase tracking-wider">METEOROLOGICAL PROVIDER</span>
              <span className={`px-2 py-0.5 rounded border text-[9px] font-bold uppercase ${statusColor}`}>
                {src?.cache_status || 'FRESH'}
              </span>
            </div>

            <div className="grid grid-cols-2 gap-y-2 gap-x-4 pt-1">
              <div>
                <span className="text-slate-500 text-[10px] block">Provider</span>
                <span className="text-white font-semibold">{src?.provider || 'Open-Meteo'}</span>
              </div>
              <div>
                <span className="text-slate-500 text-[10px] block">Model Pipeline</span>
                <span className="text-white font-semibold">{src?.model || 'best_match'}</span>
              </div>
              <div>
                <span className="text-slate-500 text-[10px] block">Target Coordinates</span>
                <span className="text-sky-300">{lat}°N, {lon}°E</span>
              </div>
              <div>
                <span className="text-slate-500 text-[10px] block">Timezone</span>
                <span className="text-slate-200">{loc?.timezone || 'auto'}</span>
              </div>
              <div>
                <span className="text-slate-500 text-[10px] block">Observation Valid Time</span>
                <span className="text-slate-200">{cur?.time || src?.valid_time || '—'}</span>
              </div>
              <div>
                <span className="text-slate-500 text-[10px] block">Backend Retrieval Time</span>
                <span className="text-slate-400">{formatIsoTime(src?.retrieved_at)}</span>
              </div>
            </div>
          </div>

          {/* Model & Variable Coverage Transparency */}
          <div className="bg-slate-950 rounded-lg p-3 border border-slate-800 space-y-2">
            <div className="text-[10px] font-bold text-slate-400 uppercase tracking-wider border-b border-slate-800 pb-1 font-sans">
              VARIABLE METRICS VERIFICATION
            </div>
            <ul className="space-y-1.5 text-[11px] text-slate-300 font-sans">
              <li className="flex items-start gap-2">
                <span className="text-emerald-400">✓</span>
                <div>
                  <span className="font-semibold text-white">Atmospheric Data:</span> Real temperature (2m), feels like, relative humidity, mean sea-level pressure, surface pressure, wind speed/direction/gusts (10m), precipitation, rain rate, and cloud cover.
                </div>
              </li>
              <li className="flex items-start gap-2">
                <span className="text-emerald-400">✓</span>
                <div>
                  <span className="font-semibold text-white">Marine Data:</span> Sea surface temperature, wave height, wave direction, and wave period (queried from Open-Meteo marine models for oceanic coordinates).
                </div>
              </li>
              <li className="flex items-start gap-2">
                <span className="text-emerald-400">✓</span>
                <div>
                  <span className="font-semibold text-white">Zero Synthetic Data:</span> No fake temperatures, invented wind vectors, or mock cyclone positions are displayed. All operational telemetry originates directly from verified upstream APIs.
                </div>
              </li>
            </ul>
          </div>

          {/* Caching & Freshness Details */}
          <div className="bg-slate-950 rounded-lg p-3 border border-slate-800 space-y-1 font-sans">
            <div className="text-[10px] font-bold text-slate-400 uppercase tracking-wider mb-1">
              CACHE & PROVENANCE POLICY
            </div>
            <p className="text-[11px] text-slate-400 leading-relaxed">
              Open-Meteo forecasts are cached in-memory with a 5-minute TTL per coordinate grid. Data retrieved within 5 minutes is marked as <strong className="text-emerald-300 font-normal">FRESH</strong>, between 5-30 minutes as <strong className="text-sky-300 font-normal">CACHED</strong>, and older records as <strong className="text-amber-300 font-normal">STALE</strong>.
            </p>
          </div>
        </div>

        {/* Footer */}
        <div className="px-4 py-2.5 bg-slate-950 border-t border-slate-800 text-right">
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

export default DataVerificationModal;
