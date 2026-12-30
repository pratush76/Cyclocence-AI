"""
Phase 10.13: Global AI Cyclonic Vortex Detection & Candidate Lifecycle Tracker.

Scans global tropical ocean grids using live Open-Meteo GFS/IFS pressure-level + marine SST data,
computes physics-based vorticity/circulation/shear/moisture/SST scores, runs the trained
vortex_detector_v1.joblib classifier, deduplicates and tracks unconfirmed AI candidates across
consecutive scans in an isolated SQLite candidate store, and matches candidates against
authoritative warning-center systems without ever inflating official active cyclone counts.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
import joblib
import numpy as np
import pandas as pd

from app.core.config import settings
from app.ml.train_ai_vortex_detector import DETECTOR_FEATURES, compute_physical_genesis_score
from app.services.official_sources import haversine_distance_km

logger = logging.getLogger("cyclone_api.ai_vortex_detector")

DETECTOR_BUNDLE_PATH = (
    Path(__file__).resolve().parent.parent.parent / "ml_models" / "ai_detector" / "vortex_detector_v1.joblib"
)
DETECTOR_REPORT_PATH = (
    Path(__file__).resolve().parent.parent.parent / "ml_models" / "ai_detector" / "vortex_detector_eval_report.json"
)

# Global tropical ocean genesis scan sectors (lat_min, lat_max, lon_min, lon_max, step_lat, step_lon, basin)
GENESIS_GRID_SECTORS: List[Tuple[float, float, float, float, float, float, str]] = [
    (6.0, 20.0, 56.0, 96.0, 5.0, 6.0, "North Indian Ocean"),
    (-22.0, -7.0, 46.0, 95.0, 5.0, 7.0, "South Indian Ocean"),
    (-22.0, -7.0, 105.0, 145.0, 5.0, 7.0, "Australian Region"),
    (-22.0, -7.0, 148.0, 178.0, 5.0, 7.0, "South Pacific"),
    (-22.0, -7.0, -175.0, -145.0, 5.0, 7.0, "South Pacific"),
    (7.0, 24.0, 114.0, 160.0, 5.0, 7.5, "Western North Pacific"),
    (8.0, 24.0, -130.0, -95.0, 5.0, 7.5, "Eastern North Pacific"),
    (9.0, 24.0, -86.0, -35.0, 5.0, 7.5, "North Atlantic"),
]


def _infer_basin(lat: float, lon: float) -> str:
    if lat >= 0:
        if 45.0 <= lon <= 100.0:
            return "North Indian Ocean"
        if 100.0 < lon <= 180.0:
            return "Western North Pacific"
        if -180.0 <= lon < -140.0:
            return "Central Pacific"
        if -140.0 <= lon < -84.0:
            return "Eastern North Pacific"
        return "North Atlantic"
    else:
        if 30.0 <= lon <= 95.0:
            return "South Indian Ocean"
        if 95.0 < lon <= 145.0:
            return "Australian Region"
        return "South Pacific"


def _bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlon = math.radians(lon2 - lon1)
    y = math.sin(dlon) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dlon)
    return round((math.degrees(math.atan2(y, x)) + 360.0) % 360.0, 1)


def _wind_uv_from_speed_dir(speed_kmh: Optional[float], dir_deg: Optional[float]) -> Tuple[float, float]:
    """Convert meteorological wind speed (km/h) & direction-from (deg) into zonal/meridional m/s."""
    if speed_kmh is None or dir_deg is None:
        return 0.0, 0.0
    spd_ms = float(speed_kmh) / 3.6
    rad = math.radians(float(dir_deg))
    return -spd_ms * math.sin(rad), -spd_ms * math.cos(rad)


def _parse_iso_dt(ts: Optional[str]) -> Optional[datetime]:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def compute_stencil_circulation(
    lat: float,
    north: Dict[str, float],
    south: Dict[str, float],
    east: Dict[str, float],
    west: Dict[str, float],
    delta_deg: float = 2.5,
) -> Tuple[float, bool]:
    """
    Estimate 850 hPa relative vorticity (s^-1) and 4-quadrant cyclonic closed circulation flag
    using central finite differences across N/S/E/W stencil neighbors.
    NH cyclonic: v_E > v_W and u_N < u_S (positive vorticity)
    SH cyclonic: v_E < v_W and u_N > u_S (negative vorticity)
    """
    re_m = 6_371_000.0
    dy = 2.0 * math.radians(delta_deg) * re_m
    dx = max(1e4, 2.0 * math.radians(delta_deg) * re_m * max(0.2, math.cos(math.radians(lat))))

    dv = float(east["v850"]) - float(west["v850"])
    du = float(north["u850"]) - float(south["u850"])
    vort = (dv / dx) - (du / dy)

    hemi = 1.0 if lat >= 0.0 else -1.0
    tangential_checks = 0
    if hemi * float(east["v850"]) > 1.2:
        tangential_checks += 1
    if hemi * float(west["v850"]) < -1.2:
        tangential_checks += 1
    if hemi * float(north["u850"]) < -1.2:
        tangential_checks += 1
    if hemi * float(south["u850"]) > 1.2:
        tangential_checks += 1

    is_closed = (tangential_checks >= 3) and ((hemi * vort * 1e5) >= 1.2)
    return float(vort), bool(is_closed)


class AIVortexDetectorService:
    """Service managing trained AI vortex classifier, live global atmospheric scans, and candidate tracking."""

    def __init__(self, bundle_path: Optional[Path] = None, report_path: Optional[Path] = None) -> None:
        self._bundle_path = Path(bundle_path) if bundle_path is not None else DETECTOR_BUNDLE_PATH
        self._report_path = Path(report_path) if report_path is not None else DETECTOR_REPORT_PATH
        self._bundle: Optional[Dict[str, Any]] = None
        self._loaded = False
        self._load_error: Optional[str] = None
        self._last_scan_result: Optional[Dict[str, Any]] = None

    def load_model(self) -> bool:
        if self._loaded and self._bundle is not None:
            return True
        if not self._bundle_path.exists():
            self._load_error = f"AI vortex detector artifact missing: {self._bundle_path}"
            return False
        try:
            self._bundle = joblib.load(self._bundle_path)
            self._loaded = True
            self._load_error = None
            return True
        except Exception as exc:
            self._load_error = str(exc)
            self._loaded = False
            return False

    def get_evaluation_report(self) -> Dict[str, Any]:
        if self._report_path.exists():
            try:
                return json.loads(self._report_path.read_text(encoding="utf-8"))
            except Exception as exc:
                return {"available": False, "error": str(exc)}
        return {"available": False, "error": "Evaluation report not generated yet."}

    def score_atmospheric_candidates(self, points: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Score atmospheric candidate records with BOTH physical genesis baseline and calibrated ML model."""
        if not points:
            return []
        self.load_model()

        rows = []
        for p in points:
            lat = float(p["latitude"])
            hemi = 1.0 if lat >= 0.0 else -1.0
            mslp = float(p.get("mslp_hpa") or 1012.0)
            u850 = float(p.get("u850_ms") or 0.0)
            v850 = float(p.get("v850_ms") or 0.0)
            u500 = float(p.get("u500_ms") or 0.0)
            v500 = float(p.get("v500_ms") or 0.0)
            vort_s1 = float(p.get("vorticity_850_s1") or 0.0)
            shear_kts = p.get("vertical_wind_shear_kts")
            if shear_kts is None:
                shear_kts = math.hypot(u500 - u850, v500 - v850) * 1.94384
            z850 = float(p.get("z850_m") or 1500.0)
            z500 = float(p.get("z500_m") or 5850.0)
            closed_flag = bool(p.get("circulation_closed", False))
            cyc_vort_1e5 = vort_s1 * 1e5 * hemi
            mslp_def = max(0.0, 1012.0 - mslp)
            closed_proxy = min(1.5, max(0.0, (0.45 * cyc_vort_1e5) + (0.08 * mslp_def) + (0.35 if closed_flag else 0.0)))

            rows.append(
                {
                    "abs_latitude": abs(lat),
                    "lat_signed": lat,
                    "mslp_hpa": mslp,
                    "mslp_deficit_hpa": mslp_def,
                    "cyclonic_vorticity_850_1e5": cyc_vort_1e5,
                    "wind_850_ms": math.hypot(u850, v850),
                    "vertical_wind_shear_kts": float(shear_kts),
                    "rh850_pct": float(p.get("rh850_pct") if p.get("rh850_pct") is not None else 70.0),
                    "sst_c": float(p.get("sst_c") if p.get("sst_c") is not None else 27.5),
                    "t850_c": float(p.get("t850_c") if p.get("t850_c") is not None else 18.0),
                    "z850_m": z850,
                    "z500_m": z500,
                    "thickness_850_500_m": z500 - z850,
                    "u850_ms": u850,
                    "v850_ms": v850,
                    "u500_ms": u500,
                    "v500_ms": v500,
                    "shear_u_ms": u500 - u850,
                    "shear_v_ms": v500 - v850,
                    "closed_circulation_proxy": closed_proxy,
                }
            )

        df = pd.DataFrame(rows)
        phys_scores = compute_physical_genesis_score(df)

        if self._loaded and self._bundle is not None:
            clf = self._bundle["classifier"]
            feats = self._bundle["features"]
            ml_probs = clf.predict_proba(df[feats])[:, 1]
            rec_th = float(self._bundle.get("recommended_threshold", 0.55))
        else:
            ml_probs = phys_scores
            rec_th = 0.55

        scored: List[Dict[str, Any]] = []
        for idx, p in enumerate(points):
            phys = float(phys_scores[idx])
            mlp = float(ml_probs[idx])
            # Conservative physical + ML blend confidence
            conf = round(float(0.65 * mlp + 0.35 * phys), 4)
            lat = float(p["latitude"])
            sst_val = p.get("sst_c")
            shear_val = float(df.loc[idx, "vertical_wind_shear_kts"])
            non_tropical = bool(abs(lat) > 34.0 or (sst_val is not None and float(sst_val) < 24.5) or shear_val > 38.0)

            item = dict(p)
            item["physical_score"] = round(phys, 4)
            item["ml_probability"] = round(mlp, 4)
            item["detection_confidence"] = conf
            item["threshold"] = rec_th
            item["non_tropical_flag"] = non_tropical
            item["cyclonic_vorticity_850_1e5"] = round(float(df.loc[idx, "cyclonic_vorticity_850_1e5"]), 3)
            item["vertical_wind_shear_kts"] = round(shear_val, 1)
            scored.append(item)
        return scored

    def _build_global_scan_coordinates(self) -> List[Tuple[float, float, str]]:
        coords: List[Tuple[float, float, str]] = []
        for lat0, lat1, lon0, lon1, dlat, dlon, basin in GENESIS_GRID_SECTORS:
            lat = lat0
            while lat <= lat1 + 0.01:
                lon = lon0
                while lon <= lon1 + 0.01:
                    coords.append((round(lat, 2), round(lon, 2), basin))
                    lon += dlon
                lat += dlat
        return coords

    async def _fetch_open_meteo_batch(
        self,
        client: httpx.AsyncClient,
        coords: List[Tuple[float, float]],
    ) -> List[Dict[str, Any]]:
        if not coords:
            return []
        lats = ",".join(str(c[0]) for c in coords)
        lons = ",".join(str(c[1]) for c in coords)
        fcst_params = {
            "latitude": lats,
            "longitude": lons,
            "current": "pressure_msl,wind_speed_10m,precipitation",
            "hourly": (
                "wind_speed_850hPa,wind_direction_850hPa,wind_speed_500hPa,wind_direction_500hPa,"
                "relative_humidity_850hPa,temperature_850hPa,geopotential_height_850hPa,geopotential_height_500hPa"
            ),
            "forecast_days": 1,
            "forecast_hours": 1,
            "wind_speed_unit": "kmh",
            "timezone": "UTC",
        }
        marine_params = {
            "latitude": lats,
            "longitude": lons,
            "current": "sea_surface_temperature",
            "timezone": "UTC",
        }
        f_res, m_res = await asyncio.gather(
            client.get(settings.open_meteo_base_url, params=fcst_params, timeout=10.0),
            client.get(settings.open_meteo_marine_url, params=marine_params, timeout=8.0),
            return_exceptions=True,
        )

        f_items: List[Dict[str, Any]] = []
        if isinstance(f_res, httpx.Response) and f_res.status_code == 200:
            payload = f_res.json()
            f_items = payload if isinstance(payload, list) else [payload]

        m_items: List[Dict[str, Any]] = []
        if isinstance(m_res, httpx.Response) and m_res.status_code == 200:
            mp = m_res.json()
            m_items = mp if isinstance(mp, list) else [mp]

        parsed: List[Dict[str, Any]] = []
        for idx, (lat, lon) in enumerate(coords):
            fi = f_items[idx] if idx < len(f_items) else {}
            mi = m_items[idx] if idx < len(m_items) else {}
            cur = fi.get("current") or {}
            hr = fi.get("hourly") or {}
            mcur = mi.get("current") or {}

            def _h0(k: str) -> Optional[float]:
                v = hr.get(k)
                return float(v[0]) if isinstance(v, list) and v and v[0] is not None else None

            u850, v850 = _wind_uv_from_speed_dir(_h0("wind_speed_850hPa"), _h0("wind_direction_850hPa"))
            u500, v500 = _wind_uv_from_speed_dir(_h0("wind_speed_500hPa"), _h0("wind_direction_500hPa"))
            parsed.append(
                {
                    "latitude": lat,
                    "longitude": lon,
                    "observation_time": cur.get("time") or datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
                    "mslp_hpa": cur.get("pressure_msl"),
                    "wind_10m_kmh": cur.get("wind_speed_10m"),
                    "precipitation_mm": cur.get("precipitation"),
                    "u850_ms": u850,
                    "v850_ms": v850,
                    "wind_850_kmh": _h0("wind_speed_850hPa"),
                    "u500_ms": u500,
                    "v500_ms": v500,
                    "rh850_pct": _h0("relative_humidity_850hPa"),
                    "t850_c": _h0("temperature_850hPa"),
                    "z850_m": _h0("geopotential_height_850hPa"),
                    "z500_m": _h0("geopotential_height_500hPa"),
                    "sst_c": mcur.get("sea_surface_temperature"),
                }
            )
        return parsed

    def reconcile_and_track_candidates(
        self,
        raw_detections: List[Dict[str, Any]],
        existing_candidates: List[Dict[str, Any]],
        official_systems: List[Dict[str, Any]],
        scan_time_iso: Optional[str] = None,
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """
        Pure deterministic candidate deduplication, spatial clustering (preventing duplicate hits
        from the same circulation), official system matching, and multi-scan lifecycle tracking.
        Returns (updated_candidates, new_observations).
        """
        now_iso = scan_time_iso or datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        now_dt = _parse_iso_dt(now_iso) or datetime.now(timezone.utc)

        # 1. Cluster concurrent grid detections within 420 km so 1 vortex yields 1 candidate centroid
        ordered = sorted(raw_detections, key=lambda d: float(d.get("detection_confidence") or 0.0), reverse=True)
        clustered: List[Dict[str, Any]] = []
        for det in ordered:
            if any(
                haversine_distance_km(float(det["latitude"]), float(det["longitude"]), float(c["latitude"]), float(c["longitude"])) <= 420.0
                for c in clustered
            ):
                continue
            clustered.append(det)

        updated_cands: List[Dict[str, Any]] = []
        new_obs: List[Dict[str, Any]] = []
        matched_existing_ids: set[str] = set()

        for det in clustered:
            lat = float(det["latitude"])
            lon = float(det["longitude"])
            obs_iso = det.get("observation_time") or now_iso
            obs_dt = _parse_iso_dt(obs_iso) or now_dt
            basin = det.get("basin") or _infer_basin(lat, lon)

            # Check cross-match with live authoritative official systems / Invests (<= 350 km)
            matched_off_id: Optional[str] = None
            for off in official_systems:
                olat, olon = off.get("latitude"), off.get("longitude")
                if olat is None or olon is None:
                    continue
                if haversine_distance_km(lat, lon, float(olat), float(olon)) <= 350.0:
                    matched_off_id = str(off.get("canonical_id") or off.get("id") or "")
                    break

            # Match against existing tracked AI candidates (<= plausible propagation window)
            best_prev: Optional[Dict[str, Any]] = None
            best_dist = 99999.0
            for prev in existing_candidates:
                if prev["candidateId"] in matched_existing_ids:
                    continue
                if prev.get("lifecycleStatus") in ("DISSIPATED", "REJECTED_NON_TROPICAL"):
                    continue
                p_dt = _parse_iso_dt(prev.get("lastObservedAt"))
                dt_h = max(0.0, (obs_dt - p_dt).total_seconds() / 3600.0) if p_dt else 6.0
                max_jump_km = min(900.0, max(250.0, dt_h * 45.0 + 150.0))
                dkm = haversine_distance_km(lat, lon, float(prev["latitude"]), float(prev["longitude"]))
                if dkm <= max_jump_km and dkm < best_dist:
                    best_dist = dkm
                    best_prev = prev

            if best_prev is not None:
                cid = best_prev["candidateId"]
                matched_existing_ids.add(cid)
                first_iso = best_prev["firstDetectedAt"]
                first_dt = _parse_iso_dt(first_iso) or obs_dt
                prev_dt = _parse_iso_dt(best_prev["lastObservedAt"]) or first_dt
                step_h = max(0.0, (obs_dt - prev_dt).total_seconds() / 3600.0)
                pers_h = round(max(float(best_prev.get("persistenceHours") or 0.0), (obs_dt - first_dt).total_seconds() / 3600.0), 1)
                hits = int(best_prev.get("consecutiveHits") or 1) + 1
                mov_spd = round(best_dist / step_h, 1) if step_h >= 0.25 else best_prev.get("movementSpeedKmh")
                mov_dir = _bearing_deg(float(best_prev["latitude"]), float(best_prev["longitude"]), lat, lon) if best_dist >= 5.0 else best_prev.get("movementDirectionDeg")
            else:
                stamp = obs_dt.strftime("%Y%m%d%H")
                hemi_tag = "N" if lat >= 0 else "S"
                lon_tag = f"{int(round(abs(lon))):03d}{'E' if lon >= 0 else 'W'}"
                cid = f"AIC_{stamp}_{int(round(abs(lat))):02d}{hemi_tag}_{lon_tag}"
                first_iso = obs_iso
                pers_h = 0.0
                hits = 1
                mov_spd = None
                mov_dir = None

            conf = float(det.get("detection_confidence") or 0.0)
            shear_kts = det.get("vertical_wind_shear_kts")
            if matched_off_id:
                status = "MATCHED_TO_OFFICIAL_SYSTEM"
            elif det.get("non_tropical_flag"):
                status = "REJECTED_NON_TROPICAL"
            elif hits >= 3 and pers_h >= 12.0 and conf >= 0.72 and (shear_kts is None or float(shear_kts) <= 25.0):
                status = "DEVELOPING"
            elif hits >= 2 or pers_h >= 6.0:
                status = "UNDER_OBSERVATION"
            else:
                status = "NEW_CANDIDATE"

            evidence = {
                "closedCirculationVerified": bool(det.get("circulation_closed", False)),
                "cyclonicVorticity850_1e5": det.get("cyclonic_vorticity_850_1e5"),
                "mslpDeficitHpa": round(max(0.0, 1012.0 - float(det["mslp_hpa"])), 1) if det.get("mslp_hpa") is not None else None,
                "verticalWindShearKts": shear_kts,
                "rh850Pct": det.get("rh850_pct"),
                "sstC": det.get("sst_c"),
                "precipitationMm": det.get("precipitation_mm"),
                "physicalScore": det.get("physical_score"),
                "mlProbability": det.get("ml_probability"),
            }

            updated_cands.append(
                {
                    "candidate_id": cid,
                    "first_detected_at": first_iso,
                    "last_observed_at": obs_iso,
                    "latitude": round(lat, 3),
                    "longitude": round(lon, 3),
                    "basin": basin,
                    "estimated_wind_kmh": det.get("wind_10m_kmh") or det.get("wind_850_kmh"),
                    "estimated_pressure_hpa": det.get("mslp_hpa"),
                    "vorticity_850_s1": det.get("vorticity_850_s1"),
                    "vertical_wind_shear_kts": shear_kts,
                    "rh850_pct": det.get("rh850_pct"),
                    "sst_c": det.get("sst_c"),
                    "precipitation_mm": det.get("precipitation_mm"),
                    "physical_score": det.get("physical_score"),
                    "ml_probability": det.get("ml_probability"),
                    "detection_confidence": conf,
                    "persistence_hours": pers_h,
                    "consecutive_hits": hits,
                    "movement_speed_kmh": mov_spd,
                    "movement_direction_deg": mov_dir,
                    "lifecycle_status": status,
                    "matched_official_id": matched_off_id,
                    "data_sources": det.get("data_sources") or ["Open-Meteo GFS/IFS", "CycloSence VortexML v1"],
                    "environmental_evidence": evidence,
                }
            )
            new_obs.append(
                {
                    "candidate_id": cid,
                    "observation_time": obs_iso,
                    "latitude": round(lat, 3),
                    "longitude": round(lon, 3),
                    "mslp_hpa": det.get("mslp_hpa"),
                    "vorticity_850_s1": det.get("vorticity_850_s1"),
                    "wind_850_kmh": det.get("wind_850_kmh"),
                    "vertical_wind_shear_kts": shear_kts,
                    "rh850_pct": det.get("rh850_pct"),
                    "sst_c": det.get("sst_c"),
                    "circulation_closed": bool(det.get("circulation_closed", False)),
                    "physical_score": det.get("physical_score"),
                    "ml_probability": det.get("ml_probability"),
                    "confidence": conf,
                    "source": "Open-Meteo GFS/IFS + VortexDetector v1",
                }
            )

        # Mark previously active AI candidates not refreshed within 18h as DISSIPATED
        for prev in existing_candidates:
            if prev["candidateId"] in matched_existing_ids:
                continue
            if prev.get("lifecycleStatus") in ("DISSIPATED", "REJECTED_NON_TROPICAL"):
                continue
            p_dt = _parse_iso_dt(prev.get("lastObservedAt"))
            if p_dt is not None and (now_dt - p_dt).total_seconds() / 3600.0 >= 18.0:
                updated_cands.append(
                    {
                        "candidate_id": prev["candidateId"],
                        "first_detected_at": prev["firstDetectedAt"],
                        "last_observed_at": prev["lastObservedAt"],
                        "latitude": prev["latitude"],
                        "longitude": prev["longitude"],
                        "basin": prev["basin"],
                        "estimated_wind_kmh": prev.get("estimatedWindKmh"),
                        "estimated_pressure_hpa": prev.get("estimatedPressureHpa"),
                        "vorticity_850_s1": prev.get("vorticity850S1"),
                        "vertical_wind_shear_kts": prev.get("verticalWindShearKts"),
                        "rh850_pct": prev.get("rh850Pct"),
                        "sst_c": prev.get("sstC"),
                        "precipitation_mm": prev.get("precipitationMm"),
                        "physical_score": prev.get("physicalScore"),
                        "ml_probability": prev.get("mlProbability"),
                        "detection_confidence": prev.get("detectionConfidence"),
                        "persistence_hours": prev.get("persistenceHours"),
                        "consecutive_hits": prev.get("consecutiveHits"),
                        "movement_speed_kmh": prev.get("movementSpeedKmh"),
                        "movement_direction_deg": prev.get("movementDirectionDeg"),
                        "lifecycle_status": "DISSIPATED",
                        "matched_official_id": prev.get("matchedOfficialId"),
                        "data_sources": prev.get("dataSources") or [],
                        "environmental_evidence": prev.get("environmentalEvidence") or {},
                    }
                )

        return updated_cands, new_obs

    async def scan_global_vortices(self, official_inventory: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Run one bounded global tropical grid scan via Open-Meteo, refine candidates via 4-point stencil, and track."""
        from app.services.track_store import track_store

        self.load_model()
        scan_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        grid_coords = self._build_global_scan_coordinates()
        lat_lon_only = [(la, lo) for la, lo, _ in grid_coords]

        # Batch Open-Meteo grid points (chunks of 45 to keep URL length well within HTTP limits)
        grid_points: List[Dict[str, Any]] = []
        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                chunks = [lat_lon_only[i:i + 45] for i in range(0, len(lat_lon_only), 45)]
                batch_res = await asyncio.gather(
                    *[self._fetch_open_meteo_batch(client, ch) for ch in chunks],
                    return_exceptions=True,
                )
                for br in batch_res:
                    if isinstance(br, list):
                        grid_points.extend(br)

                if not grid_points:
                    return {"status": "UNAVAILABLE", "available": False, "error": "Global meteorological grid unreachable.", "candidates": []}

                # Screen anomaly seeds (low MSLP or strong 850 hPa wind/precip) for stencil vorticity verification
                anomalies = [
                    p for p in grid_points
                    if (p.get("mslp_hpa") is not None and float(p["mslp_hpa"]) <= 1008.5)
                    or (p.get("wind_10m_kmh") is not None and float(p["wind_10m_kmh"]) >= 32.0)
                ]
                anomalies.sort(key=lambda x: float(x.get("mslp_hpa") or 1015.0))
                anomalies = anomalies[:8]  # Bound external stencil API load strictly

                # Compute finite-difference vorticity & closed circulation via 2.5 deg N/S/E/W stencil
                stencil_coords: List[Tuple[float, float]] = []
                for a in anomalies:
                    la, lo = float(a["latitude"]), float(a["longitude"])
                    stencil_coords.extend([(la + 2.5, lo), (la - 2.5, lo), (la, lo + 2.5), (la, lo - 2.5)])

                if stencil_coords:
                    s_pts = await self._fetch_open_meteo_batch(client, stencil_coords)
                    for idx, a in enumerate(anomalies):
                        base = idx * 4
                        if base + 3 < len(s_pts):
                            n_pt, s_pt, e_pt, w_pt = s_pts[base], s_pts[base + 1], s_pts[base + 2], s_pts[base + 3]
                            vort, closed = compute_stencil_circulation(
                                float(a["latitude"]),
                                {"u850": n_pt["u850_ms"], "v850": n_pt["v850_ms"]},
                                {"u850": s_pt["u850_ms"], "v850": s_pt["v850_ms"]},
                                {"u850": e_pt["u850_ms"], "v850": e_pt["v850_ms"]},
                                {"u850": w_pt["u850_ms"], "v850": w_pt["v850_ms"]},
                            )
                            a["vorticity_850_s1"] = vort
                            a["circulation_closed"] = closed
                            a["basin"] = _infer_basin(float(a["latitude"]), float(a["longitude"]))
                            a["data_sources"] = ["Open-Meteo GFS/IFS", "Open-Meteo Marine SST", "CycloSence VortexML v1"]
        except Exception as exc:
            logger.warning("Global AI vortex grid scan error: %s", exc)
            return {"status": "UNAVAILABLE", "available": False, "error": str(exc), "candidates": []}

        scored = self.score_atmospheric_candidates(anomalies)
        positive_dets = [
            s for s in scored
            if s["ml_probability"] >= float(s.get("threshold", 0.55))
            and s["physical_score"] >= 0.42
            and not s["non_tropical_flag"]
            and (s.get("circulation_closed") or (s.get("mslp_hpa") is not None and float(s["mslp_hpa"]) <= 1007.5))
        ]

        off_list: List[Dict[str, Any]] = []
        if official_inventory:
            for c in [*(official_inventory.get("cyclones") or []), *(official_inventory.get("disturbances") or [])]:
                off_list.append(c.model_dump() if hasattr(c, "model_dump") else dict(c))

        existing = await track_store.get_ai_candidates(include_closed=False)
        upd_cands, obs_rows = self.reconcile_and_track_candidates(
            positive_dets, existing, off_list, scan_time_iso=scan_iso
        )
        if upd_cands:
            await track_store.upsert_ai_candidates(upd_cands, obs_rows)

        final_cands = await track_store.get_ai_candidates(include_closed=False)
        res = {
            "status": "OK",
            "available": True,
            "scanTimestamp": scan_iso,
            "gridPointsScanned": len(grid_points),
            "anomaliesScreened": len(anomalies),
            "rawPositiveCount": len(positive_dets),
            "candidateCount": len(final_cands),
            "candidates": final_cands,
        }
        self._last_scan_result = res
        return res


ai_vortex_detector = AIVortexDetectorService()
