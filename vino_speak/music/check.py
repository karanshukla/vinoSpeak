"""Render original, synthesized MIDI, and both together to verify transcriptions by ear."""

from __future__ import annotations

import math
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .audio import load_audio, save_audio
from .midi import Note, midi_to_hz, read_midi

if TYPE_CHECKING:
    import numpy as np

DEFAULT_GAP_S = 0.4
DEFAULT_MIDI_GAIN = 0.7


def _np() -> Any:
    import numpy as np

    return np


def synthesize_notes(
    notes: Sequence[Note],
    length_samples: int,
    sample_rate: int,
) -> np.ndarray:
    """Synthesize MIDI notes into a mono float32 waveform with a clean harmonic tone."""
    np = _np()
    out = np.zeros(length_samples, dtype=np.float32)
    attack_len = max(1, round(0.008 * sample_rate))
    release_len = max(1, round(0.025 * sample_rate))

    for note in notes:
        lo = max(0, round(note.start * sample_rate))
        hi = min(length_samples, round(note.end * sample_rate))
        n = hi - lo
        if n <= 0:
            continue
        freq = midi_to_hz(note.pitch)
        t = np.arange(n, dtype=np.float64) / float(sample_rate)
        phase = 2.0 * math.pi * freq * t
        wave = np.sin(phase) + 0.35 * np.sin(2.0 * phase) + 0.15 * np.sin(3.0 * phase)

        env = np.ones(n, dtype=np.float64)
        a = min(attack_len, n)
        r = min(release_len, n)
        env[:a] *= np.linspace(0.0, 1.0, a)
        env[-r:] *= np.linspace(1.0, 0.0, r)

        gain = (note.velocity / 127.0) * 0.25
        out[lo:hi] += (wave * env * gain).astype(np.float32)

    peak = float(np.max(np.abs(out))) if out.size else 0.0
    if peak > 0.95:
        out = out * (0.95 / peak)
    return out


def build_check_audio(
    original: np.ndarray,
    notes: Sequence[Note],
    sample_rate: int,
    *,
    gap_s: float = DEFAULT_GAP_S,
    midi_gain: float = DEFAULT_MIDI_GAIN,
) -> np.ndarray:
    """Concatenate `[original, gap, midi, gap, original + midi]` as mono float32."""
    np = _np()
    orig = np.asarray(original, dtype=np.float32)
    if orig.ndim == 2:
        orig = orig.mean(axis=0, dtype=np.float32)
    synth = synthesize_notes(notes, len(orig), sample_rate) * float(midi_gain)
    mixed = orig * 0.6 + synth * 0.6
    peak = float(np.max(np.abs(mixed))) if mixed.size else 0.0
    if peak > 0.98:
        mixed = mixed * (0.98 / peak)
    gap = np.zeros(max(0, round(gap_s * sample_rate)), dtype=np.float32)
    return np.asarray(np.concatenate([orig, gap, synth, gap, mixed]), dtype=np.float32)


def render_check(
    audio_path: Path,
    midi_path: Path,
    output_path: Path,
    *,
    start: float | None = None,
    end: float | None = None,
    gap_s: float = DEFAULT_GAP_S,
    midi_gain: float = DEFAULT_MIDI_GAIN,
) -> Path:
    """Load `audio_path` and `midi_path` and save the A / B / A+B check clip to `output_path`."""
    if not midi_path.is_file():
        raise FileNotFoundError(f"MIDI file not found: {midi_path}")
    original, sample_rate = load_audio(audio_path, mono=True, start=start, end=end)
    notes = read_midi(midi_path)
    if start is not None:
        offset = start
        notes = [
            Note(
                start=max(0.0, n.start - offset),
                end=max(0.0, n.end - offset),
                pitch=n.pitch,
                velocity=n.velocity,
            )
            for n in notes
            if n.end > offset and (end is None or n.start < end)
        ]
    rendered = build_check_audio(
        original,
        notes,
        sample_rate,
        gap_s=gap_s,
        midi_gain=midi_gain,
    )
    save_audio(output_path, rendered, sample_rate)
    return output_path
