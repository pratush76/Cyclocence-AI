import { useState, useEffect, useRef, useMemo } from 'react';

/**
 * WindyForecastTimeline — Real Windy Forecast Timeline Controller
 *
 * Directly binds to Windy forecast timestamps:
 * - store.get('timestamps'): Array of available forecast step timestamps (ms)
 * - store.get('timestamp'): Active forecast timestamp
 * - store.set('timestamp', ts): Updates Windy meteorological visual engine
 */
const WindyForecastTimeline = ({
  timestamps = [],
  activeTimestamp = null,
  onTimestampChange = null,
}) => {
  const [isPlaying, setIsPlaying] = useState(false);
  const playTimerRef = useRef(null);

  const validTimestamps = useMemo(() => {
    return Array.isArray(timestamps) && timestamps.length > 0 ? timestamps : [];
  }, [timestamps]);

  const currentIndex = useMemo(() => {
    if (!activeTimestamp || validTimestamps.length === 0) return 0;
    const idx = validTimestamps.findIndex((ts) => ts === activeTimestamp);
    return idx >= 0 ? idx : 0;
  }, [validTimestamps, activeTimestamp]);

  // Handle Play/Pause Animation
  useEffect(() => {
    if (isPlaying && validTimestamps.length > 0) {
      playTimerRef.current = setInterval(() => {
        const nextIdx = (currentIndex + 1) % validTimestamps.length;
        if (onTimestampChange) {
          onTimestampChange(validTimestamps[nextIdx]);
        }
      }, 1200);
    } else {
      if (playTimerRef.current) clearInterval(playTimerRef.current);
    }

    return () => {
      if (playTimerRef.current) clearInterval(playTimerRef.current);
    };
  }, [isPlaying, currentIndex, validTimestamps, onTimestampChange]);

  const handleStep = (delta) => {
    if (validTimestamps.length === 0) return;
    let nextIdx = currentIndex + delta;
    if (nextIdx < 0) nextIdx = 0;
    if (nextIdx >= validTimestamps.length) nextIdx = validTimestamps.length - 1;
    if (onTimestampChange) {
      onTimestampChange(validTimestamps[nextIdx]);
    }
  };

  const formatTime = (ts) => {
    if (!ts) return 'Live Forecast';
    try {
      const d = new Date(ts);
      return d.toLocaleDateString(undefined, {
        weekday: 'short',
        month: 'short',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
      });
    } catch {
      return 'Forecast';
    }
  };

  if (validTimestamps.length === 0) {
    return null;
  }

  const currentFormatted = formatTime(activeTimestamp || validTimestamps[currentIndex]);

  return (
    <div className="absolute bottom-3 left-1/2 -translate-x-1/2 z-20 w-[94%] max-w-3xl bg-slate-900/95 backdrop-blur-md border border-slate-700/80 rounded-xl p-2.5 shadow-2xl font-sans select-none">
      {/* ── Timeline Header ── */}
      <div className="flex items-center justify-between gap-3 mb-2 px-1">
        <div className="flex items-center gap-2">
          {/* Play / Pause */}
          <button
            onClick={() => setIsPlaying(p => !p)}
            className="w-7 h-7 rounded-full bg-sky-600 hover:bg-sky-500 text-white flex items-center justify-center transition-colors cursor-pointer shadow"
            title={isPlaying ? 'Pause Forecast Animation' : 'Play Forecast Animation'}
          >
            <span className="material-symbols-outlined text-[16px]">
              {isPlaying ? 'pause' : 'play_arrow'}
            </span>
          </button>

          {/* Step Backward */}
          <button
            onClick={() => handleStep(-1)}
            className="w-6 h-6 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 flex items-center justify-center transition-colors cursor-pointer"
            title="Step -3h"
          >
            <span className="material-symbols-outlined text-[14px]">skip_previous</span>
          </button>

          {/* Step Forward */}
          <button
            onClick={() => handleStep(1)}
            className="w-6 h-6 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 flex items-center justify-center transition-colors cursor-pointer"
            title="Step +3h"
          >
            <span className="material-symbols-outlined text-[14px]">skip_next</span>
          </button>
        </div>

        {/* Current Forecast Time Badge */}
        <div className="flex items-center gap-2 bg-slate-950/80 border border-slate-800 px-2.5 py-1 rounded-md">
          <span className="w-2 h-2 rounded-full bg-sky-400 animate-pulse"></span>
          <span className="text-xs font-mono font-semibold text-sky-200">
            {currentFormatted}
          </span>
          <span className="text-[10px] text-slate-400 font-mono">
            ({currentIndex + 1}/{validTimestamps.length})
          </span>
        </div>
      </div>

      {/* ── Timeline Slider Track ── */}
      <div className="relative flex items-center px-1">
        <input
          type="range"
          min={0}
          max={validTimestamps.length - 1}
          value={currentIndex}
          onChange={(e) => {
            const idx = parseInt(e.target.value, 10);
            if (onTimestampChange && validTimestamps[idx]) {
              onTimestampChange(validTimestamps[idx]);
            }
          }}
          className="w-full h-1.5 bg-slate-800 rounded-lg appearance-none cursor-pointer accent-sky-400 focus:outline-none"
        />
      </div>

      {/* ── Start / End Range Labels ── */}
      <div className="flex justify-between text-[9px] text-slate-400 font-mono px-1 mt-1">
        <span>{formatTime(validTimestamps[0])}</span>
        <span>{formatTime(validTimestamps[validTimestamps.length - 1])}</span>
      </div>
    </div>
  );
};

export default WindyForecastTimeline;
