"""
Online SQLite Backup, Integrity Verification & Disaster Recovery Manager (Phase 10).

Uses SQLite's Online Backup API (`sqlite3.Connection.backup`), which produces
consistent snapshots even while WAL-mode polling writes and API reads are active.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.core.config import settings

logger = logging.getLogger("cyclone_api.backup_manager")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class SQLiteBackupManager:
    """Manage atomic online SQLite backups, SHA-256 verification, retention, and restores."""

    def __init__(
        self,
        db_path: Optional[Path] = None,
        backup_dir: Optional[Path] = None,
        retention_count: Optional[int] = None,
    ) -> None:
        self._db_path = Path(db_path) if db_path is not None else None
        self._backup_dir = Path(backup_dir) if backup_dir is not None else None
        self._retention_count = retention_count

    @property
    def db_path(self) -> Path:
        return self._db_path if self._db_path is not None else settings.resolved_track_db_path

    @property
    def backup_dir(self) -> Path:
        return self._backup_dir if self._backup_dir is not None else settings.resolved_backup_dir

    @property
    def retention_count(self) -> int:
        val = self._retention_count if self._retention_count is not None else settings.backup_retention_count
        return max(1, int(val))

    def create_backup_sync(self, reason: str = "manual") -> Dict[str, Any]:
        src_path = self.db_path
        if not src_path.exists():
            raise FileNotFoundError(f"Source SQLite database not found: {src_path}")

        bdir = self.backup_dir
        bdir.mkdir(parents=True, exist_ok=True)

        now = datetime.now(timezone.utc).replace(microsecond=0)
        stamp = now.strftime("%Y%m%dT%H%M%SZ")
        base_name = f"cyclosence_tracks_{stamp}"
        final_db = bdir / f"{base_name}.db"
        idx = 1
        while final_db.exists():
            final_db = bdir / f"{base_name}_{idx}.db"
            idx += 1
        staging_db = bdir / f".{final_db.name}.tmp"

        src_conn = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True, timeout=30.0)
        dst_conn = sqlite3.connect(str(staging_db), timeout=30.0)
        try:
            src_conn.backup(dst_conn)
            dst_conn.commit()
        finally:
            dst_conn.close()
            src_conn.close()

        # Verify integrity before promotion
        chk_conn = sqlite3.connect(str(staging_db), timeout=15.0)
        try:
            row = chk_conn.execute("PRAGMA integrity_check").fetchone()
            integrity = str(row[0]) if row else "unknown"
            sv_row = chk_conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
            schema_ver = int(sv_row[0]) if sv_row and sv_row[0] is not None else None
        except Exception as exc:
            staging_db.unlink(missing_ok=True)
            raise RuntimeError(f"Backup integrity verification failed: {exc}") from exc
        finally:
            chk_conn.close()

        if integrity.lower() != "ok":
            staging_db.unlink(missing_ok=True)
            raise RuntimeError(f"Backup PRAGMA integrity_check returned '{integrity}'")

        staging_db.replace(final_db)
        sha = _sha256_file(final_db)
        (final_db.with_suffix(".db.sha256")).write_text(f"{sha}  {final_db.name}\n", encoding="utf-8")

        meta = {
            "filename": final_db.name,
            "path": str(final_db),
            "createdAt": now.isoformat(),
            "reason": reason,
            "sizeBytes": final_db.stat().st_size,
            "sha256": sha,
            "integrityCheck": integrity,
            "schemaVersion": schema_ver,
        }
        (final_db.with_suffix(".db.json")).write_text(json.dumps(meta, indent=2), encoding="utf-8")
        pruned = self.prune_old_backups_sync()
        meta["prunedCount"] = pruned
        return meta

    async def create_backup(self, reason: str = "manual") -> Dict[str, Any]:
        return await asyncio.to_thread(self.create_backup_sync, reason)

    def prune_old_backups_sync(self) -> int:
        bdir = self.backup_dir
        if not bdir.exists():
            return 0
        files = sorted(bdir.glob("cyclosence_tracks_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
        keep = self.retention_count
        pruned = 0
        for old in files[keep:]:
            for ext in ("", ".sha256", ".json"):
                target = Path(f"{old}{ext}") if ext else old
                if target.exists():
                    target.unlink(missing_ok=True)
            pruned += 1
        return pruned

    def verify_backup_sync(self, backup_file: Path) -> Dict[str, Any]:
        bf = Path(backup_file)
        if not bf.is_absolute():
            bf = self.backup_dir / bf
        if not bf.exists():
            raise FileNotFoundError(f"Backup file not found: {bf}")

        actual_sha = _sha256_file(bf)
        sha_sidecar = Path(f"{bf}.sha256")
        expected_sha = None
        sha_match = None
        if sha_sidecar.exists():
            expected_sha = sha_sidecar.read_text(encoding="utf-8").strip().split()[0]
            sha_match = (actual_sha.lower() == expected_sha.lower())

        conn = sqlite3.connect(f"file:{bf}?mode=ro", uri=True, timeout=15.0)
        try:
            row = conn.execute("PRAGMA integrity_check").fetchone()
            integrity = str(row[0]) if row else "unknown"
            cyc_cnt = conn.execute("SELECT COUNT(*) FROM cyclones").fetchone()[0]
            obs_cnt = conn.execute("SELECT COUNT(*) FROM observed_track_fixes").fetchone()[0]
        finally:
            conn.close()

        ok = (integrity.lower() == "ok") and (sha_match in (None, True))
        return {
            "filename": bf.name,
            "ok": ok,
            "integrityCheck": integrity,
            "sha256": actual_sha,
            "sha256Match": sha_match,
            "cycloneCount": int(cyc_cnt),
            "observedFixCount": int(obs_cnt),
            "sizeBytes": bf.stat().st_size,
        }

    async def verify_backup(self, backup_file: str) -> Dict[str, Any]:
        return await asyncio.to_thread(self.verify_backup_sync, Path(backup_file))

    def list_backups_sync(self) -> List[Dict[str, Any]]:
        bdir = self.backup_dir
        if not bdir.exists():
            return []
        files = sorted(bdir.glob("cyclosence_tracks_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
        out: List[Dict[str, Any]] = []
        for f in files:
            meta_file = Path(f"{f}.json")
            if meta_file.exists():
                try:
                    out.append(json.loads(meta_file.read_text(encoding="utf-8")))
                    continue
                except Exception:
                    pass
            out.append(
                {
                    "filename": f.name,
                    "path": str(f),
                    "sizeBytes": f.stat().st_size,
                    "sha256": _sha256_file(f),
                }
            )
        return out

    async def list_backups(self) -> List[Dict[str, Any]]:
        return await asyncio.to_thread(self.list_backups_sync)

    def restore_backup_sync(self, backup_file: Path, target_db_path: Optional[Path] = None) -> Dict[str, Any]:
        """Verify backup integrity/checksum, save a pre-restore copy, and restore safely."""
        bf = Path(backup_file)
        if not bf.is_absolute():
            bf = self.backup_dir / bf
        verification = self.verify_backup_sync(bf)
        if not verification["ok"]:
            raise RuntimeError(f"Refusing to restore corrupt backup {bf.name}: {verification}")

        target = Path(target_db_path) if target_db_path is not None else self.db_path
        target.parent.mkdir(parents=True, exist_ok=True)
        pre_restore_copy: Optional[str] = None
        if target.exists():
            pre_path = target.with_suffix(".db.pre_restore.bak")
            shutil.copy2(target, pre_path)
            pre_restore_copy = str(pre_path)

        src_conn = sqlite3.connect(f"file:{bf}?mode=ro", uri=True, timeout=30.0)
        dst_conn = sqlite3.connect(str(target), timeout=30.0)
        try:
            src_conn.backup(dst_conn)
            dst_conn.commit()
        finally:
            dst_conn.close()
            src_conn.close()

        chk = sqlite3.connect(str(target), timeout=15.0)
        try:
            integrity = str(chk.execute("PRAGMA integrity_check").fetchone()[0])
            cyc_cnt = int(chk.execute("SELECT COUNT(*) FROM cyclones").fetchone()[0])
        finally:
            chk.close()

        if integrity.lower() != "ok":
            raise RuntimeError(f"Restored DB failed integrity check: {integrity}")

        return {
            "status": "RESTORED",
            "sourceBackup": bf.name,
            "targetDb": str(target),
            "preRestoreCopy": pre_restore_copy,
            "integrityCheck": integrity,
            "cycloneCount": cyc_cnt,
        }


backup_manager = SQLiteBackupManager()


def _main() -> int:
    parser = argparse.ArgumentParser(description="CycloSence AI SQLite Backup & Recovery CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    c_p = sub.add_parser("create")
    c_p.add_argument("--reason", default="cli")
    sub.add_parser("list")
    v_p = sub.add_parser("verify")
    v_p.add_argument("backup_file")
    r_p = sub.add_parser("restore")
    r_p.add_argument("backup_file")
    r_p.add_argument("--target", default=None)
    args = parser.parse_args()

    if args.cmd == "create":
        print(json.dumps(backup_manager.create_backup_sync(reason=args.reason), indent=2))
    elif args.cmd == "list":
        print(json.dumps(backup_manager.list_backups_sync(), indent=2))
    elif args.cmd == "verify":
        res = backup_manager.verify_backup_sync(Path(args.backup_file))
        print(json.dumps(res, indent=2))
        return 0 if res["ok"] else 1
    elif args.cmd == "restore":
        res = backup_manager.restore_backup_sync(Path(args.backup_file), Path(args.target) if args.target else None)
        print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(_main())
