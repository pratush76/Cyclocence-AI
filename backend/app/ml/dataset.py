"""
Dataset specification and ingestion pipeline for real historical cyclone observations.
Works with standard Best Track formats (IMD / IBTrACS / RSMC New Delhi).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
import numpy as np

logger = logging.getLogger("cyclone_api.ml")

# Standard 6-hourly milestone steps
HORIZON_STEPS = {
    "6h": 1,
    "12h": 2,
    "24h": 4,
    "48h": 8,
    "72h": 12,
}


@dataclass
class CycloneObservation:
    """A single genuine historical observation point."""
    timestamp: datetime
    latitude: float
    longitude: float
    wind_speed_kmh: float
    pressure_hpa: float
    movement_direction_deg: Optional[float] = None
    movement_speed_kmh: Optional[float] = None


@dataclass
class CycloneTrackSequence:
    """A chronological sequence of genuine historical cyclone observations."""
    cyclone_id: str
    name: str
    basin: str
    year: int
    observations: List[CycloneObservation]


def extract_training_samples(
    tracks: List[CycloneTrackSequence],
    seq_len: int = 4,  # Use last 4 steps (24 hours of history)
    horizons: Optional[Dict[str, int]] = None,
) -> Tuple[np.ndarray, Dict[str, np.ndarray]]:
    """
    Extract sliding window feature sequences and multi-horizon target coordinates
    from chronological cyclone tracks.
    
    Features per step:
      [latitude, longitude, wind_speed, pressure, movement_speed, movement_dir_sin, movement_dir_cos]
    
    Targets per horizon:
      [future_latitude, future_longitude]
    """
    target_horizons = horizons or HORIZON_STEPS
    max_horizon_step = max(target_horizons.values())

    features_list: List[np.ndarray] = []
    targets_dict: Dict[str, List[Tuple[float, float]]] = {h: [] for h in target_horizons}

    for track in tracks:
        obs = track.observations
        if len(obs) < seq_len + max_horizon_step:
            continue

        for i in range(seq_len - 1, len(obs) - max_horizon_step):
            # Input window: observations from (i - seq_len + 1) to i
            window = obs[i - seq_len + 1 : i + 1]
            feat_window = []

            for o in window:
                dir_rad = np.radians(o.movement_direction_deg or 0.0)
                feat_window.append([
                    o.latitude,
                    o.longitude,
                    o.wind_speed_kmh,
                    o.pressure_hpa,
                    o.movement_speed_kmh or 0.0,
                    np.sin(dir_rad),
                    np.cos(dir_rad),
                ])

            features_list.append(np.array(feat_window, dtype=np.float32))

            # Target future points for each horizon
            for h_name, h_step in target_horizons.items():
                target_obs = obs[i + h_step]
                targets_dict[h_name].append((target_obs.latitude, target_obs.longitude))

    if not features_list:
        return np.empty((0, seq_len, 7), dtype=np.float32), {h: np.empty((0, 2), dtype=np.float32) for h in target_horizons}

    X = np.array(features_list, dtype=np.float32)
    y = {h: np.array(targets_dict[h], dtype=np.float32) for h in target_horizons}

    return X, y
