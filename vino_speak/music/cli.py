"""CLI front end for `vinospeak[music]` subcommands."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from . import MusicDependencyError, check, notes, pitch, play, roformer, separate, slow
from .audio import SUPPORTED_FORMATS
from .midi import Note


def _add_region_args(sub: argparse.ArgumentParser) -> None:
    sub.add_argument("--start", type=float, help="Start time in seconds.")
    sub.add_argument("--end", type=float, help="End time in seconds.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vinospeak",
        description="Stem separation and note transcription (vinospeak[music]).",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    sep = subparsers.add_parser(
        "separate",
        help="Separate an audio file into stems on OpenVINO (HTDemucs or Mel-Band RoFormer).",
    )
    sep.add_argument("input", type=Path, help="Input audio file.")
    sep.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        help="Output directory (default: <input>_stems).",
    )
    sep.add_argument(
        "--model",
        choices=tuple(separate.MODELS),
        default=separate.DEFAULT_MODEL,
        help=f"Separation model (default: {separate.DEFAULT_MODEL}).",
    )
    sep.add_argument(
        "--stems",
        help="Comma-separated stems to save (e.g. vocals,guitar).",
    )
    sep.add_argument(
        "--format",
        choices=SUPPORTED_FORMATS,
        default=".wav",
        help="Output audio format (default: .wav).",
    )
    sep.add_argument(
        "--device",
        help="OpenVINO device (default: NPU for htdemucs and mel_roformer, GPU for htdemucs_6s).",
    )
    sep.add_argument(
        "--model-dir", type=Path, help="Local directory with the model's OpenVINO IRs."
    )
    sep.add_argument(
        "--overlap",
        type=float,
        help=(
            f"Segment overlap fraction in [0, 1) (default: {separate.DEFAULT_OVERLAP} for HTDemucs, "
            f"{roformer.DEFAULT_OVERLAP} for {separate.ROFORMER})."
        ),
    )
    sep.add_argument("--json", action="store_true", dest="as_json", help="Print stems as JSON.")
    _add_region_args(sep)

    nt = subparsers.add_parser(
        "notes",
        help="Transcribe polyphonic notes with Basic Pitch.",
    )
    nt.add_argument("input", type=Path, help="Input audio file.")
    nt.add_argument("-o", "--output", type=Path, help="Write detected notes to a MIDI file (.mid).")
    nt.add_argument(
        "--device",
        default=notes.DEFAULT_DEVICE,
        help=f"OpenVINO device (default: {notes.DEFAULT_DEVICE}).",
    )
    nt.add_argument("--model-dir", type=Path, help="Local directory with Basic Pitch OpenVINO IRs.")
    nt.add_argument(
        "--onset-threshold",
        type=float,
        default=notes.DEFAULT_ONSET_THRESHOLD,
        help=f"Onset confidence threshold (default: {notes.DEFAULT_ONSET_THRESHOLD}).",
    )
    nt.add_argument(
        "--frame-threshold",
        type=float,
        default=notes.DEFAULT_FRAME_THRESHOLD,
        help=f"Frame confidence threshold (default: {notes.DEFAULT_FRAME_THRESHOLD}).",
    )
    nt.add_argument(
        "--min-note-length",
        type=float,
        default=notes.DEFAULT_MIN_NOTE_LENGTH_MS,
        help=f"Minimum note length in ms (default: {notes.DEFAULT_MIN_NOTE_LENGTH_MS}).",
    )
    nt.add_argument("--min-freq", help="Minimum frequency in Hz or note name (e.g. E2).")
    nt.add_argument("--max-freq", help="Maximum frequency in Hz or note name (e.g. E6).")
    nt.add_argument("--json", action="store_true", dest="as_json", help="Print notes as JSON.")
    _add_region_args(nt)

    pt = subparsers.add_parser(
        "pitch",
        help="Track monophonic pitch with pYIN.",
    )
    pt.add_argument("input", type=Path, help="Input audio file.")
    pt.add_argument("-o", "--output", type=Path, help="Write detected notes to a MIDI file (.mid).")
    pt.add_argument("--fmin", default="E1", help="Minimum pitch in Hz or note name (default: E1).")
    pt.add_argument("--fmax", default="C7", help="Maximum pitch in Hz or note name (default: C7).")
    pt.add_argument(
        "--min-duration",
        type=float,
        default=pitch.DEFAULT_MIN_DURATION_S,
        help=f"Minimum note duration in seconds (default: {pitch.DEFAULT_MIN_DURATION_S}).",
    )
    pt.add_argument("--json", action="store_true", dest="as_json", help="Print notes as JSON.")
    _add_region_args(pt)

    ck = subparsers.add_parser(
        "check",
        help="Render original, MIDI, and mixed audio to verify by ear.",
    )
    ck.add_argument("audio", type=Path, help="Original audio file.")
    ck.add_argument("midi", type=Path, help="Transcribed MIDI file (.mid).")
    ck.add_argument(
        "-o",
        "--output",
        type=Path,
        help="Output audio path (default: <audio>_check.wav).",
    )
    ck.add_argument(
        "--gap",
        type=float,
        default=check.DEFAULT_GAP_S,
        help=f"Silence between sections in seconds (default: {check.DEFAULT_GAP_S}).",
    )
    ck.add_argument(
        "--midi-gain",
        type=float,
        default=check.DEFAULT_MIDI_GAIN,
        help=f"Relative gain for synthesized MIDI (default: {check.DEFAULT_MIDI_GAIN}).",
    )
    _add_region_args(ck)

    sl = subparsers.add_parser(
        "slow",
        help="Create a pitch-preserving slowed clip using ffmpeg.",
    )
    sl.add_argument("input", type=Path, help="Input audio file.")
    sl.add_argument(
        "-o",
        "--output",
        type=Path,
        help="Output audio path (default: <input>_slow<suffix>).",
    )
    sl.add_argument(
        "--speed",
        type=float,
        default=slow.DEFAULT_SPEED,
        help=f"Playback speed multiplier (default: {slow.DEFAULT_SPEED}).",
    )
    _add_region_args(sl)

    pl = subparsers.add_parser(
        "play",
        help="Play and mix audio files or stems.",
    )
    pl.add_argument(
        "inputs",
        nargs="+",
        help="Audio file paths, or NAME=PATH pairs for named stems.",
    )
    pl.add_argument(
        "--audio-device",
        help="Output sink name (PipeWire/PulseAudio) or ALSA device.",
    )
    pl.add_argument(
        "--volume",
        type=float,
        default=1.0,
        help="Initial playback volume from 0.0 to 1.0 (default: 1.0).",
    )
    pl.add_argument(
        "--serve",
        action="store_true",
        help="Run as a JSON-lines player on stdin/stdout (used by the GUI).",
    )
    _add_region_args(pl)

    return parser


def _print_notes(detected: Sequence[Note], *, as_json: bool, output: Path | None) -> None:
    if as_json:
        payload = [
            {
                "start": round(n.start, 4),
                "end": round(n.end, 4),
                "pitch": n.pitch,
                "name": n.name,
                "velocity": n.velocity,
            }
            for n in detected
        ]
        print(json.dumps(payload, indent=2))
        return
    for n in detected:
        print(
            f"{n.start:7.3f}s - {n.end:7.3f}s  {n.name:<4} (midi {n.pitch:3d}, vel {n.velocity:3d})"
        )
    summary = f"{len(detected)} note(s)"
    if output is not None:
        summary += f" saved to {output}"
    print(summary)


def _progress(label: str, *, as_json: bool = False) -> separate.Progress | None:
    if as_json:

        def report_json(done: int, total: int) -> None:
            print(
                json.dumps({"event": "progress", "done": done, "total": total}),
                file=sys.stderr,
                flush=True,
            )

        return report_json
    if not sys.stderr.isatty():
        return None

    def report(done: int, total: int) -> None:
        end = "\n" if done == total else ""
        print(f"\r{label}: {done} of {total}", end=end, file=sys.stderr, flush=True)

    return report


def _compiling(*, as_json: bool) -> Callable[[str], None]:
    def report(device: str) -> None:
        if as_json:
            print(json.dumps({"event": "compiling", "device": device}), file=sys.stderr, flush=True)
        else:
            print(
                f"Compiling the model for the {device}, one time only…", file=sys.stderr, flush=True
            )

    return report


def _run_separate(args: argparse.Namespace) -> None:
    output_dir: Path = args.output_dir or args.input.with_name(f"{args.input.stem}_stems")
    stems = [s.strip() for s in args.stems.split(",") if s.strip()] if args.stems else None
    written = separate.separate_file(
        args.input,
        output_dir,
        model_name=args.model,
        stems=stems,
        audio_format=args.format,
        device=args.device,
        model_dir=args.model_dir,
        overlap=args.overlap,
        start=args.start,
        end=args.end,
        on_progress=_progress("Separating", as_json=args.as_json),
        on_compile=_compiling(as_json=args.as_json),
    )
    if args.as_json:
        payload = {
            "model": args.model,
            "output_dir": str(output_dir),
            "stems": {stem: str(path) for stem, path in written.items()},
        }
        print(json.dumps(payload, indent=2))
        return
    for stem, path in written.items():
        print(f"{stem:<8} {path}")


def _run_notes(args: argparse.Namespace) -> None:
    min_freq = pitch.parse_frequency(args.min_freq) if args.min_freq else None
    max_freq = pitch.parse_frequency(args.max_freq) if args.max_freq else None
    detected = notes.transcribe_notes(
        args.input,
        output_midi=args.output,
        device=args.device,
        model_dir=args.model_dir,
        onset_threshold=args.onset_threshold,
        frame_threshold=args.frame_threshold,
        min_note_length_ms=args.min_note_length,
        min_freq=min_freq,
        max_freq=max_freq,
        start=args.start,
        end=args.end,
        on_progress=_progress("Transcribing", as_json=args.as_json),
    )
    _print_notes(detected, as_json=args.as_json, output=args.output)


def _run_pitch(args: argparse.Namespace) -> None:
    fmin = pitch.parse_frequency(args.fmin)
    fmax = pitch.parse_frequency(args.fmax)
    detected = pitch.track_pitch(
        args.input,
        output_midi=args.output,
        fmin=fmin,
        fmax=fmax,
        min_duration_s=args.min_duration,
        start=args.start,
        end=args.end,
    )
    _print_notes(detected, as_json=args.as_json, output=args.output)


def _run_check(args: argparse.Namespace) -> None:
    output: Path = args.output or args.audio.with_name(f"{args.audio.stem}_check.wav")
    dest = check.render_check(
        args.audio,
        args.midi,
        output,
        start=args.start,
        end=args.end,
        gap_s=args.gap,
        midi_gain=args.midi_gain,
    )
    print(f"Check audio saved to {dest}")


def _run_slow(args: argparse.Namespace) -> None:
    suffix = args.input.suffix or ".wav"
    output: Path = args.output or args.input.with_name(f"{args.input.stem}_slow{suffix}")
    dest = slow.slow_audio(
        args.input,
        output,
        speed=args.speed,
        start=args.start,
        end=args.end,
    )
    print(f"Slowed audio saved to {dest}")


def _run_play(args: argparse.Namespace) -> None:
    inputs = play.parse_stem_specs(args.inputs)
    if args.serve:
        play.serve_player(
            inputs,
            audio_device=args.audio_device,
            volume=args.volume,
            start=args.start,
            end=args.end,
        )
        return
    play.play_once(
        inputs,
        audio_device=args.audio_device,
        volume=args.volume,
        start=args.start,
        end=args.end,
    )


def main(argv: Sequence[str]) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "separate": _run_separate,
        "notes": _run_notes,
        "pitch": _run_pitch,
        "check": _run_check,
        "slow": _run_slow,
        "play": _run_play,
    }
    try:
        handlers[args.command](args)
    except (MusicDependencyError, OSError, RuntimeError, ValueError) as error:
        parser.error(str(error))
    except KeyboardInterrupt:
        raise SystemExit(130) from None
