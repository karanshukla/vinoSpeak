"""Interactive stem mixer and audio playback for `vinospeak play`.

Streams stereo float32 mixes through `playback.py`'s `pw-play`/`paplay`/`aplay`
pipeline in short slices so solo/mute, volume, and seek changes take effect
immediately without pulling audio crates into the desktop GUI.
"""

from __future__ import annotations

import contextlib
import json
import subprocess
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any

from .. import playback
from .audio import load_audio, save_audio

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

SAMPLE_RATE = 44100
SLICE_SECONDS = 0.1

Emit = Callable[[dict[str, Any]], None]


def parse_stem_specs(specs: Sequence[str]) -> dict[str, Path]:
    """Parse `NAME=PATH` or bare `PATH` CLI arguments into `{stem: path}`."""
    if not specs:
        raise ValueError("At least one audio file is required.")
    stems: dict[str, Path] = {}
    for spec in specs:
        if "=" in spec and not Path(spec).is_file():
            name, raw_path = spec.split("=", 1)
            name = name.strip()
            path = Path(raw_path)
            if not name:
                raise ValueError(f"Empty stem name in {spec!r}.")
        else:
            path = Path(spec)
            name = path.stem or "audio"
        unique = name
        index = 2
        while unique in stems:
            unique = f"{name}_{index}"
            index += 1
        stems[unique] = path
    return stems


def load_stems(
    inputs: Mapping[str, Path],
    *,
    start: float | None = None,
    end: float | None = None,
) -> tuple[dict[str, NDArray[np.float32]], int]:
    """Load one or more audio files as equal-length stereo `(2, N)` arrays at 44.1 kHz."""
    import numpy

    if not inputs:
        raise ValueError("At least one audio file is required.")
    loaded: dict[str, NDArray[np.float32]] = {}
    max_len = 0
    for name, path in inputs.items():
        samples, _ = load_audio(
            path,
            target_sr=SAMPLE_RATE,
            stereo=True,
            start=start,
            end=end,
        )
        max_len = max(max_len, int(samples.shape[-1]))
        loaded[name] = samples
    if max_len == 0:
        raise ValueError("Loaded audio is empty.")
    aligned: dict[str, NDArray[np.float32]] = {}
    for name, samples in loaded.items():
        if samples.shape[-1] < max_len:
            pad = max_len - int(samples.shape[-1])
            samples = numpy.pad(samples, ((0, 0), (0, pad)), mode="constant")
        aligned[name] = numpy.ascontiguousarray(samples, dtype=numpy.float32)
    return aligned, SAMPLE_RATE


def mix_frames(
    stems: Mapping[str, NDArray[np.float32]],
    gains: Mapping[str, float],
    start: int,
    end: int,
    *,
    volume: float = 1.0,
) -> NDArray[np.float32]:
    """Mix `stems[:, start:end]` weighted by `gains` and master `volume`, clipped to `[-1, 1]`."""
    import numpy

    length = max(0, end - start)
    mix = numpy.zeros((2, length), dtype=numpy.float32)
    if length == 0 or volume <= 0.0:
        return mix
    for name, audio in stems.items():
        gain = float(gains.get(name, 1.0))
        if gain > 0.0:
            mix += audio[:, start:end] * gain
    if volume != 1.0:
        mix *= float(volume)
    numpy.clip(mix, -1.0, 1.0, out=mix)
    return mix


class StemPlayer:
    """Thread-safe multi-stem mixer streaming stereo float32 PCM to `pw-play`/`paplay`/`aplay`."""

    def __init__(
        self,
        stems: Mapping[str, NDArray[np.float32]],
        sample_rate: int = SAMPLE_RATE,
        *,
        player: str | None = None,
        audio_device: str | None = None,
        volume: float = 1.0,
        on_progress: Callable[[float, float, bool], None] | None = None,
        on_done: Callable[[], None] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        if not stems:
            raise ValueError("StemPlayer requires at least one stem.")
        self._stems = dict(stems)
        self.sample_rate = sample_rate
        self.total_frames = int(next(iter(self._stems.values())).shape[-1])
        self.duration = self.total_frames / float(sample_rate)
        self._player = player
        self._audio_device = audio_device
        self._on_progress = on_progress
        self._on_done = on_done
        self._on_error = on_error

        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._gains: dict[str, float] = {name: 1.0 for name in self._stems}
        self._volume = max(0.0, min(1.0, float(volume)))
        self._loop = False
        self._pos = 0
        self._playing = False
        self._closed = False
        self._generation = 0
        self._process: subprocess.Popen[bytes] | None = None

        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    @property
    def stem_names(self) -> list[str]:
        return list(self._stems)

    def _kill_process(self) -> None:
        proc = self._process
        if proc is not None and proc.poll() is None:
            with contextlib.suppress(OSError):
                proc.kill()

    def play(self) -> None:
        with self._lock:
            if self._closed:
                return
            if self._pos >= self.total_frames:
                self._pos = 0
            if not self._playing:
                self._playing = True
                self._generation += 1
        self._wake.set()

    def pause(self) -> None:
        with self._lock:
            if not self._playing:
                return
            self._playing = False
            self._generation += 1
            self._kill_process()
            pos = self._pos
        if self._on_progress is not None:
            self._on_progress(pos / self.sample_rate, self.duration, False)

    def stop(self) -> None:
        with self._lock:
            self._playing = False
            self._pos = 0
            self._generation += 1
            self._kill_process()
        if self._on_progress is not None:
            self._on_progress(0.0, self.duration, False)

    def seek(self, position_s: float) -> None:
        clamped = max(0.0, min(self.duration, float(position_s)))
        target = min(self.total_frames, round(clamped * self.sample_rate))
        with self._lock:
            self._pos = target
            self._generation += 1
            self._kill_process()
            playing = self._playing
        if self._on_progress is not None:
            self._on_progress(target / self.sample_rate, self.duration, playing)
        if playing:
            self._wake.set()

    def set_volume(self, volume: float) -> None:
        with self._lock:
            self._volume = max(0.0, min(1.0, float(volume)))

    def set_loop(self, enabled: bool) -> None:
        with self._lock:
            self._loop = bool(enabled)

    def set_gains(self, gains: Mapping[str, float]) -> None:
        with self._lock:
            for name, gain in gains.items():
                if name in self._gains:
                    self._gains[name] = max(0.0, float(gain))

    def export_mix(self, output: Path, gains: Mapping[str, float] | None = None) -> Path:
        with self._lock:
            effective = dict(self._gains)
            if gains is not None:
                for name, gain in gains.items():
                    if name in effective:
                        effective[name] = max(0.0, float(gain))
        mixed = mix_frames(self._stems, effective, 0, self.total_frames, volume=1.0)
        save_audio(output, mixed, self.sample_rate)
        return output

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._playing = False
            self._generation += 1
            self._kill_process()
        self._wake.set()
        self._thread.join(timeout=2.0)

    def _run(self) -> None:
        slice_frames = max(1, round(self.sample_rate * SLICE_SECONDS))
        while True:
            self._wake.wait(timeout=0.2)
            self._wake.clear()
            with self._lock:
                if self._closed:
                    return
                if not self._playing:
                    continue
                gen = self._generation
                player_bin = self._player or playback.require_player()
                cmd = playback.raw_command(
                    player_bin,
                    self.sample_rate,
                    self._audio_device,
                    channels=2,
                )

            try:
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                )
            except (OSError, RuntimeError, ValueError) as error:
                with self._lock:
                    self._playing = False
                if self._on_error is not None:
                    self._on_error(str(error))
                continue

            with self._lock:
                if self._closed or self._generation != gen:
                    with contextlib.suppress(OSError):
                        proc.kill()
                    proc.wait()
                    continue
                self._process = proc

            finished_naturally = False
            try:
                if proc.stdin is None:
                    raise RuntimeError("Audio player stdin is unavailable.")
                while True:
                    with self._lock:
                        if self._closed or not self._playing or self._generation != gen:
                            break
                        if self._pos >= self.total_frames:
                            if self._loop and self.total_frames > 0:
                                self._pos = 0
                            else:
                                finished_naturally = True
                                break
                        start = self._pos
                        end = min(self.total_frames, start + slice_frames)
                        gains = dict(self._gains)
                        volume = self._volume

                    chunk = mix_frames(self._stems, gains, start, end, volume=volume)
                    raw = bytes(chunk.T.astype("<f4", copy=False).tobytes())
                    try:
                        proc.stdin.write(raw)
                        proc.stdin.flush()
                    except BrokenPipeError:
                        break

                    with self._lock:
                        if self._generation != gen:
                            break
                        self._pos = end
                    if self._on_progress is not None:
                        self._on_progress(end / self.sample_rate, self.duration, True)
            except OSError as error:
                if self._on_error is not None:
                    self._on_error(str(error))
            finally:
                if proc.stdin is not None:
                    with contextlib.suppress(OSError):
                        proc.stdin.close()
                proc.wait()
                with self._lock:
                    if self._process is proc:
                        self._process = None
                    if finished_naturally and self._generation == gen:
                        self._playing = False
                        self._pos = 0
                if finished_naturally:
                    if self._on_progress is not None:
                        self._on_progress(0.0, self.duration, False)
                    if self._on_done is not None:
                        self._on_done()


def _stdout_emit(event: dict[str, Any]) -> None:
    print(json.dumps(event), flush=True)


def serve_player(
    inputs: Mapping[str, Path],
    *,
    audio_device: str | None = None,
    volume: float = 1.0,
    start: float | None = None,
    end: float | None = None,
    stdin: IO[str] | None = None,
    emit: Emit | None = None,
    player_bin: str | None = None,
) -> None:
    """Serve JSON-line playback and stem-mixing commands on stdin/stdout."""
    send = emit or _stdout_emit
    emit_lock = threading.Lock()

    def safe_emit(payload: dict[str, Any]) -> None:
        with emit_lock:
            send(payload)

    stems, sr = load_stems(inputs, start=start, end=end)
    mixer = StemPlayer(
        stems,
        sr,
        player=player_bin,
        audio_device=audio_device,
        volume=volume,
        on_progress=lambda pos, dur, playing: safe_emit(
            {
                "event": "progress",
                "position": round(pos, 3),
                "duration": round(dur, 3),
                "playing": playing,
            }
        ),
        on_done=lambda: safe_emit({"event": "done"}),
        on_error=lambda msg: safe_emit({"event": "error", "message": msg}),
    )
    safe_emit(
        {
            "event": "ready",
            "duration": round(mixer.duration, 3),
            "stems": mixer.stem_names,
        }
    )

    stream = stdin if stdin is not None else sys.stdin
    try:
        for raw_line in stream:
            line = raw_line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError as error:
                safe_emit({"event": "error", "message": f"Invalid JSON: {error}"})
                continue
            if not isinstance(req, dict):
                safe_emit({"event": "error", "message": "Request must be a JSON object."})
                continue
            op = req.get("op")
            try:
                if op == "play":
                    mixer.play()
                elif op == "pause":
                    mixer.pause()
                elif op == "stop":
                    mixer.stop()
                elif op == "seek":
                    mixer.seek(float(req["position"]))
                elif op == "volume":
                    mixer.set_volume(float(req["volume"]))
                elif op == "loop":
                    mixer.set_loop(bool(req.get("enabled", False)))
                elif op == "gains":
                    raw_gains = req.get("gains", {})
                    if not isinstance(raw_gains, dict):
                        raise ValueError("gains must be an object.")
                    mixer.set_gains({str(k): float(v) for k, v in raw_gains.items()})
                elif op == "export":
                    output = Path(str(req["output"]))
                    raw_gains = req.get("gains")
                    gains_map = (
                        {str(k): float(v) for k, v in raw_gains.items()}
                        if isinstance(raw_gains, dict)
                        else None
                    )
                    dest = mixer.export_mix(output, gains=gains_map)
                    safe_emit({"event": "exported", "output": str(dest)})
                elif op == "quit":
                    break
                else:
                    safe_emit({"event": "error", "message": f"Unknown op: {op!r}"})
            except (KeyError, TypeError, ValueError, OSError, RuntimeError) as error:
                safe_emit({"event": "error", "message": str(error)})
    finally:
        mixer.close()


def play_once(
    inputs: Mapping[str, Path],
    *,
    audio_device: str | None = None,
    volume: float = 1.0,
    start: float | None = None,
    end: float | None = None,
) -> None:
    """Play one or more audio files mixed together once to completion."""
    done = threading.Event()
    err: list[str] = []
    stems, sr = load_stems(inputs, start=start, end=end)

    def on_error(msg: str) -> None:
        err.append(msg)
        done.set()

    mixer = StemPlayer(
        stems,
        sr,
        audio_device=audio_device,
        volume=volume,
        on_done=done.set,
        on_error=on_error,
    )
    try:
        mixer.play()
        done.wait()
    finally:
        mixer.close()
    if err:
        raise RuntimeError(err[0])
