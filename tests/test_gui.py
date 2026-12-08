import json
import os
import time
from pathlib import Path
from threading import Event

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from fft_analyzer.data.model import Source
from fft_analyzer.services.export import ExportOptions
from fft_analyzer.ui.main_window import MainWindow
from fft_analyzer.ui.tasks import JobRunner
from fft_analyzer.ui.widgets import choose


EXAMPLES = Path(__file__).parents[1] / "examples"


@pytest.fixture(scope="module")
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def wait_until(condition, timeout=10):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out waiting for GUI"
        QTest.qWait(10)


@pytest.fixture
def window(app, monkeypatch, tmp_path):
    def unexpected_message(parent, title, message):
        raise AssertionError(f"{title}: {message}")

    monkeypatch.setenv("FFT_ANALYZER_HOME", str(tmp_path / "settings"))
    monkeypatch.setattr(QMessageBox, "warning", unexpected_message)
    window = MainWindow()
    window.resize(1280, 720)
    window.show()
    app.processEvents()
    yield window
    window.close()
    app.processEvents()


def import_file(window, path):
    window.open_source(Source.file(path))
    dialog = window.import_dialog
    wait_until(dialog.ok.isEnabled)
    QTest.mouseClick(dialog.ok, Qt.MouseButton.LeftButton)
    wait_until(lambda: window.raw is not None and window.raw.source.path == path)


def test_csv_multichannel_interval_modes_and_report_exports(window, tmp_path):
    import_file(window, EXAMPLES / "motor_vibration.csv")
    wait_until(lambda: bool(window.views))
    assert window.result.sample_count == 2048 and window.result.fs == 1024
    assert len(window.frequency_plot.groups) == 2
    assert window.result.channels[0].peaks.main.frequency == pytest.approx(12)
    assert window.result.channels[1].peaks.main.frequency == pytest.approx(18)
    assert window.result.channels[2].peaks.main.frequency == pytest.approx(31.5)
    original = window.result
    window.frequency_plot.boxes[0].scaleBy((0.45, 0.9))
    assert window.result is original
    window.results.peaks.selectRow(0)
    assert window.result is original
    assert window.frequency_plot.boxes[0].viewRange()[0][1] < 300
    choose(window.parameters.scope, True)
    assert window.time_plot.region is not None
    window.time_plot.region.setRegion((0.0, 1023 / 1024))
    wait_until(lambda: window.result is not original and bool(window.views))
    assert window.result.sample_count == 1024
    changed = window.result
    choose(window.parameters.spectrum_mode, "psd")
    wait_until(lambda: window.view_options and window.view_options.mode == "psd")
    assert window.result is changed
    assert window.views[0].unit == "rpm²/Hz"
    for mode in ("two_sided", "phase", "db", "power", "psd"):
        choose(window.parameters.spectrum_mode, mode)
        wait_until(lambda: window.view_options and window.view_options.mode == mode)
        assert window.result is changed
    window.frequency_plot.zoom.setChecked(True)
    assert window.frequency_plot.boxes[0].state["mouseMode"] == window.frequency_plot.boxes[0].RectMode
    window.frequency_plot.expand.click()
    assert not window.time_plot.isVisible()
    window.frequency_plot.expand.click()
    assert window.time_plot.isVisible()
    for extension in ("png", "svg"):
        items = frozenset({"spectrum", "time_plot", "spectrum_plot", "peaks", "original", "config"})
        window.export_to(tmp_path, ExportOptions(items, "csv", extension, 1200))
        wait_until(lambda: window.jobs.active is None)
        found = list(tmp_path.glob(f"FFT-*/time.{extension}"))
        assert len(found) == 1
        if extension == "png":
            assert found[0].read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
        else:
            assert b"<svg" in found[0].read_bytes()
        info = json.loads((found[0].parent / "analysis.json").read_text(encoding="utf-8"))
        assert info["effective_samples"] == 1024 and info["spectrum"]["mode"] == "psd"
        assert (found[0].parent / "spectrum_03.csv").stat().st_size > 100


def test_txt_requires_explicit_sampling_and_settings_persist(window, app):
    import_file(window, EXAMPLES / "signal_only.txt")
    assert window.result is None
    assert window.time_plot.labels[0] == "采样序号"
    window.parameters.fs.setText("1000")
    window.actions["analyze"].trigger()
    wait_until(lambda: bool(window.views))
    assert window.result.channels[0].peaks.main.frequency == pytest.approx(50)
    assert window.result.channels[0].peaks.main.amplitude == pytest.approx(2)
    window.theme = "dark"
    window.update_theme()
    choose(window.parameters.window, "hann")
    window.actions["left"].trigger()
    window.save_settings()
    restored = MainWindow()
    assert restored.theme == "dark" and restored.parameters.window.currentData() == "hann"
    assert not restored.actions["left"].isChecked()
    restored.close()
    app.processEvents()


def test_worker_cancelled_and_old_results_are_discarded(app):
    runner = JobRunner()
    output = []
    started = Event()
    release = Event()

    def slow(progress):
        started.set()
        release.wait(3)
        return "old"

    runner.start(slow, output.append, output.append)
    wait_until(started.is_set)
    runner.start(lambda progress: "new", output.append, output.append)
    wait_until(lambda: output == ["new"])
    release.set()
    wait_until(lambda: not runner.pending)
    assert output == ["new"]
