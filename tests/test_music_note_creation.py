from __future__ import annotations

import numpy as np
import pytest

from vino_speak.music import note_creation as nc


def test_empty_frames_returns_no_notes():
    empty_f = np.zeros((0, nc.ANNOTATIONS_N_SEMITONES), dtype=np.float32)
    assert nc.output_to_notes_polyphonic(empty_f, empty_f) == []


def test_detects_polyphonic_chord_and_pitch_bends():
    n_frames = 100
    frames = np.zeros((n_frames, nc.ANNOTATIONS_N_SEMITONES), dtype=np.float32)
    onsets = np.zeros_like(frames)
    contours = np.zeros(
        (n_frames, nc.ANNOTATIONS_N_SEMITONES * nc.CONTOURS_BINS_PER_SEMITONE),
        dtype=np.float32,
    )

    # C4 (midi 60 -> bin 39) and E4 (midi 64 -> bin 43) held for 30 frames
    for pitch_idx in (39, 43):
        onsets[10, pitch_idx] = 0.9
        frames[10:40, pitch_idx] = 0.85
        center = pitch_idx * nc.CONTOURS_BINS_PER_SEMITONE + 1
        contours[10:40, center + 1] = 0.95  # +1 contour bin bend

    notes = nc.output_to_notes_polyphonic(frames, onsets, contours)
    assert [n.pitch for n in notes] == [60, 64]
    assert all(n.duration > 0.25 for n in notes)
    assert all(len(n.pitch_bends) > 0 and n.pitch_bends[0] == 1 for n in notes)


def test_melodia_trick_recovers_sustained_note_without_onset():
    n_frames = 80
    frames = np.zeros((n_frames, nc.ANNOTATIONS_N_SEMITONES), dtype=np.float32)
    onsets = np.zeros_like(frames)
    # Sustained A4 (midi 69 -> bin 48) with no onset peak
    frames[15:55, 48] = 0.75

    without = nc.output_to_notes_polyphonic(frames, onsets, infer_onsets=False, melodia_trick=False)
    assert without == []

    with_melodia = nc.output_to_notes_polyphonic(
        frames, onsets, infer_onsets=False, melodia_trick=True
    )
    assert [n.pitch for n in with_melodia] == [69]


def test_frequency_constraints_filter_notes():
    n_frames = 80
    frames = np.zeros((n_frames, nc.ANNOTATIONS_N_SEMITONES), dtype=np.float32)
    onsets = np.zeros_like(frames)
    # Low note (bin 5, midi 26) and high note (bin 75, midi 96) and mid A4 (bin 48, midi 69)
    for b in (5, 48, 75):
        onsets[10, b] = 0.9
        frames[10:40, b] = 0.8

    notes = nc.output_to_notes_polyphonic(frames, onsets, min_freq=200.0, max_freq=1000.0)
    assert [n.pitch for n in notes] == [69]


def test_min_note_length_frames_validation():
    assert nc.min_note_length_frames(127.70) == 10
    with pytest.raises(ValueError):
        nc.min_note_length_frames(-1.0)


def test_argrelmax_on_short_array():
    rows, cols = nc._argrelmax_axis0(np.zeros((2, 4), dtype=np.float32))
    assert len(rows) == 0 and len(cols) == 0
