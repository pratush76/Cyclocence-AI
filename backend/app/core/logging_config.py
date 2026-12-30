"""
Structured console + rotating file logging configuration (Phase 11).

Uses separate log files per service (`cyclosence_api.log` vs `cyclosence_worker.log`)
so concurrent API and worker processes never contend on Windows file locks during rollover.
"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Dict, Optional

from app.core.config import settings

_LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
_MANAGED_HANDLER_ATTR = "_cyclosence_managed"
_UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")


def _clear_managed_handlers(target_logger: logging.Logger) -> None:
    kept = []
    for h in list(target_logger.handlers):
        if getattr(h, _MANAGED_HANDLER_ATTR, False):
            try:
                h.flush()
                h.close()
            except Exception:
                pass
        else:
            kept.append(h)
    target_logger.handlers[:] = kept


def configure_logging(
    service_name: str = "api",
    *,
    log_dir: Optional[Path] = None,
    log_to_file: Optional[bool] = None,
    max_bytes: Optional[int] = None,
    backup_count: Optional[int] = None,
    debug: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    Configure root and uvicorn loggers with console output and optional RotatingFileHandler.

    Returns metadata describing the configured file path and handler count.
    """
    resolved_dir = Path(log_dir) if log_dir is not None else settings.resolved_log_dir
    use_file = settings.log_to_file if log_to_file is None else bool(log_to_file)
    eff_max_bytes = max(128, int(settings.log_max_bytes if max_bytes is None else max_bytes))
    eff_backups = max(1, int(settings.log_backup_count if backup_count is None else backup_count))
    eff_debug = settings.app_debug if debug is None else bool(debug)

    level = logging.DEBUG if eff_debug else logging.INFO
    formatter = logging.Formatter(_LOG_FORMAT)

    root_logger = logging.getLogger()
    root_logger.setLevel(level)
    _clear_managed_handlers(root_logger)

    handlers: list[logging.Handler] = []
    stream_handler = logging.StreamHandler()
    stream_handler.setLevel(level)
    stream_handler.setFormatter(formatter)
    setattr(stream_handler, _MANAGED_HANDLER_ATTR, True)
    handlers.append(stream_handler)

    log_file: Optional[Path] = None
    if use_file:
        safe_svc = "worker" if str(service_name).strip().lower() == "worker" else "api"
        resolved_dir.mkdir(parents=True, exist_ok=True)
        log_file = resolved_dir / f"cyclosence_{safe_svc}.log"
        file_handler = RotatingFileHandler(
            filename=str(log_file),
            maxBytes=eff_max_bytes,
            backupCount=eff_backups,
            encoding="utf-8",
            delay=True,
        )
        file_handler.setLevel(level)
        file_handler.setFormatter(formatter)
        setattr(file_handler, _MANAGED_HANDLER_ATTR, True)
        handlers.append(file_handler)

    for h in handlers:
        root_logger.addHandler(h)

    # Route uvicorn loggers cleanly through the same managed handlers without duplicate lines
    for u_name in _UVICORN_LOGGERS:
        u_logger = logging.getLogger(u_name)
        _clear_managed_handlers(u_logger)
        u_logger.setLevel(level)
        u_logger.propagate = True

    return {
        "service": service_name,
        "logToFile": use_file,
        "logFile": str(log_file) if log_file else None,
        "maxBytes": eff_max_bytes,
        "backupCount": eff_backups,
        "uvicornLoggersIncluded": list(_UVICORN_LOGGERS),
    }
