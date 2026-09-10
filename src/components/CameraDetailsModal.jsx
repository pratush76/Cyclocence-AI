import { useState, useEffect, useCallback } from 'react';

/**
 * CameraDetailsModal
 *
 * In-site modal displaying comprehensive camera details, real image snapshot/preview,
 * geographic coordinates, and status.
 *
 * Requirements:
 * 1. Opens directly over the Cyclone AI map without navigating away or redirecting.
 * 2. Uses real camera image (prefers image_url, fallbacks to thumbnail_url).
 * 3. Graceful fallback to "Camera image unavailable" if image fails.
 * 4. Responsive modal (~500px-620px width) with 16:9 image aspect ratio.
 * 5. Supports X button, ESC key, and outside backdrop click to dismiss.
 * 6. "Open Original Source" button opens provider source in a new tab without redirecting the app.
 */
const CameraDetailsModal = ({
  camera = null,
  onClose = null,
}) => {
  const [imageSrc, setImageSrc] = useState(null);
  const [imageLoaded, setImageLoaded] = useState(false);
  const [imageError, setImageError] = useState(false);
  const [triedFallback, setTriedFallback] = useState(false);

  // Sync and reset image state when camera changes
  useEffect(() => {
    if (!camera) return;
    const initial = camera.image_url || camera.thumbnail_url || null;
    setImageSrc(initial);
    setImageLoaded(false);
    setImageError(false);
    setTriedFallback(false);
  }, [camera?.id, camera?.image_url, camera?.thumbnail_url]);

  // Handle ESC key press to close modal
  const handleKeyDown = useCallback(
    (e) => {
      if (e.key === 'Escape' && onClose) {
        onClose();
      }
    },
    [onClose]
  );

  useEffect(() => {
    window.addEventListener('keydown', handleKeyDown);
    return () => {
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [handleKeyDown]);

  if (!camera) return null;

  const handleImageError = () => {
    if (!triedFallback && camera.thumbnail_url && camera.thumbnail_url !== imageSrc) {
      setTriedFallback(true);
      setImageSrc(camera.thumbnail_url);
    } else {
      setImageError(true);
    }
  };

  // Status Badge Builder
  const renderStatusBadge = () => {
    if (camera.status === 'live') {
      if (camera.provider === 'youtube') {
        return (
          <span className="inline-flex items-center gap-1.5 px-2.5 py-1 bg-red-500/15 border border-red-500/60 text-red-400 rounded-full text-xs font-mono font-bold uppercase tracking-wider">
            <span className="w-2 h-2 rounded-full bg-red-500 animate-ping"></span>
            🔴 YouTube Live
          </span>
        );
      }
      return (
        <span className="inline-flex items-center gap-1.5 px-2.5 py-1 bg-green-500/15 border border-green-500/60 text-green-400 rounded-full text-xs font-mono font-bold uppercase tracking-wider">
          <span className="w-2 h-2 rounded-full bg-green-500 animate-pulse"></span>
          🟢 LIVE
        </span>
      );
    }

    if (camera.provider === 'mapillary') {
      return (
        <span className="inline-flex items-center gap-1.5 px-2.5 py-1 bg-sky-500/15 border border-sky-500/60 text-sky-400 rounded-full text-xs font-mono font-bold uppercase tracking-wider">
          🔵 MAPILLARY Street View
        </span>
      );
    }

    if (camera.status === 'latest_image') {
      return (
        <span className="inline-flex items-center gap-1.5 px-2.5 py-1 bg-amber-500/15 border border-amber-500/60 text-amber-400 rounded-full text-xs font-mono font-bold uppercase tracking-wider">
          🟡 LATEST IMAGE
        </span>
      );
    }

    return (
      <span className="inline-flex items-center gap-1.5 px-2.5 py-1 bg-slate-500/15 border border-slate-500/60 text-slate-400 rounded-full text-xs font-mono font-bold uppercase tracking-wider">
        ⚫ OFFLINE
      </span>
    );
  };

  const latNum = Number(camera.latitude);
  const lonNum = Number(camera.longitude);
  const formattedLat = Number.isFinite(latNum)
    ? `${Math.abs(latNum).toFixed(2)}° ${latNum >= 0 ? 'N' : 'S'}`
    : 'N/A';
  const formattedLon = Number.isFinite(lonNum)
    ? `${Math.abs(lonNum).toFixed(2)}° ${lonNum >= 0 ? 'E' : 'W'}`
    : 'N/A';

  const locationString = [camera.city, camera.country].filter(Boolean).join(', ') || 'Coastal Station';

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 sm:p-6 bg-black/65 backdrop-blur-sm animate-fadeIn"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-labelledby="camera-modal-title"
    >
      {/* Modal Container */}
      <div
        onClick={(e) => e.stopPropagation()}
        className="
          relative w-full max-w-xl bg-[#09121f] border border-slate-700/80 rounded-2xl shadow-2xl overflow-hidden flex flex-col text-slate-100 max-h-[90vh]
          transform transition-all
        "
      >
        {/* ── Header ── */}
        <div className="p-4 sm:p-5 border-b border-slate-800 bg-[#060c18] flex items-start justify-between shrink-0">
          <div className="min-w-0 pr-3">
            <div className="flex items-center gap-2 mb-1">
              <span className="text-xl">📷</span>
              <h2
                id="camera-modal-title"
                className="text-base sm:text-lg font-bold text-white tracking-tight truncate"
              >
                {camera.name || 'Weather Webcam'}
              </h2>
            </div>
            <div className="flex items-center gap-2 flex-wrap mt-2">
              {renderStatusBadge()}
              <span className="text-[11px] font-mono uppercase tracking-wider px-2 py-0.5 bg-slate-800 text-slate-300 border border-slate-700 rounded-md font-semibold">
                Provider: {camera.provider ? camera.provider.toUpperCase() : 'WINDY'}
              </span>
            </div>
          </div>

          <button
            onClick={onClose}
            className="text-slate-400 hover:text-white hover:bg-slate-800 p-2 rounded-xl transition-colors shrink-0 cursor-pointer"
            title="Close Camera Modal (Esc)"
          >
            <span className="material-symbols-outlined text-[22px]">close</span>
          </button>
        </div>

        {/* ── Scrollable Body ── */}
        <div className="flex-1 overflow-y-auto p-4 sm:p-5 space-y-4 custom-scrollbar">
          {/* Real Camera Image / Preview Box (16:9 Aspect Ratio) */}
          <div className="bg-[#020617] rounded-xl overflow-hidden border border-slate-800/90 relative aspect-video flex items-center justify-center shadow-inner">
            {imageSrc && !imageError ? (
              <div className="relative w-full h-full flex items-center justify-center bg-[#020617]">
                {!imageLoaded && (
                  <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-[#020617]">
                    <div className="w-7 h-7 border-2 border-sky-400 border-t-transparent rounded-full animate-spin"></div>
                    <span className="text-xs font-mono text-slate-400">Loading webcam image...</span>
                  </div>
                )}
                <img
                  src={imageSrc}
                  alt={camera.name || 'Webcam Snapshot'}
                  className={`w-full h-full object-cover transition-opacity duration-300 ${
                    imageLoaded ? 'opacity-100' : 'opacity-0'
                  }`}
                  onLoad={() => setImageLoaded(true)}
                  onError={handleImageError}
                />
              </div>
            ) : (
              <div className="text-center p-6 text-xs font-mono text-slate-400 flex flex-col items-center justify-center gap-2">
                <span className="text-4xl text-slate-600">📷</span>
                <p className="font-semibold text-slate-300 text-sm">Camera image unavailable</p>
                <p className="text-[11px] text-slate-500 max-w-xs">
                  The upstream provider snapshot is temporarily offline or unreachable
                </p>
              </div>
            )}
          </div>

          {/* Location & Metadata Details Grid */}
          <div className="bg-[#050a14] border border-slate-800/90 rounded-xl p-4 space-y-2.5 text-xs">
            <div className="flex items-center gap-1.5 text-sky-400 font-bold uppercase tracking-wider border-b border-slate-800/80 pb-2 mb-2">
              <span className="material-symbols-outlined text-[16px]">pin_drop</span>
              <span>Webcam Location &amp; Coordinates</span>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <div className="flex justify-between items-center bg-[#09121f] p-2.5 rounded-lg border border-slate-800/70">
                <span className="text-slate-400">Location:</span>
                <span className="font-semibold text-white truncate max-w-[170px]" title={locationString}>
                  {locationString}
                </span>
              </div>

              <div className="flex justify-between items-center bg-[#09121f] p-2.5 rounded-lg border border-slate-800/70">
                <span className="text-slate-400">Latitude:</span>
                <span className="font-mono font-bold text-sky-300">{formattedLat}</span>
              </div>

              <div className="flex justify-between items-center bg-[#09121f] p-2.5 rounded-lg border border-slate-800/70">
                <span className="text-slate-400">Longitude:</span>
                <span className="font-mono font-bold text-sky-300">{formattedLon}</span>
              </div>

              {camera.distance_km != null && (
                <div className="flex justify-between items-center bg-[#09121f] p-2.5 rounded-lg border border-slate-800/70">
                  <span className="text-slate-400">Distance:</span>
                  <span className="font-mono font-bold text-sky-400 bg-sky-950/80 border border-sky-800/60 px-2 py-0.5 rounded text-[11px]">
                    {camera.distance_km} km away
                  </span>
                </div>
              )}
            </div>

            {camera.updated_at && (
              <div className="flex justify-between items-center pt-2 border-t border-slate-800/80 text-[11px] text-slate-400">
                <span>Last Updated:</span>
                <span className="font-mono text-slate-300">{camera.updated_at}</span>
              </div>
            )}
          </div>

          {/* Legal Attribution */}
          <div className="bg-[#050a14]/80 border border-slate-800/70 rounded-xl p-3 text-[11px] font-mono text-slate-400 flex items-start gap-2.5">
            <span className="material-symbols-outlined text-[16px] text-sky-400 shrink-0 mt-0.5">verified</span>
            <p className="leading-snug">
              {camera.attribution || (camera.provider === 'windy' ? 'Webcam data provided by Windy.com' : 'Webcam data provided by upstream provider')}
            </p>
          </div>
        </div>

        {/* ── Footer Actions ── */}
        <div className="p-4 border-t border-slate-800 bg-[#060c18] flex items-center justify-between gap-3 shrink-0">
          <button
            onClick={onClose}
            className="px-4 py-2.5 rounded-xl border border-slate-700 bg-slate-800/60 hover:bg-slate-700/60 text-slate-200 text-xs font-semibold transition-all cursor-pointer"
          >
            Close
          </button>

          {/* Optional Open Original Source Button - ONLY button that navigates externally */}
          {camera.source_url && (
            <a
              href={camera.source_url}
              target="_blank"
              rel="noopener noreferrer"
              className="bg-gradient-to-r from-sky-600 to-blue-600 hover:from-sky-500 hover:to-blue-500 text-white py-2.5 px-5 rounded-xl font-bold text-xs flex items-center justify-center gap-2 shadow-lg transition-all"
            >
              <span>Open Original Source</span>
              <span className="material-symbols-outlined text-[15px]">open_in_new</span>
            </a>
          )}
        </div>
      </div>
    </div>
  );
};

export default CameraDetailsModal;
