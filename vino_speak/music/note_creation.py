"""Polyphonic note creation from Basic Pitch frame/onset/contour posteriors.

Adapted from Spotify's `basic-pitch` (`basic_pitch/note_creation.py`,
Apache-2.0, Copyright 2022 Spotify AB) to run purely on NumPy with no
TensorFlow, resampy, or pretty_midi dependencies.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from .midi import Note, hz_to_midi

if TYPE_CHECKING:
    import numpy as np

AUDIO_SAMPLE_RATE = 22050
FFT_HOP = 256
ANNOTATIONS_FPS = AUDIO_SAMPLE_RATE // FFT_HOP
AUDIO_WINDOW_LENGTH = 2
AUDIO_N_SAMPLES = AUDIO_SAMPLE_RATE * AUDIO_WINDOW_LENGTH - FFT_HOP
ANNOT_N_FRAMES = ANNOTATIONS_FPS * AUDIO_WINDOW_LENGTH
ANNOTATIONS_N_SEMITONES = 88
CONTOURS_BINS_PER_SEMITONE = 3
MIDI_OFFSET = 21  # A0

WINDOW_OFFSET_S = (FFT_HOP / AUDIO_SAMPLE_RATE) * (
    ANNOT_N_FRAMES - AUDIO_N_SAMPLES / FFT_HOP
) + 0.0018


def _np() -> Any:
    import numpy as np

    return np


def model_frames_to_time(n_frames: int) -> np.ndarray:
    """Convert Basic Pitch frame indices `0..n_frames-1` to timestamps in seconds."""
    np = _np()
    original = np.arange(n_frames, dtype=np.float64) * (FFT_HOP / AUDIO_SAMPLE_RATE)
    window_numbers = np.floor(np.arange(n_frames, dtype=np.float64) / ANNOT_N_FRAMES)
    return np.asarray(original - (WINDOW_OFFSET_S * window_numbers), dtype=np.float64)


def get_infered_onsets(
    onsets: np.ndarray,
    frames: np.ndarray,
    n_diff: int = 2,
) -> np.ndarray:
    """Infer additional onsets from positive frame-energy differences."""
    np = _np()
    diffs = []
    for step in range(1, n_diff + 1):
        frames_appended = np.concatenate([np.zeros((step, frames.shape[1])), frames])
        diffs.append(frames_appended[step:, :] - frames_appended[:-step, :])
    frame_diff = np.min(diffs, axis=0)
    frame_diff[frame_diff < 0] = 0
    frame_diff[:n_diff, :] = 0
    max_diff = float(np.max(frame_diff))
    max_onset = float(np.max(onsets))
    if max_diff > 0.0 and max_onset > 0.0:
        frame_diff = max_onset * frame_diff / max_diff
    return np.asarray(np.maximum(onsets, frame_diff), dtype=np.float32)


def _argrelmax_axis0(values: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Strict local maxima along axis 0, matching `scipy.signal.argrelmax(arr, axis=0)`."""
    np = _np()
    if values.shape[0] < 3:
        empty = np.empty(0, dtype=np.intp)
        return empty, empty
    mask = (values[1:-1] > values[:-2]) & (values[1:-1] > values[2:])
    rows, cols = np.nonzero(mask)
    return rows + 1, cols


def _constrain_frequency(
    onsets: np.ndarray,
    frames: np.ndarray,
    min_freq: float | None,
    max_freq: float | None,
) -> tuple[np.ndarray, np.ndarray]:
    out_onsets = onsets.copy()
    out_frames = frames.copy()
    if max_freq is not None:
        max_idx = int(round(hz_to_midi(max_freq) - MIDI_OFFSET))
        if max_idx < out_onsets.shape[1]:
            lo = max(0, max_idx)
            out_onsets[:, lo:] = 0.0
            out_frames[:, lo:] = 0.0
    if min_freq is not None:
        min_idx = int(round(hz_to_midi(min_freq) - MIDI_OFFSET))
        if min_idx > 0:
            hi = min(out_onsets.shape[1], min_idx)
            out_onsets[:, :hi] = 0.0
            out_frames[:, :hi] = 0.0
    return out_onsets, out_frames


def _extract_pitch_bends(
    contours: np.ndarray,
    start_idx: int,
    end_idx: int,
    pitch_idx: int,
) -> tuple[int, ...]:
    """Weighted pitch-bend offset in contour bins around `pitch_idx`."""
    np = _np()
    center = pitch_idx * CONTOURS_BINS_PER_SEMITONE + 1
    lo = max(0, center - CONTOURS_BINS_PER_SEMITONE)
    hi = min(contours.shape[1], center + CONTOURS_BINS_PER_SEMITONE + 1)
    window = contours[start_idx:end_idx, lo:hi]
    if window.size == 0:
        return ()
    bends: list[int] = []
    for row in window:
        peak = int(np.argmax(row))
        bends.append((lo + peak) - center)
    return tuple(bends)


def output_to_notes_polyphonic(
    frames: np.ndarray,
    onsets: np.ndarray,
    contours: np.ndarray | None = None,
    *,
    onset_threshold: float = 0.5,
    frame_threshold: float = 0.3,
    min_note_len: int = 11,
    infer_onsets: bool = True,
    max_freq: float | None = None,
    min_freq: float | None = None,
    melodia_trick: bool = True,
    energy_tol: int = 11,
) -> list[Note]:
    """Decode Basic Pitch `(frames, onsets, contours)` into sorted MIDI `Note` events."""
    np = _np()
    n_frames = int(frames.shape[0])
    if n_frames == 0:
        return []

    onsets_work, frames_work = _constrain_frequency(
        np.asarray(onsets, dtype=np.float32),
        np.asarray(frames, dtype=np.float32),
        min_freq,
        max_freq,
    )
    if infer_onsets:
        onsets_work = get_infered_onsets(onsets_work, frames_work)

    peak_thresh_mat = np.zeros_like(onsets_work)
    peak_rows, peak_cols = _argrelmax_axis0(onsets_work)
    peak_thresh_mat[peak_rows, peak_cols] = onsets_work[peak_rows, peak_cols]

    onset_rows, onset_cols = np.where(peak_thresh_mat >= onset_threshold)
    order = np.argsort(onset_rows)[::-1]

    remaining_energy = frames_work.copy()
    note_events: list[tuple[int, int, int, float]] = []

    for pos in order:
        note_start_idx = int(onset_rows[pos])
        freq_idx = int(onset_cols[pos])
        if note_start_idx >= n_frames - 1:
            continue

        idx = note_start_idx + 1
        below = 0
        while idx < n_frames - 1 and below < energy_tol:
            if remaining_energy[idx, freq_idx] < frame_threshold:
                below += 1
            else:
                below = 0
            idx += 1

        idx -= below
        if idx - note_start_idx <= min_note_len:
            continue

        remaining_energy[note_start_idx:idx, freq_idx] = 0.0
        if freq_idx < ANNOTATIONS_N_SEMITONES - 1:
            remaining_energy[note_start_idx:idx, freq_idx + 1] = 0.0
        if freq_idx > 0:
            remaining_energy[note_start_idx:idx, freq_idx - 1] = 0.0

        amplitude = float(np.mean(frames_work[note_start_idx:idx, freq_idx]))
        note_events.append((note_start_idx, idx, freq_idx, amplitude))

    if melodia_trick:
        while float(np.max(remaining_energy)) > frame_threshold:
            flat_idx = int(np.argmax(remaining_energy))
            i_mid, freq_idx = divmod(flat_idx, remaining_energy.shape[1])
            remaining_energy[i_mid, freq_idx] = 0.0

            idx = i_mid + 1
            below = 0
            while idx < n_frames - 1 and below < energy_tol:
                if remaining_energy[idx, freq_idx] < frame_threshold:
                    below += 1
                else:
                    below = 0
                remaining_energy[idx, freq_idx] = 0.0
                if freq_idx < ANNOTATIONS_N_SEMITONES - 1:
                    remaining_energy[idx, freq_idx + 1] = 0.0
                if freq_idx > 0:
                    remaining_energy[idx, freq_idx - 1] = 0.0
                idx += 1
            i_end = idx - below

            idx = i_mid - 1
            below = 0
            while idx > 0 and below < energy_tol:
                if remaining_energy[idx, freq_idx] < frame_threshold:
                    below += 1
                else:
                    below = 0
                remaining_energy[idx, freq_idx] = 0.0
                if freq_idx < ANNOTATIONS_N_SEMITONES - 1:
                    remaining_energy[idx, freq_idx + 1] = 0.0
                if freq_idx > 0:
                    remaining_energy[idx, freq_idx - 1] = 0.0
                idx -= 1
            i_start = idx + below

            if i_end - i_start <= min_note_len:
                continue

            amplitude = float(np.mean(frames_work[i_start:i_end, freq_idx]))
            note_events.append((i_start, i_end, freq_idx, amplitude))

    times = model_frames_to_time(n_frames + 1)
    notes: list[Note] = []
    for start_idx, end_idx, freq_idx, amplitude in note_events:
        pitch = MIDI_OFFSET + freq_idx
        velocity = max(1, min(127, int(round(127.0 * amplitude))))
        bends = (
            _extract_pitch_bends(contours, start_idx, end_idx, freq_idx)
            if contours is not None
            else ()
        )
        start_s = max(0.0, float(times[start_idx]))
        end_s = max(start_s, float(times[min(end_idx, n_frames)]))
        notes.append(
            Note(start=start_s, end=end_s, pitch=pitch, velocity=velocity, pitch_bends=bends)
        )

    notes.sort(key=lambda note: (note.start, note.pitch, note.end))
    return notes


def min_note_length_frames(min_note_length_ms: float) -> int:
    """Convert minimum note length in milliseconds to Basic Pitch frames."""
    if min_note_length_ms < 0.0:
        raise ValueError(f"Minimum note length must be non-negative, got {min_note_length_ms}.")
    return int(math.floor(min_note_length_ms / 1000.0 * ANNOTATIONS_FPS))
