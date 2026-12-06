from __future__ import annotations

import math

import pytest

from vino_speak.music import midi


def test_note_name_and_parse_round_trip():
    assert midi.note_name(60) == "C4"
    assert midi.note_name(69) == "A4"
    assert midi.note_name(21) == "A0"
    assert midi.parse_note_name("C4") == 60
    assert midi.parse_note_name("A4") == 69
    assert midi.parse_note_name("Bb3") == 58
    assert midi.parse_note_name("A#3") == 58
    assert midi.parse_note_name("c#5") == 73


@pytest.mark.parametrize("bad_pitch", [-1, 128])
def test_note_name_rejects_out_of_range(bad_pitch):
    with pytest.raises(ValueError):
        midi.note_name(bad_pitch)


@pytest.mark.parametrize("bad_label", ["", "X", "H4", "Cfoo", "C12", "C-5"])
def test_parse_note_name_rejects_invalid(bad_label):
    with pytest.raises(ValueError):
        midi.parse_note_name(bad_label)


def test_hz_midi_conversions():
    assert math.isclose(midi.hz_to_midi(440.0), 69.0, abs_tol=1e-9)
    assert math.isclose(midi.midi_to_hz(69.0), 440.0, abs_tol=1e-9)
    assert math.isclose(midi.midi_to_hz(midi.hz_to_midi(261.625565)), 261.625565, rel_tol=1e-6)
    with pytest.raises(ValueError):
        midi.hz_to_midi(0.0)


def test_write_and_read_midi_round_trip(tmp_path):
    notes = [
        midi.Note(start=0.0, end=0.5, pitch=60, velocity=90),
        midi.Note(start=0.0, end=0.5, pitch=64, velocity=85),
        midi.Note(start=0.5, end=1.25, pitch=67, velocity=110),
    ]
    assert notes[0].duration == pytest.approx(0.5)
    assert notes[0].name == "C4"

    path = tmp_path / "sub" / "melody.mid"
    midi.write_midi(path, notes, tempo_bpm=120.0)
    assert path.is_file()
    assert not path.with_name(path.name + ".partial").exists()

    loaded = midi.read_midi(path)
    assert len(loaded) == len(notes)
    for expected, got in zip(notes, loaded, strict=True):
        assert got.pitch == expected.pitch
        assert got.velocity == expected.velocity
        assert got.start == pytest.approx(expected.start, abs=1e-3)
        assert got.end == pytest.approx(expected.end, abs=1e-3)


def test_encode_midi_validates_tempo_and_ticks():
    with pytest.raises(ValueError):
        midi.encode_midi([], tempo_bpm=0.0)
    with pytest.raises(ValueError):
        midi.encode_midi([], ticks_per_beat=0)


def test_decode_midi_rejects_bad_headers():
    with pytest.raises(ValueError, match="MThd"):
        midi.decode_midi(b"not midi")
    with pytest.raises(ValueError, match="header length"):
        midi.decode_midi(b"MThd\x00\x00\x00\x02\x00\x01\x00\x01\x01\xe0")
    with pytest.raises(ValueError, match="SMPTE"):
        midi.decode_midi(b"MThd\x00\x00\x00\x06\x00\x01\x00\x01\x80\x20")


def test_decode_midi_handles_running_status_note_on_zero_and_sysex():
    # Minimal track with sysex, running-status note-on, and velocity-0 note-off.
    track = bytes(
        [
            0x00,
            0xF0,
            0x02,
            0x7E,
            0x7F,  # sysex
            0x00,
            0x90,
            60,
            100,  # note on C4
            0x83,
            0x60,
            60,
            0x00,  # delta 480 (VLQ), running status note-on vel 0 = note off
            0x00,
            0xFF,
            0x2F,
            0x00,
        ]
    )
    data = (
        b"MThd\x00\x00\x00\x06\x00\x00\x00\x01\x01\xe0"
        + b"MTrk"
        + len(track).to_bytes(4, "big")
        + track
    )
    loaded = midi.decode_midi(data)
    assert len(loaded) == 1
    assert loaded[0].pitch == 60
    assert loaded[0].start == pytest.approx(0.0)
    assert loaded[0].end == pytest.approx(0.5, abs=1e-3)


def test_vlq_rejects_negative_and_truncated():
    with pytest.raises(ValueError):
        midi._encode_vlq(-1)
    with pytest.raises(ValueError, match="Truncated"):
        midi._decode_vlq(b"\x81", 0)
