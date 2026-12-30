import { useState, useEffect } from 'react';
import { Link } from 'react-router-dom';
import { getActiveCyclones, getAlerts, getModelStatus } from '../services/api';

const HERO_IMAGE = "https://lh3.googleusercontent.com/aida-public/AB6AXuC7kZtpYszaFbUioKnLSzx7TaeGj_5efRa0D0X65VE_TcOtFYsD9SFZxlywfmzFk17D5naBxxfiSUciUIzhfh12Guw8lwpLc8Hcxs3iW9eIX48o9Ve6oJCJS8Qgxs2oCyvv5dnhOIpGpdaKkWApkchXwThRP3H4Yi8bq4QjIvKC8MV_2DQOLgOq8Q9vdZvdr6Q1Dq7zX3N-mPBHGazBtfUregBOA27kICKPhEskMK2-pOTw5UDRSsLrdQ";

const HomePage = () => {
  const [cyclonesData, setCyclonesData] = useState({
    status: 'UNAVAILABLE',
    count: null,
    cyclones: [],
    source: null,
    updated_at: '',
  });

  const [alertsData, setAlertsData] = useState({
    status: 'UNAVAILABLE',
    highest_alert: null,
    alerts: [],
    source: null,
    last_updated: '',
  });

  const [modelStatus, setModelStatus] = useState({
    status: 'not_trained',
    deployment_status: 'offline',
    mode: 'OFFLINE HISTORICAL EVALUATION',
    model_label: 'OFFLINE TRACK MODEL',
    horizons: [6, 12, 24, 48, 72],
    test_metrics: {},
    dataset_info: null,
  });

  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let isCancelled = false;

    const loadDashboardData = async () => {
      try {
        const [cyclonesRes, alertsRes, statusRes] = await Promise.all([
          getActiveCyclones(),
          getAlerts(),
          getModelStatus(),
        ]);

        if (!isCancelled) {
          if (cyclonesRes) {
            setCyclonesData({
              status: cyclonesRes.status || 'UNAVAILABLE',
              available: Boolean(cyclonesRes.available),
              count: typeof cyclonesRes.count === 'number' ? cyclonesRes.count : null,
              disturbanceCount: typeof cyclonesRes.disturbanceCount === 'number' ? cyclonesRes.disturbanceCount : 0,
              cyclones: Array.isArray(cyclonesRes.cyclones) ? cyclonesRes.cyclones : [],
              source: cyclonesRes.source || null,
              updated_at: cyclonesRes.updated_at || '',
            });
          }

          if (alertsRes) {
            setAlertsData({
              status: alertsRes.status || 'UNAVAILABLE',
              highest_alert: alertsRes.highest_alert || (alertsRes.alerts?.length > 0 ? alertsRes.alerts[0].severity : null),
              alerts: Array.isArray(alertsRes.alerts) ? alertsRes.alerts : [],
              source: alertsRes.source || null,
              last_updated: alertsRes.last_updated || '',
            });
          }

          if (statusRes) {
            setModelStatus(statusRes);
          }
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
    const timer = setInterval(loadDashboardData, 60000);
    return () => {
      isCancelled = true;
      clearInterval(timer);
    };
  }, []);

  const isCyclonesAvailable = cyclonesData.status === 'OK' && cyclonesData.count !== null;
  const isAlertsAvailable = alertsData.status === 'ok';
  const isModelTrained = modelStatus.status === 'trained';

  // Format timestamp for display
  const formatTime = (ts) => {
    if (!ts) return 'Standby';
    try {
      const d = new Date(ts);
      if (isNaN(d.getTime())) return ts;
      return d.toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', timeZone: 'UTC' }) + ' UTC';
    } catch (_) {
      return ts;
    }
  };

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
        {/* 1. System Status / Active Cyclones */}
        <div className="bg-surface-container-lowest border border-outline-variant flex flex-col rounded-DEFAULT">
          <div className="bg-surface-container-low h-8 px-4 flex items-center justify-between border-b border-outline-variant">
            <span className="text-label-mono font-label-mono text-on-surface-variant uppercase tracking-wider text-[11px]">
              System Status
            </span>
            {isCyclonesAvailable && (
              <span className="text-[10px] font-label-mono text-emerald-500 font-semibold flex items-center gap-1">
                <span className="w-1.5 h-1.5 rounded-full bg-emerald-400"></span> Verified Feed
              </span>
            )}
          </div>
          <div className="p-4 flex items-center justify-between">
            <div>
              <p className="text-body-md font-body-md text-on-surface-variant">Active Cyclones</p>
              {isCyclonesAvailable ? (
                <p className="text-headline-md font-headline-md text-primary mt-1 font-bold">
                  {cyclonesData.count}
                </p>
              ) : (
                <p className="text-sm font-label-mono text-amber-400 mt-1 font-medium">
                  Data unavailable
                </p>
              )}
              <p className="text-[10px] font-label-mono text-on-surface-variant/80 mt-1 truncate max-w-[180px]">
                {isCyclonesAvailable
                  ? `Source: ${cyclonesData.source || 'Official Warning Centers'}`
                  : 'Source not connected'}
              </p>
            </div>
            <span className={`material-symbols-outlined text-3xl ${isCyclonesAvailable ? 'text-primary' : 'text-outline'}`}>
              cyclone
            </span>
          </div>
        </div>

        {/* 2. Monitored Basins (Configuration-based) */}
        <div className="bg-surface-container-lowest border border-outline-variant flex flex-col rounded-DEFAULT">
          <div className="bg-surface-container-low h-8 px-4 flex items-center border-b border-outline-variant">
            <span className="text-label-mono font-label-mono text-on-surface-variant uppercase tracking-wider text-[11px]">
              MONITORED BASINS
            </span>
          </div>
          <div className="p-4 flex items-center justify-between">
            <div>
              <p className="text-body-md font-body-md text-on-surface-variant">Global Coverage</p>
              <p className="text-label-bold font-label-bold text-primary mt-1">
                NHC • JTWC • IMD • JMA
              </p>
              <p className="text-[10px] font-label-mono text-on-surface-variant/80 mt-1">
                {cyclonesData.disturbanceCount > 0
                  ? `${cyclonesData.disturbanceCount} Developing Invest(s)`
                  : 'Global Official Warning Centers'}
              </p>
            </div>
            <span className="material-symbols-outlined text-primary-container text-3xl">radar</span>
          </div>
        </div>

        {/* 3. Severity / Highest Alert */}
        <div className="bg-surface-container-lowest border border-outline-variant flex flex-col rounded-DEFAULT">
          <div className="bg-surface-container-low h-8 px-4 flex items-center justify-between border-b border-outline-variant">
            <span className="text-label-mono font-label-mono text-on-surface-variant uppercase tracking-wider text-[11px]">
              Severity
            </span>
            {isAlertsAvailable && (
              <span className="text-[10px] font-label-mono text-emerald-500 font-semibold flex items-center gap-1">
                <span className="w-1.5 h-1.5 rounded-full bg-emerald-400"></span> Verified
              </span>
            )}
          </div>
          <div className="p-4 flex items-center justify-between">
            <div>
              <p className="text-body-md font-body-md text-on-surface-variant">Highest Alert</p>
              {isAlertsAvailable ? (
                alertsData.highest_alert === 'All Clear' ? (
                  <div className="mt-2 inline-flex items-center px-2 py-1 bg-surface-bright border border-outline-variant rounded-sm">
                    <div className="w-2 h-2 rounded-full bg-[#22c55e] mr-2"></div>
                    <span className="text-label-bold font-label-bold text-[#15803d]">All Clear</span>
                  </div>
                ) : (
                  <div className="mt-2 inline-flex items-center px-2 py-1 bg-error-container border border-error rounded-sm">
                    <div className="w-2 h-2 rounded-full bg-error mr-2"></div>
                    <span className="text-label-bold font-label-bold text-on-error-container">
                      {alertsData.highest_alert || 'Active Alert'}
                    </span>
                  </div>
                )
              ) : (
                <div className="mt-2 inline-flex items-center px-2 py-1 bg-slate-900 border border-slate-700 rounded-sm">
                  <div className="w-2 h-2 rounded-full bg-amber-400 mr-2"></div>
                  <span className="text-label-bold font-label-bold text-amber-300 text-[11px]">
                    ALERT DATA UNAVAILABLE
                  </span>
                </div>
              )}
              <p className="text-[10px] font-label-mono text-on-surface-variant/80 mt-1.5 truncate max-w-[180px]">
                {isAlertsAvailable ? `Source: ${alertsData.source || 'IMD / NDMA'}` : 'Alert feed not connected'}
              </p>
            </div>
            <span
              className={`material-symbols-outlined text-3xl ${
                !isAlertsAvailable
                  ? 'text-outline'
                  : alertsData.highest_alert === 'All Clear'
                  ? 'text-[#22c55e]'
                  : 'text-error'
              }`}
            >
              {isAlertsAvailable && alertsData.highest_alert !== 'All Clear' ? 'notifications_active' : 'verified'}
            </span>
          </div>
        </div>

        {/* 4. AI Model Status: Cyclone Track Model (Offline Historical Model) */}
        <div className="bg-surface-container-lowest border border-outline-variant flex flex-col rounded-DEFAULT">
          <div className="bg-surface-container-low h-8 px-4 flex items-center justify-between border-b border-outline-variant">
            <span className="text-label-mono font-label-mono text-on-surface-variant uppercase tracking-wider text-[11px]">
              CYCLONE TRACK MODEL
            </span>
            <span className="text-[10px] font-label-mono text-cyan-400 font-semibold px-1.5 py-0.5 rounded bg-cyan-950/60 border border-cyan-800/40">
              OFFLINE
            </span>
          </div>
          <div className="p-3.5 flex flex-col justify-between flex-1">
            <div>
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-emerald-400 flex items-center gap-1">
                  <span className="w-1.5 h-1.5 rounded-full bg-emerald-400"></span>
                  Status: {isModelTrained ? 'TRAINED' : 'NOT TRAINED'}
                </span>
                <span className="text-[10px] font-mono text-slate-400">
                  {modelStatus.model_label || 'OFFLINE TRACK MODEL'}
                </span>
              </div>
              <p className="text-[11px] font-label-mono text-cyan-300 font-medium mt-1">
                {modelStatus.mode || 'OFFLINE HISTORICAL EVALUATION'}
              </p>

              {/* Multi-Horizon Evaluation Metrics */}
              {isModelTrained && modelStatus.test_metrics && (
                <div className="grid grid-cols-5 gap-1 mt-2 text-center bg-surface-bright p-1 rounded border border-outline-variant">
                  {['6h', '12h', '24h', '48h', '72h'].map((h) => (
                    <div key={h} className="flex flex-col">
                      <span className="text-[9px] font-bold text-on-surface-variant">{h}</span>
                      <span className="text-[10px] font-mono font-semibold text-primary">
                        {modelStatus.test_metrics[h]?.mae_km ? `${modelStatus.test_metrics[h].mae_km}` : '—'}
                      </span>
                      <span className="text-[8px] text-slate-500">km</span>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Dataset Statistics */}
            {isModelTrained && modelStatus.dataset_info && (
              <div className="flex items-center justify-between text-[10px] font-label-mono text-on-surface-variant pt-2 mt-2 border-t border-outline-variant">
                <span>Test: {modelStatus.dataset_info.test_storms} storms ({modelStatus.dataset_info.test_years})</span>
                <span>Train: {modelStatus.dataset_info.train_years}</span>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Summary Section */}
      <div className="col-span-12 grid grid-cols-1 md:grid-cols-2 gap-gutter">
        {/* Active Cyclone Systems */}
        <div className="bg-surface-container-lowest border border-outline-variant rounded-DEFAULT flex flex-col">
          <div className="bg-surface-container-low h-10 px-4 flex items-center justify-between border-b border-outline-variant">
            <span className="text-label-bold font-label-bold text-primary uppercase tracking-wider">
              Active Cyclone Systems
            </span>
            <Link to="/track-cyclone" className="text-label-mono font-label-mono text-primary-container hover:underline text-xs">
              View All Data
            </Link>
          </div>
          <div className="p-0">
            {isCyclonesAvailable && cyclonesData.cyclones.length > 0 ? (
              <table className="w-full text-left border-collapse">
                <thead>
                  <tr className="border-b border-outline-variant bg-surface-bright">
                    <th className="py-2 px-4 text-label-mono font-label-mono text-on-surface-variant font-medium text-xs">Identifier</th>
                    <th className="py-2 px-4 text-label-mono font-label-mono text-on-surface-variant font-medium text-xs">Category</th>
                    <th className="py-2 px-4 text-label-mono font-label-mono text-on-surface-variant font-medium text-xs">Wind Speed</th>
                    <th className="py-2 px-4 text-label-mono font-label-mono text-on-surface-variant font-medium text-right text-xs">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {cyclonesData.cyclones.map((sys) => (
                    <tr key={sys.id} className="border-b border-outline-variant hover:bg-surface transition-colors">
                      <td className="py-3 px-4 text-body-md font-body-md font-medium text-primary">{sys.name}</td>
                      <td className="py-3 px-4 text-body-md font-body-md text-on-surface-variant">{sys.category || 'Monitored'}</td>
                      <td className="py-3 px-4 text-label-mono font-label-mono text-on-surface-variant">{sys.windSpeed ? `${sys.windSpeed} km/h` : '—'}</td>
                      <td className="py-3 px-4 text-right">
                        <span className="inline-block px-2 py-1 bg-surface-variant border border-outline-variant text-on-surface-variant text-label-bold font-label-bold rounded-sm text-xs">
                          {sys.status || 'Active'}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : isCyclonesAvailable ? (
              <div className="p-8 text-center flex flex-col items-center justify-center">
                <span className="material-symbols-outlined text-emerald-400 text-4xl mb-2">storm</span>
                <p className="text-body-md font-body-md text-primary font-medium">No active cyclone systems detected</p>
                <p className="text-xs font-label-mono text-on-surface-variant mt-1.5">
                  Source: {cyclonesData.source || 'Official Warning Centers'}
                </p>
                <p className="text-[11px] font-label-mono text-slate-500 mt-0.5">
                  Last checked: {formatTime(cyclonesData.updated_at)}
                </p>
              </div>
            ) : (
              <div className="p-8 text-center flex flex-col items-center justify-center">
                <span className="material-symbols-outlined text-amber-400 text-4xl mb-2">cloud_off</span>
                <p className="text-body-md font-body-md text-amber-300 font-medium">Cyclone data unavailable</p>
                <p className="text-xs font-label-mono text-on-surface-variant mt-1.5">
                  Live cyclone observation feed is currently offline or not connected
                </p>
              </div>
            )}
          </div>
        </div>

        {/* Coastal Regions on Alert */}
        <div className="bg-surface-container-lowest border border-outline-variant rounded-DEFAULT flex flex-col">
          <div className="bg-surface-container-low h-10 px-4 flex items-center justify-between border-b border-outline-variant">
            <span className="text-label-bold font-label-bold text-primary uppercase tracking-wider">
              Coastal Regions on Alert
            </span>
            <Link to="/alerts">
              <span className="material-symbols-outlined text-on-surface-variant text-[18px]">open_in_new</span>
            </Link>
          </div>
          <div className="p-4 flex flex-col gap-3">
            {isAlertsAvailable && alertsData.alerts.length > 0 ? (
              alertsData.alerts.map((al, idx) => (
                <div key={idx} className="flex items-center justify-between p-3 border border-outline-variant rounded-sm bg-surface-bright border-l-4 border-l-error">
                  <div className="flex items-center space-x-3">
                    <span className="material-symbols-outlined text-outline">location_on</span>
                    <div className="flex flex-col">
                      <span className="text-body-md font-body-md font-medium text-primary">{al.region}</span>
                      <span className="text-label-mono font-label-mono text-on-surface-variant text-xs">
                        {al.message_text}
                      </span>
                      <div className="flex items-center gap-2 mt-1 text-[10px] text-slate-500 font-label-mono">
                        {al.source && <span>Source: {al.source}</span>}
                        {al.issue_time && <span>Issued: {al.issue_time}</span>}
                        {al.valid_time && <span>Valid: {al.valid_time}</span>}
                      </div>
                    </div>
                  </div>
                  <span className="text-label-bold font-label-bold text-error uppercase text-xs">
                    {al.severity}
                  </span>
                </div>
              ))
            ) : isAlertsAvailable ? (
              <div className="p-8 text-center flex flex-col items-center justify-center">
                <span className="material-symbols-outlined text-[#16a34a] text-4xl mb-2">verified</span>
                <p className="text-body-md font-body-md text-primary font-medium">All Coastal Sectors Normal</p>
                <p className="text-xs font-label-mono text-on-surface-variant mt-1.5">
                  Source: {alertsData.source || 'IMD / NDMA Official Bulletins'}
                </p>
                <p className="text-[11px] font-label-mono text-slate-500 mt-0.5">
                  Last checked: {formatTime(alertsData.last_updated)}
                </p>
              </div>
            ) : (
              <div className="p-8 text-center flex flex-col items-center justify-center">
                <span className="material-symbols-outlined text-amber-400 text-4xl mb-2">notification_important</span>
                <p className="text-body-md font-body-md text-amber-300 font-medium">Alert data unavailable</p>
                <p className="text-xs font-label-mono text-on-surface-variant mt-1.5">
                  Official regional emergency warning feed is currently not connected
                </p>
              </div>
            )}
          </div>
        </div>
      </div>
    </main>
  );
};

export default HomePage;
