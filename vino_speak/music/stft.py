"""Pure-numpy HTDemucs STFT, iSTFT and complex-as-channels (CaC) helpers.

Replaces PyTorch's `torch.stft` / `torch.istft` and masking at runtime so
`vinospeak[music]` never needs torch (OpenVINO cannot take complex tensors).
Matches Demucs 4.1 (`demucs/spec.py` and `demucs/htdemucs.py`).
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    import numpy as np

HTDEMUCS_N_FFT = 4096
HTDEMUCS_HOP_LENGTH = 1024


def hann_periodic(n_fft: int) -> np.ndarray:
    """Periodic Hann window, identical to `torch.hann_window(n_fft, periodic=True)`."""
    import numpy as np

    return np.asarray(np.hanning(n_fft + 1)[:-1], dtype=np.float64)


def _reflect_pad_1d(x: np.ndarray, pad_left: int, pad_right: int) -> np.ndarray:
    """Reflect-pad along the last axis; falls back to edge padding if input is too short."""
    import numpy as np

    mode: Literal["reflect", "edge"] = (
        "reflect" if x.shape[-1] > max(pad_left, pad_right) else "edge"
    )
    widths = [(0, 0)] * (x.ndim - 1) + [(pad_left, pad_right)]
    return np.asarray(np.pad(x, widths, mode=mode), dtype=x.dtype)


def stft(
    x: np.ndarray,
    *,
    n_fft: int = HTDEMUCS_N_FFT,
    hop_length: int = HTDEMUCS_HOP_LENGTH,
) -> np.ndarray:
    """Centered, reflect-padded, normalized one-sided STFT matching `torch.stft`.

    Input shape `(..., length)` -> output shape `(..., n_fft // 2 + 1, frames)` complex64.
    """
    import numpy as np

    x64 = np.asarray(x, dtype=np.float64)
    padded = _reflect_pad_1d(x64, n_fft // 2, n_fft // 2)
    n_frames = 1 + (padded.shape[-1] - n_fft) // hop_length
    window = hann_periodic(n_fft)

    leading = padded.shape[:-1]
    flat = padded.reshape(-1, padded.shape[-1])
    strides = (flat.strides[0], flat.strides[1] * hop_length, flat.strides[1])
    frames = np.lib.stride_tricks.as_strided(
        flat,
        shape=(flat.shape[0], n_frames, n_fft),
        strides=strides,
    )
    windowed = frames * window
    # Normalized unitary scaling (1 / sqrt(n_fft)), matching torch.stft(..., normalized=True).
    spec = np.fft.rfft(windowed, n=n_fft, axis=-1) / math.sqrt(n_fft)
    spec = np.swapaxes(spec, -1, -2)
    return np.asarray(spec.reshape(*leading, n_fft // 2 + 1, n_frames), dtype=np.complex64)


def istft(
    z: np.ndarray,
    *,
    n_fft: int = HTDEMUCS_N_FFT,
    hop_length: int = HTDEMUCS_HOP_LENGTH,
    length: int | None = None,
) -> np.ndarray:
    """Inverse of `stft`, matching `torch.istft(..., center=True, normalized=True)`."""
    import numpy as np

    z128 = np.asarray(z, dtype=np.complex128)
    leading = z128.shape[:-2]
    n_frames = z128.shape[-1]
    flat = z128.reshape(-1, z128.shape[-2], n_frames)

    window = hann_periodic(n_fft)
    frames = np.fft.irfft(np.swapaxes(flat, -1, -2), n=n_fft, axis=-1) * math.sqrt(n_fft)
    frames = frames * window

    out_len = n_fft + hop_length * (n_frames - 1)
    output = np.zeros((flat.shape[0], out_len), dtype=np.float64)
    envelope = np.zeros(out_len, dtype=np.float64)
    win_sq = window * window

    for idx in range(n_frames):
        pos = idx * hop_length
        output[:, pos : pos + n_fft] += frames[:, idx, :]
        envelope[pos : pos + n_fft] += win_sq

    pad = n_fft // 2
    end = pad + length if length is not None else out_len - pad
    denom = np.where(envelope[pad:end] > 1e-11, envelope[pad:end], 1.0)
    trimmed = output[:, pad:end] / denom
    return np.asarray(trimmed.reshape(*leading, end - pad), dtype=np.float32)


def htdemucs_spec(
    x: np.ndarray,
    *,
    n_fft: int = HTDEMUCS_N_FFT,
    hop_length: int = HTDEMUCS_HOP_LENGTH,
) -> np.ndarray:
    """HTDemucs `_spec`: extra reflection padding, drops Nyquist bin and 2 border frames."""
    le = math.ceil(x.shape[-1] / hop_length)
    pad = hop_length // 2 * 3
    padded = _reflect_pad_1d(x, pad, pad + le * hop_length - x.shape[-1])
    z = stft(padded, n_fft=n_fft, hop_length=hop_length)
    return z[..., :-1, 2 : 2 + le]


def htdemucs_ispec(
    z: np.ndarray,
    length: int,
    *,
    n_fft: int = HTDEMUCS_N_FFT,
    hop_length: int = HTDEMUCS_HOP_LENGTH,
) -> np.ndarray:
    """HTDemucs `_ispec`: restores Nyquist bin and border frames, then inverts STFT."""
    import numpy as np

    widths = [(0, 0)] * (z.ndim - 2) + [(0, 1), (2, 2)]
    z_padded = np.pad(z, widths, mode="constant")
    pad = hop_length // 2 * 3
    le = hop_length * math.ceil(length / hop_length) + 2 * pad
    x = istft(z_padded, n_fft=n_fft, hop_length=hop_length, length=le)
    return np.asarray(x[..., pad : pad + length], dtype=np.float32)


def complex_to_channels(z: np.ndarray) -> np.ndarray:
    """Pack complex `(..., C, F, T)` as real `(..., 2*C, F, T)` interleaved `[Re, Im]`."""
    import numpy as np

    stacked = np.stack((z.real, z.imag), axis=-3)
    shape = (*z.shape[:-3], z.shape[-3] * 2, z.shape[-2], z.shape[-1])
    return np.asarray(stacked.reshape(shape), dtype=np.float32)


def channels_to_complex(x: np.ndarray) -> np.ndarray:
    """Unpack real `(..., 2*C, F, T)` interleaved `[Re, Im]` into complex `(..., C, F, T)`."""
    import numpy as np

    if x.shape[-3] % 2 != 0:
        raise ValueError(f"Expected even channel count for CaC, got {x.shape[-3]}.")
    channels = x.shape[-3] // 2
    reshaped = x.reshape(*x.shape[:-3], channels, 2, x.shape[-2], x.shape[-1])
    return np.asarray(reshaped[..., 0, :, :] + 1j * reshaped[..., 1, :, :], dtype=np.complex64)
