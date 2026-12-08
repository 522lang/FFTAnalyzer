"""Native single-window analysis workflow."""

import json
import logging
from pathlib import Path

import numpy as np
from PySide6.QtCore import QSettings, QSize, QStandardPaths, Qt, QTimer
from PySide6.QtGui import QAction, QIcon, QKeySequence
from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QMainWindow, QMessageBox,
                               QProgressBar, QSizePolicy, QSplitter, QToolBar, QToolButton,
                               QVBoxLayout, QWidget)

from .. import __version__
from ..core.generator import generate
from ..core.sampling import RepairNeeded, raw_view, sampling_rate
from ..core.spectrum import SpectrumOptions
from ..data.model import AnalysisError, Channel, Selection, Source
from ..data.reader import EXCEL_EXTENSIONS, TEXT_EXTENSIONS, read_table
from ..services.analysis import analyze, spectra
from ..services.config import app_data, asset_path
from ..services.export import write_results
from .dialogs import ExportDialog, GeneratorDialog, ImportChoice, ImportDialog, TextDialog, buttons, error_text
from .parameters import REPAIRS, ParameterPanel
from .plots import PlotPane, Series
from .results import ResultPanel
from .tasks import JobRunner
from .theme import apply_theme, icon
from .widgets import choices, choose, fmt, form, label

log = logging.getLogger(__name__)
FILES = "采样数据 (*.csv *.txt *.tsv *.dat *.xlsx *.xls);;所有文件 (*.*)"
THEMES = (("system", "跟随系统"), ("light", "浅色"), ("dark", "深色"))
REPAIR_LABELS = {"drop": "排除对应的整行", "interpolate": "对分析副本线性插值", "zero": "对分析副本填 0",
                 "first": "保留每组首条", "last": "保留每组末条", "sort": "使用按时间排序的副本",
                 True: "线性重采样", "head": "保留区间起始", "tail": "保留区间末尾"}


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("FFT Analyzer")
        self.setWindowIcon(QIcon(str(asset_path("assets/FFTAnalyzer.ico"))))
        self.setAcceptDrops(True)
        screen = QApplication.primaryScreen().availableGeometry()
        self.setMinimumSize(min(850, screen.width()), min(530, screen.height()))
        self.resize(min(1380, screen.width()), min(820, screen.height()))
        self.settings = QSettings(str(app_data() / "settings.ini"), QSettings.Format.IniFormat)
        self.theme = self.settings.value("appearance/theme", "system")
        if self.theme not in dict(THEMES):
            self.theme = "system"
        self.raw = self.raw_data_view = self.result = self.prepared_cache = None
        self.views = ()
        self.view_options = None
        self.dirty = False
        self.work_kind = None
        self.time_key = None
        self.plot_expanded = None
        self.import_dialog = None
        self.analysis_input = None

        self.parameters = ParameterPanel()
        self.results = ResultPanel()
        self.time_plot = PlotPane("时域波形", True)
        self.frequency_plot = PlotPane("FFT 频谱", False)
        self.plots = QSplitter(Qt.Orientation.Vertical)
        self.plots.setChildrenCollapsible(False)
        self.plots.setHandleWidth(5)
        self.plots.addWidget(self.time_plot)
        self.plots.addWidget(self.frequency_plot)
        self.plots.setSizes((325, 360))
        self.workspace = QSplitter(Qt.Orientation.Horizontal)
        self.workspace.setChildrenCollapsible(False)
        self.workspace.setHandleWidth(5)
        for widget in (self.parameters, self.plots, self.results):
            self.workspace.addWidget(widget)
        self.workspace.setStretchFactor(0, 0)
        self.workspace.setStretchFactor(1, 1)
        self.workspace.setStretchFactor(2, 0)
        self.workspace.setSizes((260, 780, 306))
        self.setCentralWidget(self.workspace)
        self.actions = {}
        self.create_actions()
        self.create_status_bar()

        self.jobs = JobRunner(self)
        self.view_jobs = JobRunner(self)
        self.jobs.working.connect(self.working)
        self.jobs.progress.connect(self.progress)
        self.range_timer = QTimer(self, singleShot=True, interval=170)
        self.range_timer.timeout.connect(lambda: self.run_analysis())
        self.parameters.analysisEdited.connect(self.analysis_edited)
        self.parameters.selectionEdited.connect(self.selection_edited)
        self.parameters.intervalEdited.connect(self.interval_edited)
        self.parameters.spectrumEdited.connect(self.spectrum_edited)
        self.parameters.visibilityEdited.connect(self.visibility_edited)
        self.parameters.reviseImport.connect(self.revise_import)
        self.time_plot.viewOptionChanged.connect(self.time_option_changed)
        self.time_plot.regionChanged.connect(self.region_moved)
        self.time_plot.maximize.connect(lambda: self.expand_plot(self.time_plot))
        self.frequency_plot.maximize.connect(lambda: self.expand_plot(self.frequency_plot))
        self.results.peakSelected.connect(self.locate_peak)
        self.restore_settings()
        self.update_theme()
        QApplication.styleHints().colorSchemeChanged.connect(self.system_theme_changed)
        self.refresh_actions()

    def action(self, key, title, handler, shortcut=None, *, checkable=False):
        action = QAction(title, self, checkable=checkable)
        if shortcut:
            action.setShortcuts([QKeySequence(item) for item in shortcut] if isinstance(shortcut, list)
                                else [QKeySequence(shortcut)])
            action.setToolTip(f"{title} · {action.shortcut().toString(QKeySequence.SequenceFormat.NativeText)}")
        action.triggered.connect(handler)
        self.actions[key] = action
        return action

    def create_actions(self):
        self.action("open", "导入", self.open_file, "Ctrl+O")
        self.action("paste", "粘贴", self.paste, "Ctrl+V")
        self.action("analyze", "分析", lambda: self.run_analysis(),
                    ["Ctrl+Return", "Ctrl+Enter", "F5"])
        self.action("reset", "重置视图", self.reset_view)
        self.action("export", "导出", self.export, "Ctrl+S")
        self.action("settings", "设置", self.preferences)
        self.action("wave", "信号生成器", self.generator, "Ctrl+G")
        self.action("left", "参数", self.parameters.setVisible, checkable=True)
        self.action("right", "结果", self.results.setVisible, checkable=True)
        self.actions["left"].setChecked(True)
        self.actions["right"].setChecked(True)
        self.action("manual", "手动输入", self.manual_entry)
        self.action("exit", "退出", self.close, "Ctrl+Q")
        self.action("about", "关于 FFT Analyzer", self.about)
        menu = self.menuBar()
        files = menu.addMenu("文件")
        for key in ("open", "paste", "manual"):
            files.addAction(self.actions[key])
        examples = files.addMenu("内置示例")
        for title, filename in (("50 Hz 正弦波", "sine_50hz.csv"),
                                ("多通道电机与振动", "motor_vibration.csv"),
                                ("无时间戳 TXT", "signal_only.txt")):
            examples.addAction(title, lambda name=filename: self.open_source(Source.file(asset_path(f"examples/{name}"))))
        files.addSeparator()
        files.addAction(self.actions["export"])
        files.addAction(self.actions["exit"])
        view = menu.addMenu("视图")
        for key in ("reset", "left", "right"):
            view.addAction(self.actions[key])
        tools = menu.addMenu("工具")
        for key in ("analyze", "wave", "settings"):
            tools.addAction(self.actions[key])
        menu.addMenu("帮助").addAction(self.actions["about"])
        self.toolbar = QToolBar("分析工具")
        self.toolbar.setMovable(False)
        self.toolbar.setFloatable(False)
        self.toolbar.setIconSize(QSize(19, 19))
        self.toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.addToolBar(self.toolbar)
        for key in ("open", "paste", "analyze", "reset", "export", "wave", "settings"):
            if key in {"analyze", "wave"}:
                self.toolbar.addSeparator()
            self.toolbar.addAction(self.actions[key])
        self.toolbar.widgetForAction(self.actions["analyze"]).setObjectName("PrimaryAction")
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.toolbar.addWidget(spacer)
        self.toolbar.addAction(self.actions["left"])
        self.toolbar.addAction(self.actions["right"])

    def create_status_bar(self):
        bar = self.statusBar()
        self.file_status = label("未导入数据")
        self.file_status.setMaximumWidth(235)
        self.samples_status = label("N —")
        self.fs_status = label("Fs —")
        self.spacing_status = label("Δf —")
        for widget in (self.file_status, self.samples_status, self.fs_status, self.spacing_status):
            widget.setContentsMargins(8, 0, 8, 0)
            bar.addWidget(widget)
        self.state = label("就绪")
        self.state.setContentsMargins(8, 0, 8, 0)
        bar.addPermanentWidget(self.state)
        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedWidth(104)
        self.progress_bar.setFixedHeight(13)
        self.progress_bar.hide()
        self.cancel_button = QToolButton(text="取消")
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.hide()
        bar.addPermanentWidget(self.progress_bar)
        bar.addPermanentWidget(self.cancel_button)

    def update_theme(self):
        app = QApplication.instance()
        colors = apply_theme(app, self.theme, app.styleHints().colorScheme() == Qt.ColorScheme.Dark)
        for action, shape in (("open", "open"), ("paste", "paste"), ("analyze", "play"), ("reset", "reset"),
                              ("export", "export"), ("settings", "settings"), ("wave", "wave"),
                              ("left", "left"), ("right", "right")):
            self.actions[action].setIcon(icon(shape, "#ffffff" if action == "analyze" else colors.muted))
        self.time_plot.set_palette(colors)
        self.frequency_plot.set_palette(colors)

    def system_theme_changed(self):
        if self.theme == "system":
            self.update_theme()

    def preferences(self):
        dialog = QDialog(self, windowTitle="软件设置")
        layout = QVBoxLayout(dialog)
        fields = form()
        style = choices(THEMES)
        choose(style, self.theme)
        fields.addRow("界面主题", style)
        layout.addLayout(fields)
        info = label(f"配置与日志目录\n{app_data()}")
        info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        info.setWordWrap(True)
        layout.addWidget(info)
        dialog.resize(400, 145)
        box = buttons("应用", dialog)
        box.accepted.connect(dialog.accept)
        layout.addWidget(box)
        if dialog.exec():
            self.theme = style.currentData()
            self.update_theme()
            self.save_settings()

    def about(self):
        QMessageBox.about(self, "关于 FFT Analyzer",
                          f"FFT Analyzer {__version__}\n工程信号 FFT 与频谱分析\n\n"
                          "Ctrl+O  导入    Ctrl+V  粘贴\nCtrl+Enter / F5  分析    Ctrl+S  导出\n"
                          "滚轮缩放，拖动平移，双击恢复当前坐标轴。")

    def restore_settings(self):
        for key, restore in (("geometry", self.restoreGeometry), ("workspace", self.workspace.restoreState),
                             ("plots", self.plots.restoreState)):
            value = self.settings.value(f"layout/{key}")
            if value is not None:
                restore(value)
        for key, panel in (("left", self.parameters), ("right", self.results)):
            visible = self.settings.value(f"layout/{key}", True, type=bool)
            panel.setVisible(visible)
            self.actions[key].setChecked(visible)
        choose(self.time_plot.time_axis, self.settings.value("display/time_axis", "seconds"))
        self.results.tabs.setCurrentIndex(self.settings.value("layout/result_tab", 0, type=int))
        try:
            options = json.loads(self.settings.value("analysis/common", "{}"))
        except (ValueError, TypeError):
            options = {}
        if isinstance(options, dict):
            self.parameters.restore_common(options)

    def save_settings(self):
        self.settings.setValue("appearance/theme", self.theme)
        self.settings.setValue("layout/geometry", self.saveGeometry())
        self.settings.setValue("layout/workspace", self.workspace.saveState())
        if self.plot_expanded is None:
            self.settings.setValue("layout/plots", self.plots.saveState())
        self.settings.setValue("layout/left", self.actions["left"].isChecked())
        self.settings.setValue("layout/right", self.actions["right"].isChecked())
        self.settings.setValue("layout/result_tab", self.results.tabs.currentIndex())
        self.settings.setValue("display/time_axis", self.time_plot.time_axis.currentData())
        self.settings.setValue("analysis/common", json.dumps(self.parameters.common_settings(), ensure_ascii=False))
        self.settings.sync()
        if self.settings.status() != QSettings.Status.NoError:
            log.warning("Failed to save settings in %s", app_data())

    def closeEvent(self, event):
        self.range_timer.stop()
        self.jobs.shutdown()
        self.view_jobs.shutdown()
        self.save_settings()
        super().closeEvent(event)

    def refresh_actions(self):
        self.actions["analyze"].setEnabled(self.raw is not None)
        self.actions["export"].setEnabled(self.raw is not None)

    def working(self, active):
        self.progress_bar.setVisible(active)
        self.cancel_button.setVisible(active)
        if active:
            self.progress_bar.setRange(0, 0)

    def progress(self, message, percent):
        self.state.setText(message)
        self.progress_bar.setRange(0, 0 if percent < 0 else 100)
        if percent >= 0:
            self.progress_bar.setValue(percent)

    def start_job(self, kind, work, done, failed=None):
        self.work_kind = kind

        def finished(value):
            self.work_kind = None
            done(value)

        def failure(error):
            self.work_kind = None
            (failed or self.show_error)(error)

        self.jobs.start(work, finished, failure)

    def cancel(self):
        self.range_timer.stop()
        self.jobs.cancel()
        self.view_jobs.cancel()
        self.work_kind = None
        self.state.setText("已取消")

    def show_error(self, error, title="无法完成操作"):
        self.state.setText("请检查数据或设置")
        QMessageBox.warning(self, title, error_text(error))

    def last_directory(self):
        return self.settings.value("files/last_dir", QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DocumentsLocation))

    def open_file(self):
        filename, _ = QFileDialog.getOpenFileName(self, "导入采样数据", self.last_directory(), FILES)
        if filename:
            self.open_source(Source.file(filename))

    def open_source(self, source, original=None):
        if self.import_dialog is not None:
            return
        self.range_timer.stop()
        dialog = ImportDialog(self, source, original)
        self.import_dialog = dialog

        def finished(code):
            self.import_dialog = None
            if code == QDialog.DialogCode.Accepted:
                self.load_source(source, dialog.choice)
            dialog.deleteLater()

        dialog.finished.connect(finished)
        dialog.open()

    def load_source(self, source, choice, *, infer_sampling=True):
        self.state.setText("正在导入")

        def load(progress):
            raw = read_table(source, choice.options, progress)
            if choice.selection.start_row > len(raw.frame):
                raise AnalysisError(f"起始样本行超过总行数 {len(raw.frame):,}。请调整导入设置。")
            progress("正在准备时域预览", -1)
            return raw, raw_view(raw, choice.selection)

        def loaded(data):
            if source.path and source.path.parent != asset_path("examples"):
                self.settings.setValue("files/last_dir", str(source.path.parent))
            self.set_data(*data, choice.selection, infer_sampling=infer_sampling)

        self.start_job("import", load, loaded, lambda error: self.show_error(error, "导入失败"))

    def revise_import(self):
        if self.raw:
            self.open_source(self.raw.source, ImportChoice(self.raw.options, self.parameters.selection()))

    def paste(self):
        payload = QApplication.clipboard().text()
        if payload.strip():
            self.open_source(Source("剪贴板数据", text=payload))
        else:
            self.manual_entry()

    def manual_entry(self):
        dialog = TextDialog(self)
        if dialog.exec():
            self.open_source(Source("手动输入", text=dialog.text.toPlainText()))

    def generator(self):
        dialog = GeneratorDialog(self)
        if not dialog.exec():
            return
        options, components = dialog.output
        selection = Selection((Channel(1, "Signal", options.unit),), 0)
        self.state.setText("正在生成信号")

        def work(progress):
            progress("正在生成测试信号", 10)
            raw = generate(options, components)
            progress("正在准备波形", 90)
            return raw, raw_view(raw, selection)

        self.start_job("generate", work, lambda data: self.set_data(*data, selection))

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if (len(urls) == 1 and urls[0].isLocalFile()
                and Path(urls[0].toLocalFile()).suffix.lower() in TEXT_EXTENSIONS | EXCEL_EXTENSIONS):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile():
            self.open_source(Source.file(urls[0].toLocalFile()))
            event.acceptProposedAction()

    def set_data(self, table, preview, selection, *, infer_sampling=True):
        self.range_timer.stop()
        self.view_jobs.cancel()
        self.raw = table
        self.raw_data_view = preview
        self.result = self.prepared_cache = self.view_options = None
        self.views = ()
        self.dirty = False
        self.parameters.load(table, selection)
        choose(self.time_plot.time_view, "raw")
        self.results.show_result(None)
        self.frequency_plot.set_series((), "频率 / Hz", "幅值")
        self.time_key = None
        self.draw_time()
        self.refresh_actions()
        self.update_status()
        self.state.setText("已导入" if selection.time_column is not None else "请输入 Fs 或 Ts")
        if infer_sampling and selection.time_column is not None:
            self.run_analysis()

    def update_status(self):
        if self.raw:
            name = self.raw.source.name
            shown = self.file_status.fontMetrics().elidedText(name, Qt.TextElideMode.ElideMiddle, 209)
            self.file_status.setText(shown)
            self.file_status.setToolTip(name)
            samples = self.result.sample_count if self.result and not self.dirty else len(self.raw.frame)
            self.samples_status.setText(f"N {samples:,}")
        if self.result and not self.dirty:
            self.fs_status.setText(f"Fs {fmt(self.result.fs)} Hz")
            self.spacing_status.setText(f"Δf {fmt(self.result.fs / self.result.nfft)} Hz")
        else:
            self.fs_status.setText("Fs —")
            self.spacing_status.setText("Δf —")

    def inputs(self):
        return self.parameters.selection(), self.parameters.analysis_options()

    def analysis_edited(self):
        if not self.raw:
            return
        try:
            equivalent = self.inputs() == self.analysis_input
        except AnalysisError:
            equivalent = False
        if not equivalent:
            self.mark_dirty()

    def mark_dirty(self):
        if self.work_kind == "analysis":
            self.jobs.cancel()
            self.work_kind = None
        self.view_jobs.cancel()
        if self.result:
            self.dirty = True
            self.state.setText("参数已修改 · Ctrl+Enter 更新")
        self.update_status()

    def selection_edited(self):
        if not self.raw:
            return
        self.mark_dirty()
        selection = self.parameters.selection()
        raw = self.raw
        if self.work_kind in {"import", "generate", "export"}:
            return
        try:
            requested_fs = sampling_rate(self.parameters.analysis_options().sampling, selection.time_column is not None)
        except AnalysisError:
            requested_fs = None

        def done(view):
            if self.raw is raw and selection == self.parameters.selection():
                self.raw_data_view = view
                choose(self.time_plot.time_view, "raw")
                self.draw_time()

        self.start_job("preview", lambda progress: raw_view(raw, selection, requested_fs), done)

    def interval_edited(self):
        self.analysis_edited()
        if (self.result and self.parameters.scope.currentData()
                and self.time_plot.time_view.currentData() == "raw" and self.timeline() is None):
            choose(self.time_plot.time_view, "prepared")
        self.update_region()
        if self.result and self.dirty:
            self.range_timer.start()

    def run_analysis(self):
        self.range_timer.stop()
        if not self.raw or self.work_kind in {"import", "generate", "export"}:
            return
        try:
            selection, options = self.inputs()
            self.parameters.spectrum_options()
        except AnalysisError as error:
            self.show_error(error, "检查分析参数")
            return
        raw = self.raw
        prepared = None
        if self.prepared_cache and self.prepared_cache[:2] == (selection, options.sampling):
            prepared = self.prepared_cache[2]
        self.analysis_input = selection, options
        self.state.setText("正在分析")

        def processed(result):
            if self.raw is not raw:
                return
            try:
                if self.inputs() != (selection, options):
                    return
            except AnalysisError:
                return
            same_source = self.result is not None
            self.result = result
            self.dirty = False
            self.prepared_cache = selection, options.sampling, result.prepared
            self.raw_data_view = result.prepared.raw_view
            total = len(result.prepared.seconds)
            self.parameters.set_limit(total)
            if not self.parameters.scope.currentData():
                self.parameters.set_interval(1, total, full=True)
            self.results.show_result(result)
            self.draw_time(keep_range=same_source)
            self.spectrum_edited(force=True, keep_range=same_source)
            self.update_status()
            self.state.setText("分析完成 · 有处理记录" if result.prepared.notes else "分析完成")

        self.start_job("analysis", lambda progress: analyze(raw, selection, options, progress, prepared=prepared),
                       processed, self.analysis_failed)

    def analysis_failed(self, error):
        if not isinstance(error, RepairNeeded):
            self.show_error(error, "分析失败")
            return
        self.state.setText("需要选择处理方式")
        box = QMessageBox(QMessageBox.Icon.Warning, "选择分析处理方式", str(error), parent=self)
        box.setInformativeText("选择将应用到本次数据的分析副本。")
        repairs = {}
        for value, _ in REPAIRS[error.action][1:]:
            button = box.addButton(REPAIR_LABELS[value], QMessageBox.ButtonRole.ActionRole)
            repairs[button] = value
        cancel = box.addButton("取消分析", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        selected = box.clickedButton()
        if selected in repairs:
            choose(self.parameters.repairs[error.action], repairs[selected])
            self.run_analysis()
        else:
            self.state.setText("分析已取消")

    def spectrum_edited(self, *, force=False, keep_range=True):
        if not self.result or self.dirty:
            return
        try:
            options = self.parameters.spectrum_options()
        except AnalysisError as error:
            self.show_error(error, "检查频谱显示")
            return
        if not force and options == self.view_options and self.views:
            self.draw_frequency(keep_range=keep_range)
            return
        result = self.result
        self.views = ()
        self.view_options = None
        self.view_jobs.start(lambda progress: spectra(result, options, progress),
                             lambda views: self.set_spectrum(result, options, views, keep_range),
                             self.spectrum_error)

    def spectrum_error(self, error):
        self.frequency_plot.set_series((), "频率 / Hz", "幅值")
        self.show_error(error, "频谱显示失败")

    def set_spectrum(self, result, options, views, keep_range):
        if self.result is not result or self.dirty:
            return
        self.view_options, self.views = options, views
        self.draw_frequency(keep_range=keep_range)

    def visibility_edited(self):
        self.draw_time(keep_range=True)
        self.draw_frequency(keep_range=True)

    def time_option_changed(self):
        self.time_key = None
        self.draw_time()

    def time_arrays(self, choice, selection):
        result = self.result if self.result and self.result.selection == selection else None
        if choice == "raw" or result is None:
            preview = self.raw_data_view
            if preview is None or len(preview.channels) != len(selection.channels):
                return None, (), 1
            return preview.seconds, preview.channels, 1
        if choice == "prepared":
            return result.prepared.seconds, result.prepared.values, 1
        if choice == "windowed":
            return result.padded_seconds(), tuple(result.windowed(row) for row in result.channels), result.effective_slice.start + 1
        return result.seconds, tuple(row.input for row in result.channels), result.effective_slice.start + 1

    def draw_time(self, *, keep_range=False):
        if not self.raw:
            return
        mode = self.time_plot.time_view.currentData()
        axis = self.time_plot.time_axis.currentData()
        picked = self.parameters.selection()
        selection = self.result.selection if self.result and not self.dirty and mode != "raw" else picked
        visible = self.parameters.visible_columns()
        key = (id(self.raw_data_view) if mode == "raw" else id(self.result), mode, axis, selection, frozenset(visible))
        if key != self.time_key:
            timed, arrays, first = self.time_arrays(mode, selection)
            if arrays:
                if timed is None or axis == "index":
                    ticks = np.arange(first, first + len(arrays[0]), dtype=float)
                    xlabel = "采样序号"
                else:
                    ticks = timed * 1000 if axis == "milliseconds" else timed
                    xlabel = "时间 / ms" if axis == "milliseconds" else "时间 / s"
                series = tuple(Series(row.column, row.name, row.unit, ticks, array)
                               for row, array in zip(selection.channels, arrays) if row.column in visible)
            else:
                series = ()
                xlabel = "采样序号"
            self.time_plot.set_series(series, xlabel, "信号", keep_range=keep_range)
            self.time_key = key
        self.update_region()

    def timeline(self):
        if not self.result:
            return None
        mode = self.time_plot.time_view.currentData()
        if mode not in {"raw", "prepared"}:
            return None
        prepared = self.result.prepared
        actual = self.time_plot.labels[0]
        if mode == "raw" and actual == "采样序号" and not prepared.source_indices_aligned:
            return None
        if actual == "采样序号":
            start = self.result.selection.start_row if mode == "raw" else 1
            return np.arange(start, start + len(prepared.seconds), dtype=float)
        return prepared.seconds * 1000 if actual == "时间 / ms" else prepared.seconds

    def update_region(self):
        if not self.time_plot.series or not self.parameters.scope.currentData():
            self.time_plot.set_region(None)
            return
        timeline = self.timeline()
        if timeline is None:
            self.time_plot.set_region(None)
            return
        begin = min(self.parameters.first.value() - 1, len(timeline) - 1)
        end = min(self.parameters.last.value() - 1, len(timeline) - 1)
        self.time_plot.set_region((float(timeline[begin]), float(timeline[end]),
                                  (float(timeline[0]), float(timeline[-1]))))

    def region_moved(self, low, high):
        timeline = self.timeline()
        if timeline is None:
            return
        # Snap to sample centres, so dragging a boundary back onto a sample
        # includes that sample despite subpixel and floating-point roundoff.
        endpoints = []
        for value in (low, high):
            index = int(np.clip(np.searchsorted(timeline, value), 0, len(timeline) - 1))
            if index and abs(timeline[index - 1] - value) < abs(timeline[index] - value):
                index -= 1
            endpoints.append(index)
        begin, end = endpoints
        if begin == end:
            begin = min(begin, len(timeline) - 2)
            end = begin + 1
        self.parameters.set_interval(begin + 1, end + 1)
        self.interval_edited()

    def draw_frequency(self, *, keep_range=False):
        if not self.result or not self.views:
            return
        log_x, log_y = self.parameters.log_axes()
        visible = self.parameters.visible_columns()
        show_dc = self.parameters.dc.isChecked() and not log_x
        series = []
        two_sided = self.view_options.mode == "two_sided"
        for row, view in zip(self.result.channels, self.views):
            if row.channel.column not in visible:
                continue
            freq, values = view.frequency, view.value
            markers = []
            if self.parameters.markers.isChecked():
                for peak in row.peaks.peaks:
                    f = peak.frequency
                    if not show_dc and f == 0:
                        continue
                    if two_sided:
                        # Nyquist is represented at the negative endpoint.
                        f = -f if row.transform.nfft % 2 == 0 and peak.bin_index == len(row.transform.frequency) - 1 else f
                        index = int(np.searchsorted(freq, f))
                        if index >= len(freq):
                            continue
                    else:
                        index = peak.bin_index
                    markers.append((float(freq[index]), float(values[index])))
            if not show_dc:
                if two_sided:
                    values = values.copy()
                    values[int(np.searchsorted(freq, 0.0))] = np.nan
                else:
                    freq, values = freq[1:], values[1:]
            series.append(Series(row.channel.column, row.channel.name, view.unit, freq, values, tuple(markers)))
        ordinate = {"amplitude": "幅值", "two_sided": "幅值", "phase": "相位", "power": "功率谱",
                    "psd": "功率谱密度", "db": "幅值"}[self.view_options.mode]
        self.frequency_plot.set_series(series, "频率 / Hz", ordinate, logarithmic=(log_x, log_y), keep_range=keep_range)

    def locate_peak(self, channel, peak):
        if self.dirty or not self.result or self.view_options is None:
            return
        frequency = peak.frequency
        if self.view_options.mode == "two_sided" and self.result.nfft % 2 == 0 and peak.bin_index == self.result.nfft // 2:
            frequency = -frequency
        if not self.parameters.dc.isChecked() and frequency == 0:
            self.state.setText("直流分量已在频谱中隐藏")
            return
        if self.plot_expanded is self.time_plot:
            self.expand_plot(self.time_plot)
        self.frequency_plot.locate(channel, frequency, self.result.fs / self.result.nfft)

    def reset_view(self):
        self.time_plot.reset_view()
        self.frequency_plot.reset_view()

    def expand_plot(self, pane):
        other = self.frequency_plot if pane is self.time_plot else self.time_plot
        switching = self.plot_expanded is not pane
        self.plot_expanded = pane if switching else None
        pane.show()
        pane.set_maximized(switching)
        other.set_maximized(False)
        other.setVisible(not switching)

    def export(self):
        if not self.raw or self.work_kind in {"import", "generate", "export"}:
            return
        ready = self.result is not None and not self.dirty and bool(self.views)
        dialog = ExportDialog(self, ready, bool(self.time_plot.series) and self.plot_expanded is not self.frequency_plot,
                              ready and bool(self.frequency_plot.series) and self.plot_expanded is not self.time_plot)
        if not dialog.exec():
            return
        folder = QFileDialog.getExistingDirectory(self, "选择导出目录",
                                                  self.settings.value("files/export_dir", self.last_directory()))
        if not folder:
            return
        self.export_to(Path(folder), dialog.output)

    def export_to(self, folder, options):
        raw = self.raw
        if not raw:
            return
        selection = self.parameters.selection()
        result = self.result if not self.dirty and self.views else None
        view = self.view_options or SpectrumOptions()
        views = self.views
        images = {}
        try:
            for key, pane, name in (("time_plot", self.time_plot, "time"),
                                    ("spectrum_plot", self.frequency_plot, "spectrum")):
                if key in options.items:
                    images[f"{name}.{options.image_format}"] = pane.image(options.image_format, options.width)
        except (AnalysisError, OSError) as error:
            self.show_error(error, "图表导出失败")
            return
        display = {"log_x": self.parameters.log_axes()[0], "log_y": self.parameters.log_axes()[1],
                   "show_dc": self.parameters.dc.isChecked(), "show_peaks": self.parameters.markers.isChecked(),
                   "time_view": self.time_plot.time_view.currentData(), "time_axis": self.time_plot.labels[0],
                   "visible_columns": sorted(self.parameters.visible_columns()),
                   "time_ranges": self.time_plot.export_ranges(), "frequency_ranges": self.frequency_plot.export_ranges()}

        def done(target):
            self.settings.setValue("files/export_dir", str(folder))
            self.state.setText(f"已导出 · {target.name}")
            self.state.setToolTip(str(target))
            log.info("Exported result files to %s", target)

        self.start_job("export", lambda progress: write_results(folder, options, raw, selection, result, view,
                                                               views, images, display, progress),
                       done, lambda error: self.show_error(error, "导出失败"))
