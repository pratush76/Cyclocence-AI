"""
Cyclone Service managing active tropical storm systems, real-time positions, and official tracks.

Integrates real-time official warning center feeds:
- IMD (India Meteorological Department)
- NOAA NHC (National Hurricane Center)
- JTWC (Joint Typhoon Warning Center)

NO FAKE/DEMO COORDINATES. If no cyclone is active in a queried basin, returns None or empty tracks.
"""

from __future__ import annotations

import logging
from typing import List, Optional

from app.schemas.cyclone import (
    ActiveCyclonesResponse,
    Cyclone,
    CycloneTrack,
    IntensityCategorySummary,
    IntensitySummaryResponse,
)
from app.services.official_sources import (
    DISPLAY_INTENSITY_BANDS,
    WIND_NORMALIZATION_POLICY,
    enrich_cyclone_intensity,
    get_all_active_official_cyclones,
    get_official_cyclone_by_id,
    get_official_cyclone_track,
)

logger = logging.getLogger("cyclone_api.cyclone_service")

_ALLOWED_INTENSITY_FILTERS = {"STY", "TY", "STS", "TS", "TD", "UNKNOWN", "ALL"}


class CycloneService:
    """Service providing real-time official warning-center cyclone telemetry."""

    async def get_current_cyclone(self, cyclone_id: Optional[str] = None) -> Optional[Cyclone]:
        """
        Retrieve current active cyclone telemetry from official feeds.
        Returns None when no tropical cyclone is currently active.
        """
        if cyclone_id and cyclone_id.lower() != "none":
            return await get_official_cyclone_by_id(cyclone_id)

        # Retrieve all active cyclones across monitored basins
        res = await get_all_active_official_cyclones()
        cyclones = res.get("cyclones", [])

        if cyclones:
            # Prioritize North Indian Ocean storms if present, else primary active storm
            for cyc in cyclones:
                if "INDIAN" in cyc.basin.upper():
                    return cyc
            return cyclones[0]

        return None

    async def get_active_cyclones(
        self,
        intensity: Optional[str] = None,
        basin: Optional[str] = None,
    ) -> ActiveCyclonesResponse:
        """
        Retrieve active cyclone systems, developing disturbances, and provider statuses
        currently monitored across global warning centers, optionally filtered by normalized intensity or basin.
        """
        res = await get_all_active_official_cyclones()
        is_avail = bool(res.get("available", False))
        disturbances = res.get("disturbances", [])
        all_cyclones = [enrich_cyclone_intensity(c) for c in res.get("cyclones", [])]

        counts: dict = {"STY": 0, "TY": 0, "STS": 0, "TS": 0, "TD": 0, "UNKNOWN": 0}
        for c in all_cyclones:
            code = (c.normalized_category or "UNKNOWN").upper()
            counts[code if code in counts else "UNKNOWN"] += 1

        filtered = list(all_cyclones)
        if intensity and intensity.strip().upper() != "ALL":
            norm_f = intensity.strip().upper()
            filtered = [c for c in filtered if (c.normalized_category or "UNKNOWN").upper() == norm_f]

        if basin and basin.strip().upper() not in ("ALL", "GLOBAL"):
            b_q = basin.strip().lower()
            filtered = [c for c in filtered if b_q in (c.basin or "").lower()]

        return ActiveCyclonesResponse(
            status="OK" if is_avail else "UNAVAILABLE",
            available=is_avail,
            source=res.get("source"),
            updated_at=res.get("updated_at", ""),
            retrieved_at=res.get("retrieved_at") or res.get("updated_at", ""),
            count=len(filtered) if is_avail else None,
            total_active_count=len(all_cyclones) if is_avail else None,
            disturbance_count=len(disturbances),
            intensity_counts=counts if is_avail else {},
            cyclones=filtered if is_avail else [],
            disturbances=disturbances,
            provider_statuses=res.get("provider_statuses", {}),
            error=res.get("error"),
        )

    async def get_intensity_summary(self) -> IntensitySummaryResponse:
        """Return aggregated global live intensity breakdown across all 5 display categories and basins."""
        res = await get_all_active_official_cyclones()
        is_avail = bool(res.get("available", False))
        all_cyclones = [enrich_cyclone_intensity(c) for c in res.get("cyclones", [])] if is_avail else []
        disturbances = res.get("disturbances", [])
        provider_statuses = res.get("provider_statuses", {})

        counts: dict = {"STY": 0, "TY": 0, "STS": 0, "TS": 0, "TD": 0, "UNKNOWN": 0}
        storm_ids_by_cat: dict = {"STY": [], "TY": [], "STS": [], "TS": [], "TD": [], "UNKNOWN": []}
        basin_counts: dict = {}

        for cyc in all_cyclones:
            code = (cyc.normalized_category or "UNKNOWN").upper()
            if code not in counts:
                code = "UNKNOWN"
            counts[code] += 1
            storm_ids_by_cat[code].append(cyc.id)
            bname = cyc.basin or "Global"
            basin_counts[bname] = basin_counts.get(bname, 0) + 1

        categories = [
            IntensityCategorySummary(
                code=band["code"],
                label=band["label"],
                wind_range_label=band["wind_range_label"],
                min_wind_kmh=band["min_wind_kmh"],
                max_wind_kmh=band["max_wind_kmh"],
                color=band["color"],
                count=counts[band["code"]],
                storm_ids=storm_ids_by_cat[band["code"]],
            )
            for band in DISPLAY_INTENSITY_BANDS
        ]

        issue_times = [
            p.advisory_issue_time
            for p in provider_statuses.values()
            if getattr(p, "advisory_issue_time", None)
        ]
        latest_provider_update = max(issue_times) if issue_times else res.get("updated_at")

        return IntensitySummaryResponse(
            status="OK" if is_avail else "UNAVAILABLE",
            available=is_avail,
            updated_at=res.get("updated_at", ""),
            retrieved_at=res.get("retrieved_at") or res.get("updated_at", ""),
            latest_provider_update=latest_provider_update,
            total_active_cyclones=len(all_cyclones),
            disturbance_count=len(disturbances),
            unknown_intensity_count=counts["UNKNOWN"],
            counts_by_intensity=counts,
            categories=categories,
            basin_counts=basin_counts,
            provider_statuses=provider_statuses,
            wind_normalization_policy=WIND_NORMALIZATION_POLICY,
        )

    async def get_cyclone_track(self, cyclone_id: Optional[str] = None) -> CycloneTrack:
        """
        Retrieve chronological past observations and official projected forecast track.
        Returns empty tracks when no active cyclone is monitored.
        """
        if not cyclone_id or cyclone_id.lower() == "none":
            curr = await self.get_current_cyclone()
            if curr:
                cyclone_id = curr.id
            else:
                return CycloneTrack(
                    cyclone_id="none",
                    past_track=[],
                    forecast_track=[],
                    cone=[],
                    source="Official Warning Center (No active storm)",
                )

        return await get_official_cyclone_track(cyclone_id)


# Global singleton instance
cyclone_service = CycloneService()
