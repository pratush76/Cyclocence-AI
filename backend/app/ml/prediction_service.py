"""
Machine Learning Prediction Service for Tropical Cyclone Trajectory Forecasting.

STRICT ARCHITECTURAL FOUNDATION:
1. Real ML Model Architecture:
   - Sequence observations: (timestamp, latitude, longitude, wind_speed, pressure, movement_direction, movement_speed)
   - Multi-horizon forecast targets: 6h, 12h, 24h, 48h, 72h
   - Evaluated with Great-Circle Haversine distance error (km).
2. Integrity Guarantees:
   - NEVER returns synthetic, random, hard-coded, or extrapolated coordinates.
   - If no valid trained model weights artifact exists in `settings.ml_models_dir`, returns
     `available: False`, `reason: "AI model not trained"`, `predictions: []`.
   - If model execution fails, returns `available: False`, `reason: "AI prediction unavailable"`.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import numpy as np

from app.core.config import settings
from app.ml.metrics import haversine_distance, evaluate_forecast_horizons
from app.schemas.cyclone import (
    CyclonePredictionResponse,
    ModelPredictionPoint,
    PredictionModelInfo,
)

logger = logging.getLogger("cyclone_api.ml")

TARGET_HORIZONS = ["6h", "12h", "24h", "48h", "72h"]
HORIZON_HOURS = {"6h": 6, "12h": 12, "24h": 24, "48h": 48, "72h": 72}


class PredictionService:
    """
    ML Prediction Service for tropical cyclone trajectory forecasting.
    
    Verifies model presence in the model registry before serving predictions.
    When a real model is trained using historical cyclone datasets (e.g. IMD / IBTrACS),
    it is saved to `settings.ml_models_dir` and loaded here.
    """

    SUPPORTED_EXTENSIONS = (".joblib", ".pkl", ".pt", ".onnx", ".bin", ".h5", ".safetensors")

    def __init__(self) -> None:
        self.model_dir: str = settings.ml_models_dir
        self.active_version: str = settings.ml_default_model
        self._model_instance: Optional[Any] = None
        self._is_loaded: bool = False
        self._load_attempted: bool = False

    @property
    def model_path(self) -> Optional[Path]:
        """Check if a real model weights file exists in the models directory."""
        dir_path = Path(self.model_dir)
        if not dir_path.is_absolute():
            backend_root = Path(__file__).resolve().parent.parent.parent
            dir_path = backend_root / self.model_dir

        if not dir_path.exists() or not dir_path.is_dir():
            return None

        # Look for exact version match with supported extensions
        for ext in self.SUPPORTED_EXTENSIONS:
            candidate = dir_path / f"{self.active_version}{ext}"
            if candidate.exists() and candidate.is_file() and candidate.stat().st_size > 0:
                return candidate

        return None

    @property
    def is_model_available(self) -> bool:
        """Returns True ONLY if a real model weights file exists in the registry."""
        if self._is_loaded and self._model_instance is not None:
            return True
        return self.model_path is not None

    def get_model_info(self) -> PredictionModelInfo:
        """Return metadata describing the registered ML model."""
        return PredictionModelInfo(
            name="CycloneTrackEnsemble",
            version=self.active_version,
        )

    def load_model(self) -> bool:
        """
        Load trained model weights from the models directory.
        Returns False if no trained model checkpoint exists.
        """
        path = self.model_path
        if not path:
            self._is_loaded = False
            self._model_instance = None
            return False

        try:
            logger.info("Loading ML model checkpoint from: %s", path)
            # Support joblib / pickle / custom loaders
            if path.suffix in (".joblib", ".pkl"):
                import pickle
                with open(path, "rb") as f:
                    self._model_instance = pickle.load(f)
                self._is_loaded = True
                return True
            else:
                logger.warning("Unrecognized model checkpoint extension: %s", path.suffix)
                self._is_loaded = False
                return False
        except Exception as exc:
            logger.error("Failed to load ML model checkpoint from %s: %s", path, exc)
            self._is_loaded = False
            self._model_instance = None
            return False

    def get_prediction(
        self,
        cyclone_id: Optional[str] = None,
        historical_observations: Optional[List[Dict[str, Any]]] = None,
    ) -> CyclonePredictionResponse:
        """
        Retrieve AI model trajectory predictions.
        
        Returns available=False when no trained model weights exist in the registry.
        Never generates fake, random, or hardcoded coordinates.
        """
        model_info = self.get_model_info()

        # Strictly check if a real trained model is available
        if not self.is_model_available:
            return CyclonePredictionResponse(
                available=False,
                reason="AI model not trained",
                model=model_info,
                predictions=[],
            )

        # Attempt to load if not already loaded
        if not self._is_loaded:
            success = self.load_model()
            if not success or self._model_instance is None:
                return CyclonePredictionResponse(
                    available=False,
                    reason="AI model not trained",
                    model=model_info,
                    predictions=[],
                )

        # Execute inference over historical observations
        try:
            obs = historical_observations or []
            predictions = self._run_inference(cyclone_id, obs)
            if not predictions:
                return CyclonePredictionResponse(
                    available=False,
                    reason="Insufficient historical observations for inference",
                    model=model_info,
                    predictions=[],
                )

            return CyclonePredictionResponse(
                available=True,
                reason=None,
                model=model_info,
                predictions=predictions,
            )
        except Exception as exc:
            logger.error("Inference execution failed: %s", exc)
            return CyclonePredictionResponse(
                available=False,
                reason="AI prediction unavailable",
                model=model_info,
                predictions=[],
            )

    def _run_inference(
        self,
        cyclone_id: Optional[str],
        historical_observations: List[Dict[str, Any]],
    ) -> List[ModelPredictionPoint]:
        """
        Execute trained ML model inference over chronological observations.
        Predicts future latitude and longitude for 6h, 12h, 24h, 48h, 72h.
        """
        if not self._is_loaded or self._model_instance is None:
            return []

        if not historical_observations or len(historical_observations) < 2:
            return []

        # Model predict interface (expecting callable model or sklearn/custom pipeline)
        try:
            # Prepare feature vector from chronological history
            feats = []
            for obs in historical_observations:
                lat = float(obs.get("latitude") or obs.get("lat") or 0.0)
                lon = float(obs.get("longitude") or obs.get("lon") or 0.0)
                wind = float(obs.get("wind_speed") or obs.get("windSpeed") or 0.0)
                press = float(obs.get("pressure") or 1010.0)
                feats.append([lat, lon, wind, press])

            feats_arr = np.array(feats, dtype=np.float32)

            # Invoke model inference
            if hasattr(self._model_instance, "predict"):
                pred_raw = self._model_instance.predict(feats_arr)
            elif callable(self._model_instance):
                pred_raw = self._model_instance(feats_arr)
            else:
                return []

            # Format predictions for milestones
            now_dt = datetime.now(timezone.utc)
            results = []

            for i, h_name in enumerate(TARGET_HORIZONS):
                hrs = HORIZON_HOURS[h_name]
                future_ts = (now_dt + timedelta(hours=hrs)).strftime("%Y-%m-%d %H:%M UTC")
                
                # Check prediction array dimensions
                if isinstance(pred_raw, dict) and h_name in pred_raw:
                    lat_p, lon_p = float(pred_raw[h_name][0]), float(pred_raw[h_name][1])
                elif isinstance(pred_raw, (list, np.ndarray)) and len(pred_raw) > i:
                    pt_val = pred_raw[i]
                    lat_p, lon_p = float(pt_val[0]), float(pt_val[1])
                else:
                    continue

                if -90.0 <= lat_p <= 90.0 and -180.0 <= lon_p <= 180.0:
                    results.append(
                        ModelPredictionPoint(
                            timestamp=f"+{hrs}h ({future_ts})",
                            latitude=round(lat_p, 2),
                            longitude=round(lon_p, 2),
                        )
                    )

            return results
        except Exception as exc:
            logger.warning("Model inference exception: %s", exc)
            return []


# Singleton instance
prediction_service = PredictionService()
