"""Detect significant peaks in linear one-sided amplitude, independent of display mode."""

from bisect import bisect_left
from dataclasses import dataclass
from math import isfinite

import numpy as np
from scipy.signal import find_peaks

from ..data.model import AnalysisError
from .spectrum import Transform


@dataclass(frozen=True)
class PeakOptions:
    limit: int = 8
    minimum_amplitude: float = 0.0
    minimum_spacing: float = 0.0
    prominence: float | None = None
    low: float = 0.0
    high: float | None = None
    exclude_dc: bool = True
    interpolate: bool = False


@dataclass(frozen=True)
class Peak:
    bin_index: int
    frequency: float
    estimated_frequency: float | None
    amplitude: float
    relative: float
    period: float | None
    prominence: float


@dataclass(frozen=True)
class PeakResult:
    peaks: tuple[Peak, ...]
    main: Peak | None
    prominence_threshold: float


def detect_peaks(transform: Transform, options: PeakOptions, *, flat: bool = False) -> PeakResult:
    high = options.high if options.high is not None else transform.fs / 2
    if (not 1 <= options.limit <= 1000
            or not all(isfinite(value) and value >= 0
                       for value in (options.low, high, options.minimum_amplitude, options.minimum_spacing))
            or (options.high is not None and high < options.low)
            or (options.prominence is not None and (not isfinite(options.prominence) or options.prominence < 0))):
        raise AnalysisError("峰值数量、频段、幅值、间距或显著性设置无效。")
    amplitude = transform.amplitude
    frequencies = transform.frequency
    maximum = float(amplitude.max())
    in_band = (frequencies >= options.low) & (frequencies <= high + abs(np.spacing(high)) * 2)
    noise_bins = amplitude[1:][in_band[1:]]
    baseline = float(np.median(noise_bins)) if len(noise_bins) >= 5 else 0.0
    fraction = maximum * 1e-9
    if options.prominence is None:
        threshold = max(fraction, min(baseline, np.finfo(float).max / 6) * 5)
    else:
        threshold = max(fraction, options.prominence)
    if maximum == 0 or not in_band.any():
        return PeakResult((), None, threshold)

    # Padding includes a genuine DC or Nyquist endpoint in the same local-max test.
    candidates, extra = find_peaks(np.r_[0.0, amplitude, 0.0],
                                  height=max(fraction, options.minimum_amplitude),
                                  prominence=threshold)
    candidates -= 1
    valid = in_band[candidates]
    if options.exclude_dc:
        valid &= candidates > 0
    if flat:
        valid &= candidates == 0
    indices = candidates[valid]
    prominences = extra["prominences"][valid]
    if not len(indices):
        return PeakResult((), None, threshold)
    order = np.argsort(-amplitude[indices], kind="stable")
    strongest = float(amplitude[indices[order[0]]])

    def make_peak(position: int) -> Peak:
        index = int(indices[position])
        frequency = float(frequencies[index])
        estimate = None
        if options.interpolate and 0 < index < len(frequencies) - 1 and all(amplitude[index - 1:index + 2] > 0):
            left, center, right = np.log(amplitude[index - 1:index + 2])
            curvature = left - 2 * center + right
            if curvature < 0:
                offset = (left - right) / (2 * curvature)
                if abs(offset) <= 0.5:
                    estimate = float(frequency + offset * transform.bin_spacing)
        period_frequency = frequency if estimate is None else estimate
        period = 1.0 / period_frequency if period_frequency > 0 else None
        if period is not None and not isfinite(period):
            period = None
        height = float(amplitude[index])
        return Peak(index, frequency, estimate, height, height / strongest, period,
                    float(prominences[position]))

    accepted_freqs = []
    selected = []
    main = None
    for position in order:
        index = indices[position]
        frequency = frequencies[index]
        where = bisect_left(accepted_freqs, frequency)
        if (where > 0 and frequency - accepted_freqs[where - 1] < options.minimum_spacing
                or where < len(accepted_freqs) and accepted_freqs[where] - frequency < options.minimum_spacing):
            continue
        peak = make_peak(position)
        if index > 0 and main is None:
            main = peak
        if len(selected) < options.limit:
            selected.append(peak)
            accepted_freqs.insert(where, frequency)
        if len(selected) >= options.limit and main is not None:
            break
    return PeakResult(tuple(selected), main, threshold)
