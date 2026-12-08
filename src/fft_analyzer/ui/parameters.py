"""Data selection and analysis parameters for the left-hand panel."""

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QFrame, QHBoxLayout, QHeaderView, QPushButton,
                               QScrollArea, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget)

from ..core.peaks import PeakOptions
from ..core.sampling import SamplingOptions, TIME_SCALE
from ..core.spectrum import FFTOptions, MAX_NFFT, MODES, SpectrumOptions, WINDOWS
from ..data.model import Channel, RawTable, Selection
from ..services.analysis import AnalysisOptions, Interval
from .widgets import choices, choose, entry, form, integer, label, number, table

REPAIRS = {
    "missing": (("reject", "询问"), ("drop", "排除整行"), ("interpolate", "线性插值"), ("zero", "填 0")),
    "invalid_time": (("reject", "询问"), ("drop", "排除整行")),
    "duplicates": (("reject", "询问"), ("first", "保留首条"), ("last", "保留末条")),
    "out_of_order": (("reject", "询问"), ("sort", "按时间排序")),
    "resample": ((False, "询问"), (True, "线性重采样")),
    "truncate": (("reject", "询问"), ("head", "保留区间起始"), ("tail", "保留区间末尾")),
}


class ParameterPanel(QWidget):
    analysisEdited = Signal()
    selectionEdited = Signal()
    intervalEdited = Signal()
    spectrumEdited = Signal()
    visibilityEdited = Signal()
    reviseImport = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("SidePanel")
        self.setMinimumWidth(235)
        self.updating = False
        self.raw = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        heading = QWidget(objectName="PanelHeading")
        heading_layout = QHBoxLayout(heading)
        heading_layout.setContentsMargins(11, 6, 9, 6)
        heading_layout.addWidget(label("分析参数", "heading"))
        layout.addWidget(heading)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        layout.addWidget(scroll)
        content = QWidget(objectName="SidePanel")
        scroll.setWidget(content)
        body = QVBoxLayout(content)
        body.setContentsMargins(10, 9, 10, 10)
        body.setSpacing(8)

        body.addWidget(label("数据源", "section"))
        self.file_name = label("未导入数据")
        self.file_name.setWordWrap(True)
        body.addWidget(self.file_name)
        self.edit_import = QPushButton("导入设置 / 预览")
        self.edit_import.setEnabled(False)
        self.edit_import.clicked.connect(self.reviseImport)
        body.addWidget(self.edit_import)

        body.addWidget(label("数据通道", "section"))
        self.channels = table(("通道", "单位", "分析", "显示"), editable=True)
        self.channels.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column, width in enumerate((0, 58, 39, 39)):
            if width:
                self.channels.setColumnWidth(column, width)
        self.channels.setFixedHeight(74)
        self.channels.itemChanged.connect(self.channel_edited)
        body.addWidget(self.channels)

        body.addWidget(label("采样设置", "section"))
        layout = form()
        self.time_column = choices(((None, "无时间戳"),))
        self.time_unit = choices((unit, unit) for unit in TIME_SCALE)
        self.start = integer(1, 1, 1)
        self.method = choices((("auto", "根据时间戳"), ("fs", "采样频率 Fs"), ("ts", "采样周期 Ts")))
        choose(self.method, "fs")
        self.fs = entry("", "需填写")
        self.ts = entry("", "需填写")
        self.period_unit = choices((unit, unit) for unit in TIME_SCALE)
        layout.addRow("时间戳列", self.time_column)
        layout.addRow("时间戳单位", self.time_unit)
        layout.addRow("起始样本行", self.start)
        layout.addRow("采样方式", self.method)
        layout.addRow("Fs / Hz", self.fs)
        period = QWidget()
        row = QHBoxLayout(period)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        row.addWidget(self.ts, 1)
        row.addWidget(self.period_unit)
        layout.addRow("Ts", period)
        self.sampling_form = layout
        self.period_widget = period
        body.addLayout(layout)

        body.addWidget(label("FFT 参数", "section"))
        layout = form()
        self.length = choices((("original", "原始长度"), ("fast", "自动快速长度"), ("custom", "自定义")))
        self.nfft = integer(2, MAX_NFFT, 1024)
        self.window = choices((key, values[0]) for key, values in WINDOWS.items())
        self.detrend = choices((("none", "无"), ("mean", "减去均值"), ("linear", "去除线性趋势")))
        self.spectrum_mode = choices(MODES.items())
        layout.addRow("FFT 点数", self.length)
        layout.addRow("自定义点数", self.nfft)
        layout.addRow("窗函数", self.window)
        layout.addRow("去趋势", self.detrend)
        layout.addRow("频谱类型", self.spectrum_mode)
        self.fft_form = layout
        body.addLayout(layout)

        body.addWidget(label("分析区间", "section"))
        layout = form()
        self.scope = choices(((False, "全记录"), (True, "选择区间")))
        layout.addRow("范围", self.scope)
        self.first = integer(1, 1, 1)
        self.last = integer(1, 1, 1)
        bounds = QWidget()
        row = QHBoxLayout(bounds)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        row.addWidget(self.first)
        row.addWidget(label("至"))
        row.addWidget(self.last)
        layout.addRow("样本区间", bounds)
        self.scope_form = layout
        self.bounds = bounds
        body.addLayout(layout)

        self.advanced_button = QToolButton(text="高级设置", checkable=True)
        self.advanced_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.advanced_button.setArrowType(Qt.ArrowType.RightArrow)
        body.addWidget(self.advanced_button)
        advanced = QWidget()
        body.addWidget(advanced)
        advanced.setVisible(False)
        self.advanced_button.toggled.connect(advanced.setVisible)
        self.advanced_button.toggled.connect(
            lambda visible: self.advanced_button.setArrowType(Qt.ArrowType.DownArrow if visible else Qt.ArrowType.RightArrow))
        advanced_layout = QVBoxLayout(advanced)
        advanced_layout.setContentsMargins(0, 0, 0, 0)
        advanced_layout.setSpacing(6)
        advanced_layout.addWidget(label("异常处理", "section"))
        self.repairs = {key: choices(values) for key, values in REPAIRS.items()}
        self.jitter = entry("0.5")
        self.jitter.setToolTip("间隔相对中位周期的最大允许偏差。超过 1.5 倍中位周期的间隔计为疑似丢帧。")
        layout = form()
        for key, text in (("missing", "信号异常值"), ("invalid_time", "异常时间戳"),
                          ("duplicates", "重复时间戳"), ("out_of_order", "倒序时间戳"),
                          ("resample", "不均匀采样"), ("truncate", "FFT 截断")):
            layout.addRow(text, self.repairs[key])
        layout.addRow("周期容差 / %", self.jitter)
        advanced_layout.addLayout(layout)

        advanced_layout.addWidget(label("峰值检测", "section"))
        self.peak_count = integer(1, 1000, 8)
        self.peak_amp = entry("0")
        self.peak_spacing = entry("0")
        self.peak_prominence = entry("", "自动")
        self.peak_low = entry("0")
        self.peak_high = entry("", "至奈奎斯特")
        self.peak_no_dc = QCheckBox("排除 DC")
        self.peak_no_dc.setChecked(True)
        self.peak_interpolate = QCheckBox("亚频点插值")
        layout = form()
        for title, control in (("最多峰值", self.peak_count), ("最小幅值", self.peak_amp),
                               ("最小间距 / Hz", self.peak_spacing), ("显著性", self.peak_prominence),
                               ("起始频率 / Hz", self.peak_low), ("终止频率 / Hz", self.peak_high)):
            layout.addRow(title, control)
        layout.addRow(self.peak_no_dc)
        layout.addRow(self.peak_interpolate)
        advanced_layout.addLayout(layout)

        advanced_layout.addWidget(label("频谱显示", "section"))
        self.phase_unit = choices((("deg", "角度 °"), ("rad", "弧度 rad")))
        self.phase_unwrap = QCheckBox("展开相位")
        self.phase_threshold = entry("0")
        self.db_reference = entry("1")
        self.dc = QCheckBox("显示 DC")
        self.dc.setChecked(True)
        self.markers = QCheckBox("显示峰值")
        self.markers.setChecked(True)
        self.log_x = QCheckBox("频率对数轴")
        self.log_y = QCheckBox("幅值对数轴")
        self.log_x.setToolTip("可用于非负频谱。对数横轴省略直流分量。")
        self.log_y.setToolTip("仅显示正值。相位与 dB 频谱使用线性纵轴。")
        layout = form()
        layout.addRow("相位单位", self.phase_unit)
        layout.addRow("相位幅值阈值", self.phase_threshold)
        layout.addRow("dB 参考幅值", self.db_reference)
        for control in (self.phase_unwrap, self.dc, self.markers, self.log_x, self.log_y):
            layout.addRow(control)
        advanced_layout.addLayout(layout)
        body.addStretch(1)

        self.time_column.currentIndexChanged.connect(self.time_edited)
        self.time_unit.currentIndexChanged.connect(lambda: self.signal_selection())
        self.start.valueChanged.connect(lambda: self.signal_selection())
        for control in (self.method, self.period_unit, self.length, self.window, self.detrend, *self.repairs.values()):
            control.currentIndexChanged.connect(lambda: self.signal_analysis())
        for control in (self.fs, self.ts, self.jitter, self.peak_amp, self.peak_spacing,
                        self.peak_prominence, self.peak_low, self.peak_high):
            control.editingFinished.connect(self.signal_analysis)
        for control in (self.peak_count, self.nfft):
            control.valueChanged.connect(lambda: self.signal_analysis())
        self.peak_no_dc.toggled.connect(self.signal_analysis)
        self.peak_interpolate.toggled.connect(self.signal_analysis)
        self.scope.currentIndexChanged.connect(self.signal_interval)
        self.first.editingFinished.connect(self.signal_interval)
        self.last.editingFinished.connect(self.signal_interval)
        for control in (self.spectrum_mode, self.phase_unit):
            control.currentIndexChanged.connect(self.signal_spectrum)
        for control in (self.phase_threshold, self.db_reference):
            control.editingFinished.connect(self.signal_spectrum)
        for control in (self.phase_unwrap, self.dc, self.markers, self.log_x, self.log_y):
            control.toggled.connect(self.signal_spectrum)
        self.update_rows()

    def update_rows(self):
        automatic = self.method.currentData() == "auto"
        self.sampling_form.setRowVisible(self.fs, self.method.currentData() == "fs")
        self.sampling_form.setRowVisible(self.period_widget, not automatic and self.method.currentData() == "ts")
        self.time_unit.setEnabled(self.time_column.currentData() is not None)
        self.fft_form.setRowVisible(self.nfft, self.length.currentData() == "custom")
        self.scope_form.setRowVisible(self.bounds, bool(self.scope.currentData()))
        self.window.setToolTip(WINDOWS[self.window.currentData()][1])
        mode = self.spectrum_mode.currentData()
        self.log_x.setEnabled(mode != "two_sided")
        self.log_y.setEnabled(mode not in {"phase", "db"})
        self.phase_unit.setEnabled(mode == "phase")
        self.phase_unwrap.setEnabled(mode == "phase")
        self.phase_threshold.setEnabled(mode == "phase")
        self.db_reference.setEnabled(mode == "db")

    def signal_analysis(self):
        self.update_rows()
        if not self.updating:
            self.analysisEdited.emit()

    def signal_selection(self):
        if not self.updating:
            self.selectionEdited.emit()

    def signal_interval(self):
        self.update_rows()
        if not self.updating:
            self.intervalEdited.emit()

    def signal_spectrum(self):
        self.update_rows()
        if not self.updating:
            self.spectrumEdited.emit()

    def channel_edited(self, item):
        if not self.updating:
            if item.column() == 3:
                self.visibilityEdited.emit()
            else:
                self.selectionEdited.emit()

    def time_edited(self):
        self.update_rows()
        if self.updating:
            return
        self.updating = True
        active = self.time_column.currentData()
        for row in range(self.channels.rowCount()):
            for column in (2, 3):
                item = self.channels.item(row, column)
                flags = item.flags() & ~Qt.ItemFlag.ItemIsEnabled
                item.setFlags(flags if row == active else flags | Qt.ItemFlag.ItemIsEnabled)
                if row == active:
                    item.setCheckState(Qt.CheckState.Unchecked)
        if active is None and self.method.currentData() == "auto":
            choose(self.method, "fs")
            self.fs.clear()
        self.updating = False
        self.signal_selection()

    def load(self, raw: RawTable, selection: Selection):
        self.updating = True
        self.raw = raw
        self.file_name.setText(f"{raw.source.name}   ·   {len(raw.frame):,} 行")
        self.file_name.setToolTip(str(raw.source.path or raw.source.name))
        self.edit_import.setEnabled(not bool(raw.generator))
        self.time_column.clear()
        self.time_column.addItem("无时间戳", None)
        signals = {channel.column: channel for channel in selection.channels}
        self.channels.setRowCount(len(raw.headers))
        for row, name in enumerate(raw.headers):
            self.time_column.addItem(name, row)
            text = QTableWidgetItem(name)
            text.setFlags(text.flags() & ~Qt.ItemFlag.ItemIsEditable)
            text.setToolTip(name)
            self.channels.setItem(row, 0, text)
            self.channels.setItem(row, 1, QTableWidgetItem(signals[row].unit if row in signals else ""))
            for column in (2, 3):
                item = QTableWidgetItem()
                flags = Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable
                if row != selection.time_column:
                    flags |= Qt.ItemFlag.ItemIsEnabled
                item.setFlags(flags)
                item.setCheckState(Qt.CheckState.Checked if row in signals else Qt.CheckState.Unchecked)
                self.channels.setItem(row, column, item)
        self.channels.setFixedHeight(max(51, min(143, 27 + 23 * len(raw.headers))))
        choose(self.time_column, selection.time_column)
        choose(self.time_unit, selection.time_unit)
        self.start.setMaximum(len(raw.frame))
        self.start.setValue(selection.start_row)
        choose(self.method, "auto" if selection.time_column is not None else "fs")
        if selection.time_column is None:
            self.fs.clear()
            self.ts.clear()
        for control in self.repairs.values():
            control.setCurrentIndex(0)
        choose(self.scope, False)
        self.set_interval(1, max(1, len(raw.frame) - selection.start_row + 1), full=True)
        self.updating = False
        self.update_rows()

    def set_limit(self, total):
        for control in (self.first, self.last):
            with QSignalBlocker(control):
                control.setMaximum(max(1, total))

    def set_interval(self, first, last, *, full=False):
        with QSignalBlocker(self.scope), QSignalBlocker(self.first), QSignalBlocker(self.last):
            choose(self.scope, not full)
            self.first.setMaximum(max(self.first.maximum(), last))
            self.last.setMaximum(max(self.last.maximum(), last))
            self.first.setValue(first)
            self.last.setValue(last)
        self.update_rows()

    def selection(self):
        channels = tuple(Channel(row, name, self.channels.item(row, 1).text().strip())
                         for row, name in enumerate(self.raw.headers) if row != self.time_column.currentData()
                         and self.channels.item(row, 2).checkState() == Qt.CheckState.Checked)
        return Selection(channels, self.time_column.currentData(), self.time_unit.currentData(), self.start.value())

    def visible_columns(self):
        return {row for row in range(self.channels.rowCount())
                if self.channels.item(row, 3).checkState() == Qt.CheckState.Checked}

    def analysis_options(self):
        method = self.method.currentData()
        value = (number(self.fs, "采样频率 Fs") if method == "fs" else
                 number(self.ts, "采样周期 Ts") if method == "ts" else None)
        sampling_values = {key: widget.currentData() for key, widget in self.repairs.items() if key != "truncate"}
        sampling = SamplingOptions(method, value, self.period_unit.currentData(),
                                   **sampling_values, jitter_percent=number(self.jitter, "采样周期容差"))
        fft = FFTOptions(self.length.currentData(), self.nfft.value(), self.repairs["truncate"].currentData(),
                         self.window.currentData(), self.detrend.currentData())
        peak = PeakOptions(self.peak_count.value(), number(self.peak_amp, "峰值最小幅值"),
                           number(self.peak_spacing, "峰值最小间距"),
                           number(self.peak_prominence, "峰值显著性", optional=True),
                           number(self.peak_low, "峰值频率下限"),
                           number(self.peak_high, "峰值频率上限", optional=True),
                           self.peak_no_dc.isChecked(), self.peak_interpolate.isChecked())
        interval = Interval(self.first.value(), self.last.value()) if self.scope.currentData() else Interval()
        return AnalysisOptions(sampling, fft, peak, interval)

    def spectrum_options(self):
        mode = self.spectrum_mode.currentData()
        return SpectrumOptions(mode, self.phase_unit.currentData(), self.phase_unwrap.isChecked(),
                               number(self.phase_threshold, "相位幅值阈值") if mode == "phase" else 0.0,
                               number(self.db_reference, "dB 参考幅值") if mode == "db" else 1.0)

    def log_axes(self):
        return tuple(widget.isEnabled() and widget.isChecked() for widget in (self.log_x, self.log_y))

    def common_settings(self):
        return {
            "fft_length": self.length.currentData(), "nfft": self.nfft.value(),
            "window": self.window.currentData(), "detrend": self.detrend.currentData(),
            "mode": self.spectrum_mode.currentData(), "phase": self.phase_unit.currentData(),
            "unwrap": self.phase_unwrap.isChecked(), "phase_threshold": self.phase_threshold.text(),
            "reference": self.db_reference.text(), "peak_count": self.peak_count.value(),
            "peak_amplitude": self.peak_amp.text(), "peak_spacing": self.peak_spacing.text(),
            "peak_prominence": self.peak_prominence.text(), "peak_low": self.peak_low.text(),
            "peak_high": self.peak_high.text(), "exclude_dc": self.peak_no_dc.isChecked(),
            "interpolate": self.peak_interpolate.isChecked(), "jitter": self.jitter.text(),
            "display_dc": self.dc.isChecked(), "display_markers": self.markers.isChecked(),
            "log_x": self.log_x.isChecked(), "log_y": self.log_y.isChecked(),
            "advanced": self.advanced_button.isChecked(),
        }

    def restore_common(self, settings):
        self.updating = True
        for key, widget in (("fft_length", self.length), ("window", self.window),
                            ("detrend", self.detrend), ("mode", self.spectrum_mode), ("phase", self.phase_unit)):
            if key in settings:
                choose(widget, settings[key])
        for key, widget in (("phase_threshold", self.phase_threshold), ("reference", self.db_reference),
                            ("peak_amplitude", self.peak_amp), ("peak_spacing", self.peak_spacing),
                            ("peak_prominence", self.peak_prominence), ("peak_low", self.peak_low),
                            ("peak_high", self.peak_high), ("jitter", self.jitter)):
            if isinstance(settings.get(key), str):
                widget.setText(settings[key])
        for key, widget in (("nfft", self.nfft), ("peak_count", self.peak_count)):
            if isinstance(settings.get(key), int):
                widget.setValue(settings[key])
        for key, widget in (("unwrap", self.phase_unwrap), ("exclude_dc", self.peak_no_dc),
                            ("interpolate", self.peak_interpolate), ("display_dc", self.dc),
                            ("display_markers", self.markers), ("log_x", self.log_x), ("log_y", self.log_y),
                            ("advanced", self.advanced_button)):
            if isinstance(settings.get(key), bool):
                widget.setChecked(settings[key])
        self.updating = False
        self.update_rows()
