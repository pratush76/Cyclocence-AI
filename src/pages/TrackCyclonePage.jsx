import { useState, useEffect } from 'react';
import { Link } from 'react-router-dom';
import { getActiveCyclones, getCycloneTrack } from '../services/api';

const TrackCyclonePage = () => {
  const [activeSystems, setActiveSystems] = useState([]);
  const [loading, setLoading] = useState(true);
  const [trackTime, setTrackTime] = useState('');

  useEffect(() => {
    const now = new Date();
    setTrackTime(
      now.toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Kolkata' }) + ' IST'
    );

    let isCancelled = false;
    const loadTrackingData = async () => {
      try {
        const systems = await getActiveCyclones();
        if (!isCancelled) {
          setActiveSystems(systems || []);
        }
      } catch (err) {
        console.info('Tracking data fetch standby:', err.message);
      } finally {
        if (!isCancelled) {
          setLoading(false);
        }
      }
    };

    loadTrackingData();
    return () => {
      isCancelled = true;
    };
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

        {/* Dynamic Tracking Content or Clean Empty State */}
        {activeSystems.length > 0 ? (
          <div className="instrument-grid mb-6">
            {activeSystems.map((sys) => (
              <div key={sys.id} className="col-span-12 bg-white border border-outline-variant rounded p-6">
                <div className="flex items-center justify-between border-b border-outline-variant pb-3 mb-4">
                  <div>
                    <h3 className="text-headline-md font-headline-md text-primary font-bold">{sys.name}</h3>
                    <p className="text-xs font-label-mono text-on-surface-variant">{sys.category || 'Active System'}</p>
                  </div>
                  <span className="bg-surface-variant text-on-surface-variant border border-outline-variant px-2.5 py-1 rounded text-xs font-label-mono font-medium">
                    {sys.status}
                  </span>
                </div>
                <div className="grid grid-cols-2 md:grid-cols-4 gap-4 text-xs font-label-mono">
                  <div>
                    <span className="text-on-surface-variant block">Coordinates:</span>
                    <span className="font-bold text-on-surface">{sys.latitude}°N, {sys.longitude}°E</span>
                  </div>
                  <div>
                    <span className="text-on-surface-variant block">Wind Speed:</span>
                    <span className="font-bold text-on-surface">{sys.windSpeed || '—'}</span>
                  </div>
                  <div>
                    <span className="text-on-surface-variant block">Pressure:</span>
                    <span className="font-bold text-on-surface">{sys.pressure || '—'}</span>
                  </div>
                  <div>
                    <span className="text-on-surface-variant block">Direction:</span>
                    <span className="font-bold text-on-surface">{sys.movementDirection || '—'}</span>
                  </div>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div className="bg-surface-container-lowest border border-outline-variant rounded-DEFAULT p-12 text-center flex flex-col items-center justify-center my-6">
            <div className="w-16 h-16 rounded-full bg-surface-container-low border border-outline-variant flex items-center justify-center mb-4">
              <span className="material-symbols-outlined text-outline text-3xl">radar</span>
            </div>
            <h3 className="text-headline-md font-headline-md text-primary font-bold mb-2">
              No cyclone tracking data available
            </h3>
            <p className="text-body-md font-body-md text-on-surface-variant max-w-lg mb-6">
              No active cyclonic disturbances or depressions are currently flagged across the North Indian Ocean basin.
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
