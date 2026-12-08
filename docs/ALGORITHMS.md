# FFT 算法、归一化与时间轴约定

## 采样与区间

数字时间戳按所选的 s、ms、µs 单位换算成秒，并以首个有效时间戳为时间零点。自动采样率使用 `Fs = 1 / median(diff(t))`。采样周期手工输入模式使用 `Fs = 1 / Ts`。无时间戳时，时间轴由明确给定的 Fs 或 Ts 和原始序号构造。若排除缺失行，序号里的缺口仍按原时间间隔检查。

在处理倒序和重复时间戳之后，软件以中位周期为基准计算最大相对偏差和 RMS 相对偏差。默认容差为 0.5%，超过中位周期 1.5 倍的间隔计为疑似丢帧间隔。周期不均匀或手工采样率与测得间隔不符时，可选择分析副本线性重采样。以首个有效点为起点，用目标周期生成等间隔网格，覆盖至最后一个网格内点。大间隔会被线性跨越。线性降采样的结果仍可受混叠影响。元数据记录实际使用的处理选项、目标 Fs、网格端点、抖动、疑似丢帧、异常行数及发生的修复。

区间为待分析数据上的 1 基闭区间。自定义 FFT 点数小于区间长度时，可显式保留区间起始或末尾的 NFFT 个样本。时域统计基于实际有效区间的修复后样本，发生在去趋势与加窗之前。方差与标准差采用总体定义，RMS 为均方根。

## 实值 FFT

令 `N` 为区间和截断处理后有效样本数，`M = NFFT ≥ N`，`v[n]` 为去趋势后样本，`w[n]` 为长度 N 的周期窗。使用 SciPy 计算 `X = rfft(v × w, M)`，由 `rfftfreq` 生成频率，`f[k] = k·Fs/M`。保留窗系数和 `S = Σ w[n]`，窗能量 `E = Σ w[n]²`。相干增益为 `S/N`。快速长度使用 `scipy.fft.next_fast_len(N, real=True)`。周期窗的具体定义沿用 SciPy。 [SciPy 窗函数文档](https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.get_window.html)

| 分量 | 单边补偿系数 D |
| --- | ---: |
| 直流 k = 0 | 1 |
| M 为偶数时，k = M/2 的奈奎斯特分量 | 1 |
| 其余正频点，包括奇数 M 的最高频点 | 2 |

| 模式 | 公式 | 单位 |
| --- | --- | --- |
| 单边幅度 | `D · abs(X) / abs(S)` | U |
| 双边幅度 | `abs(X) / abs(S)`，按正负频点对称重建 | U |
| 单边功率谱 | `D · abs(X)² / S²` | U² |
| 单边 PSD | `D · abs(X)² / (Fs·E)` | U²/Hz |
| dB 幅度 | `max(-300, 20·log10(单边幅度 / 参考幅值))` | dB |
| 相位 | `arg(X)`，可在连续有效频段内展开 | rad 或 ° |

偶数长度的双边谱以 `-Fs/2` 表示唯一的奈奎斯特频点。对正交且整频点的实正弦，矩形窗的单边峰值接近信号峰值，功率谱对应的峰值为该分量 RMS 的平方。dB 的默认参考幅值为 1 U，零幅值显示为下限 −300 dB。频点幅值低于设定阈值或数值相位判定下限时，相位计为空值。按余弦约定，余弦初相位为 φ，对应正弦的频谱相位为 φ − π/2（模 2π）。

功率与 PSD 使用 SciPy periodogram 的 `spectrum` 和 `density` 约定。对所有单边频点加和有 `Σ PSD[k]·(Fs/M) = Σ(v·w)² / E`。矩形窗下等于去趋势后的时域均方值。非矩形窗下对应窗加权均方值。两种谱的比例为窗的等效噪声带宽 `Fs·E/S²`。 [SciPy periodogram 文档](https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.periodogram.html)

## 时间长度、间隔与峰值

- 记录时长为 `N/Fs`。首末点跨度为实际区间的 `t[last] − t[first]`，严格均匀时为 `(N−1)/Fs`。
- 原始频点间隔为 `Fs/N`，FFT 频点间隔为 `Fs/M`，奈奎斯特频率为 `Fs/2`。真实可分辨频差由有效记录时长、窗主瓣和信号条件决定。只改变 M 的补零是在同一频谱曲线上取更密的频点。
- 峰值在单边线性幅度谱上检测，和选择的显示模式独立。自动显著性阈值取频带内正频点幅度中位数的 5 倍与数值下限的较大者，正频点不足 5 个时使用数值下限。可由用户设置阈值。端点采用零填充邻点参加局部极大值和显著性计算。峰值间距按强峰优先施加。相对幅值以通过筛选的最高峰为 100%。
- 插值在三个相邻频点的对数幅度上拟合抛物线。表格同时保留原始频点和估计频率，幅值仍取该 FFT 频点，周期取估计频率或 FFT 频点的倒数。全零与常量信号无非直流主频。

## Python API 示例

```python
import numpy as np
from fft_analyzer.core.peaks import PeakOptions, detect_peaks
from fft_analyzer.core.spectrum import SpectrumOptions, real_transform

fs = 1000.0
t = np.arange(1000) / fs
fft = real_transform(2 * np.sin(2 * np.pi * 50 * t), fs, nfft=4000, window="hann")
peak = detect_peaks(fft, PeakOptions(limit=1)).main
psd = fft.spectrum(SpectrumOptions("psd"), unit="V")
print(peak.frequency, peak.amplitude, psd.unit)
```
