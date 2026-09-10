"""
Historical cyclone archive service with search & filter capabilities.
"""

from __future__ import annotations

from typing import List, Optional
from app.schemas.historical import HistoricalCycloneRecord, HistoricalResponse


AMPHAN_ACTUAL = "https://lh3.googleusercontent.com/aida-public/AB6AXuDSXmdVYLCaRLaneGzUnTRUeFREYjFThA2x-l_vzq2GlvP2nXRDPKLsya23357sKUN84IFzq9JmXjIvw4yC2ZJLeiG06LE4uDWN2yZ_4qqK7XFAWKvu2Ztl2eBOGUGzOJwDjHoOxIiYS-XY7mmAMa6hRTa2xpsxiEI9ZspRBuqkzxblQyH09ryb888gojEuMxEGF1DjB_Mc5I6E4Th5clQVdHEMpaIr1-20D3YLTR2Oq3UkJUoEgu5Vbw"
AMPHAN_PREDICTED = "https://lh3.googleusercontent.com/aida-public/AB6AXuDr6hIPmCYyQlED0mth5q_6bAe33rA4kiZ0ggUjVLI6gcXx5VrO1NXi61vj1nmZrTqzvfR4PiyKTz3IHvA9-TVkdOErAKA0idMN0ogtUEnsKC6e2uL9ok2MJAtH6DpqztN8EEGYraNkc5NEGCNydU8MyaJVZEMN26RxTAPr8_cnOyZysOabvbUeCFZ9Oi0tlQ9A5CDyjhaf0jVJ2Z9rjBvwrsAeDv-ZRMT7FP5v8lJRkxVbb3GRB9vn3w"
FANI_ACTUAL = "https://lh3.googleusercontent.com/aida-public/AB6AXuB5GbdjAexCM97rMpj76vgcxIpMtTx_PUvxAnxPzojEefgqBS_2z61u1P9x24yQv5OLAz2Fq_u-T6wfv7hF4mb9iLI-2Gz4hIBWUoaYYoliOq3K4618VBlj8iaW13qqMhAONqOJEAxuI1de2VpJEYNCKccZFtXLZPdp4tXF6QfiaK_bjXKZ4Oec0Yp600ewiPlCYicg1QddmULlylGPQE-DkJh9gjcZPX_TW9rGdWbBeU9qrig0x0IoJw"
FANI_PREDICTED = "https://lh3.googleusercontent.com/aida-public/AB6AXuDoh_KP2pbUsE_AAjzBaBLFIULLcnjEOmap_BX3bxbrePD8Qw4-Vep80r3x3XXFY-PiA-nIV_C3yQBFoX0n9Z0IpUCfV9qTPuCtJCbkQlZcTpN29xuo7eEaJIM6-iAhWOWiOBm7ZRTGxXTHeEydFj7x1cHt9vD_3tnyTuMUnswKyIMsTjusXDmqGXlRnWhPQbHu-Jkb17vCrVWDC91-DMTRQ5oVKcg7pfFs0uqcOvLSTOvojX0WqS0CWw"


class HistoricalService:
    """Service providing access to archived cyclone records and AI verification tracks."""

    def __init__(self) -> None:
        self._records: List[HistoricalCycloneRecord] = [
            HistoricalCycloneRecord(
                id="amphan",
                name="Amphan",
                category_code="SuCS",
                category_name="Super Cyclonic Storm (SuCS)",
                dates="May 16 - 21, 2020 • Bay of Bengal",
                region="Bay of Bengal",
                year=2020,
                max_wind_kmh="240 km/h",
                lowest_pressure_hpa="920 hPa",
                landfall_point="Bakkhali, West Bengal",
                prediction_accuracy_pct="94% Accuracy",
                actual_track_url=AMPHAN_ACTUAL,
                predicted_track_url=AMPHAN_PREDICTED,
                border_primary=True,
            ),
            HistoricalCycloneRecord(
                id="fani",
                name="Fani",
                category_code="ESCS",
                category_name="Extremely Severe (ESCS)",
                dates="April 26 - May 4, 2019 • Bay of Bengal",
                region="Bay of Bengal",
                year=2019,
                max_wind_kmh="215 km/h",
                lowest_pressure_hpa="932 hPa",
                landfall_point="Puri, Odisha",
                prediction_accuracy_pct="91% Accuracy",
                actual_track_url=FANI_ACTUAL,
                predicted_track_url=FANI_PREDICTED,
                border_primary=False,
            ),
        ]

    def get_historical_records(
        self,
        region: Optional[str] = None,
        category: Optional[str] = None,
        year: Optional[int] = None,
    ) -> HistoricalResponse:
        """Filter and return archived storm events."""
        filtered = self._records

        if region and region not in ("All", "All Regions"):
            filtered = [r for r in filtered if r.region.lower() == region.lower()]

        if category and category not in ("All", "All Categories"):
            filtered = [
                r for r in filtered
                if category.lower() in r.category_name.lower() or category.lower() == r.category_code.lower()
            ]

        if year:
            filtered = [r for r in filtered if r.year == year]

        return HistoricalResponse(
            status="ok",
            source="imd_ibtracs_historical_archive",
            total_records=len(filtered),
            records=filtered,
        )


historical_service = HistoricalService()
