"""
Scheduled Cyclone Provider Polling & Synoptic Historical Backfill Service (Phases 6.3 & 6.4).

Runs independent asyncio background tasks during FastAPI lifespan:
- NOAA NHC (600s)
- US Navy JTWC (900s)
- IMD RSMC New Delhi (900s)
- JMA RSMC Tokyo (900s)
- GDACS + CIRA Supplementary Consensus (1800s)
- Australian BoM / MFR La Réunion / RSMC Nadi availability probe (3600s; never hammers 403/unavailable sites)
- Historical Track Backfill (startup + 6-hourly synoptic alignment, idempotent & resumable)

Guarantees:
- Prevents duplicate scheduler instances
- Prevents overlapping executions of the same provider job via per-job asyncio.Lock
- Isolates provider failures with bounded exponential backoff
- Shuts down gracefully when FastAPI closes
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from app.core.config import settings
from app.schemas.cyclone import Cyclone, ProviderStatus
from app.services.official_sources import (
    _invalidate_official_cache,
    backfill_storm_history_from_providers,
    deduplicate_and_filter_cyclones,
    fetch_imd_bundle,
    fetch_jma_bundle,
    fetch_jtwc_bundle,
    fetch_nhc_bundle,
    fetch_supplementary_consensus_bundle,
    probe_regional_rsmc_statuses,
)
from app.services.track_store import track_store

logger = logging.getLogger("cyclone_api.scheduler")


class CyclonePollingScheduler:
    """Manages independent periodic provider ingestion and idempotent historical backfill."""

    def __init__(self) -> None:
        self._running: bool = False
        self._stop_event: Optional[asyncio.Event] = None
        self._tasks: Dict[str, asyncio.Task] = {}
        self._job_locks: Dict[str, asyncio.Lock] = {}
        self._job_failures: Dict[str, int] = {}
        self._latest_bundles: Dict[str, Tuple[List[Cyclone], List[Cyclone]]] = {}
        self._started_at: Optional[str] = None
        self._last_backfill_at: Optional[str] = None
        self._poll_cycles: int = 0
        self._heartbeat_task: Optional[asyncio.Task] = None

    @property
    def is_running(self) -> bool:
        return self._running

    def _get_lock(self, job_name: str) -> asyncio.Lock:
        if job_name not in self._job_locks:
            self._job_locks[job_name] = asyncio.Lock()
        return self._job_locks[job_name]

    async def _sleep_or_stop(self, seconds: float) -> bool:
        """Sleep up to `seconds`, returning True immediately if shutdown was requested."""
        if self._stop_event is None:
            return True
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=max(0.1, seconds))
            return True
        except asyncio.TimeoutError:
            return False

    async def run_provider_once(self, job_name: str) -> bool:
        """
        Execute a single provider poll safely with overlap lock and SQLite persistence.
        Returns True if the provider responded operationally; False on transient/provider errors.
        """
        lock = self._get_lock(job_name)
        if lock.locked():
            logger.debug("Skipping overlapping execution of polling job '%s'", job_name)
            return False

        async with lock:
            attempt_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
            try:
                if job_name == "nhc":
                    cycs, dists, pstatus = await fetch_nhc_bundle()
                    await self._handle_bundle_result(job_name, cycs, dists, pstatus, attempt_iso)
                    return pstatus.status.startswith("operational")

                if job_name == "jtwc":
                    cycs, dists, pstatus = await fetch_jtwc_bundle()
                    await self._handle_bundle_result(job_name, cycs, dists, pstatus, attempt_iso)
                    return pstatus.status.startswith("operational")

                if job_name == "imd":
                    cycs, dists, pstatus = await fetch_imd_bundle()
                    await self._handle_bundle_result(job_name, cycs, dists, pstatus, attempt_iso)
                    return pstatus.status.startswith("operational")

                if job_name == "jma":
                    cycs, dists, pstatus = await fetch_jma_bundle()
                    await self._handle_bundle_result(job_name, cycs, dists, pstatus, attempt_iso)
                    return pstatus.status.startswith("operational")

                if job_name == "supplementary":
                    gdacs_cycs, _cira, statuses = await fetch_supplementary_consensus_bundle()
                    self._latest_bundles[job_name] = (gdacs_cycs, [])
                    for pstatus in statuses.values():
                        ok = pstatus.status.startswith("operational")
                        await track_store.record_provider_poll(
                            pstatus,
                            attempted_at=attempt_iso,
                            succeeded=ok,
                            error_msg=None if ok else pstatus.detail,
                        )
                    return True

                if job_name == "regional_probe":
                    statuses = await probe_regional_rsmc_statuses()
                    for pstatus in statuses.values():
                        # Blocked/unavailable regional RSMCs are expected; record attempted telemetry cleanly
                        await track_store.record_provider_poll(
                            pstatus,
                            attempted_at=attempt_iso,
                            succeeded=False,
                            error_msg=pstatus.detail,
                        )
                    return True

                if job_name == "backfill":
                    await self.run_historical_backfill()
                    return True

                if job_name == "ai_vortex_scan":
                    from app.ml.ai_vortex_detector import ai_vortex_detector
                    from app.services.official_sources import get_all_active_official_cyclones

                    inv = await get_all_active_official_cyclones()
                    res = await ai_vortex_detector.scan_global_vortices(official_inventory=inv)
                    return bool(res.get("available"))

            except Exception as exc:
                failures = self._job_failures.get(job_name, 0) + 1
                self._job_failures[job_name] = failures
                logger.warning("Scheduler job '%s' raised exception (failure #%d): %s", job_name, failures, exc)
                await track_store.record_provider_poll(
                    ProviderStatus(
                        provider=job_name.upper(),
                        status="unavailable",
                        retrieved_at=attempt_iso,
                        detail=str(exc),
                    ),
                    attempted_at=attempt_iso,
                    succeeded=False,
                    error_msg=str(exc),
                )
                return False

        return False

    async def _handle_bundle_result(
        self,
        job_name: str,
        cyclones: List[Cyclone],
        disturbances: List[Cyclone],
        pstatus: ProviderStatus,
        attempt_iso: str,
    ) -> None:
        ok = pstatus.status.startswith("operational")
        if ok:
            self._job_failures[job_name] = 0
            self._poll_cycles += 1
            self._latest_bundles[job_name] = (cyclones, disturbances)
            deduped = deduplicate_and_filter_cyclones(list(cyclones))
            deduped_dist = deduplicate_and_filter_cyclones(list(disturbances))
            await track_store.merge_persisted_past_track(deduped)
            await track_store.upsert_cyclone_inventory(deduped, deduped_dist, retrieved_at=attempt_iso)
            if job_name in ("jtwc", "nhc"):
                agency_name = "US Navy JTWC" if job_name == "jtwc" else "NOAA NHC"
                active_dist_ids = [(d.canonical_id or d.id).upper() for d in deduped_dist]
                await track_store.expire_provider_disturbances(agency_name, active_dist_ids, observed_at=attempt_iso)
            _invalidate_official_cache()
            if settings.phase8_candidate_shadow_enabled and deduped:
                try:
                    from app.ml.phase8_shadow_service import phase8_shadow_service
                    for cyc in deduped:
                        await phase8_shadow_service.run_and_persist_shadow_for_cyclone(cyc)
                    await track_store.verify_pending_shadow_predictions()
                except Exception as sh_exc:
                    logger.debug("Non-blocking shadow telemetry skipped on poll '%s': %s", job_name, sh_exc)
        else:
            self._job_failures[job_name] = self._job_failures.get(job_name, 0) + 1
            if disturbances:
                await track_store.upsert_cyclone_inventory([], disturbances, retrieved_at=attempt_iso)

        await track_store.record_provider_poll(
            pstatus,
            attempted_at=attempt_iso,
            succeeded=ok,
            error_msg=None if ok else pstatus.detail,
        )

    async def run_historical_backfill(self) -> Dict[str, Any]:
        """
        Idempotent historical track recovery across currently tracked cyclones.
        Fetches official best-track KMZs / CIRA archival fixes without fabricating data.
        """
        started_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        recovered_total = 0
        details: List[str] = []

        try:
            current_storms: List[Cyclone] = []
            for cycs, _dists in self._latest_bundles.values():
                current_storms.extend(cycs)
            deduped = deduplicate_and_filter_cyclones(current_storms)

            recovered = await backfill_storm_history_from_providers(deduped)
            if recovered:
                stats = await track_store.upsert_cyclone_inventory(recovered, [], retrieved_at=started_iso)
                recovered_total = int(stats.get("observed_fixes_upserted", 0))
                details.append(f"Backfilled {len(recovered)} storm(s), {recovered_total} fix records")
            else:
                details.append("No additional missing historical fixes discovered")

            completed_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
            self._last_backfill_at = completed_iso
            await track_store.record_backfill_run(
                provider="MULTI_AGENCY_BACKFILL",
                canonical_id=None if len(recovered) != 1 else (recovered[0].canonical_id or recovered[0].id),
                started_at=started_iso,
                completed_at=completed_iso,
                status="OK",
                recovered_fixes=recovered_total,
                detail="; ".join(details),
            )
            return {"status": "OK", "recovered_fixes": recovered_total, "detail": "; ".join(details)}
        except Exception as exc:
            completed_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
            logger.warning("Historical backfill failed cleanly: %s", exc)
            await track_store.record_backfill_run(
                provider="MULTI_AGENCY_BACKFILL",
                canonical_id=None,
                started_at=started_iso,
                completed_at=completed_iso,
                status="PARTIAL_OR_FAILED",
                recovered_fixes=recovered_total,
                detail=str(exc),
            )
            return {"status": "ERROR", "recovered_fixes": recovered_total, "detail": str(exc)}

    async def _job_loop(self, job_name: str, interval_seconds: int, initial_delay_seconds: float) -> None:
        if initial_delay_seconds > 0:
            if await self._sleep_or_stop(initial_delay_seconds):
                return

        while self._running and self._stop_event is not None and not self._stop_event.is_set():
            ok = await self.run_provider_once(job_name)
            failures = self._job_failures.get(job_name, 0)
            if not ok and failures > 0 and job_name not in ("regional_probe", "backfill"):
                # Bounded exponential backoff (60s -> 120s -> 240s ..., capped at provider interval)
                wait_seconds = min(float(interval_seconds), float(60 * (2 ** min(failures - 1, 5))))
            else:
                wait_seconds = float(interval_seconds)

            if await self._sleep_or_stop(wait_seconds):
                break

    async def _publish_heartbeat(self, status: str = "running") -> None:
        try:
            active_jobs = {name: (not t.done()) for name, t in self._tasks.items()}
            await track_store.upsert_worker_heartbeat(
                worker_name="cyclosence_poller",
                started_at=self._started_at,
                status=status,
                active_jobs=active_jobs,
                poll_cycle_count=self._poll_cycles,
            )
        except Exception as exc:
            logger.debug("Non-blocking worker heartbeat write skipped: %s", exc)

    async def _heartbeat_loop(self) -> None:
        interval = max(5, int(settings.worker_heartbeat_interval_seconds))
        while self._running and self._stop_event is not None and not self._stop_event.is_set():
            if await self._sleep_or_stop(float(interval)):
                break
            await self._publish_heartbeat(status="running")

    async def start(self) -> bool:
        """Start scheduled provider polling jobs idempotently. Returns False if disabled or already running."""
        if not settings.polling_enabled:
            logger.info("CyclonePollingScheduler disabled via POLLING_ENABLED=false")
            return False
        if self._running:
            logger.info("CyclonePollingScheduler already running; skipping duplicate start")
            return False

        await track_store.initialize()
        self._stop_event = asyncio.Event()
        self._running = True
        self._started_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()

        job_specs: List[Tuple[str, int, float]] = [
            ("nhc", settings.poll_interval_nhc_seconds, 1.0),
            ("jtwc", settings.poll_interval_jtwc_seconds, 2.0),
            ("imd", settings.poll_interval_imd_seconds, 3.0),
            ("jma", settings.poll_interval_jma_seconds, 4.0),
            ("supplementary", settings.poll_interval_supplementary_seconds, 5.0),
            ("regional_probe", settings.poll_interval_regional_probe_seconds, 6.0),
            ("backfill", settings.synoptic_backfill_interval_seconds, 12.0),
            ("ai_vortex_scan", settings.poll_interval_supplementary_seconds, 20.0),
        ]

        for name, interval, delay in job_specs:
            self._tasks[name] = asyncio.create_task(
                self._job_loop(name, interval, delay),
                name=f"cyclone_poll_{name}",
            )

        await self._publish_heartbeat(status="running")
        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop(), name="cyclone_worker_heartbeat")

        logger.info("CyclonePollingScheduler started with %d background provider tasks", len(self._tasks))
        return True

    async def stop(self) -> None:
        """Gracefully cancel and await all scheduled polling tasks."""
        if not self._running:
            return
        self._running = False
        if self._stop_event is not None:
            self._stop_event.set()

        tasks = list(self._tasks.values())
        if self._heartbeat_task is not None:
            tasks.append(self._heartbeat_task)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        await self._publish_heartbeat(status="stopped")
        self._heartbeat_task = None
        self._tasks.clear()
        self._stop_event = None
        logger.info("CyclonePollingScheduler shut down gracefully")

    def get_scheduler_status(self) -> Dict[str, Any]:
        return {
            "enabled": bool(settings.polling_enabled),
            "running": self._running,
            "startedAt": self._started_at,
            "lastBackfillAt": self._last_backfill_at,
            "activeJobs": {name: (not t.done()) for name, t in self._tasks.items()},
            "intervalsSeconds": {
                "nhc": settings.poll_interval_nhc_seconds,
                "jtwc": settings.poll_interval_jtwc_seconds,
                "imd": settings.poll_interval_imd_seconds,
                "jma": settings.poll_interval_jma_seconds,
                "supplementary": settings.poll_interval_supplementary_seconds,
                "regionalProbe": settings.poll_interval_regional_probe_seconds,
                "synopticBackfill": settings.synoptic_backfill_interval_seconds,
            },
            "consecutiveFailures": dict(self._job_failures),
        }


# Global singleton instance
polling_scheduler = CyclonePollingScheduler()
