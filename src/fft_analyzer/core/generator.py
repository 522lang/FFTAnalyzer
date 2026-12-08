"""Generate real test signals without accessing files, devices or the network."""

from dataclasses import asdict, dataclass, replace
from math import isfinite
from secrets import randbits

import numpy as np
import pandas as pd
from scipy import signal

from ..data.model import AnalysisError, ImportOptions, RawTable, Source

WAVEFORMS = {
    "sine": "正弦波", "cosine": "余弦波", "square": "方波", "triangle": "三角波",
    "sawtooth": "锯齿波", "noise": "白噪声", "chirp": "线性扫频",
}


@dataclass(frozen=True)
class Component:
    waveform: str = "sine"
    frequency: float = 50.0
    amplitude: float = 2.0
    phase_deg: float = 0.0
    end_frequency: float = 150.0


@dataclass(frozen=True)
class GeneratorOptions:
    fs: float = 1000.0
    duration: float = 1.0
    dc_offset: float = 0.0
    noise_sigma: float = 0.0
    seed: int | None = 0
    unit: str = "V"


def generate(options: GeneratorOptions, components: tuple[Component, ...],
             name: str = "合成信号") -> RawTable:
    if (not all(isfinite(value) for value in (options.fs, options.duration, options.dc_offset, options.noise_sigma))
            or options.fs <= 0 or options.duration <= 0 or options.noise_sigma < 0):
        raise AnalysisError("生成信号需要有限的幅值、正数采样率/时长和非负噪声强度。")
    points = options.fs * options.duration
    if not isfinite(points) or not 2 <= points <= 5_000_000:
        raise AnalysisError("生成信号的采样点数（Fs × 时长）须在 2–5,000,000 之间。")
    if not components or len(components) > 32:
        raise AnalysisError("请添加 1–32 个信号分量。")
    seed = randbits(32) if options.seed is None else options.seed
    if not isinstance(seed, int) or not 0 <= seed < 2**32:
        raise AnalysisError("随机种子必须是 0–4294967295 的整数。")
    options = replace(options, seed=seed)
    rng = np.random.default_rng(seed)
    time = np.arange(round(points), dtype=float) / options.fs
    output = np.full_like(time, options.dc_offset)
    for component in components:
        kind = component.waveform
        if kind not in WAVEFORMS or not isfinite(component.amplitude) or component.amplitude < 0:
            raise AnalysisError("信号类型或幅值无效，幅值必须是有限非负数。")
        if kind == "noise":
            output += rng.normal(0, component.amplitude, len(time))
            continue
        if (not isfinite(component.frequency) or not 0 <= component.frequency <= options.fs / 2
                or not isfinite(component.phase_deg)):
            raise AnalysisError("起始频率须位于 0–Fs/2，并提供有限的初相位。")
        cycles = component.frequency * time
        if kind == "chirp":
            if not isfinite(component.end_frequency) or not 0 <= component.end_frequency <= options.fs / 2:
                raise AnalysisError("扫频终止频率须位于 0–Fs/2。")
            cycles += 0.5 * (component.end_frequency - component.frequency) * time * (time / options.duration)
        angle = 2 * np.pi * cycles + np.deg2rad(component.phase_deg % 360)
        if kind in {"sine", "chirp"}:
            waveform = np.sin(angle)
        elif kind == "cosine":
            waveform = np.cos(angle)
        elif kind == "square":
            waveform = signal.square(angle)
        else:
            waveform = signal.sawtooth(angle, width=0.5 if kind == "triangle" else 1.0)
        output += component.amplitude * waveform
    if options.noise_sigma:
        output += rng.normal(0, options.noise_sigma, len(time))
    if not np.isfinite(output).all():
        raise AnalysisError("合成结果超出浮点范围，请减小幅值或时长。")
    header = ("Time", "Signal")
    return RawTable(Source(name), ImportOptions(header=True), header,
                    pd.DataFrame({"Time": time, "Signal": output}), header,
                    {"options": asdict(options), "components": [asdict(item) for item in components]})
