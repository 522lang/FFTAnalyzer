"""Compact, DPI-aware palettes and line icons for the native workspace."""

from dataclasses import dataclass

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap

from ..services.config import asset_path


@dataclass(frozen=True)
class Palette:
    base: str
    panel: str
    plot: str
    field: str
    hover: str
    line: str
    grid: str
    text: str
    muted: str
    accent: str
    primary: str
    primary_hover: str
    warning: str
    series: tuple[str, ...]


LIGHT = Palette("#edf1f5", "#f7f9fb", "#ffffff", "#ffffff", "#e6eef7", "#d4dce5",
                "#8da1b4", "#1b2b3b", "#546579", "#1269b2", "#1768af", "#0d528e", "#a04714",
                ("#126ccd", "#bb5c19", "#148173", "#a63c75", "#796020", "#6256a3", "#b73734", "#397127"))
DARK = Palette("#1b222d", "#202936", "#151c26", "#19222e", "#2b3a4b", "#344353",
               "#8195ab", "#e5edf6", "#a6b7c9", "#75baff", "#1765ac", "#2477c5", "#ffb477",
               ("#63b0ff", "#f4a361", "#5bcebb", "#ec89be", "#dbca69", "#b2a1f4", "#ff8a88", "#a4d779"))

ICONS = {
    "open": (((2, 6), (7, 6), (9, 8), (18, 8), (16, 16), (2, 16), (2, 6)), ((2, 12), (4, 8), (8, 8))),
    "paste": (((7, 4), (4, 4), (4, 18), (16, 18), (16, 4), (13, 4)),
              ((7, 2), (13, 2), (13, 6), (7, 6), (7, 2)), ((7, 10), (13, 10)), ((7, 14), (13, 14))),
    "play": (((7, 4), (16, 10), (7, 16), (7, 4)),),
    "reset": (((8, 3), (3, 3), (3, 8)), ((3, 3), (7, 7)), ((12, 3), (17, 3), (17, 8)),
              ((17, 3), (13, 7)), ((3, 12), (3, 17), (8, 17)), ((3, 17), (7, 13)),
              ((12, 17), (17, 17), (17, 12)), ((17, 17), (13, 13))),
    "export": (((3, 12), (3, 17), (17, 17), (17, 12)), ((10, 2), (10, 13)), ((6, 9), (10, 13), (14, 9))),
    "settings": (((3, 5), (17, 5)), ((3, 10), (17, 10)), ((3, 15), (17, 15)),
                 ((7, 2.5), (7, 7.5)), ((13, 7.5), (13, 12.5)), ((8, 12.5), (8, 17.5))),
    "wave": (((2, 10), (5, 10), (7, 4), (10, 16), (13, 6), (15, 10), (18, 10)),),
    "left": (((3, 4), (17, 4), (17, 16), (3, 16), (3, 4)), ((8, 4), (8, 16))),
    "right": (((3, 4), (17, 4), (17, 16), (3, 16), (3, 4)), ((12, 4), (12, 16))),
    "crosshair": (((10, 2), (10, 7)), ((10, 13), (10, 18)), ((2, 10), (7, 10)), ((13, 10), (18, 10))),
    "rect": (((3, 4), (17, 4), (17, 16), (3, 16), (3, 4)), ((7, 10), (13, 10)), ((10, 7), (10, 13))),
    "expand": (((3, 8), (3, 3), (8, 3)), ((12, 3), (17, 3), (17, 8)),
               ((17, 12), (17, 17), (12, 17)), ((8, 17), (3, 17), (3, 12))),
    "restore": (((3, 8), (8, 8), (8, 3)), ((12, 3), (12, 8), (17, 8)),
                ((17, 12), (12, 12), (12, 17)), ((8, 17), (8, 12), (3, 12))),
    "more": (((5, 10), (5.4, 10)), ((10, 10), (10.4, 10)), ((15, 10), (15.4, 10))),
}


def icon(name: str, color: str) -> QIcon:
    result = QIcon()
    for density in (1, 2):
        image = QPixmap(20 * density, 20 * density)
        image.setDevicePixelRatio(density)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(color), 1.45, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.scale(0.9, 0.9)
        painter.translate(1, 1)
        for first, *rest in ICONS[name]:
            path = QPainterPath(QPointF(*first))
            for point in rest:
                path.lineTo(QPointF(*point))
            painter.drawPath(path)
        painter.end()
        result.addPixmap(image)
    return result


def apply_theme(app, theme: str, dark_system: bool) -> Palette:
    style = DARK if theme == "dark" or theme == "system" and dark_system else LIGHT
    app.setStyle("Fusion")
    font = QFont("Microsoft YaHei UI", 9)
    font.setStyleHint(QFont.StyleHint.SansSerif)
    app.setFont(font)
    palette = QPalette()
    for role, color in (
        (QPalette.ColorRole.Window, style.base), (QPalette.ColorRole.WindowText, style.text),
        (QPalette.ColorRole.Base, style.field), (QPalette.ColorRole.AlternateBase, style.panel),
        (QPalette.ColorRole.Text, style.text), (QPalette.ColorRole.Button, style.panel),
        (QPalette.ColorRole.ButtonText, style.text), (QPalette.ColorRole.Highlight, style.primary),
        (QPalette.ColorRole.HighlightedText, "#ffffff"), (QPalette.ColorRole.PlaceholderText, style.muted),
        (QPalette.ColorRole.ToolTipBase, style.panel), (QPalette.ColorRole.ToolTipText, style.text),
    ):
        palette.setColor(role, QColor(color))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(style.muted))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(style.muted))
    app.setPalette(palette)
    sheet = asset_path("assets/theme.qss").read_text(encoding="utf-8")
    for token, color in vars(style).items():
        if isinstance(color, str):
            sheet = sheet.replace("@" + token.upper() + "@", color)
    arrow = asset_path(f"assets/chevron-{'dark' if style is DARK else 'light'}.png")
    sheet = sheet.replace("@CHEVRON@", arrow.as_posix())
    app.setStyleSheet(sheet)
    return style
