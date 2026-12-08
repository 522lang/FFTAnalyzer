"""Common form controls and compact tables."""

from math import isfinite

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFormLayout, QLabel, QLineEdit,
                               QSpinBox, QTableWidget, QTableWidgetItem)

from ..data.model import AnalysisError


def label(text="", role="muted"):
    widget = QLabel(text)
    widget.setProperty("role", role)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    return widget


def choices(items):
    widget = QComboBox()
    for key, text in items:
        widget.addItem(text, key)
    return widget


def choose(widget, value):
    index = widget.findData(value)
    if index >= 0:
        widget.setCurrentIndex(index)


def entry(text="", placeholder=""):
    widget = QLineEdit(str(text))
    widget.setPlaceholderText(placeholder)
    return widget


def number(field, name, *, optional=False):
    raw = field.text().strip()
    if not raw and optional:
        return None
    try:
        value = float(raw)
        if isfinite(value):
            return value
    except ValueError:
        pass
    raise AnalysisError(f"请输入有效的{name}。")


def integer(lower, upper, value):
    widget = QSpinBox()
    widget.setRange(lower, upper)
    widget.setValue(value)
    return widget


def form():
    layout = QFormLayout()
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setHorizontalSpacing(9)
    layout.setVerticalSpacing(5)
    layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    return layout


def table(headers, *, editable=False):
    widget = QTableWidget(0, len(headers))
    widget.setHorizontalHeaderLabels(headers)
    widget.verticalHeader().hide()
    widget.verticalHeader().setDefaultSectionSize(23)
    widget.horizontalHeader().setDefaultSectionSize(75)
    widget.setShowGrid(False)
    widget.setAlternatingRowColors(True)
    widget.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    widget.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    if not editable:
        widget.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    return widget


def fmt(value):
    return "—" if value is None else f"{value:.8g}"


class NumericItem(QTableWidgetItem):
    def __init__(self, value, display=None):
        super().__init__(fmt(value) if display is None else display)
        self.value = float("-inf") if value is None else value
        self.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

    def __lt__(self, other):
        return self.value < other.value if isinstance(other, NumericItem) else super().__lt__(other)
