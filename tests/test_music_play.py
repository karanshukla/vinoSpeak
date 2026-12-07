from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from vino_speak import playback
from vino_speak.music import play


def test_parse_stem_specs_handles_named_and_bare_paths(tmp_path: Path) -> None:
    vocals = tmp_path / "vocals.wav"
    drums = tmp_path / "drums.wav"
    specs = play.parse_stem_specs([f"vox={vocals}", str(drums), str(drums)])
    assert specs == {"vox": vocals, "drums": drums, "drums_2": drums}


def test_parse_stem_specs_rejects_empty() -> None:
    with pytest.raises(ValueError, match="At least one audio file"):
        play.parse_stem_specs([])
    with pytest.raises(ValueError, match="Empty stem name"):
        play.parse_stem_specs(["=/tmp/a.wav"])


def test_load_stems_pads_shorter_stems_and_rejects_empty(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with pytest.raises(ValueError, match="At least one audio file"):
        play.load_stems({})

    def fake_load(path: Path, **kw: Any) -> tuple[np.ndarray, int]:
        if path.name == "short.wav":
            return np.ones((2, 4), dtype=np.float32), 44100
        if path.name == "empty.wav":
            return np.zeros((2, 0), dtype=np.float32), 44100
        return np.full((2, 8), 0.5, dtype=np.float32), 44100

    monkeypatch.setattr(play, "load_audio", fake_load)
    aligned, sr = play.load_stems({"short": tmp_path / "short.wav", "long": tmp_path / "long.wav"})
    assert sr == 44100
    assert aligned["short"].shape == (2, 8)
    assert np.allclose(aligned["short"][:, :4], 1.0)
    assert np.allclose(aligned["short"][:, 4:], 0.0)

    with pytest.raises(ValueError, match="empty"):
        play.load_stems({"empty": tmp_path / "empty.wav"})


def test_mix_frames_applies_gains_volume_and_clips() -> None:
    stems = {
        "drums": np.full((2, 8), 0.6, dtype=np.float32),
        "vocals": np.full((2, 8), 0.7, dtype=np.float32),
    }
    mixed = play.mix_frames(stems, {"drums": 1.0, "vocals": 0.0}, 0, 8, volume=0.5)
    assert np.allclose(mixed, 0.3)

    clipped = play.mix_frames(stems, {"drums": 1.0, "vocals": 1.0}, 0, 8, volume=1.0)
    assert np.allclose(clipped, 1.0)

    silent = play.mix_frames(stems, {"drums": 1.0}, 0, 8, volume=0.0)
    assert np.allclose(silent, 0.0)


def test_raw_command_supports_stereo_channels() -> None:
    assert "--channels=2" in playback.raw_command("/usr/bin/pw-play", 44100, channels=2)
    assert "--channels=2" in playback.raw_command("/usr/bin/paplay", 44100, channels=2)
    cmd = playback.raw_command("/usr/bin/aplay", 44100, channels=2)
    assert cmd[cmd.index("-c") + 1] == "2"


def test_stem_player_plays_through_and_supports_controls(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with pytest.raises(ValueError, match="at least one stem"):
        play.StemPlayer({})

    sink_cmd = [sys.executable, "-c", "import sys; sys.stdin.buffer.read()"]
    monkeypatch.setattr(playback, "raw_command", lambda *a, **kw: sink_cmd)
    monkeypatch.setattr(playback, "require_player", lambda: "/usr/bin/pw-play")

    stems = {"vocals": np.full((2, 4410), 0.25, dtype=np.float32)}
    progress: list[tuple[float, float, bool]] = []
    done_flag: list[bool] = []
    mixer = play.StemPlayer(
        stems,
        44100,
        on_progress=lambda pos, dur, playing: progress.append((pos, dur, playing)),
        on_done=lambda: done_flag.append(True),
    )
    try:
        mixer.set_volume(0.75)
        mixer.set_gains({"vocals": 0.5, "unknown": 1.0})
        mixer.seek(0.02)
        mixer.pause()
        mixer.play()
        import time

        deadline = time.monotonic() + 5.0
        while not done_flag and time.monotonic() < deadline:
            time.sleep(0.02)
        assert done_flag == [True]
        assert any(playing for _, _, playing in progress)
        mixer.stop()
    finally:
        mixer.close()
        mixer.play()  # no-op after close


def test_serve_player_handles_all_ops_and_errors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake_stems = {
        "drums": np.full((2, 4410), 0.25, dtype=np.float32),
        "vocals": np.full((2, 4410), 0.5, dtype=np.float32),
    }
    monkeypatch.setattr(play, "load_stems", lambda inputs, **kw: (fake_stems, 44100))

    saved: dict[str, Any] = {}

    def fake_save(path: Path, samples: np.ndarray, sr: int) -> None:
        saved["path"] = path
        saved["samples"] = samples.copy()
        saved["sr"] = sr

    monkeypatch.setattr(play, "save_audio", fake_save)

    out_path = tmp_path / "mix.wav"
    requests = "\n".join(
        [
            "",
            "not-json",
            "[]",
            json.dumps({"op": "unknown"}),
            json.dumps({"op": "gains", "gains": "bad"}),
            json.dumps({"op": "gains", "gains": {"drums": 0.0, "vocals": 1.0}}),
            json.dumps({"op": "volume", "volume": 0.8}),
            json.dumps({"op": "seek", "position": 0.05}),
            json.dumps({"op": "pause"}),
            json.dumps({"op": "stop"}),
            json.dumps({"op": "export", "output": str(out_path), "gains": {"vocals": 1.0}}),
            json.dumps({"op": "quit"}),
        ]
    )
    events: list[dict[str, Any]] = []
    play.serve_player(
        {"drums": tmp_path / "drums.wav", "vocals": tmp_path / "vocals.wav"},
        stdin=io.StringIO(requests + "\n"),
        emit=events.append,
    )

    assert events[0] == {"event": "ready", "duration": 0.1, "stems": ["drums", "vocals"]}
    assert any(e.get("event") == "exported" and e.get("output") == str(out_path) for e in events)
    errors = [e["message"] for e in events if e.get("event") == "error"]
    assert len(errors) == 4
    assert saved["path"] == out_path
    assert saved["sr"] == 44100
    assert np.allclose(saved["samples"], 0.5)


def test_play_once_runs_to_completion_and_surfaces_errors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake_stems = {"vocals": np.full((2, 2205), 0.1, dtype=np.float32)}
    monkeypatch.setattr(play, "load_stems", lambda inputs, **kw: (fake_stems, 44100))
    sink_cmd = [sys.executable, "-c", "import sys; sys.stdin.buffer.read()"]
    monkeypatch.setattr(playback, "raw_command", lambda *a, **kw: sink_cmd)
    monkeypatch.setattr(playback, "require_player", lambda: "/usr/bin/pw-play")

    play.play_once({"vocals": tmp_path / "vocals.wav"})

    monkeypatch.setattr(playback, "raw_command", lambda *a, **kw: ["/nonexistent/player"])
    with pytest.raises(RuntimeError):
        play.play_once({"vocals": tmp_path / "vocals.wav"})
