"""
Geographic evaluation metrics for tropical cyclone trajectory forecasting.
Uses Great-Circle Distance (Haversine formula) to measure track prediction error in kilometers.
"""

from __future__ import annotations

import math
from typing import Dict, List, Optional, Tuple, Union
import numpy as np

EARTH_RADIUS_KM = 6371.0088


def haversine_distance(
    lat1: float,
    lon1: float,
    lat2: float,
    lon2: float,
) -> float:
    """
    Calculate the great-circle distance between two points on the Earth's surface
    using the Haversine formula.
    
    Returns distance in kilometers.
    """
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)

    a = (
        math.sin(delta_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))

    return EARTH_RADIUS_KM * c


def batch_haversine_distance(
    y_true_lat: np.ndarray,
    y_true_lon: np.ndarray,
    y_pred_lat: np.ndarray,
    y_pred_lon: np.ndarray,
) -> np.ndarray:
    """
    Vectorized great-circle distance computation for arrays of geographic coordinates.
    """
    phi1 = np.radians(y_true_lat)
    phi2 = np.radians(y_pred_lat)
    delta_phi = np.radians(y_pred_lat - y_true_lat)
    delta_lambda = np.radians(y_pred_lon - y_true_lon)

    a = (
        np.sin(delta_phi / 2.0) ** 2
        + np.cos(phi1) * np.cos(phi2) * np.sin(delta_lambda / 2.0) ** 2
    )
    c = 2.0 * np.arctan2(np.sqrt(a), np.sqrt(1.0 - a))

    return EARTH_RADIUS_KM * c


def evaluate_forecast_horizons(
    true_trajectories: List[Dict[str, Tuple[float, float]]],
    pred_trajectories: List[Dict[str, Tuple[float, float]]],
    horizons: Optional[List[str]] = None,
) -> Dict[str, Dict[str, float]]:
    """
    Calculate mean, median, min, max, and RMSE great-circle distance error (km)
    for standard forecast horizons: 6h, 12h, 24h, 48h, 72h.
    
    Args:
        true_trajectories: List of dicts mapping horizon -> (lat, lon) ground truth
        pred_trajectories: List of dicts mapping horizon -> (lat, lon) model predictions
        horizons: List of horizon identifiers (default: ["6h", "12h", "24h", "48h", "72h"])
    
    Returns:
        Dictionary mapping each horizon to its statistical error metrics in km.
    """
    target_horizons = horizons or ["6h", "12h", "24h", "48h", "72h"]
    results: Dict[str, Dict[str, float]] = {}

    for horizon in target_horizons:
        errors: List[float] = []
        for true_traj, pred_traj in zip(true_trajectories, pred_trajectories):
            if horizon in true_traj and horizon in pred_traj:
                true_lat, true_lon = true_traj[horizon]
                pred_lat, pred_lon = pred_traj[horizon]
                
                # Check valid coordinates
                if (
                    true_lat is not None and true_lon is not None and
                    pred_lat is not None and pred_lon is not None and
                    not math.isnan(true_lat) and not math.isnan(true_lon) and
                    not math.isnan(pred_lat) and not math.isnan(pred_lon)
                ):
                    dist_km = haversine_distance(true_lat, true_lon, pred_lat, pred_lon)
                    errors.append(dist_km)

        if errors:
            arr = np.array(errors)
            results[horizon] = {
                "count": len(errors),
                "mean_error_km": round(float(np.mean(arr)), 2),
                "median_error_km": round(float(np.median(arr)), 2),
                "std_error_km": round(float(np.std(arr)), 2),
                "rmse_km": round(float(np.sqrt(np.mean(arr ** 2))), 2),
                "min_error_km": round(float(np.min(arr)), 2),
                "max_error_km": round(float(np.max(arr)), 2),
            }
        else:
            results[horizon] = {
                "count": 0,
                "mean_error_km": 0.0,
                "median_error_km": 0.0,
                "std_error_km": 0.0,
                "rmse_km": 0.0,
                "min_error_km": 0.0,
                "max_error_km": 0.0,
            }

    return results
