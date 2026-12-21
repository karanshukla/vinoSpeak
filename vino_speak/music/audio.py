"""Audio I/O, slicing and resampling for `vinospeak[music]`."""

from __future__ import annotations

import contextlib
import math
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..save import FORMATS, PARTIAL, check_output, require_soundfile
from . import MISSING_MUSIC_EXTRA, MusicDependencyError

if TYPE_CHECKING:
    import numpy as np


def _require_numpy() -> Any:
    try:
        import numpy as np
    except ImportError as error:
        raise MusicDependencyError(MISSING_MUSIC_EXTRA) from error
    return np


def _decode_with_ffmpeg(path: Path, sample_rate: int, channels: int) -> Any:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise RuntimeError(f"Could not read {path.name} with soundfile, and ffmpeg is not on PATH.")
    command = [
        ffmpeg,
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(path),
        "-f",
        "f32le",
        "-acodec",
        "pcm_f32le",
        "-ac",
        str(channels),
        "-ar",
        str(sample_rate),
        "-",
    ]
    result = subprocess.run(command, capture_output=True, check=False)
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg could not decode {path.name}: {detail or result.returncode}")
    np = _require_numpy()
    raw = np.frombuffer(result.stdout, dtype=np.float32)
    if channels == 1:
        return raw.copy()
    frames = len(raw) // channels
    return raw[: frames * channels].reshape(frames, channels).T.copy()


def resample(samples: np.ndarray, orig_sr: int, target_sr: int) -> np.ndarray:
    """Resample 1-D `(N,)` or 2-D `(C, N)` float32 audio from `orig_sr` to `target_sr`."""
    if orig_sr == target_sr:
        return samples
    if orig_sr <= 0 or target_sr <= 0:
        raise ValueError(f"Sample rates must be positive, got {orig_sr} -> {target_sr}.")
    try:
        from scipy.signal import resample_poly
    except ImportError as error:
        raise MusicDependencyError(MISSING_MUSIC_EXTRA) from error
    import numpy as np

    divisor = math.gcd(orig_sr, target_sr)
    up = target_sr // divisor
    down = orig_sr // divisor
    return np.asarray(resample_poly(samples, up, down, axis=-1), dtype=np.float32)


def slice_region(
    samples: np.ndarray,
    sample_rate: int,
    start: float | None = None,
    end: float | None = None,
) -> np.ndarray:
    """Slice `samples` along its last axis between `start` and `end` seconds."""
    if start is not None and start < 0.0:
        raise ValueError(f"Start time must be non-negative, got {start}.")
    if end is not None and end <= 0.0:
        raise ValueError(f"End time must be positive, got {end}.")
    if start is not None and end is not None and end <= start:
        raise ValueError(f"End time ({end}s) must be greater than start time ({start}s).")
    lo = 0 if start is None else round(start * sample_rate)
    hi = samples.shape[-1] if end is None else min(samples.shape[-1], round(end * sample_rate))
    if lo >= hi:
        raise ValueError("Selected audio region is empty.")
    return samples[..., lo:hi]


def load_audio(
    path: Path,
    *,
    target_sr: int | None = None,
    mono: bool = False,
    stereo: bool = False,
    start: float | None = None,
    end: float | None = None,
) -> tuple[np.ndarray, int]:
    """Load an audio file as float32 `(N,)` (mono) or `(C, N)` (channels-first)."""
    if not path.is_file():
        raise FileNotFoundError(f"Audio file not found: {path}")
    if mono and stereo:
        raise ValueError("Cannot request both mono and stereo.")
    numpy = _require_numpy()
    sf = require_soundfile()
    try:
        data, sr = sf.read(str(path), dtype="float32", always_2d=True)
        # soundfile returns (samples, channels); convert to channels-first (C, N).
        audio: np.ndarray = numpy.ascontiguousarray(data.T, dtype=numpy.float32)
    except RuntimeError:
        channels = 1 if mono else 2
        sr = target_sr or 44100
        audio = _decode_with_ffmpeg(path, sr, channels)
        if audio.ndim == 1:
            audio = audio[numpy.newaxis, :]

    if start is not None or end is not None:
        audio = slice_region(audio, sr, start, end)

    if mono:
        audio = audio.mean(axis=0, dtype=numpy.float32)
    elif stereo:
        if audio.shape[0] == 1:
            audio = numpy.repeat(audio, 2, axis=0)
        elif audio.shape[0] > 2:
            audio = audio[:2]

    if target_sr is not None and sr != target_sr:
        audio = resample(audio, sr, target_sr)
        sr = target_sr

    return numpy.ascontiguousarray(audio, dtype=numpy.float32), int(sr)


def save_audio(path: Path, samples: np.ndarray, sample_rate: int) -> None:
    """Write 1-D `(N,)` or 2-D `(C, N)` float32 audio atomically."""
    sf = require_soundfile()
    container, encoding = check_output(path)
    encoding = _MUSIC_ENCODINGS.get(container, encoding)
    np = _require_numpy()
    arr = np.asarray(samples, dtype=np.float32)
    if arr.ndim == 1:
        channels = 1
        data = arr
    elif arr.ndim == 2:
        channels = int(arr.shape[0])
        data = arr.T
    else:
        raise ValueError(f"Expected 1-D or 2-D audio, got shape {arr.shape}.")

    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + PARTIAL)
    try:
        with sf.SoundFile(partial, "w", sample_rate, channels, encoding, format=container) as out:
            out.write(data)
        partial.replace(path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            partial.unlink()


SUPPORTED_FORMATS = tuple(FORMATS)

# Separated stems can peak above full scale, which integer WAV would clip
# (pinned by `test_music_engines.py::test_audio_saves_wav_as_float_and_flac_as_24_bit`).
_MUSIC_ENCODINGS = {"WAV": "FLOAT", "FLAC": "PCM_24"}
