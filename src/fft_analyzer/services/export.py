"""Write reproducible results and associated analysis metadata locally."""

import csv
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Callable

import numpy as np
import pandas as pd

from .. import __version__
from ..core.spectrum import SpectrumOptions, SpectrumView
from ..data.model import AnalysisError, Progress, RawTable, Selection, quiet_progress
from .analysis import AnalysisResult

BATCH = 65_536


@dataclass(frozen=True)
class ExportOptions:
    items: frozenset[str]
    table_format: str = "csv"
    image_format: str = "png"
    width: int = 1600


def write_blocks(path: Path, header: tuple, count: int, block: Callable[[slice], pd.DataFrame],
                 delimiter: str, progress: Progress) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        if header:
            csv.writer(stream, delimiter=delimiter, lineterminator="\r\n").writerow(header)
        for start in range(0, count, BATCH):
            stop = min(start + BATCH, count)
            block(slice(start, stop)).to_csv(stream, sep=delimiter, index=False, header=False,
                                             lineterminator="\r\n")
            progress(f"正在写入 {path.name} · {stop:,} 行", -1)


def write_raw(path: Path, table: RawTable, delimiter: str, progress: Progress = quiet_progress) -> None:
    header = table.original_header
    if header and len(header) < table.frame.shape[1]:
        header = header + ("",) * (table.frame.shape[1] - len(header))
    write_blocks(path, header, len(table.frame), lambda rows: table.frame.iloc[rows], delimiter, progress)


def name_with_unit(name: str, unit: str) -> str:
    return f"{name} [{unit}]" if unit else name


def metadata(table: RawTable, selection: Selection, result: AnalysisResult | None,
             spectrum: SpectrumOptions, display: dict) -> dict:
    settings = {
        "version": __version__,
        "original_filename": table.source.name,
        "import": asdict(table.options),
        "original_sample_rows": len(table.frame),
        "selection": asdict(selection),
        "spectrum": asdict(spectrum),
        "display": display,
    }
    if table.generator:
        settings["generator"] = table.generator
    if result:
        settings.update({
            "analysis": asdict(result.options),
            "requested_interval_1_based": [result.requested_slice.start + 1, result.requested_slice.stop],
            "effective_interval_1_based": [result.effective_slice.start + 1, result.effective_slice.stop],
            "effective_time_s": [float(result.seconds[0]), float(result.seconds[-1])],
            "fs_hz": result.fs,
            "ts_s": 1 / result.fs,
            "effective_samples": result.sample_count,
            "record_duration_s": result.acquisition_duration,
            "first_to_last_span_s": result.timespan,
            "nyquist_hz": result.fs / 2,
            "nfft": result.nfft,
            "native_bin_spacing_hz": result.fs / result.sample_count,
            "fft_bin_spacing_hz": result.fs / result.nfft,
            "window_sum": result.channels[0].transform.weight_sum,
            "window_energy": result.channels[0].transform.weight_energy,
            "timing": asdict(result.prepared.timing),
            "repairs": result.prepared.notes,
            "peak_prominence_used": {row.channel.name: row.peaks.prominence_threshold for row in result.channels},
        })
    return settings


def write_results(parent: Path, options: ExportOptions, table: RawTable, selection: Selection,
                  result: AnalysisResult | None, spectrum: SpectrumOptions, views: tuple[SpectrumView, ...],
                  images: dict[str, bytes], display: dict, progress: Progress = quiet_progress) -> Path:
    if not options.items:
        raise AnalysisError("请选择至少一项导出内容。")
    if options.table_format not in {"csv", "txt"} or options.image_format not in {"png", "svg"}:
        raise AnalysisError("不支持所选导出格式。")
    delimiter = "," if options.table_format == "csv" else "\t"
    ext = options.table_format
    with TemporaryDirectory(dir=parent, prefix=".fft-export-") as location:
        stage = Path(location)
        if "original" in options.items:
            write_raw(stage / f"original.{ext}", table, delimiter, progress)
        if result and options.items & {"processed", "windowed"}:
            time_header = ("Sample", "Time [s]")
            columns = tuple(name_with_unit(row.channel.name, row.channel.unit) for row in result.channels)
            first = result.effective_slice.start + 1
            if "processed" in options.items:
                def processed(rows):
                    return pd.DataFrame(dict(zip(time_header + columns,
                        (np.arange(rows.start + first, rows.stop + first), result.seconds[rows],
                         *(channel.input[rows] for channel in result.channels)))))

                write_blocks(stage / f"preprocessed.{ext}", time_header + columns,
                             result.sample_count, processed, delimiter, progress)
            if "windowed" in options.items:
                def windowed(rows):
                    indices = np.arange(rows.start, rows.stop)
                    sampled = indices < result.sample_count
                    t = result.seconds[-1] + (indices + 1 - result.sample_count) / result.fs
                    t[sampled] = result.seconds[indices[sampled]]
                    weighted = np.zeros((len(indices), len(columns)))
                    for c, channel in enumerate(result.channels):
                        pos = indices[sampled]
                        weighted[sampled, c] = channel.input[pos] * result.weights[pos]
                    return pd.DataFrame(dict(zip(time_header + columns,
                        (indices + first, t, *weighted.T))))

                write_blocks(stage / f"fft_input.{ext}", time_header + columns, result.nfft,
                             windowed, delimiter, progress)
        if result and "spectrum" in options.items:
            for index, (channel, view) in enumerate(zip(result.channels, views), start=1):
                header = ("Frequency [Hz]", name_with_unit("Amplitude", channel.channel.unit))
                has_other_value = spectrum.mode not in {"amplitude", "two_sided"}
                if has_other_value:
                    header += (name_with_unit(view.name, view.unit),)

                def spectrum_block(rows):
                    data = [view.frequency[rows], view.amplitude[rows]]
                    if has_other_value:
                        data.append(view.value[rows])
                    return pd.DataFrame(dict(zip(header, data)))

                write_blocks(stage / f"spectrum_{index:02}.{ext}", header, len(view.frequency),
                             spectrum_block, delimiter, progress)
        if result and "peaks" in options.items:
            with (stage / f"peaks.{ext}").open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.writer(stream, delimiter=delimiter)
                writer.writerow(("Channel", "Unit", "Rank", "FFT bin [Hz]", "Estimated [Hz]",
                                 "Amplitude", "Relative [%]", "Period [s]", "Prominence"))
                for channel in result.channels:
                    for index, row in enumerate(channel.peaks.peaks, start=1):
                        writer.writerow((channel.channel.name, channel.channel.unit, index, row.frequency,
                                         row.estimated_frequency, row.amplitude, 100 * row.relative,
                                         row.period, row.prominence))
        for name, data in images.items():
            progress(f"正在写入 {name}", -1)
            (stage / name).write_bytes(data)
        if "config" in options.items or (result and options.items - {"original"}):
            info = metadata(table, selection, result, spectrum, display)
            if options.items & {"spectrum", "peaks"} and result:
                info["spectrum_files"] = [
                    {"channel": channel.channel.name, "unit": channel.channel.unit,
                     "file": f"spectrum_{index:02}.{ext}" if "spectrum" in options.items else None}
                    for index, channel in enumerate(result.channels, start=1)]
            (stage / "analysis.json").write_text(json.dumps(info, ensure_ascii=False, indent=2, allow_nan=False),
                                                  encoding="utf-8")
        progress("正在完成导出", 100)
        base = "FFT-" + datetime.now().strftime("%Y%m%d-%H%M%S")
        for suffix in range(1000):
            target = parent / (base if suffix == 0 else f"{base}-{suffix}")
            try:
                stage.rename(target)
                return target
            except FileExistsError:
                continue
    raise AnalysisError("生成导出目录失败，请选择其他位置。")
