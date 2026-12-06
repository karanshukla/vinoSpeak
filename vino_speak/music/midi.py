"""Minimal pure-Python Standard MIDI File (SMF Type 1) reader and writer.

Keeps `vinospeak[music]` free of pretty-midi / mido while supporting polyphonic
note events, velocity, and pitch-bend contours.
"""

from __future__ import annotations

import contextlib
import math
import struct
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

TICKS_PER_BEAT = 480
DEFAULT_TEMPO_BPM = 120.0
_MICROSECONDS_PER_MINUTE = 60_000_000
_PARTIAL = ".partial"

_NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
_FLAT_TO_SHARP = {"Db": "C#", "Eb": "D#", "Gb": "F#", "Ab": "G#", "Bb": "A#"}


@dataclass(frozen=True)
class Note:
    start: float
    end: float
    pitch: int
    velocity: int = 100
    pitch_bends: tuple[int, ...] = ()

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)

    @property
    def name(self) -> str:
        return note_name(self.pitch)


def note_name(midi_pitch: int) -> str:
    """MIDI note number (0–127) to scientific pitch name (60 -> 'C4', 69 -> 'A4')."""
    if not 0 <= midi_pitch <= 127:
        raise ValueError(f"MIDI pitch must be between 0 and 127, got {midi_pitch}.")
    octave = (midi_pitch // 12) - 1
    return f"{_NOTE_NAMES[midi_pitch % 12]}{octave}"


def parse_note_name(label: str) -> int:
    """Scientific pitch name ('A4', 'C#3', 'Bb2') to MIDI note number."""
    text = label.strip()
    if len(text) < 2:
        raise ValueError(f"Not a note name: {label!r}")
    if len(text) >= 3 and text[1] in ("#", "b"):
        pitch_class, octave_text = text[:2], text[2:]
    else:
        pitch_class, octave_text = text[:1], text[1:]
    pitch_class = pitch_class[0].upper() + pitch_class[1:]
    pitch_class = _FLAT_TO_SHARP.get(pitch_class, pitch_class)
    if pitch_class not in _NOTE_NAMES:
        raise ValueError(f"Unknown pitch class in {label!r}")
    try:
        octave = int(octave_text)
    except ValueError as error:
        raise ValueError(f"Invalid octave in {label!r}") from error
    midi_pitch = (octave + 1) * 12 + _NOTE_NAMES.index(pitch_class)
    if not 0 <= midi_pitch <= 127:
        raise ValueError(f"Note {label!r} is outside MIDI range 0–127.")
    return midi_pitch


def hz_to_midi(hz: float) -> float:
    if hz <= 0.0:
        raise ValueError(f"Frequency must be positive, got {hz}.")
    return 69.0 + 12.0 * math.log2(hz / 440.0)


def midi_to_hz(midi_pitch: float) -> float:
    return float(440.0 * (2.0 ** ((midi_pitch - 69.0) / 12.0)))


def _encode_vlq(value: int) -> bytes:
    """MIDI variable-length quantity."""
    if value < 0:
        raise ValueError(f"VLQ value must be non-negative, got {value}.")
    chunks = [value & 0x7F]
    value >>= 7
    while value:
        chunks.append((value & 0x7F) | 0x80)
        value >>= 7
    chunks.reverse()
    return bytes(chunks)


def _decode_vlq(data: bytes, offset: int) -> tuple[int, int]:
    value = 0
    while offset < len(data):
        byte = data[offset]
        offset += 1
        value = (value << 7) | (byte & 0x7F)
        if not (byte & 0x80):
            return value, offset
    raise ValueError("Truncated variable-length quantity in MIDI track.")


def _chunk(tag: bytes, payload: bytes) -> bytes:
    return tag + struct.pack(">I", len(payload)) + payload


def encode_midi(
    notes: Sequence[Note],
    *,
    tempo_bpm: float = DEFAULT_TEMPO_BPM,
    ticks_per_beat: int = TICKS_PER_BEAT,
    program: int = 0,
) -> bytes:
    """Serialize `notes` into a single-track SMF Type 1 byte string."""
    if tempo_bpm <= 0.0:
        raise ValueError(f"Tempo must be positive, got {tempo_bpm}.")
    if ticks_per_beat <= 0:
        raise ValueError(f"ticks_per_beat must be positive, got {ticks_per_beat}.")

    us_per_beat = round(_MICROSECONDS_PER_MINUTE / tempo_bpm)
    ticks_per_second = ticks_per_beat * (tempo_bpm / 60.0)

    # Sort tie-breaker: note-off (0) before note-on (1) at the same tick so
    # repeated pitches don't overlap zero-length.
    events: list[tuple[int, int, bytes]] = [
        (0, 0, b"\xff\x51\x03" + us_per_beat.to_bytes(3, "big")),
        (0, 0, bytes([0xC0, max(0, min(127, program))])),
    ]
    for note in notes:
        pitch = max(0, min(127, int(note.pitch)))
        velocity = max(1, min(127, int(note.velocity)))
        start_tick = max(0, round(note.start * ticks_per_second))
        end_tick = max(start_tick + 1, round(note.end * ticks_per_second))
        events.append((start_tick, 2, bytes([0x90, pitch, velocity])))
        events.append((end_tick, 1, bytes([0x80, pitch, 0])))

    events.sort(key=lambda item: (item[0], item[1]))
    track = bytearray()
    last_tick = 0
    for tick, _, message in events:
        track.extend(_encode_vlq(tick - last_tick))
        track.extend(message)
        last_tick = tick
    track.extend(b"\x00\xff\x2f\x00")

    header = _chunk(b"MThd", struct.pack(">HHH", 1, 1, ticks_per_beat))
    return header + _chunk(b"MTrk", bytes(track))


def write_midi(
    path: Path,
    notes: Sequence[Note],
    *,
    tempo_bpm: float = DEFAULT_TEMPO_BPM,
    program: int = 0,
) -> None:
    """Write `notes` to `path` atomically."""
    payload = encode_midi(notes, tempo_bpm=tempo_bpm, program=program)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + _PARTIAL)
    try:
        partial.write_bytes(payload)
        partial.replace(path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            partial.unlink()


def decode_midi(data: bytes) -> list[Note]:
    """Parse note events from a Standard MIDI File (Type 0 or Type 1)."""
    if len(data) < 14 or data[:4] != b"MThd":
        raise ValueError("Not a Standard MIDI File (missing MThd header).")
    header_len = struct.unpack(">I", data[4:8])[0]
    if header_len < 6 or 8 + header_len > len(data):
        raise ValueError("Invalid MIDI header length.")
    _fmt, num_tracks, division = struct.unpack(">HHH", data[8:14])
    if division & 0x8000:
        raise ValueError("SMPTE timecode MIDI files are not supported.")
    ticks_per_beat = division

    tempo_changes: list[tuple[int, int]] = [
        (0, round(_MICROSECONDS_PER_MINUTE / DEFAULT_TEMPO_BPM))
    ]
    raw_notes: list[tuple[int, int, int, int]] = []

    offset = 8 + header_len
    for _ in range(num_tracks):
        if offset + 8 > len(data):
            break
        tag = data[offset : offset + 4]
        length = struct.unpack(">I", data[offset + 4 : offset + 8])[0]
        offset += 8
        track_end = min(len(data), offset + length)
        if tag == b"MTrk":
            _parse_track(data, offset, track_end, tempo_changes, raw_notes)
        offset = track_end

    tempo_changes.sort(key=lambda item: item[0])
    notes = [
        Note(
            start=_ticks_to_seconds(start_tick, ticks_per_beat, tempo_changes),
            end=_ticks_to_seconds(end_tick, ticks_per_beat, tempo_changes),
            pitch=pitch,
            velocity=velocity,
        )
        for start_tick, end_tick, pitch, velocity in raw_notes
    ]
    notes.sort(key=lambda note: (note.start, note.pitch, note.end))
    return notes


def _parse_track(
    data: bytes,
    offset: int,
    end: int,
    tempo_changes: list[tuple[int, int]],
    raw_notes: list[tuple[int, int, int, int]],
) -> None:
    tick = 0
    running_status = 0
    active: dict[tuple[int, int], list[tuple[int, int]]] = {}

    while offset < end:
        delta, offset = _decode_vlq(data, offset)
        tick += delta
        if offset >= end:
            break
        status = data[offset]
        if status >= 0x80:
            offset += 1
            if status < 0xF0:
                running_status = status
        else:
            status = running_status

        if status == 0xFF:
            if offset >= end:
                break
            meta_type = data[offset]
            offset += 1
            meta_len, offset = _decode_vlq(data, offset)
            meta_data = data[offset : offset + meta_len]
            offset += meta_len
            if meta_type == 0x51 and len(meta_data) == 3:
                tempo_changes.append((tick, int.from_bytes(meta_data, "big")))
            elif meta_type == 0x2F:
                break
        elif status in (0xF0, 0xF7):
            sysex_len, offset = _decode_vlq(data, offset)
            offset += sysex_len
        else:
            kind = status & 0xF0
            channel = status & 0x0F
            if kind in (0xC0, 0xD0):
                offset += 1
            elif kind in (0x80, 0x90, 0xA0, 0xB0, 0xE0):
                if offset + 2 > end:
                    break
                d1, d2 = data[offset], data[offset + 1]
                offset += 2
                if kind == 0x90 and d2 > 0:
                    active.setdefault((channel, d1), []).append((tick, d2))
                elif kind == 0x80 or (kind == 0x90 and d2 == 0):
                    starts = active.get((channel, d1))
                    if starts:
                        start_tick, velocity = starts.pop(0)
                        raw_notes.append((start_tick, tick, d1, velocity))
            else:
                break


def _ticks_to_seconds(
    target_tick: int,
    ticks_per_beat: int,
    tempo_changes: Sequence[tuple[int, int]],
) -> float:
    seconds = 0.0
    prev_tick = 0
    us_per_beat = tempo_changes[0][1]
    for change_tick, new_us in tempo_changes:
        if change_tick >= target_tick:
            break
        if change_tick > prev_tick:
            seconds += (change_tick - prev_tick) * (us_per_beat / 1_000_000.0) / ticks_per_beat
            prev_tick = change_tick
        us_per_beat = new_us
    seconds += (target_tick - prev_tick) * (us_per_beat / 1_000_000.0) / ticks_per_beat
    return seconds


def read_midi(path: Path) -> list[Note]:
    return decode_midi(path.read_bytes())
