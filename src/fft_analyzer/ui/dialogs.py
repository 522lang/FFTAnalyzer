"""Import preview, text entry, signal generation, export, and preferences."""

import re
from dataclasses import dataclass

from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView,
                               QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from ..core.generator import Component, GeneratorOptions, WAVEFORMS
from ..core.sampling import TIME_SCALE
from ..data.model import AnalysisError, Channel, ImportOptions, Selection, Source
from ..data.reader import EXCEL_EXTENSIONS, probe_source
from ..services.export import ExportOptions
from .tasks import JobRunner
from .widgets import choices, choose, entry, form, integer, label, number, table

SEPARATORS = ((",", "逗号 ,"), (";", "分号 ;"), ("\t", "制表符"), ("whitespace", "连续空白"))
ENCODINGS = (("utf-8-sig", "UTF-8 / BOM"), ("gb18030", "GB18030 / GBK"),
             ("gbk", "GBK"), ("utf-16", "UTF-16 (BOM)"), ("utf-16-le", "UTF-16 LE"))
TIME_LABEL = re.compile(r"^(?:time(?:stamp)?|seconds?|t|时间戳?|时刻)(?:$|[\s_\[(（/]|(?:ms|us|µs)$)", re.I)
UNIT_LABEL = re.compile(r"[\[(（]\s*([^\])）]{1,20})\s*[\])）]\s*$")


def guess_selection(headers):
    time = next((index for index, name in enumerate(headers) if TIME_LABEL.search(name.strip())), None)
    time_label = headers[time].casefold() if time is not None else ""
    time_unit = ("µs" if any(word in time_label for word in ("µs", "μs", "us", "微秒")) else
                 "ms" if any(word in time_label for word in ("ms", "毫秒")) else "s")
    channels = []
    for index, name in enumerate(headers):
        if index != time:
            match = UNIT_LABEL.search(name)
            channels.append(Channel(index, name, match[1].strip() if match else ""))
    return Selection(tuple(channels), time, time_unit)


def error_text(error):
    if isinstance(error, AnalysisError):
        return str(error)
    if isinstance(error, PermissionError):
        return "无法访问该路径。请检查文件权限、共享状态或导出位置。"
    if isinstance(error, FileNotFoundError):
        return "找不到指定文件或目录，可能已被移动。"
    if isinstance(error, UnicodeError):
        return "此编码无法解码文件，请修改导入编码。"
    if isinstance(error, MemoryError):
        return "可用内存不足，请减少数据量或通道数量。"
    return f"{error!s}" or type(error).__name__


def buttons(accept: str, dialog):
    box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    box.button(QDialogButtonBox.StandardButton.Ok).setText(accept)
    box.button(QDialogButtonBox.StandardButton.Ok).setObjectName("PrimaryAction")
    box.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
    box.rejected.connect(dialog.reject)
    return box


@dataclass(frozen=True)
class ImportChoice:
    options: ImportOptions
    selection: Selection


class ImportDialog(QDialog):
    def __init__(self, parent, source: Source, original: ImportChoice | None = None):
        super().__init__(parent, windowTitle="导入与数据预览")
        self.source = source
        self.probe = None
        self.choice = None
        self.excel = source.extension in EXCEL_EXTENSIONS
        self.previous_selection = original.selection if original else None
        self.updating = False
        screen = parent.screen().availableGeometry()
        self.resize(min(870, screen.width()), min(535, screen.height()))
        self.runner = JobRunner(self)
        self.delay = QTimer(self, interval=230, singleShot=True)
        self.delay.timeout.connect(self.refresh)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)
        layout.addWidget(label(source.name, "heading"))
        opts = QHBoxLayout()
        self.separator = choices(SEPARATORS)
        self.encoding = choices(ENCODINGS)
        self.sheet = choices(())
        self.header = QCheckBox("首行是表头")
        self.skip = integer(0, 5_000_000, 0)
        auto = QPushButton("自动识别")
        auto.clicked.connect(lambda: self.refresh(auto=True))
        if self.excel:
            opts.addWidget(label("工作表"))
            opts.addWidget(self.sheet, 1)
        else:
            opts.addWidget(label("分隔符"))
            opts.addWidget(self.separator)
            opts.addWidget(label("编码"))
            opts.addWidget(self.encoding)
        opts.addWidget(label("跳过前置行"))
        opts.addWidget(self.skip)
        opts.addWidget(self.header)
        opts.addWidget(auto)
        layout.addLayout(opts)

        parts = QSplitter()
        self.preview = table(())
        self.preview.horizontalHeader().setMinimumSectionSize(68)
        self.preview.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.preview.verticalHeader().show()
        parts.addWidget(self.preview)
        signals = QWidget()
        rhs = QVBoxLayout(signals)
        rhs.setContentsMargins(9, 0, 0, 0)
        fields = form()
        self.time = choices(((None, "无时间戳"),))
        self.unit = choices((unit, unit) for unit in TIME_SCALE)
        self.start = integer(1, 5_000_000, 1)
        fields.addRow("时间戳列", self.time)
        fields.addRow("时间戳单位", self.unit)
        fields.addRow("起始样本行", self.start)
        rhs.addLayout(fields)
        self.channels = table(("信号列", "单位", "分析"), editable=True)
        self.channels.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.channels.setColumnWidth(1, 64)
        self.channels.setColumnWidth(2, 42)
        rhs.addWidget(self.channels, 1)
        parts.addWidget(signals)
        parts.setSizes((560, 280))
        layout.addWidget(parts, 1)
        self.message = label("")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.buttons = buttons("导入", self)
        self.ok = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.buttons.accepted.connect(self.confirm)
        layout.addWidget(self.buttons)

        for combo in (self.separator, self.encoding):
            combo.currentIndexChanged.connect(self.schedule)
        self.skip.valueChanged.connect(self.schedule)
        self.header.toggled.connect(self.schedule)
        self.sheet.currentIndexChanged.connect(self.sheet_changed)
        self.time.currentIndexChanged.connect(self.update_time_controls)
        self.finished.connect(self.runner.shutdown)
        if original:
            self.set_format(original.options)
            self.refresh(override=original.options)
        else:
            self.refresh(auto=True)

    def schedule(self):
        if not self.updating:
            self.ok.setEnabled(False)
            self.delay.start()

    def sheet_changed(self):
        if not self.updating:
            self.refresh(auto=True)

    def set_format(self, options):
        self.updating = True
        choose(self.separator, options.separator)
        choose(self.encoding, options.encoding)
        self.header.setChecked(options.header)
        self.skip.setValue(options.skip)
        choose(self.sheet, options.sheet)
        self.updating = False

    def current_format(self):
        return ImportOptions(self.separator.currentData(), self.encoding.currentData(),
                             self.header.isChecked(), self.skip.value(), self.sheet.currentData())

    def refresh(self, *, auto=False, override=None):
        self.delay.stop()
        selection = self.read_selection() if self.probe and self.channels.rowCount() else self.previous_selection
        self.ok.setEnabled(False)
        self.message.setText("正在读取预览…")
        options = None if auto else override or self.current_format()
        if options and self.excel and not self.sheet.count():
            options = override
        target_sheet = self.sheet.currentData()
        source = self.source
        self.runner.start(lambda progress: probe_source(source, options, sheet_hint=target_sheet),
                          lambda probe: self.set_preview(probe, selection), self.failure)

    def failure(self, error):
        self.ok.setEnabled(False)
        self.message.setText("读取预览失败。 " + error_text(error))
        if not self.excel and not self.probe:
            self.message.setText(self.message.text() + " 可修改分隔符、前置行或编码后重试。")

    def set_preview(self, probe, previous):
        old_headers = self.probe.headers if self.probe else None
        self.probe = probe
        self.updating = True
        self.sheet.clear()
        for sheet in probe.sheets:
            self.sheet.addItem(sheet, sheet)
        self.set_format(probe.options)
        self.updating = True
        current = previous if (previous and (old_headers is None or old_headers == probe.headers)) else None
        selection = current or guess_selection(probe.headers)
        self.time.clear()
        self.time.addItem("无时间戳", None)
        self.channels.setRowCount(len(probe.headers))
        active = {channel.column: channel for channel in selection.channels}
        for row, header in enumerate(probe.headers):
            self.time.addItem(header, row)
            name = QTableWidgetItem(header)
            name.setFlags(name.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.channels.setItem(row, 0, name)
            self.channels.setItem(row, 1, QTableWidgetItem(active[row].unit if row in active else ""))
            enabled = QTableWidgetItem()
            enabled.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            enabled.setCheckState(Qt.CheckState.Checked if row in active else Qt.CheckState.Unchecked)
            self.channels.setItem(row, 2, enabled)
        choose(self.time, selection.time_column)
        choose(self.unit, selection.time_unit)
        self.start.setValue(selection.start_row)
        self.preview.clear()
        self.preview.setColumnCount(len(probe.headers))
        self.preview.setHorizontalHeaderLabels(probe.headers)
        self.preview.setRowCount(len(probe.rows))
        for row, record in enumerate(probe.rows):
            for column, value in enumerate(record):
                self.preview.setItem(row, column, QTableWidgetItem("" if value is None else str(value)))
        self.updating = False
        self.update_time_controls()
        self.ok.setEnabled(bool(probe.headers and probe.rows))
        self.message.setText(f"预览前 {len(probe.rows)} 个样本行。起始行以表头后的首个样本为第 1 行。"
                             if probe.rows else "当前位置无样本，请调整表头或前置行设置。")

    def update_time_controls(self):
        if self.updating:
            return
        time = self.time.currentData()
        self.unit.setEnabled(time is not None)
        for row in range(self.channels.rowCount()):
            check = self.channels.item(row, 2)
            if check is not None:
                flags = Qt.ItemFlag.ItemIsUserCheckable
                check.setFlags(flags if row == time else flags | Qt.ItemFlag.ItemIsEnabled)
                if row == time:
                    check.setCheckState(Qt.CheckState.Unchecked)

    def read_selection(self):
        time = self.time.currentData()
        channels = tuple(Channel(row, self.probe.headers[row], self.channels.item(row, 1).text().strip())
                         for row in range(self.channels.rowCount()) if row != time
                         and self.channels.item(row, 2).checkState() == Qt.CheckState.Checked)
        return Selection(channels, time, self.unit.currentData(), self.start.value())

    def confirm(self):
        if not self.probe or not self.ok.isEnabled():
            return
        selection = self.read_selection()
        if not selection.channels:
            self.message.setText("请勾选至少一个信号列。")
            return
        self.choice = ImportChoice(self.probe.options, selection)
        self.accept()


class TextDialog(QDialog):
    def __init__(self, parent, text: str = ""):
        super().__init__(parent, windowTitle="文本数据")
        self.resize(590, 395)
        layout = QVBoxLayout(self)
        layout.addWidget(label("粘贴或输入样本，每行一条记录。可使用数字、科学计数法及表头。"))
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("时间,信号\n0,1.02\n0.001,1.15")
        self.text.setPlainText(text)
        layout.addWidget(self.text, 1)
        box = buttons("预览", self)
        ok = box.button(QDialogButtonBox.StandardButton.Ok)
        self.text.textChanged.connect(lambda: ok.setEnabled(not self.text.document().isEmpty()))
        ok.setEnabled(not self.text.document().isEmpty())
        box.accepted.connect(self.accept)
        layout.addWidget(box)


class GeneratorDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent, windowTitle="测试信号生成器")
        self.resize(690, 427)
        self.output = None
        body = QVBoxLayout(self)
        left = form()
        self.fs, self.duration, self.dc = entry("1000"), entry("1"), entry("0")
        left.addRow("采样频率 / Hz", self.fs)
        left.addRow("信号时长 / s", self.duration)
        left.addRow("直流偏置", self.dc)
        right = form()
        self.noise, self.seed, self.unit = entry("0"), entry("0", "留空则随机"), entry("V")
        right.addRow("附加白噪声 σ", self.noise)
        right.addRow("随机种子", self.seed)
        right.addRow("物理单位", self.unit)
        row = QHBoxLayout()
        row.addLayout(left, 1)
        row.addLayout(right, 1)
        body.addLayout(row)
        body.addWidget(label("信号分量", "section"))
        self.components = table(("波形", "频率 / Hz", "幅值 / σ", "初相位 / °", "终止频率 / Hz"))
        self.components.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.components.verticalHeader().setDefaultSectionSize(32)
        body.addWidget(self.components, 1)
        row = QHBoxLayout()
        add = QPushButton("添加分量")
        add.clicked.connect(lambda: self.add_component())
        remove = QPushButton("移除选中分量")
        remove.clicked.connect(self.remove_component)
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch(1)
        body.addLayout(row)
        hints = label("白噪声的幅值表示标准差 σ。方波、三角波和锯齿波的高次谐波可能超过奈奎斯特频率。")
        hints.setWordWrap(True)
        body.addWidget(hints)
        box = buttons("生成并分析", self)
        box.accepted.connect(self.confirm)
        body.addWidget(box)
        self.add_component(Component())

    def add_component(self, component=None):
        row = self.components.rowCount()
        if row >= 32:
            return
        item = component or Component(frequency=10, amplitude=0.5)
        self.components.insertRow(row)
        kind = choices(WAVEFORMS.items())
        choose(kind, item.waveform)
        self.components.setCellWidget(row, 0, kind)
        editors = [entry(value) for value in (item.frequency, item.amplitude, item.phase_deg, item.end_frequency)]
        for column, widget in enumerate(editors, start=1):
            self.components.setCellWidget(row, column, widget)

        def update():
            editors[0].setEnabled(kind.currentData() != "noise")
            editors[2].setEnabled(kind.currentData() != "noise")
            editors[3].setEnabled(kind.currentData() == "chirp")

        kind.currentIndexChanged.connect(update)
        update()
        self.components.selectRow(row)

    def remove_component(self):
        row = self.components.currentRow()
        if row >= 0 and self.components.rowCount() > 1:
            self.components.removeRow(row)

    def confirm(self):
        try:
            seed_text = self.seed.text().strip()
            try:
                seed = int(seed_text) if seed_text else None
            except ValueError as error:
                raise AnalysisError("随机种子必须填写整数。") from error
            options = GeneratorOptions(number(self.fs, "采样频率"), number(self.duration, "信号时长"),
                                       number(self.dc, "直流偏置"), number(self.noise, "噪声强度"),
                                       seed, self.unit.text().strip())
            components = []
            for row in range(self.components.rowCount()):
                kind, frequency, amplitude, phase, end = (self.components.cellWidget(row, i) for i in range(5))
                mode = kind.currentData()
                components.append(Component(mode, number(frequency, "分量频率") if mode != "noise" else 0,
                                            number(amplitude, "分量幅值"),
                                            number(phase, "初相位") if mode != "noise" else 0,
                                            number(end, "扫频终止频率") if mode == "chirp" else 0))
            self.output = options, tuple(components)
        except AnalysisError as error:
            QMessageBox.warning(self, "信号生成设置", str(error))
            return
        self.accept()


class ExportDialog(QDialog):
    def __init__(self, parent, has_result: bool, has_time_plot: bool, has_spectrum_plot: bool):
        super().__init__(parent, windowTitle="导出结果")
        self.resize(392, 395)
        self.output = None
        layout = QVBoxLayout(self)
        self.items = {}
        for key, text, available, checked in (
            ("original", "原始数据", True, not has_result),
            ("processed", "预处理后数据（去趋势后）", has_result, False),
            ("windowed", "实际 FFT 输入（加窗及补零后）", has_result, False),
            ("spectrum", "频谱数据（按通道）", has_result, True),
            ("peaks", "峰值列表", has_result, True),
            ("time_plot", "时域波形图片", has_time_plot, False),
            ("spectrum_plot", "频域频谱图片", has_spectrum_plot, False),
            ("config", "分析参数及元信息 JSON", True, has_result),
        ):
            checkbox = QCheckBox(text)
            checkbox.setEnabled(available)
            checkbox.setChecked(available and checked)
            self.items[key] = checkbox
            layout.addWidget(checkbox)
        fields = form()
        self.table_format = choices((("csv", "CSV · 逗号"), ("txt", "TXT · 制表符")))
        self.image_format = choices((("png", "PNG · 位图"), ("svg", "SVG · 矢量")))
        self.width = integer(320, 8192, 1600)
        fields.addRow("数据格式", self.table_format)
        fields.addRow("图片格式", self.image_format)
        fields.addRow("图片宽度 / px", self.width)
        layout.addLayout(fields)
        box = buttons("选择导出目录", self)
        box.accepted.connect(self.confirm)
        layout.addWidget(box)

    def confirm(self):
        items = frozenset(key for key, checkbox in self.items.items() if checkbox.isChecked())
        if not items:
            QMessageBox.information(self, "导出结果", "请选择至少一项导出内容。")
            return
        self.output = ExportOptions(items, self.table_format.currentData(), self.image_format.currentData(),
                                    self.width.value())
        self.accept()
