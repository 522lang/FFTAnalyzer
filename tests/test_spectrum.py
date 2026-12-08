from dataclasses import replace

import numpy as np
import pytest
from scipy import signal

from fft_analyzer.core.peaks import PeakOptions, detect_peaks
from fft_analyzer.core.spectrum import FFTOptions, SpectrumOptions, WINDOWS, real_transform, transform_length
from fft_analyzer.core.statistics import describe
from fft_analyzer.data.model import AnalysisError


def test_single_tone_and_dc():
    t = np.arange(1000) / 1000
    tone = 2 * np.sin(2 * np.pi * 50 * t)
    transform = real_transform(tone + 3.25, 1000)
    assert transform.frequency[50] == pytest.approx(50)
    assert transform.amplitude[50] == pytest.approx(2)
    assert transform.amplitude[0] == pytest.approx(3.25)
    assert detect_peaks(transform, PeakOptions()).main.frequency == pytest.approx(50)
    centered = tone + 3.25 - np.mean(tone + 3.25)
    assert real_transform(centered, 1000).amplitude[0] < 1e-12


def test_multitone_sort_filter_distance_and_interpolation():
    t = np.arange(1000) / 1000
    transform = real_transform(2 * np.sin(2 * np.pi * 10 * t) + 0.5 * np.sin(2 * np.pi * 50 * t), 1000)
    peaks = detect_peaks(transform, PeakOptions())
    assert [p.frequency for p in peaks.peaks] == pytest.approx([10, 50])
    assert [p.amplitude for p in peaks.peaks] == pytest.approx([2, 0.5])
    assert peaks.peaks[1].relative == pytest.approx(0.25)
    assert peaks.peaks[1].period == pytest.approx(0.02)
    assert len(detect_peaks(transform, PeakOptions(minimum_spacing=42)).peaks) == 1
    assert detect_peaks(transform, PeakOptions(low=40, high=60)).main.frequency == pytest.approx(50)
    assert not detect_peaks(transform, PeakOptions(low=900)).peaks
    off_bin = real_transform(np.cos(2 * np.pi * 55.27 * t), 1000, 4000, "hann")
    estimated = detect_peaks(off_bin, PeakOptions(limit=1, interpolate=True)).main
    assert estimated.frequency == pytest.approx(55.25)
    assert estimated.estimated_frequency == pytest.approx(55.27, abs=0.005)


@pytest.mark.parametrize("window", WINDOWS)
def test_coherent_gain_and_window_leakage(window):
    t = np.arange(1000) / 1000
    aligned = real_transform(1.7 * np.cos(2 * np.pi * 50 * t), 1000, window=window)
    assert aligned.amplitude[50] == pytest.approx(1.7, abs=1e-10)
    off_bin = 1.7 * np.cos(2 * np.pi * 50.37 * t)
    rectangular = real_transform(off_bin, 1000)
    tapered = real_transform(off_bin, 1000, window=window)
    if window != "boxcar":
        assert np.max(tapered.amplitude[70:150]) < np.max(rectangular.amplitude[70:150])
    if window == "flattop":
        assert abs(tapered.amplitude[50] - 1.7) < abs(rectangular.amplitude[50] - 1.7) / 50


@pytest.mark.parametrize("window", ("boxcar", "hann", "flattop"))
def test_zero_padding_only_changes_bin_spacing(window):
    t = np.arange(1000) / 1000
    values = 2 * np.sin(2 * np.pi * 50 * t)
    base = real_transform(values, 1000, window=window)
    padded = real_transform(values, 1000, 4000, window)
    assert base.native_spacing == padded.native_spacing == 1
    assert padded.bin_spacing == 0.25
    assert padded.amplitude[200] == pytest.approx(base.amplitude[50])
    assert padded.samples == 1000
    assert transform_length(1001, FFTOptions(length="fast")) >= 1001


@pytest.mark.parametrize("nfft", (100, 101, 999, 1000))
def test_odd_even_nyquist_and_two_sided(nfft):
    bin_index = nfft // 2
    t = np.arange(nfft)
    values = 1.9 * np.cos(2 * np.pi * bin_index * t / nfft)
    if nfft % 2 == 0:
        values = 1.9 * (-1.0) ** t
    transform = real_transform(values, 1000)
    assert len(transform.frequency) == nfft // 2 + 1
    assert transform.frequency[bin_index] == pytest.approx(1000 * bin_index / nfft)
    assert transform.amplitude[bin_index] == pytest.approx(1.9)
    assert detect_peaks(transform, PeakOptions()).main.bin_index == bin_index
    two = transform.spectrum(SpectrumOptions("two_sided"))
    np.testing.assert_allclose(two.frequency, np.fft.fftshift(np.fft.fftfreq(nfft, 0.001)), atol=1e-12)
    np.testing.assert_allclose(two.value, np.abs(np.fft.fftshift(np.fft.fft(values))) / nfft, atol=1e-12)


@pytest.mark.parametrize("window", ("boxcar", "hann", "hamming", "flattop"))
@pytest.mark.parametrize("nfft", (401, 800))
def test_power_density_conventions_match_scipy_and_parseval(window, nfft):
    data = np.random.default_rng(15).normal(0.7, 1.8, 400)
    fs = 2000
    transform = real_transform(data, fs, nfft, window)
    for mode, scaling, unit in (("power", "spectrum", "V²"), ("psd", "density", "V²/Hz")):
        value = transform.spectrum(SpectrumOptions(mode), "V")
        frequencies, power = signal.periodogram(data, fs, window, nfft, detrend=False, scaling=scaling)
        np.testing.assert_allclose(value.frequency, frequencies, atol=1e-12)
        np.testing.assert_allclose(value.value, power, rtol=1e-12, atol=1e-14)
        assert value.unit == unit
    weights = signal.get_window(window, len(data))
    psd = transform.spectrum(SpectrumOptions("psd")).value
    assert np.sum(psd) * fs / nfft == pytest.approx(np.sum((data * weights) ** 2) / np.sum(weights ** 2))


@pytest.mark.parametrize("wave, expected", [(np.cos, 0.35), (np.sin, 0.35 - np.pi / 2)])
def test_phase_with_threshold_and_reference_db(wave, expected):
    t = np.arange(1000) / 1000
    transform = real_transform(2 * wave(2 * np.pi * 50 * t + 0.35), 1000)
    options = SpectrumOptions("phase", "rad", True, 0.01)
    phase = transform.spectrum(options)
    assert phase.value[50] == pytest.approx(expected)
    assert phase.unit == "rad" and np.isnan(phase.value[49])
    assert transform.spectrum(replace(options, phase_unit="deg")).value[50] == pytest.approx(np.rad2deg(expected))
    assert transform.spectrum(SpectrumOptions("db", db_reference=2)).value[50] == pytest.approx(0, abs=1e-11)


def test_zero_and_constant_no_false_main_frequency():
    zero = real_transform(np.zeros(32), 1000)
    assert not detect_peaks(zero, PeakOptions()).peaks
    assert np.all(zero.spectrum(SpectrumOptions("db")).value == -300)
    assert np.isnan(zero.spectrum(SpectrumOptions("phase")).value).all()
    constant = real_transform(np.full(31, 3.0), 1000, 256, "flattop")
    assert detect_peaks(constant, PeakOptions(exclude_dc=False), flat=True).main is None
    assert describe(np.asarray([0.0, 2.0])).variance == pytest.approx(1)
    assert describe(np.asarray([0.0, 2.0])).rms == pytest.approx(np.sqrt(2))


@pytest.mark.parametrize("values, fs, nfft", [
    ([1], 100, None), ([1, 2], float("nan"), None), ([1, 2], 0, None),
    ([1, 2], 100, 1), ([1, 2], 100, 2.5), ([1, float("inf")], 100, None),
    ([1 + 2j, 2], 100, None), ([[1, 2]], 100, None),
])
def test_invalid_fft_inputs(values, fs, nfft):
    with pytest.raises(AnalysisError):
        real_transform(np.asarray(values), fs, nfft)
