"""Unchanged imported cells and the user-selected interpretation."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd
from numpy.typing import NDArray

FloatArray = NDArray[np.float64]
Progress = Callable[[str, int], None]


def quiet_progress(message: str, percent: int) -> None:
    pass


class AnalysisError(ValueError):
    """An input or parameter needs the operator's attention."""


class Cancelled(Exception):
    """The operator cancelled a worker task."""


@dataclass(frozen=True)
class Source:
    name: str
    path: Path | None = None
    text: str | None = None

    @classmethod
    def file(cls, path: str | Path) -> "Source":
        location = Path(path)
        return cls(location.name, path=location)

    @property
    def extension(self) -> str:
        return self.path.suffix.lower() if self.path else ""


@dataclass(frozen=True)
class ImportOptions:
    separator: str = ","
    encoding: str = "utf-8-sig"
    header: bool = False
    skip: int = 0
    sheet: str | None = None


@dataclass(frozen=True)
class Probe:
    options: ImportOptions
    headers: tuple[str, ...]
    rows: tuple[tuple, ...]
    sheets: tuple[str, ...] = ()


@dataclass(frozen=True)
class Channel:
    column: int
    name: str
    unit: str = ""


@dataclass(frozen=True)
class Selection:
    channels: tuple[Channel, ...]
    time_column: int | None = None
    time_unit: str = "s"
    start_row: int = 1


@dataclass(frozen=True)
class RawTable:
    source: Source
    options: ImportOptions
    headers: tuple[str, ...]
    frame: pd.DataFrame
    original_header: tuple = ()
    generator: dict | None = None
    _numeric: dict[int, FloatArray] = field(default_factory=dict, repr=False, compare=False)

    def numeric(self, column: int) -> FloatArray:
        if not 0 <= column < len(self.headers):
            raise AnalysisError("所选列超出了已导入的表格。")
        if column not in self._numeric:
            values = pd.to_numeric(self.frame.iloc[:, column], errors="coerce")
            array = values.to_numpy(dtype=np.float64, na_value=np.nan).view()
            array.flags.writeable = False
            self._numeric[column] = array
        return self._numeric[column]

    def invalid_summary(self, column: int, invalid: NDArray[np.bool_], row_offset: int) -> str:
        rows = np.flatnonzero(invalid) + row_offset
        cells = self.frame.iloc[rows, column].astype("string").str.strip()
        lower = cells.str.lower()
        missing = int((cells.isna() | (cells == "")).sum())
        nonfinite = int(lower.isin(["nan", "+nan", "-nan", "inf", "+inf", "-inf",
                                    "infinity", "+infinity", "-infinity", "∞", "+∞", "-∞"]).sum())
        # Numeric overflow (e.g. 1e309) is reported as an invalid number.
        examples = "、".join(str(row + 1) for row in rows[:4])
        return (f"{self.headers[column]}：空值 {missing}，NaN/Inf {nonfinite}，"
                f"非法数值 {len(rows) - missing - nonfinite}（样本行 {examples}）")
