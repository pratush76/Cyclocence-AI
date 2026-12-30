import React from 'react';
import { formatCoords, formatTimeUtc } from '../../utils/cycloneTrackUtils';

/**
 * Right-side detail inspector for an unconfirmed AI-detected cyclonic vortex candidate.
 * Keeps official warning-center classification strictly separate from AI research detections.
 */
const AiCandidateRightDrawer = ({ candidate, onClose, onFocus }) => {
  if (!candidate) return null;

  const confPct = Math.round(Number(candidate.detectionConfidence || 0) * 100);
  const mlPct = Math.round(Number(candidate.mlProbability || 0) * 100);
  const physPct = Math.round(Number(candidate.physicalScore || 0) * 100);
  const ev = candidate.environmentalEvidence || {};
  const history = Array.isArray(candidate.trackingHistory) ? candidate.trackingHistory : [];

  return (
    <aside
      className="fixed top-[106px] right-3 bottom-3 w-[380px] max-w-[calc(100vw-24px)] z-40 bg-slate-950/95 text-slate-100 border border-cyan-600/60 rounded-xl shadow-2xl backdrop-blur-md flex flex-col overflow-hidden"
      onClick={(e) => e.stopPropagation()}
    >
      <div className="px-4 py-3 bg-cyan-950/50 border-b border-cyan-800/60 flex items-start justify-between gap-2">
        <div>
          <div className="flex items-center gap-1.5 mb-1">
            <span className="px-1.5 py-0.5 rounded bg-cyan-900/70 border border-cyan-500/60 text-cyan-200 font-mono text-[9px] font-bold uppercase">
              AI CANDIDATE VORTEX
            </span>
            <span className="px-1.5 py-0.5 rounded bg-slate-900 border border-slate-700 text-amber-300 font-mono text-[9px] uppercase">
              {candidate.lifecycleStatus || 'NEW_CANDIDATE'}
            </span>
          </div>
          <h2 className="text-sm font-bold text-white font-mono">{candidate.candidateId}</h2>
          <p className="text-[11px] text-slate-300">{candidate.basin}</p>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="p-1 rounded hover:bg-slate-800 text-slate-400 hover:text-white cursor-pointer"
          aria-label="Close AI Candidate Inspector"
        >
          <span className="material-symbols-outlined text-[18px]">close</span>
        </button>
      </div>

      <div className="p-4 overflow-y-auto space-y-3 text-xs flex-1 custom-scrollbar">
        <div className="p-2.5 rounded border border-amber-500/40 bg-amber-950/25 text-amber-200 text-[11px] leading-snug">
          <strong>Unconfirmed AI Candidate Circulation:</strong> Detected from live atmospheric grid analysis.
          This is <strong>not</strong> an official tropical cyclone advisory until verified by an authoritative RSMC.
        </div>

        {candidate.matchedOfficialId && (
          <div className="p-2 rounded border border-emerald-500/50 bg-emerald-950/30 text-emerald-200 text-[11px] font-mono">
            Matched Official System: <strong>{candidate.matchedOfficialId}</strong>
          </div>
        )}

        <div className="grid grid-cols-2 gap-2 font-mono text-[11px]">
          <div className="bg-slate-900/80 border border-slate-800 rounded p-2">
            <div className="text-slate-400 text-[9px] uppercase">Detection Confidence</div>
            <div className="text-base font-bold text-cyan-300">{confPct}%</div>
            <div className="text-[9px] text-slate-400">ML {mlPct}% • Physics {physPct}%</div>
          </div>
          <div className="bg-slate-900/80 border border-slate-800 rounded p-2">
            <div className="text-slate-400 text-[9px] uppercase">Persistence</div>
            <div className="text-base font-bold text-slate-100">{candidate.persistenceHours ?? 0}h</div>
            <div className="text-[9px] text-slate-400">{candidate.consecutiveHits ?? 1} scan hit(s)</div>
          </div>
          <div className="bg-slate-900/80 border border-slate-800 rounded p-2">
            <div className="text-slate-400 text-[9px] uppercase">Coordinates</div>
            <div className="font-bold text-slate-100">{formatCoords(candidate.latitude, candidate.longitude)}</div>
          </div>
          <div className="bg-slate-900/80 border border-slate-800 rounded p-2">
            <div className="text-slate-400 text-[9px] uppercase">Estimated Movement</div>
            <div className="font-bold text-slate-100">
              {candidate.movementSpeedKmh != null ? `${candidate.movementSpeedKmh} km/h @ ${candidate.movementDirectionDeg ?? '--'}°` : 'Pending 2nd scan'}
            </div>
          </div>
        </div>

        <div className="bg-slate-900/70 border border-slate-800 rounded p-2.5 space-y-1 font-mono text-[11px]">
          <div className="text-[10px] font-bold text-cyan-300 uppercase mb-1">Atmospheric &amp; Environmental Evidence</div>
          <div className="flex justify-between">
            <span className="text-slate-400">Estimated MSLP:</span>
            <span>{candidate.estimatedPressureHpa != null ? `${Math.round(candidate.estimatedPressureHpa)} hPa` : 'N/A'}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-slate-400">Est. Low-Level Wind:</span>
            <span>{candidate.estimatedWindKmh != null ? `${Math.round(candidate.estimatedWindKmh)} km/h` : 'N/A'}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-slate-400">850 hPa Cyclonic Vorticity:</span>
            <span>{ev.cyclonicVorticity850_1e5 != null ? `${ev.cyclonicVorticity850_1e5} ×10⁻⁵ s⁻¹` : 'Pending'}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-slate-400">Vertical Wind Shear:</span>
            <span>{candidate.verticalWindShearKts != null ? `${candidate.verticalWindShearKts} kt` : 'N/A'}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-slate-400">850 hPa Humidity / SST:</span>
            <span>
              {candidate.rh850Pct != null ? `${Math.round(candidate.rh850Pct)}%` : 'N/A'} /{' '}
              {candidate.sstC != null ? `${Number(candidate.sstC).toFixed(1)}°C` : 'N/A'}
            </span>
          </div>
          <div className="flex justify-between">
            <span className="text-slate-400">Closed 850 hPa Circulation:</span>
            <span>{ev.closedCirculationVerified ? 'Verified (Stencil)' : 'Partial / Seed'}</span>
          </div>
        </div>

        <div className="bg-slate-900/60 border border-slate-800 rounded p-2.5 font-mono text-[10px] space-y-1">
          <div className="flex justify-between">
            <span className="text-slate-400">First Detected:</span>
            <span>{formatTimeUtc(candidate.firstDetectedAt)}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-slate-400">Last Observation:</span>
            <span>{formatTimeUtc(candidate.lastObservedAt)}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-slate-400">Sources:</span>
            <span className="text-right truncate max-w-[200px]">{(candidate.dataSources || []).join(', ')}</span>
          </div>
        </div>

        {history.length > 0 && (
          <div className="bg-slate-900/60 border border-slate-800 rounded p-2.5">
            <div className="text-[10px] font-bold text-slate-300 font-mono uppercase mb-1.5">
              Candidate Tracking History ({history.length})
            </div>
            <div className="space-y-1 max-h-28 overflow-y-auto text-[10px] font-mono">
              {history.map((h, i) => (
                <div key={i} className="flex justify-between border-b border-slate-800/70 pb-0.5">
                  <span className="text-slate-400">{formatTimeUtc(h.timestamp)}</span>
                  <span>{formatCoords(h.latitude, h.longitude)}</span>
                  <span className="text-cyan-300">{Math.round((h.confidence || 0) * 100)}%</span>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>

      <div className="p-3 border-t border-slate-800 bg-slate-900/80">
        <button
          type="button"
          onClick={() => onFocus && onFocus(candidate)}
          className="w-full py-2 rounded-lg bg-cyan-600 hover:bg-cyan-500 text-white font-bold text-xs cursor-pointer transition-colors"
        >
          Center Map on Candidate
        </button>
      </div>
    </aside>
  );
};

export default AiCandidateRightDrawer;
