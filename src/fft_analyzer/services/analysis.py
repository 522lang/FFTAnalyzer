"""The workflow shared by the desktop application and the public Python API."""

from dataclasses import dataclass
from math import isfinite

import numpy as np

from ..core.peaks import PeakOptions, PeakResult, detect_peaks
from ..core.sampling import PreparedData, RepairNeeded, SamplingOptions, prepare_samples
from ..core.spectrum import (FFTOptions, SpectrumOptions, SpectrumView, Transform,
                             apply_detrend, real_transform, transform_length, window_weights)
from ..core.statistics import Statistics, describe
from ..data.model import AnalysisError, Channel, FloatArray, Progress, RawTable, Selection, quiet_progress


@dataclass(frozen=True)
class Interval:
    first: int = 1                 # 1-based, inclusive, on the prepared timeline
    last: int | None = None        # None means through the last prepared sample


@dataclass(frozen=True)
class AnalysisOptions:
    sampling: SamplingOptions = SamplingOptions()
    fft: FFTOptions = FFTOptions()
    peak: PeakOptions = PeakOptions()
    interval: Interval = Interval()


@dataclass(frozen=True)
class ChannelResult:
    channel: Channel
    input: FloatArray             # After detrending, before windowing and padding
    statistics: Statistics       # Effective interval, before detrending/windowing
    transform: Transform
    peaks: PeakResult


@dataclass(frozen=True)
class AnalysisResult:
    selection: Selection
    options: AnalysisOptions
    prepared: PreparedData
    requested_slice: slice
    effective_slice: slice
    weights: FloatArray
    channels: tuple[ChannelResult, ...]

    @property
    def seconds(self) -> FloatArray:
        return self.prepared.seconds[self.effective_slice]

    @property
    def fs(self) -> float:
        return self.prepared.fs

    @property
    def sample_count(self) -> int:
        return len(self.weights)

    @property
    def nfft(self) -> int:
        return self.channels[0].transform.nfft

    @property
    def acquisition_duration(self) -> float:
        return self.sample_count / self.fs

    @property
    def timespan(self) -> float:
        return float(self.seconds[-1] - self.seconds[0])

    def padded_seconds(self) -> FloatArray:
        if self.nfft == self.sample_count:
            return self.seconds
        # Only the synthetic zero-padding points need extrapolated timestamps.
        extra = self.seconds[-1] + np.arange(1, self.nfft - self.sample_count + 1) / self.fs
        return np.r_[self.seconds, extra]

    def windowed(self, channel: ChannelResult) -> FloatArray:
        weighted = channel.input * self.weights
        if self.nfft > self.sample_count:
            return np.pad(weighted, (0, self.nfft - self.sample_count))
        return weighted


def analyze(table: RawTable, selection: Selection, options: AnalysisOptions,
            progress: Progress = quiet_progress, *, prepared: PreparedData | None = None) -> AnalysisResult:
    if prepared is None:
        prepared = prepare_samples(table, selection, options.sampling, progress)
    total = len(prepared.seconds)
    interval = options.interval
    begin = interval.first - 1
    end = interval.last if interval.last is not None else total
    if not 0 <= begin < end <= total or end - begin < 2:
        raise AnalysisError(f"区间需位于 1–{total:,}，并至少包含两个采样点。")
    requested = slice(begin, end)
    nfft = transform_length(end - begin, options.fft)
    if nfft < end - begin:
        if options.fft.truncate == "head":
            end = begin + nfft
        elif options.fft.truncate == "tail":
            begin = end - nfft
        else:
            raise RepairNeeded("truncate", f"FFT 长度 {nfft:,} 小于区间样本数 {end - begin:,}，继续分析需要截断。")
    period = (end - begin) / prepared.fs
    if not isfinite(period):
        raise AnalysisError("记录时长超出可表示范围。")
    if (nfft // 2 + 1) * len(selection.channels) > 16_000_000:
        raise AnalysisError("频谱数据超过 1600 万个频点，请缩短 FFT 或减少同时分析的通道。")
    effective = slice(begin, end)
    window = window_weights(end - begin, options.fft.window)
    results = []
    for index, (channel, series) in enumerate(zip(selection.channels, prepared.values)):
        progress(f"正在计算 {channel.name} 的 FFT", 32 + index * 65 // len(selection.channels))
        segment = series[effective]
        stats = describe(segment)
        with np.errstate(over="ignore", invalid="ignore"):
            samples = apply_detrend(segment, options.fft.detrend)
        transform = real_transform(samples, prepared.fs, nfft, options.fft.window, weights=window)
        progress(f"正在检测 {channel.name} 的峰值", 32 + (index * 65 + 35) // len(selection.channels))
        flat = bool(np.all(samples == samples[0]))
        # Linear detrending of a mathematically constant can leave roundoff.
        if stats.peak_to_peak == 0:
            flat = True
        peaks = detect_peaks(transform, options.peak, flat=flat)
        results.append(ChannelResult(channel, samples, stats, transform, peaks))
    progress("计算完成", 100)
    return AnalysisResult(selection, options, prepared, requested, effective, window, tuple(results))


def spectra(result: AnalysisResult, options: SpectrumOptions,
            progress: Progress = quiet_progress) -> tuple[SpectrumView, ...]:
    views = []
    for index, channel in enumerate(result.channels):
        progress(f"正在准备 {channel.channel.name} 的频谱", index * 100 // len(result.channels))
        views.append(channel.transform.spectrum(options, channel.channel.unit))
    return tuple(views)
