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

from app.schemas.cyclone import ActiveCyclonesResponse, Cyclone, CycloneTrack
from app.services.official_sources import (
    get_all_active_official_cyclones,
    get_official_cyclone_by_id,
    get_official_cyclone_track,
)

logger = logging.getLogger("cyclone_api.cyclone_service")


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

    async def get_active_cyclones(self) -> ActiveCyclonesResponse:
        """
        Retrieve all active cyclone systems currently monitored across official warning centers.
        """
        res = await get_all_active_official_cyclones()
        is_avail = bool(res.get("available", False))
        return ActiveCyclonesResponse(
            status="OK" if is_avail else "UNAVAILABLE",
            available=is_avail,
            source=res.get("source"),
            updated_at=res.get("updated_at", ""),
            count=res.get("count"),
            cyclones=res.get("cyclones", []),
            error=res.get("error"),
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
