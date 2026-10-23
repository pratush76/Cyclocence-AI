"""
Download script for NOAA NCEI IBTrACS Version 4.01 Global Best Track Dataset.
Downloads ibtracs.ALL.list.v04r01.csv into backend/data/raw/ibtracs/.
"""

import sys
import time
import urllib.request
from pathlib import Path

IBTRACS_URL = (
    "https://www.ncei.noaa.gov/data/international-best-track-archive-for-climate-stewardship-ibtracs/"
    "v04r01/access/csv/ibtracs.ALL.list.v04r01.csv"
)

DEST_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "raw" / "ibtracs"
DEST_FILE = DEST_DIR / "ibtracs.ALL.list.v04r01.csv"


def download_ibtracs(force: bool = False) -> Path:
    DEST_DIR.mkdir(parents=True, exist_ok=True)

    if DEST_FILE.exists() and not force:
        size_mb = DEST_FILE.stat().st_size / (1024 * 1024)
        if size_mb > 250:
            print(f"[IBTrACS] File already exists: {DEST_FILE} ({size_mb:.1f} MB). Skipping download.")
            return DEST_FILE
        else:
            print(f"[IBTrACS] Incomplete file detected ({size_mb:.1f} MB). Re-downloading...")

    print(f"[IBTrACS] Downloading official global best-track dataset from:")
    print(f"          {IBTRACS_URL}")
    print(f"          Target: {DEST_FILE}")

    req = urllib.request.Request(
        IBTRACS_URL,
        headers={"User-Agent": "CycloneAI-Research/1.0 (Climate-Model-Training; contact: research@cyclone.ai)"},
    )

    start_time = time.time()
    with urllib.request.urlopen(req, timeout=60) as response:
        total_size = int(response.headers.get("Content-Length", 0))
        total_mb = total_size / (1024 * 1024)
        print(f"[IBTrACS] Total size to download: {total_mb:.1f} MB ({total_size:,} bytes)")

        downloaded = 0
        chunk_size = 1024 * 1024  # 1 MB chunk
        last_log = 0

        with open(DEST_FILE, "wb") as f_out:
            while True:
                chunk = response.read(chunk_size)
                if not chunk:
                    break
                f_out.write(chunk)
                downloaded += len(chunk)
                now = time.time()
                if now - last_log >= 5 or downloaded == total_size:
                    pct = (downloaded / total_size * 100) if total_size else 0
                    speed = (downloaded / (1024 * 1024)) / max(now - start_time, 0.001)
                    print(
                        f"  -> Progress: {downloaded / (1024 * 1024):.1f} / {total_mb:.1f} MB "
                        f"({pct:.1f}%) at {speed:.2f} MB/s"
                    )
                    last_log = now

    elapsed = time.time() - start_time
    final_size_mb = DEST_FILE.stat().st_size / (1024 * 1024)
    print(f"[IBTrACS] Download completed successfully in {elapsed:.1f}s ({final_size_mb:.1f} MB).")
    return DEST_FILE


if __name__ == "__main__":
    force_download = "--force" in sys.argv
    download_ibtracs(force=force_download)
