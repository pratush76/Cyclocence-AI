import { useState, useEffect } from 'react';
import { getDataFeedStatus } from '../services/api';

/**
 * DataFeedStatus
 *
 * Displays telemetry ingestion status without inventing fake synchronization timestamps.
 * Dynamically reflects network readiness.
 */
const DataFeedStatus = () => {
  const [feedStatus, setFeedStatus] = useState({
    insat3d: 'Standby',
    doppler: 'Operational',
    predictionEngine: 'Not trained',
  });

  useEffect(() => {
    let isCancelled = false;

    const loadStatus = async () => {
      try {
        const data = await getDataFeedStatus();
        if (!isCancelled && data) {
          setFeedStatus(data);
        }
      } catch (_) {}
    };

    loadStatus();
    return () => {
      isCancelled = true;
    };
  }, []);

  return (
    <div className="bg-surface-container-lowest border-t border-outline-variant w-full py-1.5">
      <div className="max-w-[1440px] mx-auto px-gutter flex flex-wrap items-center justify-center md:justify-start gap-4 text-label-mono font-label-mono text-on-surface-variant text-xs">
        <span className="font-bold text-primary uppercase mr-2">Data Feed Status:</span>
        <div className="flex items-center space-x-1.5">
          <span className="w-2 h-2 rounded-full bg-outline"></span>
          <span>INSAT-3D: {feedStatus.insat3d}</span>
        </div>
        <div className="flex items-center space-x-1.5">
          <span className="w-2 h-2 rounded-full bg-[#22c55e]"></span>
          <span>Doppler Radar: {feedStatus.doppler}</span>
        </div>
        <div className="flex items-center space-x-1.5">
          <span className="w-2 h-2 rounded-full bg-outline"></span>
          <span>AI Engine: {feedStatus.predictionEngine}</span>
        </div>
      </div>
    </div>
  );
};

export default DataFeedStatus;
