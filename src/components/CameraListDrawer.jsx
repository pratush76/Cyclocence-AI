import { useState } from 'react';

/**
 * CameraListDrawer
 *
 * Compact, collapsible sidebar drawer showing discovered weather webcams nearby.
 *
 * Features:
 * 1. Summary of total cameras with breakdown (🟢 Live vs 🟡 Latest Images)
 * 2. Real cameras array mapped 1:1 with names, distances, and localities
 * 3. Click-to-focus: pans map to camera coordinates and opens preview card
 * 4. Collapsible toggle so user can hide/show the list at any time
 */
const CameraListDrawer = ({
  cameras = [],
  selectedCamera = null,
  onSelectCamera = null,
  onCenterCamera = null,
  isOpen = true,
  onToggle = null,
}) => {
  const [searchQuery, setSearchQuery] = useState('');

  if (!isOpen) {
    return (
      <button
        onClick={onToggle}
        className="absolute top-16 left-4 z-20 bg-[#09121f]/95 hover:bg-[#0f1d33] text-slate-200 border border-slate-700/80 px-3 py-1.5 rounded-lg shadow-xl backdrop-blur-md flex items-center gap-2 text-xs font-mono transition-all cursor-pointer"
        title="Show Camera List"
      >
        <span>📷</span>
        <span className="font-semibold">Webcam List ({cameras.length})</span>
        <span className="material-symbols-outlined text-[16px] text-sky-400">chevron_right</span>
      </button>
    );
  }

  const liveCount = cameras.filter((c) => c.status === 'live').length;
  const latestCount = cameras.length - liveCount;

  // Filter cameras by search query if any
  const filteredCameras = cameras.filter((cam) => {
    if (!searchQuery) return true;
    const q = searchQuery.toLowerCase();
    return (
      (cam.name && cam.name.toLowerCase().includes(q)) ||
      (cam.city && cam.city.toLowerCase().includes(q)) ||
      (cam.country && cam.country.toLowerCase().includes(q)) ||
      (cam.provider && cam.provider.toLowerCase().includes(q))
    );
  });

  return (
    <aside
      className="
        absolute top-16 left-4 z-20 w-80 max-h-[calc(100vh-14rem)] bg-[#09121f]/95 backdrop-blur-md border border-slate-700/80 rounded-xl shadow-2xl flex flex-col text-slate-100 overflow-hidden transition-all
        max-sm:w-[calc(100vw-2rem)] max-sm:max-h-[50vh]
      "
    >
      {/* ── Header ── */}
      <div className="p-3 bg-[#060c17] border-b border-slate-800 flex items-center justify-between shrink-0">
        <div>
          <div className="flex items-center gap-1.5">
            <span className="text-sm">📷</span>
            <span className="font-bold text-xs uppercase tracking-wider text-white">Live Cameras</span>
            <span className="bg-sky-950 text-sky-300 border border-sky-800 px-1.5 py-0.2 rounded text-[10px] font-mono">
              {cameras.length} nearby
            </span>
          </div>
          <div className="flex items-center gap-2 mt-1 text-[11px] font-mono text-slate-400">
            {liveCount > 0 && (
              <span className="text-green-400 flex items-center gap-1">
                <span className="w-1.5 h-1.5 rounded-full bg-green-500"></span>
                {liveCount} Live
              </span>
            )}
            {latestCount > 0 && (
              <span className="text-amber-400 flex items-center gap-1">
                <span className="w-1.5 h-1.5 rounded-full bg-amber-500"></span>
                {latestCount} Latest Images
              </span>
            )}
          </div>
        </div>

        <button
          onClick={onToggle}
          className="text-slate-400 hover:text-white p-1 rounded hover:bg-slate-800/80 transition-colors"
          title="Collapse Camera List"
        >
          <span className="material-symbols-outlined text-[18px]">chevron_left</span>
        </button>
      </div>

      {/* ── Search Bar (if more than 5 cameras) ── */}
      {cameras.length > 5 && (
        <div className="p-2 border-b border-slate-800/80 bg-[#070e1c]">
          <div className="relative">
            <span className="material-symbols-outlined absolute left-2 top-1/2 -translate-y-1/2 text-slate-500 text-[15px]">
              search
            </span>
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search cameras by city or name..."
              className="w-full bg-[#030712] border border-slate-800 rounded-md pl-7 pr-2 py-1 text-xs text-slate-200 placeholder-slate-500 outline-none focus:border-sky-500 font-sans"
            />
            {searchQuery && (
              <button
                onClick={() => setSearchQuery('')}
                className="absolute right-2 top-1/2 -translate-y-1/2 text-slate-500 hover:text-slate-300 text-xs"
              >
                ×
              </button>
            )}
          </div>
        </div>
      )}

      {/* ── Scrollable List ── */}
      <div className="flex-1 overflow-y-auto p-1.5 space-y-1 custom-scrollbar">
        {filteredCameras.length === 0 ? (
          <div className="text-center py-6 px-4 text-xs font-mono text-slate-400">
            No webcams matched your search
          </div>
        ) : (
          filteredCameras.map((cam) => {
            const isSelected = selectedCamera && selectedCamera.id === cam.id;
            const isLive = cam.status === 'live';
            const locationStr = [cam.city, cam.country].filter(Boolean).join(', ');

            return (
              <div
                key={cam.id}
                onClick={() => {
                  if (onCenterCamera) onCenterCamera(cam);
                  if (onSelectCamera) onSelectCamera(cam);
                }}
                className={`
                  p-2.5 rounded-lg border transition-all cursor-pointer flex items-start gap-2.5 text-xs
                  ${
                    isSelected
                      ? 'bg-sky-950/80 border-sky-500 ring-1 ring-sky-500/40'
                      : 'bg-[#0b1426]/70 border-slate-800/80 hover:bg-[#101c36] hover:border-slate-700'
                  }
                `}
              >
                {/* Status Dot */}
                <div className="pt-0.5 shrink-0">
                  {isLive ? (
                    <span className="w-2.5 h-2.5 rounded-full bg-green-500 inline-block shadow-sm shadow-green-500/50 animate-pulse"></span>
                  ) : cam.status === 'latest_image' ? (
                    <span className="w-2.5 h-2.5 rounded-full bg-amber-500 inline-block shadow-sm shadow-amber-500/50"></span>
                  ) : (
                    <span className="w-2.5 h-2.5 rounded-full bg-slate-500 inline-block"></span>
                  )}
                </div>

                {/* Details */}
                <div className="flex-1 min-w-0">
                  <div className="font-semibold text-slate-100 truncate leading-snug">
                    {cam.name || 'Coastal Camera'}
                  </div>

                  <div className="flex items-center justify-between gap-2 mt-1 text-[11px]">
                    <span className="text-slate-400 truncate max-w-[140px]">
                      {locationStr || `${Number(cam.latitude).toFixed(2)}°, ${Number(cam.longitude).toFixed(2)}°`}
                    </span>

                    {cam.distance_km != null && (
                      <span className="font-mono text-sky-400 font-semibold shrink-0">
                        {cam.distance_km} km
                      </span>
                    )}
                  </div>

                  <div className="flex items-center gap-1.5 mt-1.5">
                    <span className="text-[9px] uppercase font-mono px-1.5 py-0.2 bg-slate-800/90 text-slate-400 rounded border border-slate-700/60">
                      {cam.provider || 'Windy'}
                    </span>
                    {isLive && (
                      <span className="text-[9px] font-bold text-green-400 uppercase font-mono">
                        LIVE STREAM
                      </span>
                    )}
                  </div>
                </div>

                <span className="material-symbols-outlined text-[15px] text-slate-500 self-center">
                  chevron_right
                </span>
              </div>
            );
          })
        )}
      </div>
    </aside>
  );
};

export default CameraListDrawer;
