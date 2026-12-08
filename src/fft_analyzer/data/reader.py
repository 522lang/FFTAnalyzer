"""Inspect and import text/Excel, keeping unmodified data cells for traceability."""

import codecs
import csv
import io
from collections import Counter
from contextlib import contextmanager
from dataclasses import replace
from itertools import islice
from typing import Iterable, Iterator

import pandas as pd

from .model import AnalysisError, ImportOptions, Probe, Progress, RawTable, Source, quiet_progress

TEXT_EXTENSIONS = {".csv", ".txt", ".tsv", ".dat"}
EXCEL_EXTENSIONS = {".xlsx", ".xls"}
SEPARATORS = (",", ";", "\t", "whitespace")
MAX_FILE_BYTES = 384 * 1024**2
MAX_ROWS = 5_000_000
MAX_COLUMNS = 256
MAX_CELLS = 16_000_000
CHUNK = 65_536


def check_source(source: Source) -> None:
    if source.path:
        if source.extension not in TEXT_EXTENSIONS | EXCEL_EXTENSIONS:
            raise AnalysisError("请选择 CSV、TXT、TSV、DAT、XLSX 或 XLS 文件。")
        size = source.path.stat().st_size
    else:
        size = len(source.text or "")
    if size == 0:
        raise AnalysisError("数据为空。")
    if size > MAX_FILE_BYTES:
        raise AnalysisError("文件超过 384 MiB。请按通道或时间分段导入。")


def detect_encoding(prefix: bytes) -> str:
    if prefix.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return "utf-16"
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            codecs.getincrementaldecoder(encoding)().decode(prefix, final=False)
            return encoding
        except UnicodeDecodeError:
            continue
    raise AnalysisError("无法识别文本编码。请选择正确的编码，或将文件另存为 UTF-8。")


def text_prefix(source: Source) -> tuple[str, str]:
    if not source.path:
        return (source.text or "")[:131_072].lstrip("\ufeff"), "utf-8-sig"
    with source.path.open("rb") as stream:
        prefix = stream.read(131_072)
    encoding = detect_encoding(prefix)
    sample = codecs.getincrementaldecoder(encoding)().decode(prefix, final=False)
    if "\0" in sample:
        raise AnalysisError("文本含有 NUL 字符。请确认 DAT 为文本，或选择正确的编码。")
    return sample, encoding


def split_rows(lines: Iterable[str], separator: str) -> Iterator[tuple]:
    if separator == "whitespace":
        for line in lines:
            if '"' in line:
                # Allow quoted labels containing spaces in whitespace-delimited data.
                yield tuple(next(csv.reader([line], delimiter=" ", skipinitialspace=True)))
            else:
                yield tuple(line.split())
    else:
        for row in csv.reader(lines, delimiter=separator, strict=True):
            yield tuple(row)


def looks_numeric(cell: object) -> bool:
    if cell is None or isinstance(cell, bool):
        return False
    try:
        float(cell)
        return True
    except (ValueError, TypeError, OverflowError):
        return False


def infer_layout(rows: list[tuple]) -> tuple[int, bool, int, int]:
    numeric_counts = [sum(looks_numeric(cell) for cell in row) for row in rows]
    usable = [index for index, count in enumerate(numeric_counts)
              if count and count * 2 >= len(rows[index])]
    if not usable:
        return 0, False, 0, 0
    widths = Counter(len(rows[index]) for index in usable)
    width = max(widths, key=lambda value: (widths[value], value))
    first = next(index for index in usable if len(rows[index]) == width)
    # Keep malformed sample rows once the likely table has started, including
    # blank and all-invalid rows between the header and the first numeric row.
    skip = first
    for index in range(first):
        row = rows[index]
        nonblank = [str(cell).strip() for cell in row if cell is not None and str(cell).strip()]
        if nonblank and not nonblank[0].startswith(("#", "//")) and (len(row) == width or numeric_counts[index]):
            skip = index
            break
    candidate = rows[skip]
    header = (skip < first and len(candidate) == width and numeric_counts[skip] == 0
              and all(isinstance(cell, str) and cell.strip() for cell in candidate))
    return skip, header, width, widths[width]


def infer_text(sample: str, encoding: str, hint: str = "") -> ImportOptions:
    # Use complete physical lines so the final partial probe line cannot infer a
    # different width. Full import always parses every row after the chosen skip.
    lines = sample.splitlines(keepends=True)[:90]
    best: tuple[int, int, int] = (-1, -1, -1)
    options = ImportOptions(encoding=encoding)
    for separator in SEPARATORS:
        try:
            rows = list(split_rows(lines, separator))
        except csv.Error:
            continue
        skip, header, width, count = infer_layout(rows)
        preference = int(separator == "\t" and hint == ".tsv")
        score = count * (3 if width > 1 else 1), preference, -skip
        if score > best:
            best = score
            options = ImportOptions(separator, encoding, header, skip)
    return options


@contextmanager
def excel_rows(source: Source, selected_sheet: str | None):
    if source.extension == ".xlsx":
        from openpyxl import load_workbook

        book = load_workbook(source.path, read_only=True, data_only=True, keep_links=False)
        try:
            sheets = tuple(book.sheetnames)
            sheet = selected_sheet or (sheets[0] if sheets else "")
            if sheet not in sheets:
                raise AnalysisError("所选 Excel 工作表不存在。")
            worksheet = book[sheet]
            # Some producers write incorrect used dimensions in the sheet XML.
            worksheet.reset_dimensions()
            yield sheets, sheet, worksheet.values
        finally:
            book.close()
    else:
        import xlrd

        book = xlrd.open_workbook(str(source.path), on_demand=True)
        try:
            sheets = tuple(book.sheet_names())
            sheet = selected_sheet or (sheets[0] if sheets else "")
            if sheet not in sheets:
                raise AnalysisError("所选 Excel 工作表不存在。")
            table = book.sheet_by_name(sheet)

            def rows():
                for row in table.get_rows():
                    yield tuple(xlrd.error_text_from_code.get(cell.value, "#ERROR!")
                                if cell.ctype == xlrd.XL_CELL_ERROR else cell.value
                                for cell in row)

            yield sheets, sheet, rows()
        finally:
            book.release_resources()


def make_headers(original: tuple, width: int) -> tuple[str, ...]:
    taken = set()
    labels = []
    for column in range(width):
        cell = original[column] if column < len(original) else None
        label = str(cell).strip() if cell is not None else ""
        label = label or f"列 {column + 1}"
        if label in taken:
            label = f"{label} [列 {column + 1}]"
            while label in taken:
                label += "′"
        taken.add(label)
        labels.append(label)
    return tuple(labels)


def buffered_lines(stream) -> Iterator[str]:
    """Read large blocks, then yield exact CSV physical lines in memory."""
    carry = ""
    while block := stream.read(1024 * 1024):
        combined = carry + block
        # Keep a CR at the end of a block until we can see a possible following LF.
        end = max(combined.rfind("\n"), combined.rfind("\r", 0, len(combined) - 1)) + 1
        if end:
            yield from io.StringIO(combined[:end], newline="")
        carry = combined[end:]
    if carry:
        yield carry


@contextmanager
def text_rows(source: Source, options: ImportOptions):
    stream = (source.path.open("r", encoding=options.encoding, newline="")
              if source.path else io.StringIO((source.text or "").lstrip("\ufeff"), newline=""))
    try:
        yield split_rows(buffered_lines(stream), options.separator)
    finally:
        stream.close()


def preview_rows(rows: Iterator[tuple], options: ImportOptions, sheets: tuple[str, ...]) -> Probe:
    if options.skip < 0:
        raise AnalysisError("跳过行数不能小于零。")
    sampled = tuple(islice(rows, options.skip, options.skip + 33))
    if not sampled:
        return Probe(options, (), (), sheets)
    header = sampled[0] if options.header else ()
    body = sampled[int(options.header):]
    width = max(map(len, sampled), default=0)
    if width > MAX_COLUMNS:
        raise AnalysisError(f"导入最多支持 {MAX_COLUMNS} 列。")
    return Probe(options, make_headers(header, width), body, sheets)


def probe_source(source: Source, options: ImportOptions | None = None, *, sheet_hint: str | None = None) -> Probe:
    check_source(source)
    if source.extension in EXCEL_EXTENSIONS:
        with excel_rows(source, options.sheet if options else sheet_hint) as (sheets, sheet, rows):
            if options is None:
                sample = list(islice(rows, 90))
                skip, header, _, _ = infer_layout(sample)
                return preview_rows(iter(sample), ImportOptions(header=header, skip=skip, sheet=sheet), sheets)
            return preview_rows(iter(rows), replace(options, sheet=sheet), sheets)
    if options is None:
        sample, encoding = text_prefix(source)
        options = infer_text(sample, encoding, source.extension)
    with text_rows(source, options) as rows:
        return preview_rows(rows, options, ())


def read_table(source: Source, options: ImportOptions, progress: Progress = quiet_progress) -> RawTable:
    check_source(source)
    if options.skip < 0:
        raise AnalysisError("跳过行数不能小于零。")
    progress("正在解析文件", 5)
    try:
        if source.extension in EXCEL_EXTENSIONS:
            with excel_rows(source, options.sheet) as (_, sheet, rows):
                return collect_table(source, replace(options, sheet=sheet), iter(rows), progress)
        with text_rows(source, options) as rows:
            return collect_table(source, options, rows, progress)
    except UnicodeError as error:
        raise AnalysisError("文件包含当前编码无法解码的字符。请修改导入编码。") from error
    except csv.Error as error:
        raise AnalysisError(f"分隔文本格式错误：{error}。请检查引号和分隔符。") from error


def collect_table(source: Source, options: ImportOptions, rows: Iterator[tuple], progress: Progress) -> RawTable:
    rows = islice(rows, options.skip, None)
    header = next(rows, ()) if options.header else ()
    chunks = []
    width = len(header)
    count = 0
    while batch := list(islice(rows, CHUNK)):
        count += len(batch)
        batch_width = max(map(len, batch))
        width = max(width, batch_width)
        if count > MAX_ROWS or width > MAX_COLUMNS or count * width > MAX_CELLS:
            raise AnalysisError("表格超过 500 万行、256 列或 1600 万单元格的处理上限，请分段导入。")
        # Preserve empty, invalid and extra cells, including entirely blank sample rows.
        chunks.append(pd.DataFrame([row + (None,) * (batch_width - len(row)) for row in batch],
                                   dtype=object))
        progress(f"已读取 {count:,} 行", -1)
    if not count or not width:
        raise AnalysisError("起始位置之后没有可导入的样本。请检查表头与跳过行数。")
    frame = chunks[0] if len(chunks) == 1 else pd.concat(chunks, ignore_index=True, copy=False)
    if frame.shape[1] != width:
        frame = frame.reindex(columns=range(width))
    progress(f"已读取 {count:,} 行", 100)
    return RawTable(source, options, make_headers(header, width), frame, header)
