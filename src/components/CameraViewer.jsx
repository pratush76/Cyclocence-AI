import { useState, useEffect, useCallback } from 'react';
import { getCameraById } from '../services/api';

/**
 * CameraViewer
 *
 * Professional in-site Camera Viewer component.
 * Displays real camera images, live streams, and embeddable players inside Cyclone AI.
 *
 * Requirements:
 * 1. Never navigates away from /live-map or redirects automatically to Windy.
 * 2. Fetches fresh camera details from GET /api/cameras/{provider}/{camera_id}.
 * 3. Handles token expiration / 401 errors gracefully with automatic retry.
 * 4. Supports both Image snapshot view and permitted embeddable player iframe view.
 * 5. Accurate status: 🟢 LIVE, 🟡 LATEST IMAGE, ⚫ OFFLINE, ⚪ UNAVAILABLE.
 * 6. Responsive, clean dark glassmorphism design with ESC key, X button, and backdrop dismissals.
 * 7. Small unobtrusive attribution: "Webcams provided by Windy.com".
 */
const CameraViewer = ({
  camera = null,
  onClose = null,
}) => {
  const [activeTab, setActiveTab] = useState('image'); // 'image' | 'player'
  const [cameraData, setCameraData] = useState(camera);
  const [imageSrc, setImageSrc] = useState(null);
  const [imageLoaded, setImageLoaded] = useState(false);
  const [imageError, setImageError] = useState(false);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [hasRetried, setHasRetried] = useState(false);

  // Sync state and fetch fresh details whenever camera prop changes
  useEffect(() => {
    if (!camera) return;

    setCameraData(camera);
    const initialImg = camera.image_url || camera.thumbnail_url || null;
    setImageSrc(initialImg);
    setImageLoaded(false);
    setImageError(false);
    setHasRetried(false);

    // Default to player tab if live stream is available
    if (camera.status === 'live' && camera.embed_url) {
      setActiveTab('player');
    } else {
      setActiveTab('image');
    }

    // Fetch fresh details with latest image proxy token from backend
    let isCancelled = false;
    const fetchFreshDetails = async () => {
      try {
        const fresh = await getCameraById(camera.provider, camera.id);
        if (!isCancelled && fresh) {
          setCameraData((prev) => ({ ...prev, ...fresh }));
          const freshImg = fresh.image_url || fresh.thumbnail_url;
          if (freshImg) {
            setImageSrc(freshImg);
          }
        }
      } catch (err) {
        console.warn('[CameraViewer] Fresh details notice:', err);
      }
    };

    fetchFreshDetails();

    return () => {
      isCancelled = true;
    };
  }, [camera?.id, camera?.provider]);

  // Handle ESC key press to close viewer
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

  if (!cameraData) return null;

  // Image load error handler with automatic single refresh retry
  const handleImageError = async () => {
    if (!hasRetried && cameraData.provider && cameraData.id) {
      setHasRetried(true);
      setIsRefreshing(true);
      try {
        const fresh = await getCameraById(cameraData.provider, cameraData.id);
        if (fresh && (fresh.image_url || fresh.thumbnail_url)) {
          setCameraData((prev) => ({ ...prev, ...fresh }));
          setImageSrc(fresh.image_url || fresh.thumbnail_url);
          setImageError(false);
          setIsRefreshing(false);
          return;
        }
      } catch (_) {}
      setIsRefreshing(false);
    }
    setImageError(true);
  };

  // Status Badge Builder
  const renderStatusBadge = () => {
    if (cameraData.status === 'live') {
      if (cameraData.provider === 'youtube') {
        return (
          <span className="inline-flex items-center gap-1.5 px-2.5 py-1 bg-red-500/15 border border-red-500/60 text-red-400 rounded-full text-xs font-mono font-bold uppercase tracking-wider">
            <span className="w-2 h-2 rounded-full bg-red-500 animate-ping"></span>
            🔴 LIVE STREAM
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

    if (cameraData.provider === 'mapillary') {
      return (
        <span className="inline-flex items-center gap-1.5 px-2.5 py-1 bg-sky-500/15 border border-sky-500/60 text-sky-400 rounded-full text-xs font-mono font-bold uppercase tracking-wider">
          🔵 MAPILLARY STREET VIEW
        </span>
      );
    }

    if (cameraData.status === 'latest_image') {
      return (
        <span className="inline-flex items-center gap-1.5 px-2.5 py-1 bg-amber-500/15 border border-amber-500/60 text-amber-400 rounded-full text-xs font-mono font-bold uppercase tracking-wider">
          🟡 LATEST IMAGE
        </span>
      );
    }

    if (cameraData.status === 'offline') {
      return (
        <span className="inline-flex items-center gap-1.5 px-2.5 py-1 bg-slate-500/15 border border-slate-500/60 text-slate-400 rounded-full text-xs font-mono font-bold uppercase tracking-wider">
          ⚫ OFFLINE
        </span>
      );
    }

    return (
      <span className="inline-flex items-center gap-1.5 px-2.5 py-1 bg-slate-600/15 border border-slate-600/60 text-slate-300 rounded-full text-xs font-mono font-bold uppercase tracking-wider">
        ⚪ UNAVAILABLE
      </span>
    );
  };

  const latNum = Number(cameraData.latitude);
  const lonNum = Number(cameraData.longitude);
  const formattedLat = Number.isFinite(latNum)
    ? `${Math.abs(latNum).toFixed(4)}° ${latNum >= 0 ? 'N' : 'S'}`
    : 'N/A';
  const formattedLon = Number.isFinite(lonNum)
    ? `${Math.abs(lonNum).toFixed(4)}° ${lonNum >= 0 ? 'E' : 'W'}`
    : 'N/A';

  const locationString = [cameraData.city, cameraData.country].filter(Boolean).join(', ') || 'Coastal Station';
  const hasEmbedPlayer = Boolean(cameraData.embed_url);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-6 bg-black/70 backdrop-blur-sm animate-fadeIn"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-labelledby="camera-viewer-title"
    >
      {/* Modal Dialog Container */}
      <div
        onClick={(e) => e.stopPropagation()}
        className="
          relative w-full max-w-2xl bg-[#09121f] border border-slate-700/80 rounded-2xl shadow-2xl overflow-hidden flex flex-col text-slate-100 max-h-[92vh]
          transform transition-all
        "
      >
        {/* ── Header ── */}
        <div className="p-4 sm:p-5 border-b border-slate-800 bg-[#060c18] flex items-start justify-between shrink-0">
          <div className="min-w-0 pr-3">
            <div className="flex items-center gap-2 mb-1">
              <span className="text-xl">📷</span>
              <span className="text-xs font-mono uppercase tracking-wider text-sky-400 font-bold">
                Camera Viewer
              </span>
            </div>
            <h2
              id="camera-viewer-title"
              className="text-base sm:text-lg font-bold text-white tracking-tight truncate leading-snug"
              title={cameraData.name}
            >
              {cameraData.name || 'Weather Camera'}
            </h2>
            <div className="flex items-center gap-2 flex-wrap mt-2">
              {renderStatusBadge()}
              <span className="text-[11px] font-mono uppercase tracking-wider px-2 py-0.5 bg-slate-800 text-slate-300 border border-slate-700 rounded-md font-semibold">
                Provider: {cameraData.provider ? cameraData.provider.toUpperCase() : 'WINDY'}
              </span>
            </div>
          </div>

          <button
            onClick={onClose}
            className="text-slate-400 hover:text-white hover:bg-slate-800 p-2 rounded-xl transition-colors shrink-0 cursor-pointer"
            title="Close Camera Viewer (Esc)"
          >
            <span className="material-symbols-outlined text-[22px]">close</span>
          </button>
        </div>

        {/* ── Content View Switcher (If embed player exists) ── */}
        {hasEmbedPlayer && (
          <div className="px-4 pt-3 pb-0 bg-[#070e1c] border-b border-slate-800 flex items-center gap-2 shrink-0">
            <button
              onClick={() => setActiveTab('image')}
              className={`px-3 py-1.5 text-xs font-semibold rounded-t-lg transition-colors border-b-2 flex items-center gap-1.5 ${
                activeTab === 'image'
                  ? 'border-sky-400 text-sky-400 bg-slate-800/40'
                  : 'border-transparent text-slate-400 hover:text-slate-200'
              }`}
            >
              <span className="material-symbols-outlined text-[15px]">photo</span>
              <span>Latest Snapshot</span>
            </button>

            <button
              onClick={() => setActiveTab('player')}
              className={`px-3 py-1.5 text-xs font-semibold rounded-t-lg transition-colors border-b-2 flex items-center gap-1.5 ${
                activeTab === 'player'
                  ? 'border-sky-400 text-sky-400 bg-slate-800/40'
                  : 'border-transparent text-slate-400 hover:text-slate-200'
              }`}
            >
              <span className="material-symbols-outlined text-[15px]">videocam</span>
              <span>Camera Player</span>
            </button>
          </div>
        )}

        {/* ── Scrollable Body ── */}
        <div className="flex-1 overflow-y-auto p-4 sm:p-5 space-y-4 custom-scrollbar">
          {/* Main Visual Display (16:9 Aspect Ratio) */}
          <div className="bg-[#020617] rounded-xl overflow-hidden border border-slate-800/90 relative aspect-video flex items-center justify-center shadow-inner">
            {activeTab === 'player' && hasEmbedPlayer ? (
              <iframe
                src={cameraData.embed_url}
                title={cameraData.name || 'Webcam Player'}
                className="w-full h-full border-0"
                allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture"
                referrerPolicy="no-referrer-when-downgrade"
                loading="lazy"
                allowFullScreen
              />
            ) : imageSrc && !imageError ? (
              <div className="relative w-full h-full flex items-center justify-center bg-[#020617]">
                {(!imageLoaded || isRefreshing) && (
                  <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-[#020617]">
                    <div className="w-7 h-7 border-2 border-sky-400 border-t-transparent rounded-full animate-spin"></div>
                    <span className="text-xs font-mono text-slate-400">
                      {isRefreshing ? 'Refreshing camera feed...' : 'Loading webcam image...'}
                    </span>
                  </div>
                )}
                <img
                  src={imageSrc}
                  alt={cameraData.name || 'Webcam Snapshot'}
                  className={`w-full h-full object-cover transition-opacity duration-300 ${
                    imageLoaded && !isRefreshing ? 'opacity-100' : 'opacity-0'
                  }`}
                  onLoad={() => setImageLoaded(true)}
                  onError={handleImageError}
                />
              </div>
            ) : (
              <div className="text-center p-6 text-xs font-mono text-slate-400 flex flex-col items-center justify-center gap-2">
                <span className="text-4xl text-slate-600">📷</span>
                <p className="font-semibold text-slate-300 text-sm">
                  Camera image temporarily unavailable
                </p>
                <p className="text-[11px] text-slate-500 max-w-xs">
                  The upstream camera provider feed could not be loaded directly
                </p>
                <button
                  onClick={handleImageError}
                  className="mt-2 px-3 py-1 bg-slate-800 hover:bg-slate-700 text-sky-400 rounded-lg border border-slate-700 transition-colors flex items-center gap-1 text-xs"
                >
                  <span className="material-symbols-outlined text-[14px]">refresh</span>
                  <span>Retry Refresh</span>
                </button>
              </div>
            )}
          </div>

          {/* Location & Metadata Details Grid */}
          <div className="bg-[#050a14] border border-slate-800/90 rounded-xl p-4 space-y-2.5 text-xs">
            <div className="flex items-center gap-1.5 text-sky-400 font-bold uppercase tracking-wider border-b border-slate-800/80 pb-2 mb-2">
              <span className="material-symbols-outlined text-[16px]">pin_drop</span>
              <span>Webcam Telemetry &amp; Coordinates</span>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <div className="flex justify-between items-center bg-[#09121f] p-2.5 rounded-lg border border-slate-800/70">
                <span className="text-slate-400">Location:</span>
                <span className="font-semibold text-white truncate max-w-[180px]" title={locationString}>
                  {locationString}
                </span>
              </div>

              <div className="flex justify-between items-center bg-[#09121f] p-2.5 rounded-lg border border-slate-800/70">
                <span className="text-slate-400">Coordinates:</span>
                <span className="font-mono font-bold text-sky-300">
                  {formattedLat}, {formattedLon}
                </span>
              </div>

              {cameraData.distance_km != null && (
                <div className="flex justify-between items-center bg-[#09121f] p-2.5 rounded-lg border border-slate-800/70">
                  <span className="text-slate-400">Distance from Focus:</span>
                  <span className="font-mono font-bold text-sky-400 bg-sky-950/80 border border-sky-800/60 px-2 py-0.5 rounded text-[11px]">
                    {cameraData.distance_km} km away
                  </span>
                </div>
              )}

              {cameraData.updated_at && (
                <div className="flex justify-between items-center bg-[#09121f] p-2.5 rounded-lg border border-slate-800/70">
                  <span className="text-slate-400">Last Updated:</span>
                  <span className="font-mono text-slate-300 text-[11px] truncate max-w-[160px]">
                    {cameraData.updated_at}
                  </span>
                </div>
              )}
            </div>
          </div>

          {/* Legal Attribution Notice */}
          <div className="bg-[#050a14]/80 border border-slate-800/70 rounded-xl p-3 text-[11px] font-mono text-slate-400 flex items-start gap-2.5">
            <span className="material-symbols-outlined text-[16px] text-sky-400 shrink-0 mt-0.5">verified</span>
            <p className="leading-snug">
              {cameraData.attribution || (cameraData.provider === 'windy' ? 'Webcams provided by Windy.com' : 'Webcam data provided by upstream provider')}
            </p>
          </div>
        </div>

        {/* ── Footer Actions ── */}
        <div className="p-4 border-t border-slate-800 bg-[#060c18] flex items-center justify-between gap-3 shrink-0">
          <button
            onClick={onClose}
            className="px-4 py-2.5 rounded-xl border border-slate-700 bg-slate-800/60 hover:bg-slate-700/60 text-slate-200 text-xs font-semibold transition-all cursor-pointer"
          >
            Close Viewer
          </button>

          {/* Small secondary View Source link if source_url is present */}
          {cameraData.source_url && (
            <a
              href={cameraData.source_url}
              target="_blank"
              rel="noopener noreferrer"
              className="text-slate-400 hover:text-sky-400 text-xs font-mono flex items-center gap-1.5 transition-colors p-1"
            >
              <span>View source</span>
              <span className="material-symbols-outlined text-[14px]">open_in_new</span>
            </a>
          )}
        </div>
      </div>
    </div>
  );
};

export default CameraViewer;
