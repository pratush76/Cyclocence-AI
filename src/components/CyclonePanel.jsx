/**
 * Cyclone Information Panel
 *
 * Displays validated storm telemetry loaded directly from the backend.
 * Overlays on the right side on desktop and functions as a bottom sheet on mobile.
 *
 * Empty State:
 * If no active cyclone data exists, displays:
 * CYCLONE AI
 * "No active cyclone data"
 * "Waiting for live cyclone data..."
 */
const CyclonePanel = ({
  cyclone = null,
  isOpen = true,
  onClose = null,
  onCenterOnCyclone = null,
}) => {
  if (!isOpen) return null;

  // Empty state when no real cyclone data exists
  if (!cyclone) {
    return (
      <aside
        className="
          z-30 bg-surface/95 backdrop-blur-md border border-outline-variant shadow-2xl transition-all duration-300 flex flex-col
          sm:absolute sm:right-4 sm:top-4 sm:bottom-4 sm:w-96 sm:rounded-lg sm:max-h-[calc(100%-2rem)]
          max-sm:fixed max-sm:inset-x-0 max-sm:bottom-0 max-sm:max-h-[65vh] max-sm:rounded-t-2xl max-sm:border-b-0
        "
      >
        <div className="p-4 border-b border-outline-variant bg-surface-container-low flex items-center justify-between shrink-0 sm:rounded-t-lg">
          <div>
            <h2 className="text-headline-md font-headline-md text-primary font-bold tracking-tight">
              CYCLONE AI
            </h2>
            <span className="inline-block mt-1 px-2 py-0.5 bg-surface-variant border border-outline-variant text-on-surface-variant text-label-bold font-label-bold rounded text-xs">
              Status: Operational
            </span>
          </div>
          <button
            onClick={onClose}
            className="text-secondary hover:bg-surface-variant p-2 rounded transition-colors"
            title="Close Panel"
          >
            <span className="material-symbols-outlined text-[20px]">close</span>
          </button>
        </div>

        <div className="flex-1 flex flex-col items-center justify-center p-6 text-center">
          <div className="w-16 h-16 rounded-full bg-surface-container-low border border-outline-variant flex items-center justify-center mb-4">
            <span className="material-symbols-outlined text-outline text-3xl">radar</span>
          </div>
          <h3 className="text-label-bold font-label-bold text-on-surface text-base mb-1">
            No active cyclone data
          </h3>
          <p className="text-xs font-label-mono text-on-surface-variant max-w-[220px] mb-4">
            Waiting for live cyclone data...
          </p>
          <div className="px-3 py-1.5 bg-surface-container-low rounded border border-outline-variant text-[11px] font-label-mono text-secondary">
            Monitoring: Bay of Bengal &amp; Arabian Sea
          </div>
        </div>
      </aside>
    );
  }

  const latText = cyclone.latitude != null ? `${Number(cyclone.latitude).toFixed(2)}°N` : 'Data unavailable';
  const lonText = cyclone.longitude != null ? `${Number(cyclone.longitude).toFixed(2)}°E` : 'Data unavailable';

  const windSpeedText =
    cyclone.windSpeed != null
      ? typeof cyclone.windSpeed === 'number'
        ? `${cyclone.windSpeed} km/h`
        : String(cyclone.windSpeed)
      : 'Data unavailable';

  const pressureText =
    cyclone.pressure != null
      ? typeof cyclone.pressure === 'number'
        ? `${cyclone.pressure} hPa`
        : String(cyclone.pressure)
      : 'Data unavailable';

  return (
    <aside
      className="
        z-30 bg-surface/95 backdrop-blur-md border border-outline-variant shadow-2xl transition-all duration-300 flex flex-col
        /* Desktop: Floating overlay panel on the right side */
        sm:absolute sm:right-4 sm:top-4 sm:bottom-4 sm:w-96 sm:rounded-lg sm:max-h-[calc(100%-2rem)]
        /* Mobile: Bottom drawer sheet */
        max-sm:fixed max-sm:inset-x-0 max-sm:bottom-0 max-sm:max-h-[70vh] max-sm:rounded-t-2xl max-sm:border-b-0
      "
    >
      {/* ── Panel Header ── */}
      <div className="p-4 border-b border-outline-variant bg-surface-container-low flex items-center justify-between shrink-0 sm:rounded-t-lg">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-headline-md font-headline-md text-primary font-bold tracking-tight">
              {cyclone.name || 'Data unavailable'}
            </h2>
            {cyclone.source && (
              <span className="text-[10px] font-label-mono bg-surface-variant text-on-surface-variant border border-outline-variant px-1.5 py-0.5 rounded uppercase font-medium">
                {cyclone.source}
              </span>
            )}
          </div>
          <span className="inline-block mt-1 px-2 py-0.5 bg-error/10 border border-error text-error text-label-bold font-label-bold rounded text-xs">
            {cyclone.category || cyclone.status || 'Data unavailable'}
          </span>
        </div>
        <div className="flex items-center gap-1">
          {onCenterOnCyclone && (
            <button
              onClick={onCenterOnCyclone}
              className="text-primary hover:bg-surface-variant p-2 rounded transition-colors"
              title="Center Map on Cyclone"
            >
              <span className="material-symbols-outlined text-[20px]">filter_center_focus</span>
            </button>
          )}
          <button
            onClick={onClose}
            className="text-secondary hover:bg-surface-variant p-2 rounded transition-colors"
            title="Close Panel"
          >
            <span className="material-symbols-outlined text-[20px]">close</span>
          </button>
        </div>
      </div>

      {/* ── Panel Body ── */}
      <div className="flex-1 overflow-y-auto p-4 space-y-4">
        {/* Status indicator row */}
        <div className="bg-surface-container-lowest border border-outline-variant rounded p-3 flex items-center justify-between">
          <span className="text-xs font-label-mono text-on-surface-variant uppercase">Current Status</span>
          <span className="text-xs font-label-bold font-bold text-primary">
            {cyclone.status || 'Data unavailable'}
          </span>
        </div>

        {/* Telemetry Metrics: Wind Speed & Central Pressure */}
        <div className="grid grid-cols-2 gap-3">
          <div className="bg-surface-container-lowest border border-outline-variant rounded p-3">
            <div className="flex items-center gap-1.5 mb-1">
              <span className="material-symbols-outlined text-[16px] text-secondary">air</span>
              <span className="text-label-mono font-label-mono text-on-surface-variant text-xs">Wind Speed</span>
            </div>
            <div className="text-headline-md font-headline-md text-on-surface font-semibold">
              {windSpeedText}
            </div>
          </div>

          <div className="bg-surface-container-lowest border border-outline-variant rounded p-3">
            <div className="flex items-center gap-1.5 mb-1">
              <span className="material-symbols-outlined text-[16px] text-secondary">compress</span>
              <span className="text-label-mono font-label-mono text-on-surface-variant text-xs">Central Pressure</span>
            </div>
            <div className="text-headline-md font-headline-md text-on-surface font-semibold">
              {pressureText}
            </div>
          </div>
        </div>

        {/* Geographic Coordinates & Movement */}
        <div className="bg-surface-container-lowest border border-outline-variant rounded overflow-hidden">
          <div className="bg-surface-container-low px-4 py-2 border-b border-outline-variant flex items-center gap-2">
            <span className="material-symbols-outlined text-[18px] text-primary">explore</span>
            <h3 className="text-label-bold font-label-bold text-primary text-xs uppercase tracking-wider">
              Geographic Telemetry &amp; Motion
            </h3>
          </div>
          <div className="p-3 space-y-2.5 text-xs">
            <div className="flex justify-between items-center border-b border-outline-variant/60 pb-2">
              <span className="font-body-md text-on-surface-variant">Latitude</span>
              <span className="font-label-mono text-on-surface font-bold">{latText}</span>
            </div>
            <div className="flex justify-between items-center border-b border-outline-variant/60 pb-2">
              <span className="font-body-md text-on-surface-variant">Longitude</span>
              <span className="font-label-mono text-on-surface font-bold">{lonText}</span>
            </div>
            <div className="flex justify-between items-center border-b border-outline-variant/60 pb-2">
              <span className="font-body-md text-on-surface-variant">Movement Direction</span>
              <span className="font-body-md text-on-surface font-semibold">
                {cyclone.movementDirection || 'Data unavailable'}
              </span>
            </div>
            <div className="flex justify-between items-center pt-0.5">
              <span className="font-body-md text-on-surface-variant">Last Updated</span>
              <span className="font-label-mono text-on-surface-variant truncate max-w-[180px]">
                {cyclone.lastUpdated || 'Data unavailable'}
              </span>
            </div>
          </div>
        </div>

        {/* Forecast Landfall — ONLY shown when actual data exists */}
        {cyclone.forecastLandfall && (
          <div className="bg-surface-container-lowest border border-outline-variant rounded p-3">
            <div className="flex items-center gap-1.5 mb-1">
              <span className="material-symbols-outlined text-[16px] text-error">pin_drop</span>
              <span className="text-label-mono font-label-mono text-error font-bold text-xs uppercase tracking-wide">
                Forecast Landfall
              </span>
            </div>
            <p className="text-xs font-body-md text-on-surface font-semibold mt-1">
              {cyclone.forecastLandfall}
            </p>
          </div>
        )}

        {/* Evacuation Advisory — ONLY shown when advisory directive exists */}
        {cyclone.evacuationAdvisory && (
          <div className="bg-error-container border border-error rounded p-3">
            <div className="flex items-start gap-2">
              <span className="material-symbols-outlined text-error mt-0.5 text-[18px] shrink-0">warning</span>
              <div>
                <h4 className="text-label-bold font-label-bold text-on-error-container mb-0.5 text-xs uppercase tracking-wide">
                  Safety Directive
                </h4>
                <p className="text-xs font-body-md text-on-error-container/90 leading-relaxed">
                  {cyclone.evacuationAdvisory}
                </p>
              </div>
            </div>
          </div>
        )}
      </div>

      {/* ── Panel Actions ── */}
      <div className="p-3 border-t border-outline-variant bg-surface mt-auto shrink-0 sm:rounded-b-lg flex gap-2">
        {onCenterOnCyclone && (
          <button
            onClick={onCenterOnCyclone}
            className="flex-1 border border-primary text-primary py-2 rounded text-label-bold font-label-bold text-xs flex items-center justify-center gap-1.5 hover:bg-surface-container-low transition-colors"
          >
            <span className="material-symbols-outlined text-[16px]">my_location</span>
            Center
          </button>
        )}
        <button
          onClick={() => alert(`Exporting cyclone tracking bulletin for ${cyclone.name}...`)}
          className="flex-1 bg-primary-container text-on-primary py-2 rounded text-label-bold font-label-bold text-xs flex items-center justify-center gap-1.5 hover:opacity-90 transition-opacity"
        >
          <span className="material-symbols-outlined text-[16px]">download</span>
          Export Report
        </button>
      </div>
    </aside>
  );
};

export default CyclonePanel;
