"""Runtime paths and crash logging for installed and source-tree launches."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys
from types import TracebackType
from typing import Type


APP_NAME = "REDPOINT Engineering"
PACKAGE_DIRECTORY = Path(__file__).resolve().parent
_BUNDLED_RESOURCE_ROOT = PACKAGE_DIRECTORY / "resources"
_SOURCE_RESOURCE_ROOT = PACKAGE_DIRECTORY.parents[1]

# Wheels and PyInstaller builds contain ``prism/resources/configs``. Editable
# source installs continue to use the repository's existing ``configs`` tree.
RESOURCE_ROOT = (
    _BUNDLED_RESOURCE_ROOT
    if (_BUNDLED_RESOURCE_ROOT / "configs").is_dir()
    else _SOURCE_RESOURCE_ROOT
)
CONFIG_ROOT = RESOURCE_ROOT / "configs"


def user_data_directory() -> Path:
    """Return the per-user writable application directory for this platform."""

    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return base / APP_NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "redpoint-engineering"


APP_DATA_DIRECTORY = user_data_directory()
PROJECT_DIRECTORY = APP_DATA_DIRECTORY / "projects"
EXPORT_DIRECTORY = APP_DATA_DIRECTORY / "exports"
LOG_DIRECTORY = APP_DATA_DIRECTORY / "logs"
AUTOSAVE_DIRECTORY = APP_DATA_DIRECTORY / "autosave"


def ensure_runtime_directories() -> None:
    """Create the writable directories used by desktop applications."""

    for path in (PROJECT_DIRECTORY, EXPORT_DIRECTORY, LOG_DIRECTORY, AUTOSAVE_DIRECTORY):
        path.mkdir(parents=True, exist_ok=True)


def configuration_base_directory(config_path: str | Path) -> Path:
    """Return the root used by relative references inside one config file."""

    resolved = Path(config_path).expanduser().resolve()
    try:
        resolved.relative_to(CONFIG_ROOT.resolve())
    except ValueError:
        return resolved.parent.parent
    return RESOURCE_ROOT


def resolve_output_path(configured: str | Path, config_path: str | Path) -> Path:
    """Resolve outputs, redirecting bundled defaults to writable user storage."""

    output = Path(configured).expanduser()
    if output.is_absolute():
        return output.resolve()
    resolved_config = Path(config_path).expanduser().resolve()
    try:
        resolved_config.relative_to(CONFIG_ROOT.resolve())
    except ValueError:
        return (resolved_config.parent.parent / output).resolve()
    return (APP_DATA_DIRECTORY / output).resolve()


def configure_logging() -> Path:
    """Configure one rotating application log and return its path."""

    ensure_runtime_directories()
    log_path = LOG_DIRECTORY / "engineering.log"
    logger = logging.getLogger("redpoint.engineering")
    logger.setLevel(logging.INFO)
    if not any(
        isinstance(handler, RotatingFileHandler)
        and Path(getattr(handler, "baseFilename", "")) == log_path
        for handler in logger.handlers
    ):
        handler = RotatingFileHandler(
            log_path,
            maxBytes=2_000_000,
            backupCount=3,
            encoding="utf-8",
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
        )
        logger.addHandler(handler)
    logger.info("Starting Project PRISM")
    return log_path


def install_tk_exception_handler(root: object) -> None:
    """Log uncaught Tk callbacks and show a concise path to the crash log."""

    log_path = configure_logging()

    def report_callback_exception(
        exception_type: Type[BaseException],
        exception: BaseException,
        traceback: TracebackType | None,
    ) -> None:
        logging.getLogger("prism.gui").error(
            "Unhandled GUI callback",
            exc_info=(exception_type, exception, traceback),
        )
        from tkinter import messagebox

        messagebox.showerror(
            "Project PRISM error",
            f"{exception}\n\nDiagnostic details were written to:\n{log_path}",
        )

    setattr(root, "report_callback_exception", report_callback_exception)


