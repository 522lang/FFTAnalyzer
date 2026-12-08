"""Regenerate the original application icon and sample signals."""

import csv
import struct
from pathlib import Path

import numpy as np
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen

ROOT = Path(__file__).resolve().parents[1]


def icon_image(size):
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / 64, size / 64)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#162b43"))
    painter.drawRoundedRect(QRectF(2, 2, 60, 60), 12, 12)
    painter.setPen(QPen(QColor("#3c5874"), 1.2))
    painter.drawLine(QPointF(11, 32), QPointF(53, 32))
    painter.setPen(QPen(QColor("#7ac8ff"), 3.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    path = QPainterPath(QPointF(11, 32))
    path.cubicTo(17, 32, 19, 17, 24, 17)
    path.cubicTo(29, 17, 33, 47, 38, 47)
    path.cubicTo(43, 47, 45, 32, 53, 32)
    painter.drawPath(path)
    painter.end()
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise RuntimeError("Could not encode icon")
    return bytes(data)


def write_icon():
    sizes = (16, 24, 32, 48, 64, 128, 256)
    offset = 6 + len(sizes) * 16
    images = []
    with (ROOT / "assets" / "FFTAnalyzer.ico").open("wb") as stream:
        stream.write(struct.pack("<3H", 0, 1, len(sizes)))
        for size in sizes:
            image = icon_image(size)
            images.append(image)
            dim = size % 256
            stream.write(struct.pack("<4B2H2I", dim, dim, 0, 0, 1, 32, len(image), offset))
            offset += len(image)
        stream.writelines(images)


def write_samples():
    time = np.arange(1000) / 1000
    sine = 2 * np.sin(2 * np.pi * 50 * time)
    with (ROOT / "examples" / "sine_50hz.csv").open("w", encoding="utf-8", newline="") as stream:
        csv.writer(stream).writerows([("Time [s]", "Sine [V]"), *zip(time, sine)])
    with (ROOT / "examples" / "signal_only.txt").open("w", encoding="utf-8", newline="") as stream:
        np.savetxt(stream, sine, fmt="%.12g")

    time = np.arange(2048) / 1024
    rng = np.random.default_rng(125)
    motor1 = 120 + 2.4 * np.sin(2 * np.pi * 12 * time) + 0.5 * np.sin(2 * np.pi * 31.5 * time)
    motor2 = 121 + 1.3 * np.sin(2 * np.pi * 18 * time + 0.4) + 0.4 * np.sin(2 * np.pi * 31.5 * time)
    vibration = 0.33 * np.sin(2 * np.pi * 31.5 * time) + 0.06 * np.cos(2 * np.pi * 63 * time)
    vibration += rng.normal(0, 0.007, len(time))
    with (ROOT / "examples" / "motor_vibration.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        csv.writer(stream).writerows([("时间", "电机 1 [rpm]", "电机 2 [rpm]", "振动 [g]"),
                                      *zip(time, motor1, motor2, vibration)])


def write_chevrons():
    for mode, color in (("dark", "#a6b7c9"), ("light", "#546579")):
        image = QImage(22, 16, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(color), 2.8, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        path = QPainterPath(QPointF(5, 5))
        path.lineTo(11, 11)
        path.lineTo(17, 5)
        painter.drawPath(path)
        painter.end()
        image.save(str(ROOT / "assets" / f"chevron-{mode}.png"))


if __name__ == "__main__":
    write_icon()
    write_chevrons()
    write_samples()
