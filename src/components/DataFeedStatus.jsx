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
    weather: 'Checking...',
    cyclone: 'Checking...',
    cameras: 'Checking...',
    ai_model: 'Checking...',
  });

  useEffect(() => {
    let isCancelled = false;

    const loadStatus = async (force = false) => {
      try {
        const data = await getDataFeedStatus({ force });
        if (!isCancelled && data) {
          setFeedStatus(data);
        }
      } catch (_) {}
    };

    loadStatus(false);
    const intervalId = setInterval(() => {
      loadStatus(true);
    }, 30000);

    return () => {
      isCancelled = true;
      clearInterval(intervalId);
    };
  }, []);

  const dotClass = (val) => {
    const norm = String(val || '').trim().toLowerCase();
    if (norm === 'stale') return 'bg-amber-400';
    if (['available', 'active', 'live'].includes(norm)) return 'bg-[#22c55e]';
    return 'bg-outline';
  };

  return (
    <div className="bg-surface-container-lowest border-t border-outline-variant w-full py-1.5">
      <div className="max-w-[1440px] mx-auto px-gutter flex flex-wrap items-center justify-center md:justify-start gap-4 text-label-mono font-label-mono text-on-surface-variant text-xs">
        <span className="font-bold text-primary uppercase mr-2">Data Feed Status:</span>
        <div className="flex items-center space-x-1.5">
          <span className={`w-2 h-2 rounded-full ${dotClass(feedStatus.weather)}`}></span>
          <span>Weather: {feedStatus.weather}</span>
        </div>
        <div className="flex items-center space-x-1.5">
          <span className={`w-2 h-2 rounded-full ${dotClass(feedStatus.cyclone)}`}></span>
          <span>Cyclones: {feedStatus.cyclone}</span>
        </div>
        <div className="flex items-center space-x-1.5">
          <span className={`w-2 h-2 rounded-full ${dotClass(feedStatus.cameras)}`}></span>
          <span>Cameras: {feedStatus.cameras}</span>
        </div>
        <div className="flex items-center space-x-1.5">
          <span className={`w-2 h-2 rounded-full ${dotClass(feedStatus.ai_model)}`}></span>
          <span>AI Engine: {feedStatus.ai_model}</span>
        </div>
      </div>
    </div>
  );
};

export default DataFeedStatus;
