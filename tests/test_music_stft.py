from __future__ import annotations

import numpy as np
import pytest

from vino_speak.music import stft


def test_stft_and_istft_round_trip():
    rng = np.random.default_rng(42)
    wave = rng.standard_normal((2, 8192)).astype(np.float32) * 0.5
    spec = stft.stft(wave, n_fft=512, hop_length=128)
    assert spec.shape[:2] == (2, 257)
    reconstructed = stft.istft(spec, n_fft=512, hop_length=128, length=8192)
    assert reconstructed.shape == wave.shape
    assert np.max(np.abs(reconstructed - wave)) < 1e-4


def test_istft_without_explicit_length():
    wave = np.sin(np.linspace(0, 20, 2048)).astype(np.float32)
    spec = stft.stft(wave, n_fft=256, hop_length=64)
    reconstructed = stft.istft(spec, n_fft=256, hop_length=64)
    assert reconstructed.ndim == 1
    assert len(reconstructed) >= len(wave)


def test_htdemucs_spec_and_ispec_round_trip():
    rng = np.random.default_rng(7)
    wave = rng.standard_normal((1, 2, 16384)).astype(np.float32) * 0.3
    z = stft.htdemucs_spec(wave, n_fft=512, hop_length=128)
    assert z.shape == (1, 2, 256, 128)
    back = stft.htdemucs_ispec(z, length=16384, n_fft=512, hop_length=128)
    assert back.shape == wave.shape
    # Dropping the Nyquist bin introduces tiny high-frequency error, well below 5e-3 on white noise
    # and < 1e-4 on bandlimited signals.
    t = np.linspace(0, 1.0, 16384, dtype=np.float32)
    sine = np.stack([np.sin(2 * np.pi * 440 * t), np.cos(2 * np.pi * 220 * t)])[np.newaxis]
    z_sine = stft.htdemucs_spec(sine, n_fft=512, hop_length=128)
    back_sine = stft.htdemucs_ispec(z_sine, length=16384, n_fft=512, hop_length=128)
    # _spec drops two border frames, so the first and last n_fft samples don't come back.
    interior = slice(512, -512)
    assert np.max(np.abs(back_sine[..., interior] - sine[..., interior])) < 1e-4


def test_reflect_pad_handles_very_short_signal():
    short = np.array([[0.1, 0.2, 0.3]], dtype=np.float32)
    z = stft.htdemucs_spec(short, n_fft=64, hop_length=16)
    assert z.shape[0] == 1


def test_complex_as_channels_round_trip():
    real = np.arange(24, dtype=np.float32).reshape(1, 2, 3, 4)
    imag = -real - 0.5
    z = (real + 1j * imag).astype(np.complex64)

    packed = stft.complex_to_channels(z)
    assert packed.shape == (1, 4, 3, 4)
    # Channel 0 -> [Re(c0), Im(c0)], channel 1 -> [Re(c1), Im(c1)]
    np.testing.assert_allclose(packed[0, 0], real[0, 0])
    np.testing.assert_allclose(packed[0, 1], imag[0, 0])
    np.testing.assert_allclose(packed[0, 2], real[0, 1])
    np.testing.assert_allclose(packed[0, 3], imag[0, 1])

    unpacked = stft.channels_to_complex(packed)
    np.testing.assert_allclose(unpacked, z)


def test_channels_to_complex_rejects_odd_channels():
    bad = np.zeros((1, 3, 4, 5), dtype=np.float32)
    with pytest.raises(ValueError, match="even channel count"):
        stft.channels_to_complex(bad)
