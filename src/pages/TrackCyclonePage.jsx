import { useState, useEffect } from 'react';
import { Link } from 'react-router-dom';
import { getActiveCyclones } from '../services/api';

const TrackCyclonePage = () => {
  const [activeSystems, setActiveSystems] = useState([]);
  const [disturbances, setDisturbances] = useState([]);
  const [loading, setLoading] = useState(true);
  const [apiError, setApiError] = useState(null);
  const [trackTime, setTrackTime] = useState('');

  const loadTrackingData = async (force = false) => {
    setLoading(true);
    setApiError(null);
    try {
      const res = await getActiveCyclones({ force });
      if (!res || res.status === 'UNAVAILABLE' || !res.available) {
        setApiError(res?.error || 'Backend connection unavailable');
        setActiveSystems([]);
        setDisturbances([]);
      } else {
        const systems = Array.isArray(res) ? res : (res?.cyclones || []);
        setActiveSystems(systems || []);
        setDisturbances(Array.isArray(res?.disturbances) ? res.disturbances : []);
      }
      const now = new Date();
      setTrackTime(
        now.toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Kolkata' }) + ' IST'
      );
    } catch (err) {
      console.info('Tracking data fetch standby:', err.message);
      setApiError(err.message || 'Network error');
      setActiveSystems([]);
      setDisturbances([]);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadTrackingData(false);
    const timer = setInterval(() => loadTrackingData(false), 60000);
    return () => clearInterval(timer);
  }, []);

  return (
    <div className="flex flex-1 overflow-hidden">
      <main className="flex-1 bg-surface-container-low overflow-y-auto p-container-margin">
        <div className="mb-6 flex flex-col md:flex-row justify-between items-start md:items-end gap-3">
          <div>
            <h2 className="text-headline-lg font-headline-lg text-on-background">Active Systems Tracking</h2>
            <p className="text-on-surface-variant text-body-md mt-1 font-label-mono">
              LAST CHECK: <span>{trackTime}</span> | <span className="text-primary font-bold">RADAR &amp; SATELLITE NETWORK</span>
            </p>
          </div>
          <div className="flex gap-2">
            <Link
              to="/live-map"
              className="bg-primary-container text-on-primary px-4 py-2 rounded text-label-bold font-label-bold hover:opacity-90 transition-opacity flex items-center gap-1.5"
            >
              <span className="material-symbols-outlined text-[18px]">satellite_alt</span>
              <span>Open Live Map</span>
            </Link>
          </div>
        </div>

        {/* Dynamic Tracking Content, Offline Error, or Clean Empty State */}
        {apiError ? (
          <div className="bg-amber-950/20 border border-amber-500/40 rounded p-10 text-center flex flex-col items-center justify-center my-6">
            <div className="w-14 h-14 rounded-full bg-amber-900/30 border border-amber-600/40 flex items-center justify-center mb-3">
              <span className="material-symbols-outlined text-amber-400 text-3xl">cloud_off</span>
            </div>
            <h3 className="text-headline-md font-headline-md text-amber-200 font-bold mb-2">
              LIVE DATA OFFLINE
            </h3>
            <p className="text-body-md font-body-md text-slate-300 max-w-lg mb-5">
              Backend connection unavailable ({apiError}). Please verify the backend service is running.
            </p>
            <button
              onClick={() => loadTrackingData(true)}
              disabled={loading}
              className="bg-amber-600 hover:bg-amber-500 text-white px-4 py-2 rounded text-label-bold font-bold transition-colors flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
            >
              <span className={`material-symbols-outlined text-[18px] ${loading ? 'animate-spin' : ''}`}>refresh</span>
              <span>Retry Connection</span>
            </button>
          </div>
        ) : activeSystems.length > 0 ? (
          <div className="instrument-grid mb-6">
            {activeSystems.map((sys) => {
              const latNum = Number(sys.latitude);
              const lonNum = Number(sys.longitude);
              const latStr = !isNaN(latNum) ? (latNum >= 0 ? `${latNum.toFixed(1)}°N` : `${Math.abs(latNum).toFixed(1)}°S`) : '—';
              const lonStr = !isNaN(lonNum) ? (lonNum >= 0 ? `${lonNum.toFixed(1)}°E` : `${Math.abs(lonNum).toFixed(1)}°W`) : '—';
              const wind = sys.wind_speed ?? sys.windSpeed;
              const pressure = sys.pressure;
              const movDir = sys.movement_direction ?? sys.movementDirection;

              return (
                <div key={sys.id} className="col-span-12 bg-white border border-outline-variant rounded p-6 shadow-sm">
                  <div className="flex items-center justify-between border-b border-outline-variant pb-3 mb-4">
                    <div>
                      <h3 className="text-headline-md font-headline-md text-primary font-bold">{sys.name}</h3>
                      <p className="text-xs font-label-mono text-on-surface-variant">
                        {sys.category || 'Active System'} {sys.basin ? `• ${sys.basin}` : ''}
                      </p>
                    </div>
                    <span className="bg-surface-variant text-on-surface-variant border border-outline-variant px-2.5 py-1 rounded text-xs font-label-mono font-medium">
                      {sys.status || 'Active'}
                    </span>
                  </div>
                  <div className="grid grid-cols-2 md:grid-cols-4 gap-4 text-xs font-label-mono">
                    <div>
                      <span className="text-on-surface-variant block">Coordinates:</span>
                      <span className="font-bold text-on-surface">{latStr}, {lonStr}</span>
                    </div>
                    <div>
                      <span className="text-on-surface-variant block">Wind Speed:</span>
                      <span className="font-bold text-on-surface">{wind ? `${Math.round(wind)} km/h` : '—'}</span>
                    </div>
                    <div>
                      <span className="text-on-surface-variant block">Pressure:</span>
                      <span className="font-bold text-on-surface">{pressure ? `${Math.round(pressure)} hPa` : '—'}</span>
                    </div>
                    <div>
                      <span className="text-on-surface-variant block">Direction:</span>
                      <span className="font-bold text-on-surface">{movDir || '—'}</span>
                    </div>
                  </div>
                </div>
              );
            })}
            {disturbances.length > 0 && (
              <div className="col-span-12 bg-amber-950/10 border border-amber-500/40 rounded p-4">
                <h4 className="text-xs font-label-mono font-bold uppercase text-amber-600 mb-2">
                  Developing Disturbances / Invests ({disturbances.length})
                </h4>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-2 text-xs font-label-mono">
                  {disturbances.map((d) => (
                    <div key={d.id} className="bg-white border border-amber-300/60 rounded px-3 py-2 flex items-center justify-between">
                      <span className="font-bold text-primary">{d.name || d.id} ({d.basin})</span>
                      <span className="text-on-surface-variant">{d.status}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        ) : (
          <div className="bg-surface-container-lowest border border-outline-variant rounded-DEFAULT p-12 text-center flex flex-col items-center justify-center my-6">
            <div className="w-16 h-16 rounded-full bg-surface-container-low border border-outline-variant flex items-center justify-center mb-4">
              <span className="material-symbols-outlined text-outline text-3xl">radar</span>
            </div>
            <h3 className="text-headline-md font-headline-md text-primary font-bold mb-2">
              No active cyclones currently detected
            </h3>
            <p className="text-body-md font-body-md text-on-surface-variant max-w-lg mb-6">
              Global meteorological warning centers report all clear in monitored basins.
              Real-time telemetry and trajectory projections will automatically appear here when detected.
            </p>
            <div className="flex gap-3">
              <Link
                to="/live-map"
                className="bg-primary text-on-primary px-5 py-2.5 rounded text-label-bold font-label-bold hover:opacity-90 transition-opacity flex items-center gap-1.5"
              >
                <span className="material-symbols-outlined text-[18px]">travel_explore</span>
                <span>Monitor Ocean on Live Map</span>
              </Link>
            </div>
          </div>
        )}
      </main>
    </div>
  );
};

export default TrackCyclonePage;
