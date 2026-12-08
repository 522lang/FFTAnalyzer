"""Sampling information, per-channel statistics, and sortable peak table."""

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QHeaderView, QListWidget, QTabWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from .widgets import NumericItem, fmt, label, table

SAMPLE_FIELDS = (
    "采样频率 / Hz", "采样周期 / s", "有效样本 / 点", "FFT 长度 / 点",
    "记录时长 N/Fs / s", "首末点跨度 / s", "奈奎斯特 / Hz",
    "原始间隔 Fs/N / Hz", "FFT 间隔 Fs/NFFT / Hz", "最大周期偏差 / %",
    "周期 RMS 偏差 / %", "疑似丢帧间隔 / 处",
)
STAT_FIELDS = ("最大值", "最小值", "平均值", "中位数", "方差", "标准差", "RMS", "峰峰值", "样本数")


class ResultPanel(QWidget):
    peakSelected = Signal(int, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("SidePanel")
        self.setMinimumWidth(246)
        self.result = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        heading = QWidget(objectName="PanelHeading")
        top = QHBoxLayout(heading)
        top.setContentsMargins(11, 6, 9, 6)
        top.addWidget(label("分析结果", "heading"))
        layout.addWidget(heading)

        body = QWidget()
        layout.addWidget(body, 1)
        content = QVBoxLayout(body)
        content.setContentsMargins(9, 8, 9, 9)
        content.setSpacing(6)
        self.channel = QComboBox()
        self.channel.setPlaceholderText("选择结果通道")
        self.channel.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.channel.setMinimumContentsLength(9)
        self.channel.currentIndexChanged.connect(self.update_channel)
        content.addWidget(self.channel)

        summary = QHBoxLayout()
        summary.addWidget(label("主频 · 非直流", "section"))
        summary.addStretch(1)
        content.addLayout(summary)
        self.main_frequency = label("—", "metric")
        self.main_frequency.setMinimumHeight(34)
        content.addWidget(self.main_frequency)
        self.main_amplitude = label("等待分析")
        self.main_amplitude.setWordWrap(True)
        content.addWidget(self.main_amplitude)

        self.tabs = QTabWidget()
        self.samples = self.property_table(SAMPLE_FIELDS)
        self.stats = self.property_table(STAT_FIELDS)
        self.notes = QListWidget()
        self.notes.setWordWrap(True)
        self.tabs.addTab(self.samples, "采样信息")
        self.tabs.addTab(self.stats, "时域统计")
        self.tabs.addTab(self.notes, "处理记录")
        self.tabs.setMinimumHeight(136)
        content.addWidget(self.tabs, 4)

        content.addWidget(label("峰值列表", "section"))
        self.peaks = table(("#", "频点 / Hz", "估计 / Hz", "幅值", "相对 / %", "周期 / s", "显著性"))
        for index, width in enumerate((30, 75, 75, 69, 65, 70, 70)):
            self.peaks.setColumnWidth(index, width)
        self.peaks.setColumnHidden(2, True)
        self.peaks.setSortingEnabled(True)
        self.peaks.sortByColumn(3, Qt.SortOrder.DescendingOrder)
        self.peaks.setMinimumHeight(102)
        self.peaks.itemSelectionChanged.connect(self.selected_peak)
        content.addWidget(self.peaks, 3)
        self.peak_caption = label("点击峰值定位频谱")
        self.peak_caption.setWordWrap(True)
        content.addWidget(self.peak_caption)

    @staticmethod
    def property_table(fields):
        result = table(("指标", "数值"))
        result.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        result.setRowCount(len(fields))
        for row, name in enumerate(fields):
            result.setItem(row, 0, QTableWidgetItem(name))
            result.setItem(row, 1, NumericItem(None))
        return result

    @staticmethod
    def set_values(grid, values):
        for row, value in enumerate(values):
            item = NumericItem(value)
            item.setToolTip(fmt(value))
            grid.setItem(row, 1, item)

    def show_result(self, result):
        old_channel = self.channel.currentData()
        self.result = result
        with QSignalBlocker(self.channel):
            self.channel.clear()
            if result:
                for row in result.channels:
                    channel = row.channel
                    name = f"{channel.name} [{channel.unit}]" if channel.unit else channel.name
                    self.channel.addItem(name, channel.column)
                    self.channel.setItemData(self.channel.count() - 1, name, Qt.ItemDataRole.ToolTipRole)
                index = self.channel.findData(old_channel)
                self.channel.setCurrentIndex(max(0, index))
        if result:
            timing = result.prepared.timing
            values = (result.fs, 1 / result.fs, result.sample_count, result.nfft,
                      result.acquisition_duration, result.timespan, result.fs / 2,
                      result.fs / result.sample_count, result.fs / result.nfft,
                      timing.max_jitter_percent if timing.source_timestamps else None,
                      timing.rms_jitter_percent if timing.source_timestamps else None,
                      timing.gaps if timing.source_timestamps else None)
            self.notes.clear()
            for line in result.prepared.notes or ("本次分析未修复异常采样值。",):
                self.notes.addItem(line)
            if result.options.fft.detrend != "none":
                self.notes.addItem("FFT 输入去趋势：" + {"mean": "减去均值", "linear": "线性拟合"}[result.options.fft.detrend])
            if result.effective_slice != result.requested_slice:
                self.notes.addItem(f"FFT 截断至样本 {result.effective_slice.start + 1}–{result.effective_slice.stop}。")
            if result.nfft > result.sample_count:
                self.notes.addItem(f"末尾补零 {result.nfft - result.sample_count:,} 点。"
                                   "真实频率分辨能力由有效记录时长和窗函数决定。")
        else:
            values = (None,) * len(SAMPLE_FIELDS)
            self.notes.clear()
        self.set_values(self.samples, values)
        self.update_channel()

    def update_channel(self):
        self.peaks.setSortingEnabled(False)
        self.peaks.setRowCount(0)
        index = self.channel.currentIndex()
        if not self.result or index < 0:
            self.main_frequency.setText("—")
            self.main_amplitude.setText("等待分析")
            self.set_values(self.stats, (None,) * len(STAT_FIELDS))
            self.peaks.setSortingEnabled(True)
            return
        row = self.result.channels[index]
        stats = row.statistics
        self.set_values(self.stats, (stats.maximum, stats.minimum, stats.mean, stats.median, stats.variance,
                                     stats.std, stats.rms, stats.peak_to_peak, stats.count))
        unit = row.channel.unit
        stats_title = f"时域统计 · {unit}" if unit else "时域统计"
        self.tabs.setTabToolTip(1, stats_title + "（有效区间，去趋势和加窗前。方差单位为平方。）")
        main = row.peaks.main
        if main:
            frequency = main.estimated_frequency if main.estimated_frequency is not None else main.frequency
            self.main_frequency.setText(f"{fmt(frequency)} Hz")
            self.main_amplitude.setText(f"幅值 {fmt(main.amplitude)} {unit}".rstrip() +
                                        ("  ·  插值频率" if main.estimated_frequency is not None else "  ·  FFT 频点"))
            self.main_frequency.setToolTip(f"FFT 频点 {fmt(main.frequency)} Hz")
        else:
            self.main_frequency.setText("无显著峰值")
            self.main_frequency.setToolTip("")
            self.main_amplitude.setText(f"显著性阈值 {fmt(row.peaks.prominence_threshold)} {unit}".rstrip())
        self.peaks.setColumnHidden(2, not self.result.options.peak.interpolate)
        self.peaks.setHorizontalHeaderItem(3, QTableWidgetItem(f"幅值 / {unit}" if unit else "幅值"))
        self.peaks.setRowCount(len(row.peaks.peaks))
        for position, peak in enumerate(row.peaks.peaks):
            values = (position + 1, peak.frequency, peak.estimated_frequency,
                      peak.amplitude, 100 * peak.relative, peak.period, peak.prominence)
            hint = (f"频点 {fmt(peak.frequency)} Hz\n估计 {fmt(peak.estimated_frequency)} Hz\n"
                    f"幅值 {fmt(peak.amplitude)} {unit}\n相对 {fmt(100 * peak.relative)}%"
                    f"    周期 {fmt(peak.period)} s\n显著性 {fmt(peak.prominence)} {unit}").strip()
            for column, value in enumerate(values):
                item = NumericItem(value)
                item.setData(Qt.ItemDataRole.UserRole, position)
                item.setToolTip(hint)
                self.peaks.setItem(position, column, item)
        self.peaks.setSortingEnabled(True)
        self.peak_caption.setText("点击峰值定位频谱" if row.peaks.peaks else "当前频段无符合条件的峰值")

    def selected_peak(self):
        selected = self.peaks.selectedItems()
        if not self.result or not selected or self.channel.currentIndex() < 0:
            return
        row = self.result.channels[self.channel.currentIndex()]
        index = selected[0].data(Qt.ItemDataRole.UserRole)
        if index is not None and 0 <= index < len(row.peaks.peaks):
            peak = row.peaks.peaks[index]
            self.peak_caption.setText(f"相对 {fmt(100 * peak.relative)}%  ·  周期 {fmt(peak.period)} s")
            self.peakSelected.emit(row.channel.column, peak)
