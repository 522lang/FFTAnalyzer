"""Interactive PyQtGraph plot panes and vector/raster figure export."""

from dataclasses import dataclass
from html import escape
from math import log10

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import (QBuffer, QByteArray, QEvent, QIODevice, QRectF, QSignalBlocker,
                            QSize, Qt, Signal)
from PySide6.QtGui import QColor, QFont, QImage, QPainter
from PySide6.QtSvg import QSvgGenerator
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QMessageBox, QScrollArea,
                               QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from ..data.model import AnalysisError, FloatArray
from .theme import LIGHT, Palette, icon
from .widgets import choices, entry, fmt, form, label, number


@dataclass(frozen=True)
class Series:
    column: int
    name: str
    unit: str
    x: FloatArray
    y: FloatArray
    markers: tuple[tuple[float, float], ...] = ()


class ViewBox(pg.ViewBox):
    def __init__(self):
        super().__init__(enableMenu=False)

    def mouseDoubleClickEvent(self, event):
        self.enableAutoRange()
        event.accept()


class PlotPane(QWidget):
    maximize = Signal()
    viewOptionChanged = Signal()
    regionChanged = Signal(float, float)

    def __init__(self, title: str, time_plot: bool):
        super().__init__()
        self.title = title
        self.time_plot = time_plot
        self.palette = LIGHT
        self.series = ()
        self.plots = []
        self.groups = []
        self.boxes = []
        self.cursors = []
        self.region = None
        self.region_data = None
        self.logarithmic = (False, False)
        self.labels = ("", "")
        self.setMinimumHeight(152)
        layout = QVBoxLayout(self)
        layout.setSpacing(0)
        layout.setContentsMargins(0, 0, 0, 0)
        title_bar = QWidget(objectName="PlotHeading")
        toolbar = QHBoxLayout(title_bar)
        toolbar.setContentsMargins(10, 3, 6, 3)
        toolbar.setSpacing(5)
        toolbar.addWidget(label(title, "heading"))
        toolbar.addStretch(1)
        layout.addWidget(title_bar)
        if time_plot:
            self.time_view = choices((("raw", "原始信号"), ("prepared", "待分析数据"),
                                      ("processed", "预处理后"), ("windowed", "实际 FFT 输入")))
            self.time_view.setToolTip("原始信号、修复后全记录、去趋势后的区间，或加窗与补零后的序列")
            self.time_axis = choices((("seconds", "时间 / s"), ("milliseconds", "时间 / ms"), ("index", "采样序号")))
            self.time_view.currentIndexChanged.connect(self.viewOptionChanged)
            self.time_axis.currentIndexChanged.connect(self.viewOptionChanged)
            toolbar.addWidget(self.time_view)
            toolbar.addWidget(self.time_axis)

        self.zoom = self.tool(toolbar, "框选缩放（解除后拖动平移）", True)
        self.cross = self.tool(toolbar, "十字光标与原始点提示", True)
        self.cross.setChecked(True)
        self.axes = self.tool(toolbar, "手动设置坐标范围")
        self.expand = self.tool(toolbar, "最大化或恢复图表", True)
        self.zoom.toggled.connect(self.update_mouse_mode)
        self.cross.toggled.connect(self.toggle_cursor)
        self.axes.clicked.connect(self.edit_ranges)
        self.expand.clicked.connect(self.maximize)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.canvas = pg.GraphicsLayoutWidget()
        self.canvas.setFrameShape(pg.QtWidgets.QFrame.Shape.NoFrame)
        self.canvas.ci.layout.setContentsMargins(4, 3, 9, 3)
        self.canvas.ci.layout.setSpacing(2)
        self.canvas.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.canvas.viewport().installEventFilter(self)
        layout.addWidget(scroll, 1)
        scroll.setWidget(self.canvas)
        self.coord = label("—")
        self.coord.setContentsMargins(10, 2, 8, 2)
        self.coord.setMinimumHeight(22)
        layout.addWidget(self.coord)
        self.mouse_proxy = pg.SignalProxy(self.canvas.scene().sigMouseMoved, rateLimit=30, slot=self.mouse_moved)
        self.set_palette(LIGHT)
        self.set_series((), "时间 / s" if time_plot else "频率 / Hz", "信号" if time_plot else "幅值")

    @staticmethod
    def tool(layout, tooltip, checkable=False):
        widget = QToolButton(checkable=checkable)
        widget.setIconSize(QSize(17, 17))
        widget.setToolTip(tooltip)
        widget.setAccessibleName(tooltip)
        layout.addWidget(widget)
        return widget

    def set_palette(self, palette: Palette):
        self.palette = palette
        self.canvas.setBackground(palette.plot)
        for name, button in (("rect", self.zoom), ("crosshair", self.cross),
                             ("settings", self.axes), ("expand", self.expand)):
            button.setIcon(icon(name, palette.muted))
        self.set_maximized(self.expand.isChecked())
        if self.plots:
            self.set_series(self.series, *self.labels, logarithmic=self.logarithmic, keep_range=True)

    def set_maximized(self, active):
        with QSignalBlocker(self.expand):
            self.expand.setChecked(active)
        self.expand.setIcon(icon("restore" if active else "expand", self.palette.muted))

    def set_series(self, series, x_label, y_label, *, logarithmic=(False, False), keep_range=False):
        preserve = (keep_range and self.series and self.labels == (x_label, y_label)
                    and self.logarithmic == logarithmic)
        old_ranges = self.ranges() if preserve else {}
        self.labels = x_label, y_label
        self.logarithmic = logarithmic
        self.series = tuple(series)
        self.canvas.clear()
        self.plots.clear()
        self.groups.clear()
        self.boxes.clear()
        self.cursors.clear()
        self.region = None
        grouped = {}
        for item in self.series:
            grouped.setdefault(item.unit, []).append(item)
        if not grouped:
            grouped[""] = []
        self.canvas.setMinimumHeight(145 * len(grouped) if len(grouped) > 1 else 96)
        palette = self.palette
        for row, (unit, group) in enumerate(grouped.items()):
            view = ViewBox()
            plot = self.canvas.addPlot(row=row, col=0, viewBox=view)
            plot.hideButtons()
            plot.showGrid(x=True, y=True, alpha=0.17)
            for axis_name in ("left", "bottom"):
                axis = plot.getAxis(axis_name)
                axis.setPen(pg.mkPen(palette.grid))
                axis.setTextPen(pg.mkPen(palette.muted))
                axis.setTickFont(QFont("Microsoft YaHei UI", 8))
                axis.enableAutoSIPrefix(False)
            plot.getAxis("left").setWidth(83)
            plot.setLabel("left", escape(f"{y_label} / {unit}" if unit else y_label), color=palette.muted)
            plot.setLabel("bottom", escape(x_label), color=palette.muted)
            if self.plots:
                plot.setXLink(self.plots[0])
            legend = None
            if group:
                legend = plot.addLegend(offset=(9, 8), labelTextColor=palette.text,
                                        brush=pg.mkBrush(QColor(palette.panel)),
                                        pen=pg.mkPen(palette.line), labelTextSize="9pt")
            for item in group:
                color = palette.series[item.column % len(palette.series)]
                curve = pg.PlotDataItem(item.x, item.y, pen=pg.mkPen(color, width=1),
                                        connect="finite", antialias=False, name=escape(item.name))
                plot.addItem(curve)
                curve.setDownsampling(auto=True, method="peak")
                curve.setClipToView(True)
                if item.markers:
                    points = [(self.coordinate(x, 0), self.coordinate(y, 1)) for x, y in item.markers
                              if np.isfinite(y) and (not logarithmic[0] or x > 0)
                              and (not logarithmic[1] or y > 0)]
                    if points:
                        x_mark, y_mark = zip(*points)
                        marker = pg.ScatterPlotItem(x_mark, y_mark, symbol="t2", size=9,
                                                    pen=pg.mkPen(palette.plot), brush=pg.mkBrush(color))
                        plot.addItem(marker, ignoreBounds=True)
            plot.setLogMode(*logarithmic)
            if legend:
                legend.setParentItem(view)
            cross_pen = pg.mkPen(palette.muted, width=1, style=Qt.PenStyle.DashLine)
            x_cursor = pg.InfiniteLine(pen=cross_pen, movable=False, angle=90)
            y_cursor = pg.InfiniteLine(pen=cross_pen, movable=False, angle=0)
            tip = pg.TextItem(color=palette.text, anchor=(0, 1), fill=pg.mkBrush(palette.panel),
                              border=pg.mkPen(palette.line))
            for cursor in (x_cursor, y_cursor, tip):
                cursor.setZValue(9)
                plot.addItem(cursor, ignoreBounds=True)
                cursor.hide()
            self.cursors.append((x_cursor, y_cursor, tip))
            self.plots.append(plot)
            self.boxes.append(view)
            self.groups.append((unit, group))
            view.setDefaultPadding(0.06)
            if unit in old_ranges:
                view.setRange(xRange=old_ranges[unit][0], yRange=old_ranges[unit][1], padding=0)
            else:
                view.enableAutoRange()
        self.axes.setEnabled(bool(self.series))
        self.update_mouse_mode()
        self.update_region()
        self.coord.setText("—")

    def coordinate(self, value, axis):
        return log10(value) if self.logarithmic[axis] else value

    def linear(self, value, axis):
        if not self.logarithmic[axis]:
            return value
        return float(np.power(10.0, np.clip(value, -307.5, 307.5)))

    def update_mouse_mode(self):
        for box in self.boxes:
            box.setMouseMode(pg.ViewBox.RectMode if self.zoom.isChecked() else pg.ViewBox.PanMode)

    def toggle_cursor(self, enabled):
        if not enabled:
            self.hide_cursor()

    def hide_cursor(self):
        for cursors in self.cursors:
            for cursor in cursors:
                cursor.hide()

    def eventFilter(self, watched, event):
        if watched is self.canvas.viewport() and event.type() == QEvent.Type.Leave:
            self.hide_cursor()
            self.coord.setText("—")
        return super().eventFilter(watched, event)

    def mouse_moved(self, args):
        if not self.cross.isChecked() or not self.series:
            return
        position = args[0]
        self.hide_cursor()
        for box, (_, group), (vertical, horizontal, tip) in zip(self.boxes, self.groups, self.cursors):
            if not group or not box.sceneBoundingRect().contains(position):
                continue
            point = box.mapSceneToView(position)
            x = self.linear(point.x(), 0)
            y = self.linear(point.y(), 1)
            vertical.setValue(point.x())
            horizontal.setValue(point.y())
            vertical.show()
            horizontal.show()
            line = f"x {fmt(x)}   y {fmt(y)}"
            item = group[0]
            if len(item.x):
                index = int(np.clip(np.searchsorted(item.x, x), 0, len(item.x) - 1))
                if index and abs(item.x[index - 1] - x) <= abs(item.x[index] - x):
                    index -= 1
                sample_x, sample_y = item.x[index], item.y[index]
                if np.isfinite(sample_y) and (not self.logarithmic[1] or sample_y > 0):
                    suffix = f" {item.unit}" if item.unit else ""
                    line += f"   ·   {item.name}   {fmt(sample_x)} / {fmt(sample_y)}{suffix}"
                    tip.setText(f"{item.name}\n{fmt(sample_x)}  ·  {fmt(sample_y)}{suffix}")
                    offset = (box.viewRange()[0][1] - box.viewRange()[0][0]) * 0.015
                    tip.setAnchor((1, 1) if point.x() > np.mean(box.viewRange()[0]) else (0, 1))
                    tip.setPos(point.x() + offset, point.y())
                    tip.show()
            self.coord.setText(line)
            return
        self.coord.setText("—")

    def set_region(self, region):
        self.region_data = region
        self.update_region()

    def update_region(self):
        if not self.plots:
            return
        if not self.region_data:
            if self.region is not None:
                self.plots[0].removeItem(self.region)
                self.region = None
            return
        lower, upper, bounds = self.region_data
        if self.region is None:
            accent = QColor(self.palette.accent)
            accent.setAlpha(36)
            self.region = pg.LinearRegionItem((lower, upper), brush=pg.mkBrush(accent),
                                              pen=pg.mkPen(self.palette.accent), bounds=bounds)
            self.region.setZValue(3)
            self.plots[0].addItem(self.region, ignoreBounds=True)
            self.region.sigRegionChangeFinished.connect(self.region_finished)
        else:
            with QSignalBlocker(self.region):
                self.region.setBounds(bounds)
                self.region.setRegion((lower, upper))

    def region_finished(self):
        self.regionChanged.emit(*self.region.getRegion())

    def reset_view(self):
        for box in self.boxes:
            box.enableAutoRange()

    def ranges(self):
        return {unit: box.viewRange() for box, (unit, _) in zip(self.boxes, self.groups)}

    def export_ranges(self):
        return {unit: [[self.linear(value, axis) for value in bounds]
                       for axis, bounds in enumerate(ranges)] for unit, ranges in self.ranges().items()}

    def edit_ranges(self):
        if not self.series:
            return
        dialog = QDialog(self, windowTitle="坐标范围")
        layout = QVBoxLayout(dialog)
        fields = form()
        units = choices((index, unit or "信号单位") for index, (unit, _) in enumerate(self.groups))
        fields.addRow("纵轴子图", units)
        controls = [entry() for _ in range(4)]
        for title, widget in zip(("横轴下限", "横轴上限", "纵轴下限", "纵轴上限"), controls):
            fields.addRow(title, widget)
        layout.addLayout(fields)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("应用")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        layout.addWidget(buttons)

        def refill():
            for axis, bounds in enumerate(self.boxes[units.currentData()].viewRange()):
                for offset, value in enumerate(bounds):
                    controls[axis * 2 + offset].setText(fmt(self.linear(value, axis)))

        def accept():
            try:
                values = [number(widget, "坐标范围") for widget in controls]
                if any(values[2 * axis] >= values[2 * axis + 1] or
                       self.logarithmic[axis] and values[2 * axis] <= 0 for axis in range(2)):
                    raise AnalysisError("下限必须小于上限，对数轴的两端必须为正值。")
                values = [self.coordinate(value, index // 2) for index, value in enumerate(values)]
                self.boxes[units.currentData()].setRange(xRange=values[:2], yRange=values[2:], padding=0)
                dialog.accept()
            except AnalysisError as error:
                QMessageBox.warning(dialog, "坐标范围无效", str(error))

        units.currentIndexChanged.connect(refill)
        buttons.accepted.connect(accept)
        buttons.rejected.connect(dialog.reject)
        refill()
        dialog.exec()

    def locate(self, channel, frequency, spacing):
        if not self.series or self.logarithmic[0] and frequency <= 0:
            return
        for box, (_, group) in zip(self.boxes, self.groups):
            if any(item.column == channel for item in group):
                xmin, xmax = box.viewRange()[0]
                target = self.coordinate(frequency, 0)
                half = max(spacing * 6, (xmax - xmin) * 0.12) if not self.logarithmic[0] else max(0.035, (xmax - xmin) * 0.12)
                box.setXRange(target - half, target + half, padding=0)
                self.cursors[self.boxes.index(box)][0].setValue(target)
                self.cursors[self.boxes.index(box)][0].show()
                return

    def image(self, extension: str, width: int) -> bytes:
        self.hide_cursor()
        source = self.canvas.viewport().rect()
        if source.width() <= 0 or source.height() <= 0:
            raise AnalysisError("当前绘图区域不可导出。请先恢复图表。")
        height = max(1, round(width * source.height() / source.width()))
        if height * width > 40_000_000:
            raise AnalysisError("图片超过 4000 万像素，请降低宽度或减少分图。")
        data = QByteArray()
        device = QBuffer(data)
        device.open(QIODevice.OpenModeFlag.WriteOnly)
        if extension == "svg":
            output = QSvgGenerator()
            output.setOutputDevice(device)
            output.setSize(QSize(width, height))
            output.setViewBox(QRectF(0, 0, width, height))
            output.setTitle(self.title)
        else:
            output = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
            output.fill(QColor(self.palette.plot))
        painter = QPainter(output)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        try:
            self.canvas.render(painter, QRectF(0, 0, width, height), source)
        finally:
            painter.end()
        if extension == "png" and not output.save(device, "PNG"):
            raise AnalysisError("无法编码 PNG 图片。")
        device.close()
        return bytes(data)
