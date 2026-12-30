import { useState, useEffect, useRef } from 'react';
import { Link } from 'react-router-dom';
import { getAlerts } from '../services/api';

const BASIN_OPTIONS = [
  'All Basins',
  'North Indian Ocean',
  'South Indian Ocean',
  'South Pacific',
  'Western North Pacific',
  'North Atlantic',
  'Eastern North Pacific',
  'Australian Region',
];

const SEVERITY_OPTIONS = ['ALL', 'Emergency', 'Warning', 'Watch', 'Advisory'];

function formatUtcTimestamp(ts) {
  if (!ts) return 'Pending';
  try {
    const d = new Date(ts);
    if (Number.isNaN(d.getTime())) return String(ts);
    return d.toISOString().replace('T', ' ').slice(0, 16) + ' UTC';
  } catch {
    return String(ts);
  }
}

const AlertsPage = () => {
  const [alerts, setAlerts] = useState([]);
  const [historyAlerts, setHistoryAlerts] = useState([]);
  const [highestAlert, setHighestAlert] = useState(null);
  const [feedUnavailable, setFeedUnavailable] = useState(false);
  const [feedError, setFeedError] = useState(null);
  const [loading, setLoading] = useState(true);
  const [alertTime, setAlertTime] = useState('');
  const [selectedBasin, setSelectedBasin] = useState('All Basins');
  const [selectedSeverity, setSelectedSeverity] = useState('ALL');
  const [showHistory, setShowHistory] = useState(false);
  const [browserNotifyEnabled, setBrowserNotifyEnabled] = useState(() => {
    try {
      return window.localStorage.getItem('cyclosence_browser_alerts') === 'true';
    } catch {
      return false;
    }
  });
  const notifiedKeysRef = useRef(new Set());

  const handleToggleBrowserAlerts = async () => {
    if (typeof window === 'undefined' || !('Notification' in window)) return;
    if (browserNotifyEnabled) {
      setBrowserNotifyEnabled(false);
      try { window.localStorage.setItem('cyclosence_browser_alerts', 'false'); } catch {}
      return;
    }
    let perm = window.Notification.permission;
    if (perm === 'default') {
      perm = await window.Notification.requestPermission();
    }
    if (perm === 'granted') {
      setBrowserNotifyEnabled(true);
      try { window.localStorage.setItem('cyclosence_browser_alerts', 'true'); } catch {}
    }
  };

  useEffect(() => {
    let isCancelled = false;
    const loadAlertsData = async () => {
      try {
        const data = await getAlerts({
          basin: selectedBasin,
          severity: selectedSeverity,
          includeHistory: showHistory,
        });
        const alertList = Array.isArray(data) ? data : (data?.alerts || []);
        const histList = Array.isArray(data?.history) ? data.history : [];
        if (!isCancelled) {
          setAlerts(alertList);
          setHistoryAlerts(histList);
          setHighestAlert(data?.highest_alert || null);
          const isUnavail = data?.status === 'UNAVAILABLE';
          setFeedUnavailable(isUnavail);
          setFeedError(isUnavail ? (data?.error || 'Official warning centers unavailable') : null);
          const now = new Date();
          setAlertTime(
            now.toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Kolkata' }) +
            ' IST / ' +
            now.toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' })
          );

          if (
            browserNotifyEnabled &&
            typeof window !== 'undefined' &&
            'Notification' in window &&
            window.Notification.permission === 'granted'
          ) {
            for (const al of alertList) {
              if ((al.severity === 'Emergency' || al.severity === 'Warning') && al.dedup_key && !notifiedKeysRef.current.has(al.dedup_key)) {
                notifiedKeysRef.current.add(al.dedup_key);
                try {
                  new window.Notification(`CycloSence ${al.severity}: ${al.region}`, {
                    body: al.message_text,
                  });
                } catch {}
              }
            }
          }
        }
      } catch (err) {
        console.info('Alerts data fetch standby:', err.message);
        if (!isCancelled) {
          setFeedUnavailable(true);
          setFeedError(err.message);
        }
      } finally {
        if (!isCancelled) {
          setLoading(false);
        }
      }
    };

    loadAlertsData();
    const timer = setInterval(loadAlertsData, 60000);
    return () => {
      isCancelled = true;
      clearInterval(timer);
    };
  }, [selectedBasin, selectedSeverity, showHistory, browserNotifyEnabled]);

  const badgeClass = (sev) => {
    const s = (sev || '').toLowerCase();
    if (s === 'emergency' || s === 'warning') return 'bg-error-container border-error text-on-error-container';
    if (s === 'watch') return 'bg-amber-950/50 border-amber-500 text-amber-200';
    return 'bg-surface-container border-outline-variant text-on-surface';
  };

  return (
    <main className="flex-1 w-full max-w-6xl mx-auto p-container-margin bg-background min-h-screen">
      <div className="mb-container-margin flex flex-col md:flex-row justify-between items-start md:items-end gap-3 mt-4">
        <div>
          <h1 className="text-headline-lg font-headline-lg text-primary mb-1">Active Alerts &amp; Warnings</h1>
          <p className="text-body-lg font-body-lg text-on-surface-variant">
            Official tropical cyclone warnings, developing disturbance advisories, and basin safety directives.
          </p>
        </div>
        <div className="text-left md:text-right font-label-mono text-xs flex flex-col items-start md:items-end gap-1">
          <div>
            <span className="text-outline uppercase mr-2">Highest Status:</span>
            <span className="font-bold text-primary">{highestAlert || (loading ? 'Checking...' : 'Unknown')}</span>
          </div>
          <div>
            <span className="text-outline uppercase mr-2">Last Sync:</span>
            <span className="text-body-md font-body-md font-bold text-primary">{alertTime}</span>
          </div>
        </div>
      </div>

      {/* Filters & Notification Controls */}
      <div className="mb-6 bg-surface-container-low border border-outline-variant rounded-lg p-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <label className="text-xs font-label-mono flex items-center gap-2">
            <span className="text-outline uppercase">Basin</span>
            <select
              aria-label="Filter alerts by ocean basin"
              value={selectedBasin}
              onChange={(e) => setSelectedBasin(e.target.value)}
              className="bg-surface border border-outline-variant rounded px-2.5 py-1.5 text-xs text-on-surface"
            >
              {BASIN_OPTIONS.map((b) => (
                <option key={b} value={b}>{b}</option>
              ))}
            </select>
          </label>

          <label className="text-xs font-label-mono flex items-center gap-2">
            <span className="text-outline uppercase">Severity</span>
            <select
              aria-label="Filter alerts by severity"
              value={selectedSeverity}
              onChange={(e) => setSelectedSeverity(e.target.value)}
              className="bg-surface border border-outline-variant rounded px-2.5 py-1.5 text-xs text-on-surface"
            >
              {SEVERITY_OPTIONS.map((s) => (
                <option key={s} value={s}>{s === 'ALL' ? 'All Severities' : s}</option>
              ))}
            </select>
          </label>

          <label className="text-xs font-label-mono flex items-center gap-2 cursor-pointer">
            <input
              type="checkbox"
              checked={showHistory}
              onChange={(e) => setShowHistory(e.target.checked)}
              className="rounded border-outline-variant"
            />
            <span>Include Alert History</span>
          </label>
        </div>

        <button
          type="button"
          onClick={handleToggleBrowserAlerts}
          className="px-3 py-1.5 rounded border border-outline-variant text-xs font-label-mono hover:bg-surface-container transition-colors flex items-center gap-1.5"
        >
          <span className="material-symbols-outlined text-[16px]">
            {browserNotifyEnabled ? 'notifications_active' : 'notifications_none'}
          </span>
          <span>{browserNotifyEnabled ? 'Browser Alerts Enabled' : 'Enable Browser Alerts'}</span>
        </button>
      </div>

      {alerts.length > 0 ? (
        <div className="flex flex-col gap-container-margin">
          {alerts.map((al, idx) => (
            <section key={al.dedup_key || idx} className="bg-surface-container-lowest border border-outline-variant rounded-lg overflow-hidden">
              <div className="bg-surface-container-low px-panel-padding py-3 border-b border-outline-variant flex flex-wrap justify-between items-center gap-2">
                <div>
                  <div className="flex items-center gap-2 mb-0.5">
                    <span className="text-[11px] font-label-mono uppercase px-2 py-0.5 rounded bg-surface border border-outline-variant text-on-surface-variant">
                      {al.alert_category === 'DEVELOPING_DISTURBANCE' ? 'Developing Disturbance Advisory' : 'Official Cyclone Alert'}
                    </span>
                    {al.intensity_code && al.intensity_code !== 'DISTURBANCE' && (
                      <span className="text-[11px] font-label-mono uppercase px-2 py-0.5 rounded bg-surface border border-outline-variant text-primary">
                        {al.intensity_code}
                      </span>
                    )}
                  </div>
                  <h2 className="text-headline-md font-headline-md font-bold text-primary">{al.region}</h2>
                </div>
                <span className={`px-3 py-1 border text-label-bold font-label-bold rounded ${badgeClass(al.severity)}`}>
                  {al.severity}
                </span>
              </div>
              <div className="p-panel-padding grid grid-cols-1 md:grid-cols-12 gap-gutter">
                <div className="md:col-span-8 flex flex-col gap-4">
                  <div className="flex items-start gap-3 p-4 bg-surface-container-low border-l-4 border-error rounded-r">
                    <span className="material-symbols-outlined text-error mt-0.5">warning</span>
                    <div>
                      <h3 className="text-label-bold font-label-bold text-error uppercase tracking-wider mb-1">
                        {al.message_type || 'Advisory Bulletin'}
                      </h3>
                      <p className="text-body-md font-body-md text-on-surface">{al.message_text}</p>
                      <div className="mt-2 flex flex-wrap gap-4 text-[11px] font-label-mono text-outline">
                        <span>Source: {al.source || 'Official Warning Center'}</span>
                        <span>Issued: {formatUtcTimestamp(al.issue_time)}</span>
                        <span>Valid Until: {formatUtcTimestamp(al.valid_time)}</span>
                      </div>
                    </div>
                  </div>
                  {Array.isArray(al.affected_districts) && al.affected_districts.length > 0 && (
                    <div>
                      <h4 className="text-label-bold font-label-bold text-outline mb-2 uppercase text-xs">
                        Affected Regions / Basins
                      </h4>
                      <div className="flex flex-wrap gap-2">
                        {al.affected_districts.map((d, dIdx) => (
                          <span key={dIdx} className="px-3 py-1 bg-surface-container rounded-full text-xs font-label-mono border border-outline-variant">
                            {d}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
                {Array.isArray(al.safety_directives) && al.safety_directives.length > 0 && (
                  <div className="md:col-span-4 bg-surface p-4 rounded border border-outline-variant flex flex-col gap-3">
                    <h4 className="text-label-bold font-label-bold text-primary uppercase text-xs border-b border-outline-variant pb-2">
                      Safety Directives
                    </h4>
                    {al.safety_directives.map((dir, dirIdx) => (
                      <div key={dirIdx} className="flex items-center gap-3">
                        <span className="material-symbols-outlined text-error text-[20px]">{dir.icon || 'shield'}</span>
                        <span className="text-body-md font-body-md text-on-surface text-xs">{dir.text}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </section>
          ))}
        </div>
      ) : feedUnavailable ? (
        <div className="bg-amber-950/20 border border-amber-500/40 rounded-lg p-10 text-center flex flex-col items-center justify-center my-6">
          <div className="w-16 h-16 rounded-full bg-amber-900/30 border border-amber-600/40 flex items-center justify-center mb-4">
            <span className="material-symbols-outlined text-amber-400 text-3xl">cloud_off</span>
          </div>
          <h2 className="text-headline-md font-headline-md text-amber-200 font-bold mb-2">
            Alert Telemetry Unavailable
          </h2>
          <p className="text-body-md font-body-md text-slate-300 max-w-md mb-4">
            {feedError || 'Unable to verify official warning centers; not reporting All Clear.'}
          </p>
        </div>
      ) : (
        <div className="bg-surface-container-lowest border border-outline-variant rounded-lg p-12 text-center flex flex-col items-center justify-center my-6">
          <div className="w-16 h-16 rounded-full bg-surface-container-low border border-outline-variant flex items-center justify-center mb-4">
            <span className="material-symbols-outlined text-[#16a34a] text-3xl">verified_user</span>
          </div>
          <h2 className="text-headline-md font-headline-md text-primary font-bold mb-2">
            No active alerts
          </h2>
          <p className="text-body-md font-body-md text-on-surface-variant max-w-md mb-6">
            No active official tropical cyclone warnings match the selected filters across verified basins.
          </p>
          <Link
            to="/live-map"
            className="bg-primary-container text-on-primary px-5 py-2.5 rounded text-label-bold font-label-bold hover:opacity-90 transition-opacity flex items-center gap-1.5"
          >
            <span className="material-symbols-outlined text-[18px]">satellite_alt</span>
            <span>Check Live Weather Map</span>
          </Link>
        </div>
      )}

      {showHistory && (
        <section className="mt-8 border-t border-outline-variant pt-6">
          <h2 className="text-headline-md font-headline-md text-primary font-bold mb-3">
            Archived / Expired Alert History ({historyAlerts.length})
          </h2>
          {historyAlerts.length > 0 ? (
            <div className="flex flex-col gap-3">
              {historyAlerts.map((hl, idx) => (
                <div key={hl.dedup_key || idx} className="bg-surface-container-low border border-outline-variant rounded p-4 opacity-80">
                  <div className="flex flex-wrap justify-between items-center gap-2 mb-1">
                    <span className="font-bold text-sm text-on-surface">{hl.region}</span>
                    <span className="text-xs font-label-mono uppercase px-2 py-0.5 rounded border border-outline-variant">
                      {hl.severity} (Expired)
                    </span>
                  </div>
                  <p className="text-xs text-on-surface-variant mb-1">{hl.message_text}</p>
                  <div className="text-[11px] font-label-mono text-outline flex flex-wrap gap-4">
                    <span>Source: {hl.source || 'Official Warning Center'}</span>
                    <span>First Seen: {formatUtcTimestamp(hl.first_seen_at)}</span>
                    <span>Last Seen: {formatUtcTimestamp(hl.last_seen_at)}</span>
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <p className="text-xs font-label-mono text-outline">No expired historical alerts recorded yet in persistent storage.</p>
          )}
        </section>
      )}
    </main>
  );
};

export default AlertsPage;
