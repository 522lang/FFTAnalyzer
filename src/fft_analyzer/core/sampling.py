"""Validate sample timing and prepare a uniform, non-destructive working series."""

from dataclasses import dataclass
from math import floor, isfinite

import numpy as np

from ..data.model import (AnalysisError, FloatArray, Progress, RawTable,
                          Selection, quiet_progress)

TIME_SCALE = {"s": 1.0, "ms": 1e-3, "µs": 1e-6}
MAX_PREPARED_ROWS = 5_000_000
MAX_PREPARED_CELLS = 16_000_000


class RepairNeeded(AnalysisError):
    def __init__(self, action: str, message: str):
        super().__init__(message)
        self.action = action


@dataclass(frozen=True)
class SamplingOptions:
    method: str = "auto"
    value: float | None = None
    period_unit: str = "s"
    missing: str = "reject"
    invalid_time: str = "reject"
    duplicates: str = "reject"
    out_of_order: str = "reject"
    resample: bool = False
    jitter_percent: float = 0.5


@dataclass(frozen=True)
class Timing:
    source_timestamps: bool
    origin: float | None
    origin_unit: str
    median_step: float
    max_jitter_percent: float
    rms_jitter_percent: float
    gaps: int
    duplicate_rows: int
    out_of_order_steps: int
    invalid_time_rows: int
    dropped_signal_rows: int
    resampled: bool
    uniform_before_resampling: bool
    grid_start_s: float
    grid_end_s: float


@dataclass(frozen=True)
class RawView:
    channels: tuple[FloatArray, ...]
    seconds: FloatArray | None


@dataclass(frozen=True)
class PreparedData:
    values: tuple[FloatArray, ...]
    seconds: FloatArray
    fs: float
    timing: Timing
    notes: tuple[str, ...]
    source_rows: int
    source_indices_aligned: bool
    raw_view: RawView


def sampling_rate(options: SamplingOptions, has_time: bool) -> float | None:
    if options.method == "auto":
        if not has_time:
            raise AnalysisError("无时间戳时，请明确输入采样频率 Fs 或采样周期 Ts。")
        return None
    if options.method not in {"fs", "ts"}:
        raise AnalysisError("未知的采样方式。")
    if options.value is None or not isfinite(options.value) or options.value <= 0:
        raise AnalysisError("请填写大于零的采样频率或采样周期。")
    dt = options.value * TIME_SCALE[options.period_unit] if options.method == "ts" else 1.0 / options.value
    rate = 1.0 / dt if dt > 0 else float("inf")
    if not isfinite(dt) or not isfinite(rate) or rate <= 0:
        raise AnalysisError("采样参数超出双精度浮点数的可表示范围。")
    return rate


def raw_view(table: RawTable, selection: Selection, fs: float | None = None,
             origin: float | None = None) -> RawView:
    values = tuple(table.numeric(channel.column) for channel in selection.channels)
    seconds = None
    if selection.time_column is not None:
        time = table.numeric(selection.time_column)
        finite = time[np.isfinite(time)]
        if len(finite) == len(time) and len(time) and np.all(np.diff(finite) > 0):
            with np.errstate(over="ignore", invalid="ignore"):
                seconds = (time - (finite[0] if origin is None else origin)) * TIME_SCALE[selection.time_unit]
            if np.any(np.isinf(seconds)):
                seconds = None
    elif fs:
        seconds = (np.arange(len(table.frame), dtype=float) - (selection.start_row - 1)) / fs
    return RawView(values, seconds)


def prepare_samples(table: RawTable, selection: Selection, options: SamplingOptions,
                    progress: Progress = quiet_progress) -> PreparedData:
    if not selection.channels:
        raise AnalysisError("请至少选择一个信号通道。")
    if selection.time_column in {channel.column for channel in selection.channels}:
        raise AnalysisError("同一列不能同时作为时间戳和信号通道。")
    if len({channel.column for channel in selection.channels}) != len(selection.channels):
        raise AnalysisError("信号通道不能重复选择。")
    if selection.time_unit not in TIME_SCALE or options.period_unit not in TIME_SCALE:
        raise AnalysisError("请选择有效的时间单位。")
    if (options.missing not in {"reject", "drop", "zero", "interpolate"}
            or options.invalid_time not in {"reject", "drop"}
            or options.duplicates not in {"reject", "first", "last"}
            or options.out_of_order not in {"reject", "sort"}):
        raise AnalysisError("无效的异常数据处理方式。")
    if not 0 <= options.jitter_percent < 100:
        raise AnalysisError("采样周期偏差容差必须在 0–100% 之间。")
    start = selection.start_row - 1
    if start < 0 or len(table.frame) - start < 2:
        raise AnalysisError("从起始样本行起至少需要两个采样点。")

    has_time = selection.time_column is not None
    fs = sampling_rate(options, has_time)
    count = len(table.frame) - start
    progress("正在检查原始采样值", 8)
    values = tuple(table.numeric(channel.column)[start:] for channel in selection.channels)
    original_time = (table.numeric(selection.time_column)[start:] if has_time
                     else np.arange(count, dtype=float) / fs)
    invalid_time = ~np.isfinite(original_time)
    invalid_t_count = int(np.count_nonzero(invalid_time))
    notes = []
    if invalid_t_count:
        if not has_time:
            raise AnalysisError("以当前采样频率换算的时间跨度超出浮点范围。")
        detail = table.invalid_summary(selection.time_column, invalid_time, start)
        if options.invalid_time == "reject":
            raise RepairNeeded("invalid_time", f"时间戳包含无效值。\n{detail}")
        notes.append(f"时间戳异常 {invalid_t_count:,} 行已排除。{detail}")

    bad_signal_rows = np.zeros(count, dtype=bool)
    details = []
    for channel, samples in zip(selection.channels, values):
        bad = ~np.isfinite(samples)
        if bad.any():
            bad_signal_rows |= bad
            details.append(table.invalid_summary(channel.column, bad, start))
    if details and options.missing == "reject":
        raise RepairNeeded("missing", "信号通道包含无效值。\n" + "\n".join(details))
    drop_signal = bad_signal_rows & ~invalid_time if options.missing == "drop" else None
    dropped_signals = int(np.count_nonzero(drop_signal)) if drop_signal is not None else 0
    if dropped_signals:
        notes.append(f"含异常信号值的 {dropped_signals:,} 行已整体排除。")
    drop = invalid_time | drop_signal if dropped_signals else invalid_time
    aligned = not drop.any()
    if not aligned:
        original_time = original_time[~drop]
        values = tuple(samples[~drop] for samples in values)
    if len(original_time) < 2:
        raise AnalysisError("处理异常后有效采样点少于两个。")

    progress("正在检查时间戳顺序和采样间隔", 18)
    out_of_order = int(np.count_nonzero(original_time[1:] < original_time[:-1]))
    if out_of_order:
        if options.out_of_order == "reject":
            raise RepairNeeded("out_of_order", f"发现 {out_of_order:,} 处时间戳倒序。")
        order = np.argsort(original_time, kind="stable")
        original_time = original_time[order]
        values = tuple(samples[order] for samples in values)
        aligned = False
        notes.append(f"分析副本已按时间戳稳定排序（{out_of_order:,} 处倒序）。")
    distinct = original_time[1:] != original_time[:-1]
    duplicates = len(distinct) - int(np.count_nonzero(distinct))
    if duplicates:
        if options.duplicates == "reject":
            raise RepairNeeded("duplicates", f"发现 {duplicates:,} 行重复时间戳。")
        keep = np.r_[True, distinct] if options.duplicates == "first" else np.r_[distinct, True]
        original_time = original_time[keep]
        values = tuple(samples[keep] for samples in values)
        aligned = False
        kept = "首条" if options.duplicates == "first" else "末条"
        notes.append(f"重复时间戳保留{kept}，已排除 {duplicates:,} 行。")
    if len(original_time) < 2:
        raise AnalysisError("处理重复时间戳后有效采样点少于两个。")

    origin = float(original_time[0]) if has_time else None
    scale = TIME_SCALE[selection.time_unit] if has_time else 1.0
    with np.errstate(over="ignore", invalid="ignore"):
        seconds = (original_time - original_time[0]) * scale
    steps = np.diff(seconds)
    median = float(np.median(steps))
    if not np.isfinite(seconds).all() or not isfinite(median) or median <= 0 or (steps <= 0).any():
        raise AnalysisError("时间跨度或时间间隔超出可表示范围。请检查时间戳与时间单位。")
    with np.errstate(over="ignore", invalid="ignore"):
        ratio = steps / median
        relative = np.abs(ratio - 1)
        max_jitter = float(np.max(relative) * 100)
        rms_jitter = float(np.sqrt(np.mean(np.square(relative))) * 100)
    if not isfinite(max_jitter) or not isfinite(rms_jitter):
        raise AnalysisError("采样间隔差异超出可表示范围。")
    tolerance = options.jitter_percent / 100
    rounding = np.finfo(float).eps * max(float(seconds[-1]), median) * 8
    uniform = bool(np.all(np.abs(steps - median) <= median * tolerance + rounding))
    gaps = int(np.count_nonzero(ratio > 1.5))
    chosen_rate = fs if fs is not None else 1.0 / median
    if not isfinite(chosen_rate) or chosen_rate <= 0:
        raise AnalysisError("估算采样率超出可表示范围。")
    target_step = 1.0 / chosen_rate
    incompatible_rate = bool(abs(target_step - median) > median * tolerance + rounding)
    resampled = not uniform or incompatible_rate
    if resampled and not options.resample:
        issue = "手动采样率与时间戳计算值不一致。" if uniform else "时间戳间隔不均匀。"
        raise RepairNeeded("resample", f"{issue}\n最大周期偏差 {max_jitter:.4g}%，疑似丢帧间隔 {gaps:,} 处。"
                           f"\n中位周期 {median:.8g} s，目标周期 {target_step:.8g} s。")
    if not uniform:
        notes.append(f"最大周期偏差 {max_jitter:.4g}%，疑似丢帧间隔 {gaps:,} 处。")

    repaired = []
    for channel, samples in zip(selection.channels, values):
        bad = ~np.isfinite(samples)
        if bad.any() and options.missing == "zero":
            samples = np.where(bad, 0.0, samples)
            notes.append(f"{channel.name}：{np.count_nonzero(bad):,} 个异常值填 0。")
        if bad.any() and options.missing == "interpolate":
            if bad.all():
                raise AnalysisError(f"{channel.name} 没有可用于插值的有效采样值。")
            samples = np.interp(seconds, seconds[~bad], samples[~bad])
            notes.append(f"{channel.name}：{np.count_nonzero(bad):,} 个异常值线性插值，端点沿用最近有效值。")
        repaired.append(samples)
    values = tuple(repaired)

    source_end = float(seconds[-1])
    if resampled:
        progress("正在进行线性等间隔重采样", 27)
        span_bins = source_end * chosen_rate
        if not isfinite(span_bins) or span_bins >= MAX_PREPARED_ROWS:
            raise AnalysisError("目标重采样点数过大，请降低目标采样率或分段导入。")
        new_count = floor(span_bins + np.finfo(float).eps * max(1, span_bins) * 8) + 1
        if new_count < 2:
            raise AnalysisError("目标采样周期过长，记录范围内不足两个采样点。")
        if new_count * len(values) > MAX_PREPARED_CELLS:
            raise AnalysisError("目标重采样数据超过 1600 万个数值，请减少分析通道。")
        grid = np.arange(new_count, dtype=float) / chosen_rate
        values = tuple(np.interp(grid, seconds, samples) for samples in values)
        seconds = grid
        aligned = False
        notes.append(f"线性插值重采样至 {chosen_rate:.9g} Hz，共 {new_count:,} 点。")
        if incompatible_rate and target_step > median:
            notes.append("降采样采用线性插值，未执行抗混叠滤波。")
    timing = Timing(has_time, origin, selection.time_unit, median, max_jitter, rms_jitter,
                    gaps, duplicates, out_of_order, invalid_t_count, dropped_signals, resampled,
                    uniform, 0.0, float(seconds[-1]))
    return PreparedData(values, seconds, chosen_rate, timing, tuple(details + notes), count,
                        aligned, raw_view(table, selection, chosen_rate, origin))
