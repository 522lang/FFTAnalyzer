"""Time-domain statistics with population variance and scaled RMS."""

from dataclasses import dataclass

import numpy as np

from ..data.model import AnalysisError, FloatArray


@dataclass(frozen=True)
class Statistics:
    maximum: float
    minimum: float
    mean: float
    median: float
    variance: float
    std: float
    rms: float
    peak_to_peak: float
    count: int


def describe(values: FloatArray) -> Statistics:
    minimum = float(values.min())
    maximum = float(values.max())
    scale = max(abs(minimum), abs(maximum))
    scaled = values / scale if scale else values
    std = float(np.std(scaled) * scale)
    with np.errstate(over="ignore"):
        variance = float(np.square(std))
    peak_to_peak = maximum - minimum
    if not np.isfinite([variance, peak_to_peak]).all():
        raise AnalysisError("统计量超出浮点范围，请先换算信号单位。")
    return Statistics(maximum, minimum, float(scaled.mean() * scale), float(np.median(scaled) * scale),
                      variance, std, float(np.sqrt(np.mean(np.square(scaled))) * scale),
                      peak_to_peak, len(values))
