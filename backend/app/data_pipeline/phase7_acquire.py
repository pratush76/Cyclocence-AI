"""
GSD Phase 7.2 — Idempotent Atomic Official Dataset Acquisition (IBTrACS + HURDAT2).

Downloads official NOAA NCEI IBTrACS v04r01 and NHC HURDAT2 datasets into:
- backend/data/raw/ibtracs/
- backend/data/raw/hurdat2/

Guarantees:
- Streams via temporary .tmp files and atomic os.replace()
- Never overwrites a valid verified archive with a partial download
- Verifies non-empty parseable CSV/TXT headers before accepting
- Computes SHA-256 checksums, file sizes, Last-Modified, and download_manifest.json
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("cyclone_api.phase7_acquire")

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
RAW_IBTRACS_DIR = BACKEND_DIR / "data" / "raw" / "ibtracs"
RAW_HURDAT2_DIR = BACKEND_DIR / "data" / "raw" / "hurdat2"
MANIFEST_PATH = BACKEND_DIR / "data" / "reports" / "phase7" / "download_manifest.json"

OFFICIAL_DATASETS = [
    {
        "key": "hurdat2_atlantic",
        "name": "NOAA NHC HURDAT2 North Atlantic Best Track",
        "url": "https://www.nhc.noaa.gov/data/hurdat/hurdat2-1851-2025-092326.txt",
        "dest": RAW_HURDAT2_DIR / "hurdat2-atlantic.txt",
        "min_bytes": 1 * 1024 * 1024,
        "required_header_prefix": "AL",
    },
    {
        "key": "hurdat2_nepac",
        "name": "NOAA NHC HURDAT2 Northeast & North Central Pacific Best Track",
        "url": "https://www.nhc.noaa.gov/data/hurdat/hurdat2-nepac-1949-2025-092926.txt",
        "dest": RAW_HURDAT2_DIR / "hurdat2-nepac.txt",
        "min_bytes": 1 * 1024 * 1024,
        "required_header_prefix": "EP",
    },
    {
        "key": "ibtracs_v04r01_all",
        "name": "NOAA NCEI IBTrACS v04r01 (Global All Basins)",
        "url": "https://www.ncei.noaa.gov/data/international-best-track-archive-for-climate-stewardship-ibtracs/v04r01/access/csv/ibtracs.ALL.list.v04r01.csv",
        "dest": RAW_IBTRACS_DIR / "ibtracs.ALL.list.v04r01.csv",
        "min_bytes": 250 * 1024 * 1024,
        "required_header_prefix": "SID,SEASON,NUMBER,BASIN",
    },
]


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _verify_file_parseable(path: Path, min_bytes: int, prefix: str) -> bool:
    if not path.exists():
        return False
    size = path.stat().st_size
    if size < min_bytes:
        return False
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        first_line = f.readline().strip()
    return first_line.startswith(prefix)


def acquire_official_datasets(force: bool = False, max_retries: int = 3) -> Dict[str, Any]:
    """Download official IBTrACS & HURDAT2 datasets atomically with SHA-256 & header checks."""
    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    headers = {"User-Agent": "CyclosenceAI/1.0 (Phase 7 Historical Validation; official archive ingestion)"}
    results: Dict[str, Any] = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "datasets": {},
    }

    with httpx.Client(timeout=60.0, headers=headers, follow_redirects=True) as client:
        for spec in OFFICIAL_DATASETS:
            dest: Path = spec["dest"]
            dest.parent.mkdir(parents=True, exist_ok=True)
            url: str = spec["url"]

            if not force and _verify_file_parseable(dest, spec["min_bytes"], spec["required_header_prefix"]):
                sha = _sha256_file(dest)
                size = dest.stat().st_size
                logger.info("Valid archive already cached cleanly: %s (%d bytes)", dest.name, size)
                results["datasets"][spec["key"]] = {
                    "name": spec["name"],
                    "url": url,
                    "path": str(dest),
                    "status": "cached_valid",
                    "size_bytes": size,
                    "sha256": sha,
                    "verified_at_utc": datetime.now(timezone.utc).isoformat(),
                }
                continue

            tmp_path = dest.with_suffix(dest.suffix + ".tmp")
            last_err: Optional[str] = None
            last_modified: Optional[str] = None
            downloaded = False

            for attempt in range(1, max_retries + 1):
                try:
                    logger.info("Downloading %s (attempt %d/%d)...", spec["name"], attempt, max_retries)
                    with client.stream("GET", url, timeout=httpx.Timeout(30.0, connect=15.0)) as resp:
                        if resp.status_code != 200:
                            last_err = f"HTTP {resp.status_code}"
                            logger.warning("%s returned %s", url, last_err)
                            time.sleep(2 * attempt)
                            continue
                        last_modified = resp.headers.get("last-modified")
                        expected_len = resp.headers.get("content-length")
                        written = 0
                        next_log_mb = 10
                        with open(tmp_path, "wb") as out:
                            for chunk in resp.iter_bytes(chunk_size=65536):
                                if chunk:
                                    out.write(chunk)
                                    written += len(chunk)
                                    if written >= next_log_mb * 1024 * 1024:
                                        out.flush()
                                        logger.info("  -> %s progress: %.1f MB", spec["key"], written / (1024 * 1024))
                                        next_log_mb += 10

                    if expected_len and expected_len.isdigit() and tmp_path.stat().st_size != int(expected_len):
                        last_err = f"Incomplete stream: got {tmp_path.stat().st_size}, expected {expected_len}"
                        tmp_path.unlink(missing_ok=True)
                        time.sleep(2 * attempt)
                        continue

                    if not _verify_file_parseable(tmp_path, spec["min_bytes"], spec["required_header_prefix"]):
                        last_err = "Downloaded file failed size or header parse check"
                        tmp_path.unlink(missing_ok=True)
                        time.sleep(2 * attempt)
                        continue

                    os.replace(tmp_path, dest)
                    downloaded = True
                    break
                except Exception as exc:
                    last_err = str(exc)
                    logger.warning("Attempt %d failed for %s: %s", attempt, spec["key"], exc)
                    tmp_path.unlink(missing_ok=True)
                    time.sleep(2 * attempt)

            if downloaded:
                results["datasets"][spec["key"]] = {
                    "name": spec["name"],
                    "url": url,
                    "path": str(dest),
                    "status": "downloaded",
                    "last_modified": last_modified,
                    "size_bytes": dest.stat().st_size,
                    "sha256": _sha256_file(dest),
                    "downloaded_at_utc": datetime.now(timezone.utc).isoformat(),
                }
            else:
                results["datasets"][spec["key"]] = {
                    "name": spec["name"],
                    "url": url,
                    "path": str(dest),
                    "status": "failed",
                    "error": last_err,
                    "attempted_at_utc": datetime.now(timezone.utc).isoformat(),
                }

    with open(MANIFEST_PATH, "w", encoding="utf-8") as mf:
        json.dump(results, mf, indent=2)
    logger.info("Download manifest saved to %s", MANIFEST_PATH)
    return results


if __name__ == "__main__":
    acquire_official_datasets()
