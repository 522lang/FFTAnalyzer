# 构建与验收记录

验收日期为 2026-12-07。测试主机为 Windows 11 x64，系统构建号 26300。构建使用 Python 3.14.3、PyInstaller 6.22.3、PySide6 6.12.1、PyQtGraph 0.14.0、NumPy 2.5.5、SciPy 1.18.1 和 Pandas 3.1.2。

## Windows 构建

| 项目 | 实际结果 |
| --- | --- |
| 发布文件 | [dist/FFTAnalyzer.exe](../dist/FFTAnalyzer.exe) |
| 文件大小 | 98,109,366 字节，93.56 MiB |
| SHA-256 | `38FA0259CC67E96545FE0D86F419CA5CB78BB1833D5968B260FCF50976EE56FB` |
| PE 文件头 | AMD64，Windows GUI 子系统 |
| 构建流程 | 项目虚拟环境从 wheel 缓存安装依赖，执行 pytest，再生成 PyInstaller 单文件 |
| 内嵌运行时 | 归档中检查到 Python、Qt Widgets、Qt SVG、Windows 平台插件、主题图标与示例数据 |

最终 EXE 从只放置程序文件的中文目录成功启动。将 PATH 限制为 Windows 系统目录并清除 Python 环境变量后，主窗口在 8.05 秒出现。进程模块检查确认 Python DLL 和 Qt Windows 平台插件均从单文件解包目录加载。 [实测构建日志](../build/validation/build.log)

## 自动化测试

构建执行 `python -m pytest -q`，共 **62 项通过**，用时 9.54 秒。测试包含整频点与非整频点信号、直流、奈奎斯特、奇偶长度、窗泄漏、补零、功率/PSD、相位、峰值插值、异常与重采样、数据保留和截断。文件用例使用实际写入的 CSV/TXT/TSV/DAT、XLSX 和 XLS，覆盖中文路径、字节序标记、GBK、工作表及多行字段。Qt 用例覆盖区间 FFT、分单位子图、频谱模式切换、PNG/SVG、配置恢复和取消后丢弃旧任务结果。

## 最终 EXE 功能验收

| 检查 | 实际结果 |
| --- | --- |
| 中文 CSV 与多通道 | 导入 2,048 行、三个信号通道，时间戳估算 Fs = 1024 Hz。按 rpm 与 g 分图。峰值文件的三个主频为 12、18、31.5 Hz。 |
| 中文 TXT 与手工 Fs | 导入 1,000 个无时间戳样本。填写 1000 Hz 后得到主频 50 Hz，单边幅值 2。 |
| 图表交互 | 对最终 EXE 的频谱执行滚轮缩放。区间变化、峰值定位、矩形缩放模式与最大化在自动化 Qt 用例中验证。 |
| 导出 | 最终 EXE 实际生成三个频谱 CSV、峰值 CSV、1600 × 625 的 PNG 和分析参数 JSON，并读取这些文件核对通道、频点与元信息。 |
| 设置持久化 | 实际写入 `%APPDATA%\FFTAnalyzer\settings.ini`。重新启动后，文件和目录选择器恢复了上次使用的路径。 |
| 正常退出 | 通过退出快捷键关闭窗体。Windows 进程检查确认最终版 UI 和 PyInstaller 引导进程均已退出。 |

[验收导出 PNG](../build/validation/导出结果/FFT-20261207-233855/spectrum.png) · [验收峰值 CSV](../build/validation/导出结果/FFT-20261207-233855/peaks.csv) · [验收参数 JSON](../build/validation/导出结果/FFT-20261207-233855/analysis.json)

## 性能实测

以原生 Windows Qt 平台插件运行源码，对每档数据实际写入并读取一个 CSV，包含一个时间戳列与两个数值通道。CPU 为 AMD64。记录单次运行，时间保留到毫秒量级。表中 FFT 计时覆盖两通道各一次加窗实值 FFT，分析计时包含数值转换、采样验证、统计、FFT 和峰值检测。图表刷新包含 Qt 事件处理和抓取已绘制画面。工作集为整个测量进程的 OS 峰值。

| 两通道，各自样本数 | CSV 大小 | 导入 | 完整分析 | 两通道 FFT | 时域刷新 | 频谱刷新 | 峰值工作集 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 100,000 | 4.11 MiB | 0.483 s | 2.288 s | 0.434 s | 91 ms | 46 ms | 314 MiB |
| 1,000,000 | 42.02 MiB | 2.784 s | 3.672 s | 0.584 s | 121 ms | 53 ms | 611 MiB |

12 ms 定时器在百万点文件读取期间触发 143 次，最长回调间隔 48 ms。完整分析期间触发 207 次，最长间隔 216 ms。该窗口上的频谱缩放刷新为 17 ms。应用峰值工作集包含 Qt、Python、源数据和计算临时数据。 [十万点原始记录](../build/validation/benchmark-100k.json) · [百万点原始记录](../build/validation/benchmark-1m.json)

从项目根目录可重跑测量。

```powershell
& './.venv/Scripts/python.exe' tools/benchmark.py 100000 build/validation/benchmark-100k.json
& './.venv/Scripts/python.exe' tools/benchmark.py 1000000 build/validation/benchmark-1m.json
```

## 测试边界

独立的干净 Windows 10/11 虚拟机未参与本次验收。Windows 10 的目标版本为 1809 或更高，依据 Qt 6.12 的平台说明。XLS/XLSX 读取和 SVG 导出通过源码测试，最终 EXE 的原生交互验收覆盖 CSV、TXT、PNG、峰值表与 JSON。当前 EXE 为未签名构建。表头已带方括号单位时，结果通道下拉框可能重复显示该单位。 [Qt 6.12 Windows 支持说明](https://doc.qt.io/qt-6.12/windows.html)
