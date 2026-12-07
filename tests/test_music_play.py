from __future__ import annotations

import io
import json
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


def test_mix_frames_applies_gains_volume_and_clips() -> None:
    stems = {
        "drums": np.full((2, 8), 0.6, dtype=np.float32),
        "vocals": np.full((2, 8), 0.7, dtype=np.float32),
    }
    mixed = play.mix_frames(stems, {"drums": 1.0, "vocals": 0.0}, 0, 8, volume=0.5)
    assert np.allclose(mixed, 0.3)

    clipped = play.mix_frames(stems, {"drums": 1.0, "vocals": 1.0}, 0, 8, volume=1.0)
    assert np.allclose(clipped, 1.0)


def test_raw_command_supports_stereo_channels() -> None:
    assert "--channels=2" in playback.raw_command("/usr/bin/pw-play", 44100, channels=2)
    assert "--channels=2" in playback.raw_command("/usr/bin/paplay", 44100, channels=2)
    cmd = playback.raw_command("/usr/bin/aplay", 44100, channels=2)
    assert cmd[cmd.index("-c") + 1] == "2"


def test_serve_player_handles_gains_seek_export_and_quit(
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
            json.dumps({"op": "gains", "gains": {"drums": 0.0, "vocals": 1.0}}),
            json.dumps({"op": "volume", "volume": 0.8}),
            json.dumps({"op": "seek", "position": 0.05}),
            json.dumps({"op": "export", "output": str(out_path)}),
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
    assert saved["path"] == out_path
    assert saved["sr"] == 44100
    assert np.allclose(saved["samples"], 0.5)
