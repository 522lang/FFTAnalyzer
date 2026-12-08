"""AppData settings and bounded diagnostic logging."""

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path


def asset_path(relative: str) -> Path:
    root = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[3]
    return root / relative


def app_data() -> Path:
    override = os.environ.get("FFT_ANALYZER_HOME")
    if override:
        return Path(override)
    return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "FFTAnalyzer"


def configure_logging() -> None:
    directory = app_data()
    try:
        directory.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(directory / "fft-analyzer.log", maxBytes=1_000_000,
                                      backupCount=2, encoding="utf-8")
    except OSError:
        handler = logging.NullHandler()
    logging.basicConfig(level=logging.INFO, handlers=[handler],
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
