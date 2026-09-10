import { useState, useEffect } from 'react';

/**
 * CameraPanel
 *
 * Professional weather webcam preview card.
 * Overlays on the right side on desktop and functions as a bottom sheet on mobile.
 *
 * Features:
 * 1. Live player embed if status === 'live' and embed_url is present
 * 2. Latest snapshot preview with progressive fallback (thumbnail_url -> image_url -> placeholder)
 * 3. Accurate status badges (🟢 LIVE vs 🟡 LATEST IMAGE vs ⚫ OFFLINE)
 * 4. Geographic coordinates (e.g. 18.92°N, 72.83°E) and distance away
 * 5. Open Camera source action and official Windy / provider attribution
 */
const CameraPanel = ({
  camera = null,
  isOpen = true,
  onClose = null,
}) => {
  const [imageSrc, setImageSrc] = useState(null);
  const [imageLoaded, setImageLoaded] = useState(false);
  const [imageFailed, setImageFailed] = useState(false);
  const [triedFallback, setTriedFallback] = useState(false);

  // Initialize and reset image state whenever selected camera changes
  useEffect(() => {
    if (!camera) return;
    const initialSrc = camera.thumbnail_url || camera.image_url || null;
    setImageSrc(initialSrc);
    setImageLoaded(false);
    setImageFailed(false);
    setTriedFallback(false);
  }, [camera?.id, camera?.thumbnail_url, camera?.image_url]);

  if (!isOpen || !camera) return null;

  const handleImageError = () => {
    // If thumbnail failed and we have an image_url that we haven't tried yet, try it
    if (!triedFallback && camera.image_url && camera.image_url !== imageSrc) {
      setTriedFallback(true);
      setImageSrc(camera.image_url);
    } else {
      setImageFailed(true);
    }
  };

  // Status Badge Builder
  const getStatusBadge = () => {
    if (camera.status === 'live') {
      if (camera.provider === 'youtube') {
        return (
          <span className="inline-flex items-center gap-1.5 px-2.5 py-1 bg-red-500/15 border border-red-500/60 text-red-400 rounded-full text-xs font-label-bold font-bold uppercase tracking-wider shadow-sm">
            <span className="w-2 h-2 rounded-full bg-red-500 animate-ping"></span>
            🔴 YouTube Live
          </span>
        );
      }
      return (
        <span className="inline-flex items-center gap-1.5 px-2.5 py-1 bg-green-500/15 border border-green-500/60 text-green-400 rounded-full text-xs font-label-bold font-bold uppercase tracking-wider shadow-sm">
          <span className="w-2 h-2 rounded-full bg-green-500 animate-pulse"></span>
          🟢 LIVE
        </span>
      );
    }

    if (camera.provider === 'mapillary') {
      return (
        <span className="inline-flex items-center gap-1.5 px-2.5 py-1 bg-sky-500/15 border border-sky-500/60 text-sky-400 rounded-full text-xs font-label-bold font-bold uppercase tracking-wider shadow-sm">
          🔵 MAPILLARY Street View
        </span>
      );
    }

    if (camera.status === 'latest_image') {
      return (
        <span className="inline-flex items-center gap-1.5 px-2.5 py-1 bg-amber-500/15 border border-amber-500/60 text-amber-400 rounded-full text-xs font-label-bold font-bold uppercase tracking-wider shadow-sm">
          🟡 LATEST IMAGE
        </span>
      );
    }

    return (
      <span className="inline-flex items-center gap-1.5 px-2.5 py-1 bg-slate-500/15 border border-slate-500/60 text-slate-400 rounded-full text-xs font-label-bold font-bold uppercase tracking-wider shadow-sm">
        ⚫ OFFLINE
      </span>
    );
  };

  const hasLivePlayer = Boolean(camera.status === 'live' && camera.embed_url);
  const latNum = Number(camera.latitude);
  const lonNum = Number(camera.longitude);
  const formattedLat = Number.isFinite(latNum) ? `${Math.abs(latNum).toFixed(2)}°${latNum >= 0 ? 'N' : 'S'}` : null;
  const formattedLon = Number.isFinite(lonNum) ? `${Math.abs(lonNum).toFixed(2)}°${lonNum >= 0 ? 'E' : 'W'}` : null;

  return (
    <aside
      className="
        z-30 bg-[#0b1329]/95 backdrop-blur-md border border-slate-700/70 shadow-2xl transition-all duration-300 flex flex-col text-slate-100
        /* Desktop: Floating overlay panel on the right side */
        sm:absolute sm:right-4 sm:top-4 sm:bottom-4 sm:w-[410px] sm:rounded-xl sm:max-h-[calc(100%-2rem)]
        /* Mobile: Bottom drawer sheet */
        max-sm:fixed max-sm:inset-x-0 max-sm:bottom-0 max-sm:max-h-[82vh] max-sm:rounded-t-2xl max-sm:border-b-0
      "
    >
      {/* ── Header ── */}
      <div className="p-4 border-b border-slate-800 bg-[#080d1c]/90 flex items-start justify-between shrink-0 sm:rounded-t-xl">
        <div className="min-w-0 pr-2">
          <div className="flex items-center gap-2 mb-1">
            <span className="text-xl">📷</span>
            <h2 className="text-sm sm:text-base font-bold text-white tracking-tight truncate">
              {camera.name || 'Weather Webcam'}
            </h2>
          </div>
          <div className="flex items-center gap-2 flex-wrap mt-1.5">
            {getStatusBadge()}
            <span className="text-[10px] font-mono uppercase tracking-wider px-2 py-0.5 bg-slate-800/80 text-slate-300 border border-slate-700 rounded font-medium">
              {camera.provider || 'Windy'}
            </span>
          </div>
        </div>
        <button
          onClick={onClose}
          className="text-slate-400 hover:text-white hover:bg-slate-800/60 p-2 rounded-lg transition-colors shrink-0 cursor-pointer"
          title="Close Camera Card"
        >
          <span className="material-symbols-outlined text-[20px]">close</span>
        </button>
      </div>

      {/* ── Body ── */}
      <div className="flex-1 overflow-y-auto p-4 space-y-4 custom-scrollbar">
        {/* Visual Feed (Live Player or Snapshot Preview) */}
        <div className="bg-[#020617] rounded-lg overflow-hidden border border-slate-800 relative aspect-video flex items-center justify-center shadow-inner">
          {hasLivePlayer ? (
            <iframe
              src={camera.embed_url}
              title={camera.name}
              className="w-full h-full border-0"
              allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture"
              allowFullScreen
            />
          ) : imageSrc && !imageFailed ? (
            <div className="relative w-full h-full flex items-center justify-center bg-[#020617]">
              {!imageLoaded && (
                <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-[#020617]">
                  <div className="w-6 h-6 border-2 border-sky-400 border-t-transparent rounded-full animate-spin"></div>
                  <span className="text-[11px] font-mono text-slate-400">Loading webcam preview...</span>
                </div>
              )}
              <img
                src={imageSrc}
                alt={camera.name}
                className={`w-full h-full object-cover transition-opacity duration-300 ${
                  imageLoaded ? 'opacity-100' : 'opacity-0'
                }`}
                onLoad={() => setImageLoaded(true)}
                onError={handleImageError}
              />
            </div>
          ) : (
            <div className="text-center p-6 text-xs font-mono text-slate-400 flex flex-col items-center justify-center gap-2">
              <span className="text-3xl">📷</span>
              <p className="font-semibold text-slate-300">Preview unavailable</p>
              <p className="text-[11px] text-slate-500">Live feed could not be loaded directly</p>
            </div>
          )}
        </div>

        {/* Location & Geographic Coordinates Card */}
        <div className="bg-[#080f24] border border-slate-800 rounded-lg p-3.5 space-y-2.5 text-xs">
          <div className="flex items-center gap-1.5 text-sky-400 font-bold uppercase tracking-wider border-b border-slate-800 pb-2">
            <span className="material-symbols-outlined text-[16px]">location_on</span>
            <span>Location &amp; Coordinates</span>
          </div>

          {(camera.city || camera.country) && (
            <div className="flex justify-between items-center">
              <span className="text-slate-400">Location:</span>
              <span className="font-semibold text-white truncate max-w-[220px]">
                {[camera.city, camera.country].filter(Boolean).join(', ')}
              </span>
            </div>
          )}

          {formattedLat && formattedLon && (
            <div className="flex justify-between items-center">
              <span className="text-slate-400">Coordinates:</span>
              <span className="font-mono font-bold text-sky-300">
                {formattedLat}, {formattedLon}
              </span>
            </div>
          )}

          {camera.distance_km != null && (
            <div className="flex justify-between items-center border-t border-slate-800/80 pt-2">
              <span className="text-slate-400">Distance from Focus:</span>
              <span className="font-mono font-bold text-sky-400 bg-sky-950/60 border border-sky-800/50 px-2 py-0.5 rounded">
                {camera.distance_km} km away
              </span>
            </div>
          )}

          {camera.updated_at && (
            <div className="flex justify-between items-center border-t border-slate-800/80 pt-2">
              <span className="text-slate-400">Last Updated:</span>
              <span className="font-mono text-slate-400 text-[11px] truncate max-w-[200px]">
                {camera.updated_at}
              </span>
            </div>
          )}
        </div>

        {/* Windy / Provider Attribution */}
        <div className="bg-[#080f24]/70 border border-slate-800/80 rounded-lg p-3 text-[11px] font-mono text-slate-400 flex items-start gap-2.5">
          <span className="material-symbols-outlined text-[16px] text-sky-400 shrink-0 mt-0.5">verified</span>
          <p className="leading-snug">
            {camera.attribution || (camera.provider === 'windy' ? 'Webcam data provided by Windy.com' : 'Webcam data provided by provider')}
          </p>
        </div>
      </div>

      {/* ── Footer Actions ── */}
      <div className="p-3.5 border-t border-slate-800 bg-[#080d1c] mt-auto shrink-0 sm:rounded-b-xl flex gap-2">
        {camera.source_url ? (
          <a
            href={camera.source_url}
            target="_blank"
            rel="noopener noreferrer"
            className="flex-1 bg-gradient-to-r from-sky-600 to-blue-600 hover:from-sky-500 hover:to-blue-500 text-white py-2.5 px-4 rounded-lg font-bold text-xs flex items-center justify-center gap-2 shadow-lg transition-all"
          >
            <span>Open Camera</span>
            <span className="material-symbols-outlined text-[15px]">open_in_new</span>
          </a>
        ) : (
          <div className="flex-1 text-center py-2 text-xs font-mono text-slate-500">
            External source link unavailable
          </div>
        )}
      </div>
    </aside>
  );
};

export default CameraPanel;
