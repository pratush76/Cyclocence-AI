import { useState, useEffect } from 'react';
import { Link } from 'react-router-dom';
import { getAlerts } from '../services/api';

const AlertsPage = () => {
  const [alerts, setAlerts] = useState([]);
  const [loading, setLoading] = useState(true);
  const [alertTime, setAlertTime] = useState('');

  useEffect(() => {
    const now = new Date();
    setAlertTime(
      now.toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Kolkata' }) +
      ' IST / ' +
      now.toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' })
    );

    let isCancelled = false;
    const loadAlertsData = async () => {
      try {
        const data = await getAlerts();
        const alertList = Array.isArray(data) ? data : (data?.alerts || []);
        if (!isCancelled) {
          setAlerts(alertList);
        }
      } catch (err) {
        console.info('Alerts data fetch standby:', err.message);
      } finally {
        if (!isCancelled) {
          setLoading(false);
        }
      }
    };

    loadAlertsData();
    return () => {
      isCancelled = true;
    };
  }, []);

  return (
    <main className="flex-1 w-full max-w-6xl mx-auto p-container-margin bg-background min-h-screen">
      <div className="mb-container-margin flex flex-col md:flex-row justify-between items-start md:items-end gap-3 mt-4">
        <div>
          <h1 className="text-headline-lg font-headline-lg text-primary mb-1">Active Alerts &amp; Warnings</h1>
          <p className="text-body-lg font-body-lg text-on-surface-variant">
            Official coastal warnings, evacuation advisories, and disaster management directives.
          </p>
        </div>
        <div className="text-left md:text-right font-label-mono text-xs">
          <p className="text-outline uppercase">Last Sync</p>
          <p className="text-body-md font-body-md font-bold text-primary">{alertTime}</p>
        </div>
      </div>

      {alerts.length > 0 ? (
        <div className="flex flex-col gap-container-margin">
          {alerts.map((al, idx) => (
            <section key={idx} className="bg-surface-container-lowest border border-outline-variant rounded-lg overflow-hidden">
              <div className="bg-surface-container-low px-panel-padding py-3 border-b border-outline-variant flex justify-between items-center">
                <h2 className="text-headline-md font-headline-md font-bold text-primary">{al.region}</h2>
                <span className="px-3 py-1 bg-error-container border border-error text-on-error-container text-label-bold font-label-bold rounded">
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
                    </div>
                  </div>
                  {Array.isArray(al.affected_districts) && al.affected_districts.length > 0 && (
                    <div>
                      <h4 className="text-label-bold font-label-bold text-outline mb-2 uppercase text-xs">
                        Affected Districts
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
      ) : (
        <div className="bg-surface-container-lowest border border-outline-variant rounded-lg p-12 text-center flex flex-col items-center justify-center my-6">
          <div className="w-16 h-16 rounded-full bg-surface-container-low border border-outline-variant flex items-center justify-center mb-4">
            <span className="material-symbols-outlined text-[#16a34a] text-3xl">verified_user</span>
          </div>
          <h2 className="text-headline-md font-headline-md text-primary font-bold mb-2">
            No active alerts
          </h2>
          <p className="text-body-md font-body-md text-on-surface-variant max-w-md mb-6">
            All coastal meteorological zones are currently operating under normal conditions.
            Official regional alerts and evacuation directives will be broadcast here when issued by IMD/NDMA.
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
    </main>
  );
};

export default AlertsPage;
