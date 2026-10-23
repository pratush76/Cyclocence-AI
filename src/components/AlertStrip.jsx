import { useState, useEffect } from 'react';
import { getAlerts } from '../services/api';

/**
 * Top AlertStrip
 *
 * Dynamically displays critical warnings if an active RED/CRITICAL alert
 * is broadcast by the meteorological backend.
 * If no critical alerts are active, returns null (clean, quiet operational state).
 */
const AlertStrip = () => {
  const [criticalAlert, setCriticalAlert] = useState(null);

  useEffect(() => {
    let isCancelled = false;

    const checkAlerts = async () => {
      try {
        const res = await getAlerts();
        const alerts = Array.isArray(res) ? res : (res?.alerts || []);
        if (!isCancelled && Array.isArray(alerts)) {
          const redAlert = alerts.find(
            (a) => a.severity === 'CRITICAL' || a.severity === 'Emergency' || (a.message_type && a.message_type.toLowerCase().includes('red'))
          );
          setCriticalAlert(redAlert || null);
        }
      } catch (_) {
        if (!isCancelled) setCriticalAlert(null);
      }
    };

    checkAlerts();
    return () => {
      isCancelled = true;
    };
  }, []);

  if (!criticalAlert) return null;

  return (
    <div className="bg-error text-on-error w-full px-gutter py-2 flex items-center justify-center space-x-2 z-50 relative shrink-0">
      <span className="material-symbols-outlined text-[18px]" style={{ fontVariationSettings: "'FILL' 1" }}>
        warning
      </span>
      <span className="font-label-bold text-label-bold uppercase tracking-wider text-xs">
        {criticalAlert.severity}: {criticalAlert.region} — {criticalAlert.message_text}
      </span>
    </div>
  );
};

export default AlertStrip;
