"""Real FFT and amplitude, phase, power and density conventions."""

from dataclasses import dataclass
from math import isfinite

import numpy as np
from scipy import fft, signal

from ..data.model import AnalysisError, FloatArray

MAX_NFFT = 8_388_608
WINDOWS = {
    "boxcar": ("Rectangular · 矩形窗", "主瓣窄。非整频点信号的频谱泄漏较明显。"),
    "hann": ("Hann · 汉宁窗", "常用折中。旁瓣较低，主瓣比矩形窗宽。"),
    "hamming": ("Hamming · 海明窗", "降低近旁瓣，适合一般窄带分析。"),
    "blackman": ("Blackman", "较低旁瓣。主瓣更宽。"),
    "blackmanharris": ("Blackman-Harris", "显著降低旁瓣，便于观察强分量附近的弱谱线。"),
    "flattop": ("Flat-top · 平顶窗", "降低非整频点幅值误差。主瓣较宽，频率分辨能力相应下降。"),
}
MODES = {
    "amplitude": "单边幅度谱",
    "two_sided": "双边幅度谱",
    "phase": "相位谱",
    "power": "功率谱",
    "psd": "功率谱密度",
    "db": "dB 幅度谱",
}


@dataclass(frozen=True)
class FFTOptions:
    length: str = "original"
    nfft: int | None = None
    truncate: str = "reject"
    window: str = "boxcar"
    detrend: str = "none"


@dataclass(frozen=True)
class SpectrumOptions:
    mode: str = "amplitude"
    phase_unit: str = "deg"
    unwrap: bool = False
    phase_threshold: float = 0.0
    db_reference: float = 1.0


@dataclass(frozen=True)
class SpectrumView:
    frequency: FloatArray
    amplitude: FloatArray
    value: FloatArray
    unit: str
    name: str


def transform_length(samples: int, options: FFTOptions) -> int:
    if samples < 2:
        raise AnalysisError("FFT 至少需要两个采样点。")
    if options.length == "original":
        requested = samples
    elif options.length == "fast":
        requested = fft.next_fast_len(samples, real=True)
    elif options.length == "custom":
        requested = options.nfft
    else:
        raise AnalysisError("未知的 FFT 点数模式。")
    if not isinstance(requested, (int, np.integer)) or not 2 <= requested <= MAX_NFFT:
        raise AnalysisError(f"FFT 点数必须是 2–{MAX_NFFT:,} 之间的整数。")
    return int(requested)


def apply_detrend(samples: FloatArray, mode: str) -> FloatArray:
    if mode == "none":
        return samples
    if mode == "mean":
        return samples - np.mean(samples)
    if mode == "linear":
        return signal.detrend(samples, type="linear")
    raise AnalysisError("未知的去趋势方式。")


def window_weights(samples: int, window: str) -> FloatArray:
    if window not in WINDOWS:
        raise AnalysisError("未知的窗函数。")
    # Periodic weights match the DFT analysis convention in SciPy.
    return signal.get_window(window, samples, fftbins=True)


@dataclass(frozen=True)
class Transform:
    fs: float
    samples: int
    nfft: int
    weight_sum: float
    weight_energy: float
    frequency: FloatArray
    coefficients: np.ndarray
    amplitude: FloatArray

    @property
    def native_spacing(self) -> float:
        return self.fs / self.samples

    @property
    def bin_spacing(self) -> float:
        return self.fs / self.nfft

    def spectrum(self, options: SpectrumOptions = SpectrumOptions(), unit: str = "") -> SpectrumView:
        mode = options.mode
        if mode not in MODES:
            raise AnalysisError("未知的频谱类型。")
        amplitude = self.amplitude
        frequency = self.frequency
        value = amplitude
        value_unit = unit
        if mode == "two_sided":
            # For even NFFT, fftfreq labels the one Nyquist bin as -Fs/2.
            mirror_stop = None if self.nfft % 2 else -1
            mirrored = np.abs(self.coefficients) / abs(self.weight_sum)
            if self.nfft % 2:
                value = np.r_[mirrored[1:][::-1], mirrored]
                frequency = np.r_[-self.frequency[1:][::-1], self.frequency]
            else:
                value = np.r_[mirrored[1:][::-1], mirrored[:mirror_stop]]
                frequency = np.r_[-self.frequency[1:][::-1], self.frequency[:mirror_stop]]
            amplitude = value
        elif mode in {"psd", "power"}:
            # The periodogram uses window energy for PSD and coherent gain for
            # the power spectrum. Fold negative-frequency *power* by 2, not 4.
            divisor = np.sqrt(self.weight_energy) if mode == "psd" else abs(self.weight_sum)
            with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
                magnitude = np.abs(self.coefficients) / divisor
                if mode == "psd":
                    magnitude /= np.sqrt(self.fs)
                value = np.square(magnitude)
                fold_positive(value, self.nfft)
            if not np.isfinite(value).all():
                raise AnalysisError("频谱功率超出浮点范围，请先换算信号单位。")
            squared_unit = f"{unit or '信号单位'}²"
            value_unit = f"{squared_unit}/Hz" if mode == "psd" else squared_unit
        elif mode == "db":
            if not isfinite(options.db_reference) or options.db_reference <= 0:
                raise AnalysisError("dB 参考幅值必须为有限正数。")
            # Work in log space to prevent division overflow and bound log(0).
            value = np.full_like(amplitude, -300.0)
            valid = amplitude > 0
            value[valid] = np.maximum(-300.0, 20 * (np.log10(amplitude[valid]) - np.log10(options.db_reference)))
            value_unit = "dB"
        elif mode == "phase":
            if not isfinite(options.phase_threshold) or options.phase_threshold < 0:
                raise AnalysisError("相位显示阈值必须为有限非负数。")
            if options.phase_unit not in {"rad", "deg"}:
                raise AnalysisError("相位单位必须是度或弧度。")
            floor = max(options.phase_threshold, float(amplitude.max()) * 1e-12)
            valid = (amplitude >= floor) & (amplitude > 0)
            angle = np.angle(self.coefficients)
            if options.unwrap:
                # Unwrap each run of valid bins. Gaps do not propagate phase jumps.
                edges = np.flatnonzero(np.diff(np.r_[False, valid, False]))
                for start, stop in edges.reshape(-1, 2):
                    if stop - start > 1:
                        angle[start:stop] = np.unwrap(angle[start:stop])
            if options.phase_unit == "deg":
                angle = np.rad2deg(angle)
            value = np.where(valid, angle, np.nan)
            value_unit = "°" if options.phase_unit == "deg" else "rad"
        return SpectrumView(frequency, amplitude, value, value_unit, MODES[mode])


def fold_positive(values: FloatArray, nfft: int) -> None:
    # For odd NFFT the highest bin still has a negative-frequency partner.
    values[1:None if nfft % 2 else -1] *= 2


def real_transform(values: FloatArray, fs: float, nfft: int | None = None,
                   window: str = "boxcar", *, weights: FloatArray | None = None) -> Transform:
    if np.iscomplexobj(values):
        raise AnalysisError("当前 FFT 接口仅接受实值信号。")
    samples = np.asarray(values, dtype=float)
    n = samples.size
    nfft = n if nfft is None else nfft
    if samples.ndim != 1 or not 2 <= n <= nfft <= MAX_NFFT or not isinstance(nfft, (int, np.integer)):
        raise AnalysisError("FFT 需要一维实数序列，且点数至少等于有效样本数。")
    if not isfinite(fs) or fs <= 0 or fs / nfft == 0:
        raise AnalysisError("采样频率必须为有限正数，并产生可表示的频点间隔。")
    if not np.isfinite(samples).all():
        raise AnalysisError("FFT 输入包含 NaN、无穷值或数值溢出。")
    window_data = window_weights(n, window) if weights is None else np.asarray(weights, dtype=float)
    if window_data.shape != samples.shape or not np.isfinite(window_data).all():
        raise AnalysisError("窗权重须与实际参与 FFT 的有效样本一一对应。")
    coherent_sum = float(np.sum(window_data))
    energy = float(np.sum(np.square(window_data)))
    if not isfinite(coherent_sum) or not isfinite(energy) or coherent_sum == 0 or energy <= 0:
        raise AnalysisError("窗函数相干增益或能量无效。")
    with np.errstate(over="ignore", invalid="ignore"):
        coefficients = fft.rfft(samples * window_data, n=nfft)
        amplitude = np.abs(coefficients) / abs(coherent_sum)
        fold_positive(amplitude, nfft)
    if not np.isfinite(amplitude).all():
        raise AnalysisError("FFT 幅值超出浮点范围，请先换算信号单位。")
    # The default spacing of rfftfreq is 1/NFFT. Scaling after avoids an
    # intermediate NFFT/Fs overflow for very small sample rates.
    frequency = fft.rfftfreq(nfft) * fs
    return Transform(fs, n, nfft, coherent_sum, energy, frequency, coefficients, amplitude)
