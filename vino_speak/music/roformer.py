"""Vocal separation with Mel-Band RoFormer on OpenVINO without PyTorch.

The IR holds the band split, the transformer layers and the mask estimator.
The STFT, the gather into overlapping mel bands, the mask averaging and the
iSTFT stay in NumPy, as in the model's `mel_band_roformer.py`.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import model
from .models import (
    MELROFORMER_PINS,
    compile_cache_dir,
    compile_config,
    ensure_music_model,
    open_core,
)
from .stft import istft, stft

if TYPE_CHECKING:
    import numpy as np

STEMS = ("vocals", "instrumental")
DEFAULT_DEVICE = "NPU"
DEFAULT_OVERLAP = 0.5
N_FFT = 2048
HOP_LENGTH = 441
IR = "melroformer_vocals.xml"
FREQ_INDICES = "freq_indices.npy"
BANDS_PER_FREQ = "num_bands_per_freq.npy"

Progress = Callable[[int, int], None]


def compiled_marker(device: str) -> Path:
    """Written after the first compile for `device`, so the next run knows the
    compile cache holds this revision's blob."""
    revision = model.load_pins(MELROFORMER_PINS).revision
    return compile_cache_dir() / f"melroformer-{revision}-{device.upper()}.compiled"


def _static_frames(compiled: Any) -> int:
    """STFT frames per chunk, read from the `[1, frames, features]` input."""
    return int(compiled.inputs[0].get_partial_shape()[1].get_length())


def _crossfade(length: int) -> np.ndarray:
    import numpy as np

    half = length // 2
    ramp = np.concatenate((np.arange(1, half + 1), np.arange(length - half, 0, -1)))
    return np.asarray(ramp, dtype=np.float32)


class VocalSeparator:
    """Loaded Mel-Band RoFormer pipeline: stereo mix in, vocals and instrumental out."""

    def __init__(
        self,
        *,
        device: str | None = None,
        model_dir: Path | None = None,
        on_compile: Callable[[str], None] | None = None,
    ) -> None:
        """`on_compile(device)` runs before a compile the cache can't serve
        (pinned by `test_music_engines.py::test_roformer_reports_only_the_first_compile`)."""
        import numpy as np

        device = device or DEFAULT_DEVICE
        directory = ensure_music_model(
            "melroformer-vocals-ov", MELROFORMER_PINS, model_dir=model_dir
        )
        core = open_core(device)
        marker = compiled_marker(device)
        if on_compile is not None and not marker.exists():
            on_compile(device)
        self._net = core.compile_model(str(directory / IR), device, compile_config(device))
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.touch()
        self.frames = _static_frames(self._net)
        self.chunk_samples = (self.frames - 1) * HOP_LENGTH
        self._freq_indices = np.load(directory / FREQ_INDICES)
        self._denominator = np.repeat(np.load(directory / BANDS_PER_FREQ), 2).astype(np.float32)

    def _vocals(self, chunk: np.ndarray) -> np.ndarray:
        """`(2, chunk_samples)` stereo in, the vocals of it out."""
        import numpy as np

        spec = stft(chunk, n_fft=N_FFT, hop_length=HOP_LENGTH)
        # Channels interleave into the frequency axis, `s f t -> (f s) t`
        # (pinned by `test_music_engines.py::test_roformer_keeps_left_and_right_apart`).
        rows = spec.transpose(1, 0, 2).reshape(-1, self.frames)
        # stft() is normalised; the network was trained on torch.stft(normalized=False)
        # (pinned by `test_music_engines.py::test_roformer_feeds_the_unnormalised_spectrum`).
        bands = rows[self._freq_indices] * math.sqrt(N_FFT)
        feed = np.stack((bands.real, bands.imag), axis=-1).transpose(1, 0, 2)
        feed = feed.reshape(1, self.frames, -1).astype(np.float32)
        masks = np.asarray(self._net(feed)[self._net.outputs[0]], dtype=np.float32)
        masks = masks.reshape(self.frames, -1, 2)
        band_masks = (masks[..., 0] + 1j * masks[..., 1]).T
        summed = np.zeros(rows.shape, dtype=np.complex64)
        np.add.at(summed, self._freq_indices, band_masks)
        vocal_rows = rows * summed / self._denominator[:, np.newaxis]
        vocal_spec = vocal_rows.reshape(-1, 2, self.frames).transpose(1, 0, 2)
        return istft(vocal_spec, n_fft=N_FFT, hop_length=HOP_LENGTH, length=self.chunk_samples)

    def separate_array(
        self,
        mix: np.ndarray,
        *,
        overlap: float = DEFAULT_OVERLAP,
        on_progress: Progress | None = None,
    ) -> dict[str, np.ndarray]:
        """Separate a stereo `(2, N)` float32 mix into `{"vocals", "instrumental"}`."""
        if not 0.0 <= overlap < 1.0:
            raise ValueError(f"Overlap must be in [0, 1), got {overlap}.")
        import numpy as np

        arr = np.asarray(mix, dtype=np.float32)
        if arr.ndim != 2 or arr.shape[0] != 2:
            raise ValueError(f"Expected stereo audio (2, N), got shape {arr.shape}.")
        length = int(arr.shape[1])
        size = self.chunk_samples
        step = max(1, round((1.0 - overlap) * size))
        padded = np.pad(arr, ((0, 0), (step, size + step)))
        starts = range(0, padded.shape[1] - size + 1, step)
        weight = _crossfade(size)
        vocals = np.zeros_like(padded)
        weights = np.zeros(padded.shape[1], dtype=np.float32)
        for done, start in enumerate(starts, 1):
            vocals[:, start : start + size] += (
                self._vocals(padded[:, start : start + size]) * weight
            )
            weights[start : start + size] += weight
            if on_progress is not None:
                on_progress(done, len(starts))
        vocals = (vocals / np.maximum(weights, 1e-8))[:, step : step + length]
        return {"vocals": vocals, "instrumental": arr - vocals}
