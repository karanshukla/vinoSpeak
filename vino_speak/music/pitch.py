"""Monophonic pitch tracking with pYIN (`librosa`) on CPU."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import MISSING_MUSIC_EXTRA, MusicDependencyError
from .audio import load_audio
from .midi import Note, hz_to_midi, midi_to_hz, parse_note_name, write_midi

if TYPE_CHECKING:
    import numpy as np

SAMPLE_RATE = 22050
HOP_LENGTH = 256
DEFAULT_FMIN = 41.20  # E1, a bass guitar's open low string
DEFAULT_FMAX = 2093.0  # C7
DEFAULT_MIN_DURATION_S = 0.08


def parse_frequency(value: str) -> float:
    """Accept either a frequency in Hz ('440') or a scientific note name ('C2')."""
    try:
        hz = float(value)
    except ValueError:
        return midi_to_hz(parse_note_name(value))
    if hz <= 0.0:
        raise ValueError(f"Frequency must be positive, got {value!r}.")
    return hz


def segment_f0(
    f0: np.ndarray,
    voiced_flags: np.ndarray,
    *,
    sample_rate: int = SAMPLE_RATE,
    hop_length: int = HOP_LENGTH,
    min_duration_s: float = DEFAULT_MIN_DURATION_S,
) -> list[Note]:
    """Group voiced `f0` frames into discrete monophonic `Note` events."""
    import numpy as np

    frame_s = hop_length / float(sample_rate)
    notes: list[Note] = []
    run_start: int | None = None
    run_pitch: int | None = None

    def flush(end_frame: int) -> None:
        nonlocal run_start, run_pitch
        if run_start is None or run_pitch is None:
            return
        start_s = run_start * frame_s
        end_s = end_frame * frame_s
        if end_s - start_s >= min_duration_s:
            notes.append(Note(start=start_s, end=end_s, pitch=run_pitch))
        run_start = None
        run_pitch = None

    for idx, (freq, voiced) in enumerate(zip(f0, voiced_flags, strict=False)):
        freq_val = float(freq)
        if not bool(voiced) or not np.isfinite(freq_val) or freq_val <= 0.0:
            flush(idx)
            continue
        pitch = max(0, min(127, int(round(hz_to_midi(freq_val)))))
        if run_pitch is None:
            run_start = idx
            run_pitch = pitch
        elif pitch != run_pitch:
            flush(idx)
            run_start = idx
            run_pitch = pitch

    flush(len(f0))
    return notes


def _require_librosa() -> Any:
    try:
        import librosa
    except ImportError as error:
        raise MusicDependencyError(MISSING_MUSIC_EXTRA) from error
    return librosa


def track_pitch(
    input_path: Path,
    *,
    output_midi: Path | None = None,
    fmin: float = DEFAULT_FMIN,
    fmax: float = DEFAULT_FMAX,
    min_duration_s: float = DEFAULT_MIN_DURATION_S,
    start: float | None = None,
    end: float | None = None,
) -> list[Note]:
    """Track monophonic pitch from `input_path` using librosa pYIN on CPU."""
    if fmin <= 0.0 or fmax <= fmin:
        raise ValueError(f"Expected 0 < fmin < fmax, got fmin={fmin}, fmax={fmax}.")
    librosa = _require_librosa()
    audio, sr = load_audio(input_path, target_sr=SAMPLE_RATE, mono=True, start=start, end=end)
    f0, voiced_flag, _voiced_probs = librosa.pyin(
        audio,
        fmin=fmin,
        fmax=fmax,
        sr=sr,
        hop_length=HOP_LENGTH,
    )
    notes = segment_f0(
        f0,
        voiced_flag,
        sample_rate=sr,
        hop_length=HOP_LENGTH,
        min_duration_s=min_duration_s,
    )
    if output_midi is not None:
        write_midi(output_midi, notes)
    return notes
