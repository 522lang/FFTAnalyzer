"""Windows entry point for source and frozen builds."""

import logging
import sys
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from fft_analyzer import __version__
from fft_analyzer.data.model import Source
from fft_analyzer.services.config import configure_logging
from fft_analyzer.ui.main_window import MainWindow


def main():
    configure_logging()
    app = QApplication([sys.argv[0]])
    app.setApplicationName("FFT Analyzer")
    app.setApplicationVersion(__version__)
    app.setOrganizationName("FFTAnalyzer")
    log = logging.getLogger(__name__)
    try:
        window = MainWindow()
    except Exception:
        log.exception("Failed to initialize the analysis workspace")
        QMessageBox.critical(None, "FFT Analyzer", "无法启动分析工作区。详细信息已记录到应用日志。")
        return 1
    window.show()
    if len(sys.argv) == 2:
        QTimer.singleShot(0, lambda: window.open_source(Source.file(Path(sys.argv[1]))))
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
