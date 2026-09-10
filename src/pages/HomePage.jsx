import { useState, useEffect } from 'react';
import { Link } from 'react-router-dom';
import { getActiveCyclones, getAlerts, getModelStatus } from '../services/api';

const HERO_IMAGE = "https://lh3.googleusercontent.com/aida-public/AB6AXuC7kZtpYszaFbUioKnLSzx7TaeGj_5efRa0D0X65VE_TcOtFYsD9SFZxlywfmzFk17D5naBxxfiSUciUIzhfh12Guw8lwpLc8Hcxs3iW9eIX48o9Ve6oJCJS8Qgxs2oCyvv5dnhOIpGpdaKkWApkchXwThRP3H4Yi8bq4QjIvKC8MV_2DQOLgOq8Q9vdZvdr6Q1Dq7zX3N-mPBHGazBtfUregBOA27kICKPhEskMK2-pOTw5UDRSsLrdQ";

const HomePage = () => {
  const [activeCyclones, setActiveCyclones] = useState([]);
  const [alerts, setAlerts] = useState([]);
  const [modelStatus, setModelStatus] = useState({ trained: false, statusText: 'Not trained' });
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let isCancelled = false;

    const loadDashboardData = async () => {
      try {
        const [cyclonesData, alertsData, statusData] = await Promise.all([
          getActiveCyclones(),
          getAlerts(),
          getModelStatus(),
        ]);

        if (!isCancelled) {
          setActiveCyclones(cyclonesData || []);
          setAlerts(alertsData || []);
          setModelStatus(statusData || { trained: false, statusText: 'Not trained' });
        }
      } catch (err) {
        console.info('Dashboard data fetch standby:', err.message);
      } finally {
        if (!isCancelled) {
          setLoading(false);
        }
      }
    };

    loadDashboardData();
    return () => {
      isCancelled = true;
    };
  }, []);

  const cycloneCountDisplay = activeCyclones.length > 0 ? activeCyclones.length : '—';
  const highestAlert = alerts.length > 0 ? alerts[0] : null;

  return (
    <main className="flex-grow w-full max-w-[1440px] mx-auto px-gutter py-container-margin grid grid-cols-12 gap-gutter">
      {/* Hero Section */}
      <div className="col-span-12 flex flex-col md:flex-row gap-gutter items-center bg-surface-container-lowest border border-outline-variant p-panel-padding rounded-DEFAULT relative overflow-hidden">
        <div className="flex-1 z-10 space-y-4">
          <h2 className="text-headline-lg-mobile md:text-headline-lg font-headline-lg text-primary">
            Advanced Satellite-AI Monitoring for Disaster Preparedness
          </h2>
          <p className="text-body-lg font-body-lg text-on-surface-variant max-w-2xl">
            Real-time tracking, predictive modeling, and early warning systems to safeguard coastal regions and vital infrastructure.
          </p>
          <div className="flex flex-wrap gap-4 pt-4">
            <Link
              to="/live-map"
              className="bg-primary-container text-on-primary px-6 py-3 rounded-DEFAULT text-label-bold font-label-bold uppercase tracking-wide hover:opacity-90 transition-opacity flex items-center space-x-2"
            >
              <span className="material-symbols-outlined text-[18px]">satellite_alt</span>
              <span>View Live Map</span>
            </Link>
            <Link
              to="/track-cyclone"
              className="border border-primary-container text-primary-container bg-transparent px-6 py-3 rounded-DEFAULT text-label-bold font-label-bold uppercase tracking-wide hover:bg-surface-container-low transition-colors flex items-center space-x-2"
            >
              <span className="material-symbols-outlined text-[18px]">storm</span>
              <span>Track Cyclone</span>
            </Link>
          </div>
        </div>
        <div className="w-full md:w-1/3 h-64 rounded-DEFAULT overflow-hidden border border-outline-variant flex-shrink-0 relative">
          <div className="bg-cover bg-center w-full h-full min-h-[200px]" style={{ backgroundImage: `url('${HERO_IMAGE}')` }}></div>
        </div>
      </div>

      {/* Stats Row */}
      <div className="col-span-12 grid grid-cols-1 md:grid-cols-4 gap-gutter">
        {/* System Status */}
        <div className="bg-surface-container-lowest border border-outline-variant flex flex-col rounded-DEFAULT">
          <div className="bg-surface-container-low h-8 px-4 flex items-center border-b border-outline-variant">
            <span className="text-label-mono font-label-mono text-on-surface-variant uppercase tracking-wider">System Status</span>
          </div>
          <div className="p-4 flex items-center justify-between">
            <div>
              <p className="text-body-md font-body-md text-on-surface-variant">Active Cyclones</p>
              <p className="text-headline-md font-headline-md text-primary mt-1 font-bold">
                {cycloneCountDisplay}
              </p>
            </div>
            <span className="material-symbols-outlined text-outline text-3xl">cyclone</span>
          </div>
        </div>

        {/* Active Sectors */}
        <div className="bg-surface-container-lowest border border-outline-variant flex flex-col rounded-DEFAULT">
          <div className="bg-surface-container-low h-8 px-4 flex items-center border-b border-outline-variant">
            <span className="text-label-mono font-label-mono text-on-surface-variant uppercase tracking-wider">Active Sectors</span>
          </div>
          <div className="p-4 flex items-center justify-between">
            <div>
              <p className="text-body-md font-body-md text-on-surface-variant">Monitoring Regions</p>
              <p className="text-label-bold font-label-bold text-primary mt-2">
                Bay of Bengal<br />Arabian Sea
              </p>
            </div>
            <span className="material-symbols-outlined text-primary-container text-3xl">radar</span>
          </div>
        </div>

        {/* Severity */}
        <div className="bg-surface-container-lowest border border-outline-variant flex flex-col rounded-DEFAULT">
          <div className="bg-surface-container-low h-8 px-4 flex items-center border-b border-outline-variant">
            <span className="text-label-mono font-label-mono text-on-surface-variant uppercase tracking-wider">Severity</span>
          </div>
          <div className="p-4 flex items-center justify-between">
            <div>
              <p className="text-body-md font-body-md text-on-surface-variant">Highest Alert</p>
              {highestAlert ? (
                <div className="mt-2 inline-flex items-center px-2 py-1 bg-error-container border border-error rounded-sm">
                  <div className="w-2 h-2 rounded-full bg-error mr-2"></div>
                  <span className="text-label-bold font-label-bold text-on-error-container">{highestAlert.severity || 'Active'}</span>
                </div>
              ) : (
                <div className="mt-2 inline-flex items-center px-2 py-1 bg-surface-bright border border-outline-variant rounded-sm">
                  <div className="w-2 h-2 rounded-full bg-[#22c55e] mr-2"></div>
                  <span className="text-label-bold font-label-bold text-[#15803d]">All Clear</span>
                </div>
              )}
            </div>
            <span className={`material-symbols-outlined text-3xl ${highestAlert ? 'text-error' : 'text-[#22c55e]'}`}>
              {highestAlert ? 'notifications_active' : 'verified'}
            </span>
          </div>
        </div>

        {/* AI Analytics */}
        <div className="bg-surface-container-lowest border border-outline-variant flex flex-col rounded-DEFAULT">
          <div className="bg-surface-container-low h-8 px-4 flex items-center border-b border-outline-variant">
            <span className="text-label-mono font-label-mono text-on-surface-variant uppercase tracking-wider">AI Analytics</span>
          </div>
          <div className="p-4 flex items-center justify-between">
            <div>
              <p className="text-body-md font-body-md text-on-surface-variant">AI Model Status</p>
              <p className="text-label-bold font-label-bold text-secondary mt-2">
                {modelStatus.statusText}
              </p>
            </div>
            <span className="material-symbols-outlined text-outline text-3xl">psychology</span>
          </div>
        </div>
      </div>

      {/* Summary Section */}
      <div className="col-span-12 grid grid-cols-1 md:grid-cols-2 gap-gutter">
        {/* Active Cyclone Systems */}
        <div className="bg-surface-container-lowest border border-outline-variant rounded-DEFAULT flex flex-col">
          <div className="bg-surface-container-low h-10 px-4 flex items-center justify-between border-b border-outline-variant">
            <span className="text-label-bold font-label-bold text-primary uppercase tracking-wider">Active Cyclone Systems</span>
            <Link to="/track-cyclone" className="text-label-mono font-label-mono text-primary-container hover:underline">View All Data</Link>
          </div>
          <div className="p-0">
            {activeCyclones.length > 0 ? (
              <table className="w-full text-left border-collapse">
                <thead>
                  <tr className="border-b border-outline-variant bg-surface-bright">
                    <th className="py-2 px-4 text-label-mono font-label-mono text-on-surface-variant font-medium">Identifier</th>
                    <th className="py-2 px-4 text-label-mono font-label-mono text-on-surface-variant font-medium">Category</th>
                    <th className="py-2 px-4 text-label-mono font-label-mono text-on-surface-variant font-medium">Wind Speed</th>
                    <th className="py-2 px-4 text-label-mono font-label-mono text-on-surface-variant font-medium text-right">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {activeCyclones.map((sys) => (
                    <tr key={sys.id} className="border-b border-outline-variant hover:bg-surface transition-colors">
                      <td className="py-3 px-4 text-body-md font-body-md font-medium text-primary">{sys.name}</td>
                      <td className="py-3 px-4 text-body-md font-body-md text-on-surface-variant">{sys.category || 'Monitored'}</td>
                      <td className="py-3 px-4 text-label-mono font-label-mono text-on-surface-variant">{sys.windSpeed || '—'}</td>
                      <td className="py-3 px-4 text-right">
                        <span className="inline-block px-2 py-1 bg-surface-variant border border-outline-variant text-on-surface-variant text-label-bold font-label-bold rounded-sm">
                          {sys.status || 'Monitoring'}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <div className="p-8 text-center flex flex-col items-center justify-center">
                <span className="material-symbols-outlined text-outline text-4xl mb-2">storm</span>
                <p className="text-body-md font-body-md text-primary font-medium">No active cyclone systems detected</p>
                <p className="text-xs font-label-mono text-on-surface-variant mt-1">Waiting for live satellite and radar data feed</p>
              </div>
            )}
          </div>
        </div>

        {/* Coastal Regions on Alert */}
        <div className="bg-surface-container-lowest border border-outline-variant rounded-DEFAULT flex flex-col">
          <div className="bg-surface-container-low h-10 px-4 flex items-center justify-between border-b border-outline-variant">
            <span className="text-label-bold font-label-bold text-primary uppercase tracking-wider">Coastal Regions on Alert</span>
            <Link to="/alerts"><span className="material-symbols-outlined text-on-surface-variant text-[18px]">open_in_new</span></Link>
          </div>
          <div className="p-4 flex flex-col gap-3">
            {alerts.length > 0 ? (
              alerts.map((al, idx) => (
                <div key={idx} className="flex items-center justify-between p-3 border border-outline-variant rounded-sm bg-surface-bright border-l-4 border-l-error">
                  <div className="flex items-center space-x-3">
                    <span className="material-symbols-outlined text-outline">location_on</span>
                    <div className="flex flex-col">
                      <span className="text-body-md font-body-md font-medium text-primary">{al.region}</span>
                      <span className="text-label-mono font-label-mono text-on-surface-variant">{al.message_text}</span>
                    </div>
                  </div>
                  <span className="text-label-bold font-label-bold text-error uppercase">{al.severity}</span>
                </div>
              ))
            ) : (
              <div className="p-8 text-center flex flex-col items-center justify-center">
                <span className="material-symbols-outlined text-[#16a34a] text-4xl mb-2">verified</span>
                <p className="text-body-md font-body-md text-primary font-medium">All Coastal Sectors Normal</p>
                <p className="text-xs font-label-mono text-on-surface-variant mt-1">No active regional warnings or evacuation directives issued</p>
              </div>
            )}
          </div>
        </div>
      </div>
    </main>
  );
};

export default HomePage;
