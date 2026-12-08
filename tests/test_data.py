import csv
import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import openpyxl
import pytest
import xlwt

from fft_analyzer.core.generator import Component, GeneratorOptions, generate
from fft_analyzer.core.sampling import RepairNeeded, SamplingOptions, prepare_samples
from fft_analyzer.core.spectrum import FFTOptions, SpectrumOptions
from fft_analyzer.data.model import AnalysisError, Channel, ImportOptions, Selection, Source
from fft_analyzer.data.reader import buffered_lines, probe_source, read_table
from fft_analyzer.services.analysis import AnalysisOptions, Interval, analyze, spectra
from fft_analyzer.services.export import ExportOptions, write_results


def parse(content):
    source = Source("测试数据", text=content)
    probe = probe_source(source)
    return read_table(source, probe.options)


@pytest.mark.parametrize("separator, extension, encoding", [
    (",", ".csv", "utf-8-sig"), (";", ".txt", "gbk"),
    ("\t", ".tsv", "utf-8"), ("  ", ".dat", "utf-8"), (",", ".csv", "utf-16"),
])
def test_delimiters_chinese_and_scientific_notation(tmp_path, separator, extension, encoding):
    path = tmp_path / ("样本" + extension)
    lines = (f"时间{separator}速度", f"1e-3{separator}2.21e2", f"2e-3{separator}-1e-1")
    path.write_text("\n".join(lines), encoding=encoding)
    source = Source.file(path)
    guess = probe_source(source)
    assert guess.headers == ("时间", "速度") and guess.options.header
    data = read_table(source, guess.options)
    np.testing.assert_allclose(data.numeric(1), [221, -0.1])


def test_preamble_manual_override_ragged_and_raw_values(tmp_path):
    source = Source("粘贴", text="#说明文字\nTime;转速\nbad;bad\n\n0.001;NaN\n0.002;13;extra\n0.003\n")
    preview = probe_source(source, ImportOptions(";", header=True, skip=1))
    raw = read_table(source, preview.options)
    assert raw.headers == ("Time", "转速", "列 3")
    assert len(raw.frame) == 5 and raw.frame.iloc[3, 2] == "extra"
    assert raw.frame.iloc[0, 1] == "bad"
    assert len(raw.invalid_summary(1, ~np.isfinite(raw.numeric(1)), 0)) > 0
    assert read_table(Source("粘贴", text="1\n2\n3"), ImportOptions()).headers == ("列 1",)


def test_automatic_header_preserves_first_malformed_samples():
    raw = parse("Time;Signal\nbad;bad\n\n0.001;2\n0.002;13\n0.003;2")
    assert raw.options.skip == 0
    assert raw.headers == ("Time", "Signal")
    assert raw.frame.iloc[0, 1] == "bad"
    assert len(raw.frame) == 5


def test_buffered_text_preserves_line_endings_at_block_boundary():
    import io

    long_line = "a" * (1024 * 1024 - 1)
    text = long_line + "\r\nb\rc\n\nlast"
    assert list(buffered_lines(io.StringIO(text, newline=""))) == [long_line + "\r\n", "b\r", "c\n", "\n", "last"]
    source = Source("多行单元格", text='x,y\r\n0,"one\r\ntwo"\r\n1,5\r\n')
    raw = read_table(source, ImportOptions(header=True))
    assert raw.frame.iloc[0, 1] == "one\r\ntwo"


@pytest.mark.parametrize("extension", (".xlsx", ".xls"))
def test_excel_sheet_preview_and_read(tmp_path, extension):
    path = tmp_path / f"振动数据{extension}"
    rows = (("时间", "信号"), (0.0, 4.0), (0.001, 5.0))
    if extension == ".xlsx":
        workbook = openpyxl.Workbook()
        workbook.active.title = "说明"
        workbook.active.append(["说明"])
        sheet = workbook.create_sheet("记录")
        for row in rows:
            sheet.append(row)
        workbook.save(path)
    else:
        workbook = xlwt.Workbook()
        workbook.add_sheet("说明").write(0, 0, "说明")
        sheet = workbook.add_sheet("记录")
        for row, values in enumerate(rows):
            for column, value in enumerate(values):
                sheet.write(row, column, value)
        workbook.save(str(path))
    source = Source.file(path)
    assert probe_source(source).sheets == ("说明", "记录")
    preview = probe_source(source, sheet_hint="记录")
    assert preview.headers == ("时间", "信号")
    np.testing.assert_allclose(read_table(source, preview.options).numeric(1), [4, 5])


@pytest.mark.parametrize("unit, step", (("s", 0.001), ("ms", 1), ("µs", 1000)))
def test_time_units_and_manual_interval(unit, step):
    raw = parse(f"Time,Signal\n0,2\n{step},3\n{2 * step},4\n{3 * step},5")
    selection = Selection((Channel(1, "Signal", "V"),), 0, unit)
    result = analyze(raw, selection, AnalysisOptions(interval=Interval(2, 4)))
    assert result.fs == pytest.approx(1000) and result.sample_count == 3
    assert result.acquisition_duration == pytest.approx(0.003)
    assert result.timespan == pytest.approx(0.002)
    assert result.channels[0].statistics.mean == pytest.approx(4)
    plain = parse("1\n2\n3")
    column = Selection((Channel(0, "信号"),))
    with pytest.raises(AnalysisError, match="明确输入"):
        prepare_samples(plain, column, SamplingOptions())
    fixed = prepare_samples(plain, column, SamplingOptions("ts", 1, "ms"))
    assert fixed.fs == pytest.approx(1000)


def test_invalid_values_require_decisions_and_preserve_rows():
    raw = parse("Time,Signal\n0,1\n1,bad\n2,NaN\n3,inf\n4,5\n5,")
    selection = Selection((Channel(1, "Signal"),), 0)
    with pytest.raises(RepairNeeded, match="NaN/Inf 2"):
        prepare_samples(raw, selection, SamplingOptions())
    clean = prepare_samples(raw, selection, SamplingOptions(missing="interpolate"))
    np.testing.assert_allclose(clean.values[0], [1, 2, 3, 4, 5, 5])
    assert raw.frame.iloc[1, 1] == "bad" and np.isnan(raw.numeric(1)[1])
    bad_time = parse("Time,Signal\n0,1\nbad,2\n1,3\n2,4")
    with pytest.raises(RepairNeeded) as info:
        prepare_samples(bad_time, selection, SamplingOptions())
    assert info.value.action == "invalid_time"
    assert prepare_samples(bad_time, selection, SamplingOptions(invalid_time="drop")).timing.invalid_time_rows == 1


def test_order_duplicates_jitter_resampling_and_raw_protection():
    raw = parse("Time,Signal\n0,0\n0.002,2\n0.001,1\n0.001,9\n0.0041,4.1\n0.005,5")
    selection = Selection((Channel(1, "Signal"),), 0)
    with pytest.raises(RepairNeeded) as order:
        prepare_samples(raw, selection, SamplingOptions())
    assert order.value.action == "out_of_order"
    with pytest.raises(RepairNeeded) as duplicate:
        prepare_samples(raw, selection, SamplingOptions(out_of_order="sort"))
    assert duplicate.value.action == "duplicates"
    opts = SamplingOptions("fs", 1000, out_of_order="sort", duplicates="first")
    with pytest.raises(RepairNeeded) as uneven:
        prepare_samples(raw, selection, opts)
    assert uneven.value.action == "resample"
    data = prepare_samples(raw, selection, replace(opts, resample=True))
    np.testing.assert_allclose(data.values[0], np.arange(6))
    assert data.timing.gaps == data.timing.duplicate_rows == data.timing.out_of_order_steps == 1
    assert data.timing.resampled
    np.testing.assert_allclose(raw.numeric(1), [0, 2, 1, 9, 4.1, 5])


def test_drop_signal_keeps_original_time_gaps():
    raw = parse("0\n1\nbad\n3\n4\n5\n6\n7\n8\n9")
    selection = Selection((Channel(0, "Signal"),))
    options = SamplingOptions("fs", 1000, missing="drop")
    with pytest.raises(RepairNeeded, match="不均匀"):
        prepare_samples(raw, selection, options)
    repaired = prepare_samples(raw, selection, replace(options, resample=True))
    np.testing.assert_allclose(repaired.values[0], np.arange(10))


def test_truncation_explicit_windowed_and_export(tmp_path):
    raw = generate(GeneratorOptions(), (Component(),))
    selection = Selection((Channel(1, "Signal", "V"),), 0)
    short = AnalysisOptions(fft=FFTOptions("custom", 64))
    with pytest.raises(RepairNeeded, match="截断"):
        analyze(raw, selection, short)
    shortened = analyze(raw, selection, replace(short, fft=replace(short.fft, truncate="tail")))
    assert shortened.effective_slice == slice(936, 1000)
    result = analyze(raw, selection, AnalysisOptions(fft=FFTOptions("custom", 2000, window="hann", detrend="mean")))
    assert result.windowed(result.channels[0]).shape == (2000,)
    np.testing.assert_allclose(result.windowed(result.channels[0])[1000:], 0)
    view_options = SpectrumOptions("psd")
    options = ExportOptions(frozenset({"original", "processed", "windowed", "spectrum", "peaks", "config"}),
                            "txt")
    target = write_results(tmp_path, options, raw, selection, result, view_options, spectra(result, view_options), {}, {})
    info = json.loads((target / "analysis.json").read_text(encoding="utf-8"))
    assert info["nfft"] == 2000 and info["original_filename"] == "合成信号"
    assert info["generator"]["options"]["seed"] == 0
    with (target / "spectrum_01.txt").open(encoding="utf-8-sig", newline="") as stream:
        assert next(csv.reader(stream, delimiter="\t")) == ["Frequency [Hz]", "Amplitude [V]", "功率谱密度 [V²/Hz]"]
    assert (target / "original.txt").is_file() and (target / "peaks.txt").is_file()


@pytest.mark.parametrize("waveform", ("sine", "cosine", "square", "triangle", "sawtooth", "noise", "chirp"))
def test_generator_reproducibility_and_finiteness(waveform):
    options = GeneratorOptions(noise_sigma=0.025)
    components = (Component(waveform, 20, 1, 45, 400), Component("sine", 10, 1))
    generated = generate(options, components)
    np.testing.assert_equal(generated.numeric(1), generate(options, components).numeric(1))
    assert np.isfinite(generated.numeric(1)).all() and len(generated.frame) == 1000


def test_empty_and_corrupt_input(tmp_path):
    with pytest.raises(AnalysisError, match="为空"):
        probe_source(Source("空", text=""))
    path = tmp_path / "broken.xlsx"
    path.write_bytes(b"not an xlsx")
    with pytest.raises(Exception, match="not a zip"):
        probe_source(Source.file(path))
