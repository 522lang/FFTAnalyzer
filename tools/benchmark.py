"""Measure actual CSV load, FFT and Qt repaint on 100k or 1M input frames."""

import argparse
import ctypes as ct
import json
import os
import platform
import sys
from ctypes import wintypes as wt
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np
from PySide6 import __version__ as qt_version
from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fft_analyzer.core.spectrum import SpectrumOptions, real_transform
from fft_analyzer.data.model import Channel, Selection, Source
from fft_analyzer.data.reader import probe_source, read_table
from fft_analyzer.services.analysis import AnalysisOptions, analyze, spectra
from fft_analyzer.ui.main_window import MainWindow


class ProcessMemory(ct.Structure):
    _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD)] + [
        (name, ct.c_size_t) for name in ("PeakWorkingSetSize", "WorkingSetSize",
                                        "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
                                        "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
                                        "PagefileUsage", "PeakPagefileUsage")]


def working_set():
    counters = ProcessMemory()
    counters.cb = ct.sizeof(counters)
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wt.HANDLE
    kernel.K32GetProcessMemoryInfo.argtypes = [wt.HANDLE, ct.POINTER(ProcessMemory), wt.DWORD]
    kernel.K32GetProcessMemoryInfo.restype = wt.BOOL
    if not kernel.K32GetProcessMemoryInfo(kernel.GetCurrentProcess(), ct.byref(counters), counters.cb):
        raise ct.WinError(ct.get_last_error())
    return counters.WorkingSetSize / 1024**2, counters.PeakWorkingSetSize / 1024**2


def await_job(runner, work):
    finished = []
    failures = []

    def sampled(progress):
        begin = perf_counter()
        value = work(progress)
        return perf_counter() - begin, value

    runner.start(sampled, finished.append, failures.append)
    deadline = perf_counter() + 120
    while not finished and not failures:
        if perf_counter() > deadline:
            runner.cancel()
            raise TimeoutError("benchmark worker timeout")
        QTest.qWait(2)
    if failures:
        raise failures[0]
    return finished[0]


def measure(points, output, screenshot):
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="fft-benchmark-", dir=output.parent) as temporary:
        directory = Path(temporary)
        os.environ["FFT_ANALYZER_HOME"] = str(directory / "settings")
        source = Source.file(directory / "性能样本.csv")
        fs = 2048
        time = np.arange(points, dtype=float) / fs
        generator = np.random.default_rng(742)
        raw = np.column_stack((time,
                               2 * np.sin(2 * np.pi * 53.25 * time) + generator.normal(0, 0.08, points),
                               0.5 * np.cos(2 * np.pi * 102.4 * time) + generator.normal(0, 0.05, points)))
        np.savetxt(source.path, raw, delimiter=",", fmt=("%.12f", "%.10g", "%.10g"),
                   header="Time,SensorA,SensorB", comments="")
        del raw, time
        selection = Selection((Channel(1, "SensorA", "V"), Channel(2, "SensorB", "V")), 0)
        options = AnalysisOptions()
        spectrum_options = SpectrumOptions()
        window = MainWindow()
        window.resize(1280, 700)
        window.show()
        QTest.qWait(170)

        intervals = []
        heartbeat = QTimer(interval=12, timerType=Qt.TimerType.PreciseTimer)
        previous = perf_counter()

        def tick():
            nonlocal previous
            now = perf_counter()
            intervals.append(now - previous)
            previous = now

        baseline_working_set, _ = working_set()
        heartbeat.timeout.connect(tick)
        heartbeat.start()

        csv_seconds, imported = await_job(window.jobs, lambda progress: read_table(source, probe_source(source).options, progress))
        read_heartbeat = intervals[:]
        intervals.clear()
        analysis_seconds, result = await_job(window.jobs, lambda progress: analyze(imported, selection, options, progress))
        analysis_heartbeat = intervals[:]
        intervals.clear()
        fft_seconds, standalone_transforms = await_job(window.jobs, lambda progress: tuple(
            real_transform(row.input, result.fs, result.nfft, weights=result.weights) for row in result.channels))
        del standalone_transforms
        values = spectra(result, spectrum_options)

        def repaint(action):
            begin = perf_counter()
            action()
            QApplication.processEvents()
            window.grab()
            seconds = perf_counter() - begin
            QTest.qWait(25)
            return seconds

        time_plot_seconds = repaint(lambda: window.set_data(imported, result.prepared.raw_view, selection, infer_sampling=False))
        window.result = result
        window.views = values
        window.view_options = spectrum_options
        window.results.show_result(result)
        window.update_status()
        window.state.setText("分析完成")
        spectrum_plot_seconds = repaint(window.draw_frequency)
        zoom_seconds = repaint(lambda: window.frequency_plot.boxes[0].scaleBy((0.25, 1.0)))
        window.reset_view()
        QTest.qWait(140)
        if screenshot and not window.grab().save(str(screenshot)):
            raise OSError("Failed to save workspace screenshot")
        last, peak = working_set()
        heartbeat.stop()
        window.close()

        result = {
            "points_per_channel": points,
            "channels": 2,
            "sample_rate_hz": fs,
            "csv_mib": source.path.stat().st_size / 1024**2,
            "csv_load_s": csv_seconds,
            "analysis_s": analysis_seconds,
            "fft_both_channels_s": fft_seconds,
            "time_plot_refresh_s": time_plot_seconds,
            "spectrum_plot_refresh_s": spectrum_plot_seconds,
            "spectrum_zoom_refresh_s": zoom_seconds,
            "working_set_before_load_mib": baseline_working_set,
            "working_set_after_plot_mib": last,
            "peak_process_working_set_mib": peak,
            "heartbeat_interval_ms": heartbeat.interval(),
            "load_heartbeat_count": len(read_heartbeat),
            "load_max_gui_callback_gap_ms": max(read_heartbeat, default=0) * 1000,
            "analysis_heartbeat_count": len(analysis_heartbeat),
            "analysis_max_gui_callback_gap_ms": max(analysis_heartbeat, default=0) * 1000,
            "platform": platform.platform(),
            "platform_plugin": QApplication.platformName(),
            "python": platform.python_version(),
            "qt": qt_version,
            "cpu": os.environ.get("PROCESSOR_IDENTIFIER"),
        }
        output.write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("points", choices=(100_000, 1_000_000), type=int)
    parser.add_argument("output", type=Path)
    parser.add_argument("--screenshot", type=Path)
    args = parser.parse_args()
    application = QApplication([])
    measure(args.points, args.output.resolve(), args.screenshot)
