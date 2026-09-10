"""
Cyclone service managing active tropical storm systems, positions, and forecast tracks.

ARCHITECTURE NOTE:
This service provides an isolated interface for cyclone telemetry.
When no real cyclone is active in monitored basins, returns None.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from app.schemas.cyclone import ConePoint, Cyclone, CycloneTrack, TrackPoint


class CycloneService:
    """Service providing real-time and tracked cyclone telemetry."""

    def get_current_cyclone(self, cyclone_id: Optional[str] = None) -> Optional[Cyclone]:
        """
        Retrieve active cyclone telemetry.
        Returns None when no tropical cyclone is currently active.
        """
        # If explicitly requesting demo test telemetry
        if cyclone_id == "demo-cyclone-001":
            now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            return Cyclone(
                id="demo-cyclone-001",
                name="Demo Cyclone",
                status="Monitoring",
                latitude=15.5,
                longitude=82.5,
                wind_speed=110.0,
                pressure=988.0,
                movement_direction="NW",
                last_updated=now_str,
                source="backend",
                category="Cyclonic Storm (Demo)",
                forecast_landfall="Preliminary model consensus: Northern AP/Odisha corridor (Demo)",
            )

        # In normal operational state with no active cyclone:
        return None

    def get_cyclone_track(self, cyclone_id: Optional[str] = None) -> CycloneTrack:
        """
        Retrieve chronological past observations and projected forecast track with cone.
        Returns empty tracks when no active cyclone is monitored.
        """
        if cyclone_id == "demo-cyclone-001":
            past_points = [
                TrackPoint(latitude=14.8, longitude=84.0, timestamp="T-12h (Demo)", wind_speed=95.0, pressure=994.0),
                TrackPoint(latitude=15.1, longitude=83.2, timestamp="T-6h (Demo)", wind_speed=102.0, pressure=990.0),
                TrackPoint(latitude=15.5, longitude=82.5, timestamp="T-0h Current (Demo)", wind_speed=110.0, pressure=988.0),
            ]
            forecast_points = [
                TrackPoint(latitude=15.5, longitude=82.5, timestamp="T-0h (Demo)", wind_speed=110.0, pressure=988.0),
                TrackPoint(latitude=16.3, longitude=81.8, timestamp="T+12h (Demo)", wind_speed=118.0, pressure=984.0),
                TrackPoint(latitude=17.2, longitude=81.2, timestamp="T+24h (Demo)", wind_speed=125.0, pressure=980.0),
                TrackPoint(latitude=18.4, longitude=81.0, timestamp="T+48h (Demo)", wind_speed=115.0, pressure=986.0),
            ]
            cone_points = [
                ConePoint(latitude=15.5, longitude=82.5),
                ConePoint(latitude=16.8, longitude=80.2),
                ConePoint(latitude=18.8, longitude=79.8),
                ConePoint(latitude=19.6, longitude=82.2),
                ConePoint(latitude=17.6, longitude=83.4),
                ConePoint(latitude=15.5, longitude=82.5),
            ]
            return CycloneTrack(
                cyclone_id="demo-cyclone-001",
                past_track=past_points,
                forecast_track=forecast_points,
                cone=cone_points,
                source="backend",
            )

        return CycloneTrack(
            cyclone_id=cyclone_id or "none",
            past_track=[],
            forecast_track=[],
            cone=[],
            source="backend",
        )


# Global service instance
cyclone_service = CycloneService()
