"""
Script to generate backend/data/processed/ml/live_feature_mapping.json
Audits and documents all 211 features for Phase 4.2A.
"""

import json
from pathlib import Path
from app.ml.dataset import RAW_STEP_FEATURE_NAMES, STEP_TAGS, SUMMARY_FEATURE_NAMES, FULL_FEATURE_NAMES

print("Total features in schema:", len(FULL_FEATURE_NAMES))
assert len(FULL_FEATURE_NAMES) == 211

ENV_VARS = {
    "environmental_mslp_hpa": {
        "meaning": "Ambient mean sea-level pressure at storm location",
        "unit": "hPa",
        "training_source": "NOAA PSL NCEP/NCAR Reanalysis 1 (slp.nc)",
        "live_source": "Open-Meteo Forecast API (pressure_msl) / NOAA GFS (PRMSL)",
        "classification": "AVAILABLE_EXACT",
        "conversion_required": False,
        "conversion_notes": "Direct hPa value matched at cyclone coordinates",
    },
    "surface_pressure_hpa": {
        "meaning": "Atmospheric pressure at surface elevation",
        "unit": "hPa",
        "training_source": "NOAA PSL NCEP/NCAR Reanalysis 1 (pres.sfc.nc)",
        "live_source": "Open-Meteo Forecast API (surface_pressure) / NOAA GFS (PRES)",
        "classification": "AVAILABLE_EXACT",
        "conversion_required": False,
        "conversion_notes": "Direct hPa value matched at cyclone coordinates",
    },
    "u850_ms": {
        "meaning": "Zonal wind component at 850 hPa isobaric level",
        "unit": "m/s",
        "training_source": "NOAA PSL NCEP/NCAR Reanalysis 1 (uwnd.sig995.nc)",
        "live_source": "Open-Meteo Pressure Levels API (wind_speed_850hPa, wind_direction_850hPa) / NOAA GFS (UGRD 850)",
        "classification": "AVAILABLE_WITH_VALID_UNIT_CONVERSION",
        "conversion_required": True,
        "conversion_notes": "Calculated via u = - (wind_speed_kmh / 3.6) * sin(wind_direction_rad) or direct GFS vector",
    },
    "v850_ms": {
        "meaning": "Meridional wind component at 850 hPa isobaric level",
        "unit": "m/s",
        "training_source": "NOAA PSL NCEP/NCAR Reanalysis 1 (vwnd.sig995.nc)",
        "live_source": "Open-Meteo Pressure Levels API (wind_speed_850hPa, wind_direction_850hPa) / NOAA GFS (VGRD 850)",
        "classification": "AVAILABLE_WITH_VALID_UNIT_CONVERSION",
        "conversion_required": True,
        "conversion_notes": "Calculated via v = - (wind_speed_kmh / 3.6) * cos(wind_direction_rad) or direct GFS vector",
    },
    "u500_ms": {
        "meaning": "Zonal wind component at 500 hPa steering level",
        "unit": "m/s",
        "training_source": "NOAA PSL NCEP/NCAR Reanalysis 1 (derived from mid-tropospheric flow)",
        "live_source": "Open-Meteo Pressure Levels API (wind_speed_500hPa, wind_direction_500hPa) / NOAA GFS (UGRD 500)",
        "classification": "AVAILABLE_WITH_VALID_UNIT_CONVERSION",
        "conversion_required": True,
        "conversion_notes": "Calculated via u = - (wind_speed_kmh / 3.6) * sin(wind_direction_rad) or direct GFS vector",
    },
    "v500_ms": {
        "meaning": "Meridional wind component at 500 hPa steering level",
        "unit": "m/s",
        "training_source": "NOAA PSL NCEP/NCAR Reanalysis 1 (derived from mid-tropospheric flow)",
        "live_source": "Open-Meteo Pressure Levels API (wind_speed_500hPa, wind_direction_500hPa) / NOAA GFS (VGRD 500)",
        "classification": "AVAILABLE_WITH_VALID_UNIT_CONVERSION",
        "conversion_required": True,
        "conversion_notes": "Calculated via v = - (wind_speed_kmh / 3.6) * cos(wind_direction_rad) or direct GFS vector",
    },
    "t850_c": {
        "meaning": "Atmospheric temperature at 850 hPa level",
        "unit": "deg C",
        "training_source": "NOAA PSL NCEP/NCAR Reanalysis 1 (air.sig995.nc in K converted to C)",
        "live_source": "Open-Meteo Pressure Levels API (temperature_850hPa) / NOAA GFS (TMP 850)",
        "classification": "AVAILABLE_EXACT",
        "conversion_required": False,
        "conversion_notes": "Direct Celsius measurement at 850 hPa",
    },
    "rh850_pct": {
        "meaning": "Relative humidity at 850 hPa level",
        "unit": "%",
        "training_source": "NOAA PSL NCEP/NCAR Reanalysis 1 (rhum.sig995.nc)",
        "live_source": "Open-Meteo Pressure Levels API (relative_humidity_850hPa) / NOAA GFS (RH 850)",
        "classification": "AVAILABLE_EXACT",
        "conversion_required": False,
        "conversion_notes": "Direct relative humidity percentage [0-100%]",
    },
    "z850_m": {
        "meaning": "Geopotential height at 850 hPa isobaric surface",
        "unit": "m",
        "training_source": "NOAA PSL NCEP/NCAR Reanalysis 1 (nominal standard 1500m / reanalysis grid)",
        "live_source": "Open-Meteo Pressure Levels API (geopotential_height_850hPa) / NOAA GFS (HGT 850)",
        "classification": "AVAILABLE_EXACT",
        "conversion_required": False,
        "conversion_notes": "Direct geopotential height in meters",
    },
    "z500_m": {
        "meaning": "Geopotential height at 500 hPa isobaric surface",
        "unit": "m",
        "training_source": "NOAA PSL NCEP/NCAR Reanalysis 1 (nominal standard 5800m / reanalysis grid)",
        "live_source": "Open-Meteo Pressure Levels API (geopotential_height_500hPa) / NOAA GFS (HGT 500)",
        "classification": "AVAILABLE_EXACT",
        "conversion_required": False,
        "conversion_notes": "Direct geopotential height in meters",
    },
    "vorticity850_s1": {
        "meaning": "Relative vorticity at 850 hPa isobaric surface",
        "unit": "s^-1",
        "training_source": "NOAA PSL NCEP/NCAR Reanalysis 1 (derived from 2.5 deg wind vector curl)",
        "live_source": "Derived from live 850 hPa U/V field curl across grid or GFS vorticity",
        "classification": "AVAILABLE_APPROXIMATE_ONLY",
        "conversion_required": True,
        "conversion_notes": "Derived from spatial finite differences of 850 hPa wind vector",
    },
    "vertical_wind_shear_kts": {
        "meaning": "Deep-layer vertical wind shear between 850 hPa and 500 hPa",
        "unit": "kts",
        "training_source": "NOAA PSL NCEP/NCAR Reanalysis 1 (vector difference magnitude)",
        "live_source": "Derived from vector difference magnitude |V500 - V850| in knots",
        "classification": "AVAILABLE_WITH_VALID_UNIT_CONVERSION",
        "conversion_required": True,
        "conversion_notes": "Computed from sqrt((u500 - u850)^2 + (v500 - v850)^2) * 1.94384",
    },
    "precipitation_mm": {
        "meaning": "Total surface precipitation rate / accumulation",
        "unit": "mm",
        "training_source": "NOAA PSL NCEP/NCAR Reanalysis 1 (prate.sfc.gauss.nc)",
        "live_source": "Open-Meteo Forecast API (precipitation) / NOAA GFS (APCP)",
        "classification": "AVAILABLE_EXACT",
        "conversion_required": False,
        "conversion_notes": "Direct precipitation in mm",
    },
    "sst_c": {
        "meaning": "Sea Surface Temperature",
        "unit": "deg C",
        "training_source": "NOAA ERSST v5 (sst.mnmean.nc)",
        "live_source": "Open-Meteo Marine API (sea_surface_temperature) / NOAA GFS SST",
        "classification": "AVAILABLE_EXACT",
        "conversion_required": False,
        "conversion_notes": "Direct sea surface temperature in Celsius",
    },
}

mapping = {}

for feat_name in FULL_FEATURE_NAMES:
    if feat_name in SUMMARY_FEATURE_NAMES:
        if feat_name == "net_lat_change_24h":
            info = {
                "feature_name": feat_name,
                "category": "derived_summary_kinematics",
                "physical_meaning": "Net 24-hour displacement in latitude: lat(t0) - lat(t-24h)",
                "unit": "degrees",
                "training_source": "Derived from IBTrACS / Best Track history",
                "live_source": "Derived from live cyclone past_track points (t0 and t-24h)",
                "live_availability": "AVAILABLE_EXACT",
                "conversion_required": False,
                "safely_generable_at_inference": True,
                "missing_flag_required": False,
            }
        elif feat_name == "net_lon_change_24h":
            info = {
                "feature_name": feat_name,
                "category": "derived_summary_kinematics",
                "physical_meaning": "Net 24-hour displacement in longitude with dateline unwrapping",
                "unit": "degrees",
                "training_source": "Derived from IBTrACS / Best Track history",
                "live_source": "Derived from live cyclone past_track points with unwrap_lon_diff",
                "live_availability": "AVAILABLE_EXACT",
                "conversion_required": False,
                "safely_generable_at_inference": True,
                "missing_flag_required": False,
            }
        elif feat_name == "wind_trend_kts_24h":
            info = {
                "feature_name": feat_name,
                "category": "derived_summary_kinematics",
                "physical_meaning": "24-hour wind intensity change: wind_kts(t0) - wind_kts(t-24h)",
                "unit": "knots",
                "training_source": "Derived from IBTrACS / Best Track intensity",
                "live_source": "Derived from live cyclone past_track wind observations",
                "live_availability": "AVAILABLE_EXACT",
                "conversion_required": False,
                "safely_generable_at_inference": True,
                "missing_flag_required": False,
            }
        elif feat_name == "mean_speed_kmh_24h":
            info = {
                "feature_name": feat_name,
                "category": "derived_summary_kinematics",
                "physical_meaning": "Mean translation speed over the 24-hour window (average of 4 step speeds)",
                "unit": "km/h",
                "training_source": "Derived from IBTrACS / Best Track sequence",
                "live_source": "Derived from 6-hourly haversine distances / 6h",
                "live_availability": "AVAILABLE_EXACT",
                "conversion_required": False,
                "safely_generable_at_inference": True,
                "missing_flag_required": False,
            }
        elif feat_name == "has_environmental_t0":
            info = {
                "feature_name": feat_name,
                "category": "indicator_flag",
                "physical_meaning": "Binary flag indicating whether environmental reanalysis data is available at t0",
                "unit": "binary {0.0, 1.0}",
                "training_source": "Observation join validation flag",
                "live_source": "Live environmental fetcher success indicator at t0",
                "live_availability": "AVAILABLE_EXACT",
                "conversion_required": False,
                "safely_generable_at_inference": True,
                "missing_flag_required": False,
            }
        elif feat_name == "has_environmental_all_steps":
            info = {
                "feature_name": feat_name,
                "category": "indicator_flag",
                "physical_meaning": "Binary flag indicating whether environmental data is available for all 5 steps",
                "unit": "binary {0.0, 1.0}",
                "training_source": "Observation join validation flag across all window steps",
                "live_source": "Live environmental fetcher success indicator across all 5 steps",
                "live_availability": "AVAILABLE_EXACT",
                "conversion_required": False,
                "safely_generable_at_inference": True,
                "missing_flag_required": False,
            }
    else:
        tag = feat_name.split("_")[0]
        base_feat = feat_name[len(tag) + 1 :]

        if base_feat == "latitude":
            info = {
                "feature_name": feat_name,
                "category": "cyclone_observation",
                "step": tag,
                "physical_meaning": f"Cyclone center latitude at step {tag}",
                "unit": "degrees North [-90, 90]",
                "training_source": "IBTrACS / RSMC Best Track bulletin latitude",
                "live_source": f"NOAA NHC / IMD active cyclone telemetry ({tag} waypoint)",
                "live_availability": "AVAILABLE_EXACT",
                "conversion_required": False,
                "safely_generable_at_inference": True,
                "missing_flag_required": False,
            }
        elif base_feat == "longitude":
            info = {
                "feature_name": feat_name,
                "category": "cyclone_observation",
                "step": tag,
                "physical_meaning": f"Cyclone center longitude at step {tag}",
                "unit": "degrees East [-180, 180]",
                "training_source": "IBTrACS / RSMC Best Track bulletin longitude",
                "live_source": f"NOAA NHC / IMD active cyclone telemetry ({tag} waypoint)",
                "live_availability": "AVAILABLE_EXACT",
                "conversion_required": False,
                "safely_generable_at_inference": True,
                "missing_flag_required": False,
            }
        elif base_feat == "wind_kts":
            info = {
                "feature_name": feat_name,
                "category": "cyclone_observation",
                "step": tag,
                "physical_meaning": f"1-minute or 3-minute sustained wind speed at {tag}",
                "unit": "knots",
                "training_source": "IBTrACS / RSMC Best Track bulletin wind (kts)",
                "live_source": f"NOAA NHC intensity ({tag} waypoint) or kmh / 1.852",
                "live_availability": "AVAILABLE_EXACT",
                "conversion_required": False,
                "safely_generable_at_inference": True,
                "missing_flag_required": True,
            }
        elif base_feat == "wind_kmh":
            info = {
                "feature_name": feat_name,
                "category": "derived_kinematics",
                "step": tag,
                "physical_meaning": f"1-minute or 3-minute sustained wind speed in km/h at {tag}",
                "unit": "km/h",
                "training_source": "IBTrACS wind_kts * 1.852",
                "live_source": f"NOAA NHC / IMD wind speed ({tag} waypoint)",
                "live_availability": "AVAILABLE_EXACT",
                "conversion_required": False,
                "safely_generable_at_inference": True,
                "missing_flag_required": True,
            }
        elif base_feat == "wind_missing":
            info = {
                "feature_name": feat_name,
                "category": "indicator_flag",
                "step": tag,
                "physical_meaning": f"Binary flag: 1.0 if wind speed missing/unreported at {tag}, 0.0 if observed",
                "unit": "binary {0.0, 1.0}",
                "training_source": "Missingness check in training pipeline",
                "live_source": "Derived: 1.0 if wind is null or NaN at inference, else 0.0",
                "live_availability": "AVAILABLE_EXACT",
                "conversion_required": False,
                "safely_generable_at_inference": True,
                "missing_flag_required": False,
            }
        elif base_feat == "pressure_hpa":
            info = {
                "feature_name": feat_name,
                "category": "cyclone_observation",
                "step": tag,
                "physical_meaning": f"Minimum central sea level pressure at {tag}",
                "unit": "hPa",
                "training_source": "IBTrACS / RSMC Best Track bulletin pressure (hPa)",
                "live_source": f"NOAA NHC / IMD pressure ({tag} waypoint)",
                "live_availability": "AVAILABLE_EXACT",
                "conversion_required": False,
                "safely_generable_at_inference": True,
                "missing_flag_required": True,
            }
        elif base_feat == "pressure_missing":
            info = {
                "feature_name": feat_name,
                "category": "indicator_flag",
                "step": tag,
                "physical_meaning": f"Binary flag: 1.0 if pressure missing/unreported at {tag}, 0.0 if observed",
                "unit": "binary {0.0, 1.0}",
                "training_source": "Missingness check in training pipeline",
                "live_source": "Derived: 1.0 if pressure is null or NaN at inference, else 0.0",
                "live_availability": "AVAILABLE_EXACT",
                "conversion_required": False,
                "safely_generable_at_inference": True,
                "missing_flag_required": False,
            }
        elif base_feat == "translation_speed_kmh":
            info = {
                "feature_name": feat_name,
                "category": "derived_kinematics",
                "step": tag,
                "physical_meaning": f"Great-circle translation speed over step interval prior to {tag}",
                "unit": "km/h",
                "training_source": "Haversine distance(prev, curr) / delta_hours",
                "live_source": "Computed via haversine_distance(prev, curr) / delta_hours",
                "live_availability": "AVAILABLE_EXACT",
                "conversion_required": False,
                "safely_generable_at_inference": True,
                "missing_flag_required": False,
            }
        elif base_feat == "movement_direction_sin":
            info = {
                "feature_name": feat_name,
                "category": "derived_kinematics",
                "step": tag,
                "physical_meaning": f"Sine of forward azimuth direction of motion at {tag}",
                "unit": "dimensionless [-1.0, 1.0]",
                "training_source": "sin(radians(forward_azimuth(prev, curr)))",
                "live_source": "Computed via np.sin(np.radians(forward_azimuth(prev, curr)))",
                "live_availability": "AVAILABLE_EXACT",
                "conversion_required": False,
                "safely_generable_at_inference": True,
                "missing_flag_required": False,
            }
        elif base_feat == "movement_direction_cos":
            info = {
                "feature_name": feat_name,
                "category": "derived_kinematics",
                "step": tag,
                "physical_meaning": f"Cosine of forward azimuth direction of motion at {tag}",
                "unit": "dimensionless [-1.0, 1.0]",
                "training_source": "cos(radians(forward_azimuth(prev, curr)))",
                "live_source": "Computed via np.cos(np.radians(forward_azimuth(prev, curr)))",
                "live_availability": "AVAILABLE_EXACT",
                "conversion_required": False,
                "safely_generable_at_inference": True,
                "missing_flag_required": False,
            }
        elif base_feat == "delta_hours":
            info = {
                "feature_name": feat_name,
                "category": "derived_kinematics",
                "step": tag,
                "physical_meaning": f"Time elapsed in hours since previous observation (nominally 6.0h)",
                "unit": "hours",
                "training_source": "timestamp difference in hours (default 6.0h for genesis fix)",
                "live_source": "Computed via (timestamp[k] - timestamp[k-1]).total_seconds() / 3600.0",
                "live_availability": "AVAILABLE_EXACT",
                "conversion_required": False,
                "safely_generable_at_inference": True,
                "missing_flag_required": False,
            }
        elif base_feat == "latitude_change":
            info = {
                "feature_name": feat_name,
                "category": "derived_kinematics",
                "step": tag,
                "physical_meaning": f"Displacement in latitude over step: lat(curr) - lat(prev)",
                "unit": "degrees",
                "training_source": "lat(curr) - lat(prev)",
                "live_source": "Computed via lat(curr) - lat(prev)",
                "live_availability": "AVAILABLE_EXACT",
                "conversion_required": False,
                "safely_generable_at_inference": True,
                "missing_flag_required": False,
            }
        elif base_feat == "longitude_change":
            info = {
                "feature_name": feat_name,
                "category": "derived_kinematics",
                "step": tag,
                "physical_meaning": f"Displacement in longitude over step with dateline unwrapping",
                "unit": "degrees",
                "training_source": "unwrap_lon_diff(lon(prev), lon(curr))",
                "live_source": "Computed via unwrap_lon_diff(lon(prev), lon(curr))",
                "live_availability": "AVAILABLE_EXACT",
                "conversion_required": False,
                "safely_generable_at_inference": True,
                "missing_flag_required": False,
            }
        elif base_feat.endswith("_missing"):
            var_name = base_feat[:-8]
            info = {
                "feature_name": feat_name,
                "category": "indicator_flag",
                "step": tag,
                "physical_meaning": f"Binary missingness flag for environmental predictor {var_name} at {tag}",
                "unit": "binary {0.0, 1.0}",
                "training_source": f"NCEP R1 / ERSST v5 missing flag for {var_name}",
                "live_source": f"Derived: 1.0 if live environmental {var_name} unavailable, 0.0 if observed",
                "live_availability": "AVAILABLE_EXACT",
                "conversion_required": False,
                "safely_generable_at_inference": True,
                "missing_flag_required": False,
            }
        else:
            var_meta = ENV_VARS.get(base_feat, {})
            meaning_str = var_meta.get("meaning", base_feat)
            info = {
                "feature_name": feat_name,
                "category": "environmental_data",
                "step": tag,
                "physical_meaning": f"{meaning_str} at {tag}",
                "unit": var_meta.get("unit"),
                "training_source": var_meta.get("training_source"),
                "live_source": var_meta.get("live_source"),
                "live_availability": var_meta.get("classification"),
                "conversion_required": var_meta.get("conversion_required", False),
                "conversion_notes": var_meta.get("conversion_notes"),
                "safely_generable_at_inference": True,
                "missing_flag_required": True,
            }

    mapping[feat_name] = info

out_file = Path("data/processed/ml/live_feature_mapping.json")
out_file.parent.mkdir(parents=True, exist_ok=True)
with open(out_file, "w", encoding="utf-8") as f:
    json.dump(
        {
            "schema_name": "CycloneAI Multi-Horizon Track 211-Feature Live Mapping",
            "total_features": len(mapping),
            "step_tags": STEP_TAGS,
            "raw_step_features_count": len(RAW_STEP_FEATURE_NAMES),
            "summary_features_count": len(SUMMARY_FEATURE_NAMES),
            "mapping": mapping,
        },
        f,
        indent=2,
    )

print("SUCCESS: Wrote live_feature_mapping.json with", len(mapping), "features.")
