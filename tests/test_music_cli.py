from __future__ import annotations

import json
import subprocess
import sys

import pytest

from vino_speak import cli
from vino_speak.music import MusicDependencyError, check, midi, notes, pitch, separate, slow


def test_importing_vino_speak_stays_free_of_music_deps():
    code = (
        "import sys, vino_speak; "
        "loaded = [m for m in ('numpy', 'scipy', 'librosa', 'openvino', 'torch') if m in sys.modules]; "
        "assert not loaded, loaded"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_cli_dispatches_separate(monkeypatch, capsys, tmp_path):
    called = {}

    def fake_sep(input_path, output_dir, **kwargs):
        called["input"] = input_path
        called["output_dir"] = output_dir
        called["kwargs"] = kwargs
        return {"vocals": output_dir / "vocals.wav"}

    monkeypatch.setattr(separate, "separate_file", fake_sep)
    cli.main(
        ["separate", str(tmp_path / "song.mp3"), "--stems", "vocals", "--model", "htdemucs_6s"]
    )
    assert called["output_dir"] == tmp_path / "song_stems"
    assert called["kwargs"]["stems"] == ["vocals"]
    assert called["kwargs"]["model_name"] == "htdemucs_6s"
    assert "vocals" in capsys.readouterr().out
    called["kwargs"]["on_compile"]("NPU")
    assert "Compiling the model for the NPU, one time only" in capsys.readouterr().err


def test_cli_dispatches_notes_json_and_text(monkeypatch, capsys, tmp_path):
    sample = [midi.Note(start=0.5, end=1.0, pitch=69, velocity=95)]
    monkeypatch.setattr(notes, "transcribe_notes", lambda *a, **kw: sample)

    cli.main(["notes", str(tmp_path / "riff.wav"), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert payload == [{"start": 0.5, "end": 1.0, "pitch": 69, "name": "A4", "velocity": 95}]

    cli.main(["notes", str(tmp_path / "riff.wav"), "-o", str(tmp_path / "riff.mid")])
    out = capsys.readouterr().out
    assert "A4" in out and "saved to" in out


def test_cli_dispatches_pitch(monkeypatch, capsys, tmp_path):
    sample = [midi.Note(start=0.0, end=0.4, pitch=60, velocity=100)]
    monkeypatch.setattr(pitch, "track_pitch", lambda *a, **kw: sample)
    cli.main(["pitch", str(tmp_path / "vox.wav"), "--fmin", "C2", "--fmax", "C6"])
    assert "C4" in capsys.readouterr().out


def test_cli_dispatches_check(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(check, "render_check", lambda a, m, out, **kw: out)
    cli.main(["check", str(tmp_path / "vox.wav"), str(tmp_path / "vox.mid")])
    assert "vox_check.wav" in capsys.readouterr().out


def test_cli_dispatches_slow(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(slow, "slow_audio", lambda inp, out, **kw: out)
    cli.main(["slow", str(tmp_path / "riff.wav"), "--speed", "0.7"])
    assert "riff_slow.wav" in capsys.readouterr().out


def test_music_cli_reports_errors_and_ctrl_c(monkeypatch, capsys, tmp_path):
    def missing(*a, **kw):
        raise MusicDependencyError("install vinospeak[music]")

    monkeypatch.setattr(pitch, "track_pitch", missing)
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["pitch", str(tmp_path / "vox.wav")])
    assert exit_info.value.code == 2
    assert "vinospeak[music]" in capsys.readouterr().err

    def interrupted(*a, **kw):
        raise KeyboardInterrupt

    monkeypatch.setattr(slow, "slow_audio", interrupted)
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["slow", str(tmp_path / "riff.wav")])
    assert exit_info.value.code == 130


def test_cli_dispatches_separate_json_and_progress(monkeypatch, capsys, tmp_path):
    def fake_sep(input_path, output_dir, **kwargs):
        kwargs["on_compile"]("NPU")
        if kwargs.get("on_progress") is not None:
            kwargs["on_progress"](1, 2)
            kwargs["on_progress"](2, 2)
        return {"drums": output_dir / "drums.wav", "vocals": output_dir / "vocals.wav"}

    monkeypatch.setattr(separate, "separate_file", fake_sep)
    cli.main(["separate", str(tmp_path / "song.mp3"), "--json"])
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["model"] == separate.DEFAULT_MODEL
    assert set(payload["stems"]) == {"drums", "vocals"}
    progress_lines = [json.loads(line) for line in captured.err.strip().splitlines()]
    assert progress_lines == [
        {"event": "compiling", "device": "NPU"},
        {"event": "progress", "done": 1, "total": 2},
        {"event": "progress", "done": 2, "total": 2},
    ]


def test_cli_dispatches_play(monkeypatch, tmp_path):
    from vino_speak.music import play

    called = {}
    monkeypatch.setattr(
        play, "serve_player", lambda inputs, **kw: called.update(mode="serve", inputs=inputs, kw=kw)
    )
    monkeypatch.setattr(
        play, "play_once", lambda inputs, **kw: called.update(mode="once", inputs=inputs, kw=kw)
    )
    cli.main(["play", "--serve", f"vocals={tmp_path / 'vocals.wav'}"])
    assert called["mode"] == "serve"
    assert called["inputs"] == {"vocals": tmp_path / "vocals.wav"}

    cli.main(["play", str(tmp_path / "song.wav")])
    assert called["mode"] == "once"
    assert called["inputs"] == {"song": tmp_path / "song.wav"}


@pytest.mark.parametrize("word", ["separate", "notes", "pitch", "check", "slow", "play"])
def test_double_dash_speaks_a_subcommand_word(monkeypatch, word):
    spoken: list[str] = []
    monkeypatch.setattr(cli, "speak", lambda text, **kwargs: spoken.append(text))
    monkeypatch.setattr(cli, "synthesize", lambda *args, **kwargs: pytest.fail("wrote a file"))
    cli.main(["--", word])
    assert spoken == [word]


def test_a_subcommand_word_inside_a_sentence_is_spoken(monkeypatch):
    spoken: list[str] = []
    monkeypatch.setattr(cli, "speak", lambda text, **kwargs: spoken.append(text))
    cli.main(["check the oven"])
    assert spoken == ["check the oven"]
