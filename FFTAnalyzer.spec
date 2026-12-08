# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

root = Path(SPECPATH)
analysis = Analysis(
    [str(root / "src" / "fft_analyzer" / "main.py")],
    pathex=[str(root / "src")],
    datas=[(str(root / "assets"), "assets"), (str(root / "examples"), "examples")],
    hiddenimports=["openpyxl", "xlrd"],
    excludes=[
        "IPython", "jupyter", "matplotlib", "numba", "PIL", "pyarrow", "pytest", "PyQt5", "PyQt6",
        "PySide2", "PySide6.QtTest", "pyqtgraph.opengl", "tkinter", "torch", "xlsxwriter", "xlwt",
    ],
)
# The workspace and built-in dialogs provide their own localized text.
analysis.datas = [item for item in analysis.datas
                  if not item[0].replace("\\", "/").startswith("PySide6/translations/")]
archive = PYZ(analysis.pure)

# Supplying binaries and data directly to EXE produces a one-file executable.
exe = EXE(
    archive, analysis.scripts, analysis.binaries, analysis.datas, [],
    name="FFTAnalyzer", icon=str(root / "assets" / "FFTAnalyzer.ico"),
    version=str(root / "assets" / "version_info.txt"),
    console=False, debug=False, upx=False,
)
