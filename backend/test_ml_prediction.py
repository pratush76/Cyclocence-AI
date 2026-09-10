"""
Comprehensive test suite for Real ML Cyclone Prediction System and Evaluation Metrics.
"""

import math
import unittest
from unittest.mock import MagicMock, patch

from app.ml.metrics import haversine_distance, evaluate_forecast_horizons
from app.ml.prediction_service import PredictionService, TARGET_HORIZONS
from app.schemas.cyclone import CyclonePredictionResponse


class TestMLCyclonePrediction(unittest.TestCase):

    def setUp(self):
        self.service = PredictionService()

    def test_haversine_distance_accuracy(self):
        """Test great-circle distance calculation between known geographic milestones."""
        # Distance between BAKKHALI (21.57°N, 88.26°E) and PURI (19.81°N, 85.83°E) ~ 320 km
        dist = haversine_distance(21.57, 88.26, 19.81, 85.83)
        self.assertGreater(dist, 300.0)
        self.assertLess(dist, 350.0)

        # Same point distance should be 0.0
        self.assertEqual(haversine_distance(16.5, 88.0, 16.5, 88.0), 0.0)

    def test_evaluate_forecast_horizons(self):
        """Verify multi-horizon evaluation calculates mean, median, and RMSE great-circle distance in km."""
        true_traj = [
            {
                "6h": (16.0, 87.5),
                "12h": (16.8, 87.0),
                "24h": (18.2, 86.2),
                "48h": (20.5, 85.5),
                "72h": (22.8, 86.0),
            }
        ]
        # Simulated prediction points with small deviations
        pred_traj = [
            {
                "6h": (16.1, 87.6),   # ~15 km error
                "12h": (17.0, 87.2),  # ~30 km error
                "24h": (18.6, 86.5),  # ~55 km error
                "48h": (21.2, 85.9),  # ~88 km error
                "72h": (23.8, 86.6),  # ~125 km error
            }
        ]

        metrics = evaluate_forecast_horizons(true_traj, pred_traj)
        
        for h in TARGET_HORIZONS:
            self.assertIn(h, metrics)
            self.assertIn("mean_error_km", metrics[h])
            self.assertIn("rmse_km", metrics[h])
            self.assertGreater(metrics[h]["mean_error_km"], 0.0)

        # Ensure error increases with longer forecast horizons (standard meteorological physical reality)
        self.assertLess(metrics["6h"]["mean_error_km"], metrics["12h"]["mean_error_km"])
        self.assertLess(metrics["12h"]["mean_error_km"], metrics["24h"]["mean_error_km"])
        self.assertLess(metrics["24h"]["mean_error_km"], metrics["48h"]["mean_error_km"])
        self.assertLess(metrics["48h"]["mean_error_km"], metrics["72h"]["mean_error_km"])

    def test_no_trained_model_returns_honest_untrained_state(self):
        """Verify that when no model checkpoint is saved, honest untrained state is returned with ZERO fake predictions."""
        with patch.object(PredictionService, "is_model_available", False):
            resp = self.service.get_prediction(cyclone_id="amphan-01")
            self.assertFalse(resp.available)
            self.assertEqual(resp.reason, "AI model not trained")
            self.assertEqual(resp.predictions, [])

    def test_model_inference_with_trained_pipeline(self):
        """Verify multi-horizon output structure (6h, 12h, 24h, 48h, 72h) when a real model pipeline is loaded."""
        mock_model = MagicMock()
        # Mock predict returns 5 horizon points
        mock_model.predict.return_value = [
            [16.2, 87.4],  # 6h
            [17.0, 86.8],  # 12h
            [18.5, 86.0],  # 24h
            [20.8, 85.4],  # 48h
            [23.1, 86.2],  # 72h
        ]

        sample_history = [
            {"latitude": 15.0, "longitude": 88.5, "wind_speed": 90.0, "pressure": 995.0},
            {"latitude": 15.5, "longitude": 88.0, "wind_speed": 110.0, "pressure": 988.0},
        ]

        with patch.object(PredictionService, "is_model_available", True):
            with patch.object(PredictionService, "load_model", return_value=True):
                self.service._is_loaded = True
                self.service._model_instance = mock_model

                resp = self.service.get_prediction(cyclone_id="amphan-01", historical_observations=sample_history)
                
                self.assertTrue(resp.available)
                self.assertIsNone(resp.reason)
                self.assertEqual(len(resp.predictions), 5)
                
                # Verify horizons
                horizons_returned = [p.timestamp.split()[0] for p in resp.predictions]
                self.assertEqual(horizons_returned, ["+6h", "+12h", "+24h", "+48h", "+72h"])
                
                # Check coordinates
                self.assertEqual(resp.predictions[0].latitude, 16.2)
                self.assertEqual(resp.predictions[0].longitude, 87.4)
                self.assertEqual(resp.predictions[4].latitude, 23.1)
                self.assertEqual(resp.predictions[4].longitude, 86.2)


if __name__ == "__main__":
    unittest.main()
