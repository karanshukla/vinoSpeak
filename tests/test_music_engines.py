from __future__ import annotations

import builtins
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import numpy as np
import pytest

from vino_speak import model, ovfetch
from vino_speak.music import (
    MusicDependencyError,
    audio,
    check,
    midi,
    models,
    notes,
    pitch,
    roformer,
    separate,
    slow,
)


class _FakeDim:
    def __init__(self, val: int | None):
        self._val = val
        self.is_static = val is not None

    def get_length(self) -> int:
        assert self._val is not None
        return self._val


class _FakePort:
    def __init__(self, shape: tuple[int | None, ...], name: str = ""):
        self._shape = [_FakeDim(v) for v in shape]
        self.any_name = name

    def get_partial_shape(self):
        return self._shape


class _FakeCompiled:
    def __init__(self, inputs: list[_FakePort], outputs: list[_FakePort], fn):
        self.inputs = inputs
        self.outputs = outputs
        self._fn = fn

    def output(self, idx: int):
        return self.outputs[idx]

    def __call__(self, feed):
        vals = self._fn(feed)
        return {self.outputs[i]: vals[i] for i in range(len(vals))}


def _fake_soundfile_module(monkeypatch, stereo_data=None, sr=44100, fail_read=False):
    written: list[tuple[Path, np.ndarray, int, int, str]] = []

    class _SF:
        def __init__(self, path, mode, samplerate, channels, subtype, format):
            self.path = Path(path)
            self.subtype = subtype
            self.samplerate = samplerate
            self.channels = channels
            self._buf: list[np.ndarray] = []

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            arr = np.concatenate(self._buf, axis=0) if self._buf else np.zeros((0,))
            self.path.write_bytes(b"RIFF")
            written.append((self.path, arr, self.samplerate, self.channels, self.subtype))

        def write(self, data):
            self._buf.append(np.array(data))

    def _read(path, dtype="float32", always_2d=True):
        if fail_read:
            raise RuntimeError("unsupported format")
        data = stereo_data if stereo_data is not None else np.ones((sr, 2), dtype=np.float32) * 0.25
        return data, sr

    mod = ModuleType("soundfile")
    mod.SoundFile = _SF  # type: ignore[attr-defined]
    mod.read = _read  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "soundfile", mod)
    return written


# ── models.py ────────────────────────────────────────────────────────────────


def test_models_cache_and_find_ir(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    assert models.music_cache_dir() == tmp_path / "vinospeak" / "music"
    assert models.compile_cache_dir() == tmp_path / "vinospeak" / "music" / "ov-cache"
    assert models.default_model_dir("htdemucs") == tmp_path / "vinospeak" / "music" / "htdemucs"

    d = tmp_path / "ir"
    d.mkdir()
    (d / "custom.xml").write_text("<net/>")
    assert models.find_ir(d, ("htdemucs.xml",)) == d / "custom.xml"

    (d / "htdemucs.xml").write_text("<net/>")
    assert models.find_ir(d, ("htdemucs.xml",)) == d / "htdemucs.xml"

    with pytest.raises(FileNotFoundError):
        models.find_ir(d, ("missing.xml",))


def _pins_file(tmp_path, content: bytes):
    import hashlib

    path = tmp_path / "pins.json"
    path.write_text(
        json.dumps(
            {
                "model_id": "org/m",
                "revision": "abc123",
                "files": {
                    "m.xml": {"sha256": hashlib.sha256(content).hexdigest(), "size": len(content)}
                },
            }
        )
    )
    return path


def test_ensure_music_model_trusts_a_model_dir_with_irs(tmp_path):
    local = tmp_path / "local"
    local.mkdir()
    (local / "custom.xml").write_text("<anything/>")
    assert models.ensure_music_model("m", tmp_path / "unread.json", model_dir=local) == local


def test_ensure_music_model_downloads_the_pinned_revision(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    pins = _pins_file(tmp_path, b"<net/>")
    calls = []

    def fake_dl(repo_id, revision, local_dir, allow_patterns):
        calls.append((repo_id, revision, allow_patterns))
        Path(local_dir, "m.xml").write_bytes(b"<net/>")

    fake_hub = ModuleType("huggingface_hub")
    fake_hub.snapshot_download = fake_dl  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake_hub)

    target = models.ensure_music_model("m", pins)
    assert target == models.default_model_dir("m")
    assert calls == [("org/m", "abc123", ["m.xml"])]
    assert models.ensure_music_model("m", pins) == target
    assert len(calls) == 1


def test_ensure_music_model_rejects_a_cache_that_isnt_the_pins(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    target = models.default_model_dir("m")
    target.mkdir(parents=True)
    (target / "m.xml").write_bytes(b"<tampered/>")
    with pytest.raises(model.ModelIntegrityError, match="not the pinned revision"):
        models.ensure_music_model("m", _pins_file(tmp_path, b"<net/>"))


def test_music_pins_are_the_files_the_code_loads():
    for path, names in (
        (
            models.HTDEMUCS_PINS,
            separate._ir_candidates("htdemucs")[:1] + separate._ir_candidates("htdemucs_6s")[:1],
        ),
        (models.BASIC_PITCH_PINS, ("basic_pitch_frontend.xml", "basic_pitch_backbone.xml")),
    ):
        pinned = model.load_pins(path).files
        for name in names:
            assert name in pinned
            assert name.replace(".xml", ".bin") in pinned
    pinned = model.load_pins(models.MELROFORMER_PINS).files
    ir = roformer.IR
    for name in (ir, ir.replace(".xml", ".bin"), roformer.FREQ_INDICES, roformer.BANDS_PER_FREQ):
        assert name in pinned
    pinned = model.load_pins(models.HTDEMUCS_PINS).files
    for piece in separate.SPLIT_PIECES:
        assert piece in pinned
        assert piece.replace(".xml", ".bin") in pinned


def test_open_core_preloads_on_npu_only(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    preloaded = []
    monkeypatch.setattr(ovfetch, "preload", lambda: preloaded.append(True))

    props = {}

    class _Core:
        def set_property(self, p):
            props.update(p)

    ov = ModuleType("openvino")
    ov.Core = _Core  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "openvino", ov)

    models.open_core("GPU")
    assert preloaded == []
    assert "CACHE_DIR" in props

    models.open_core("NPU")
    assert preloaded == [True]


# ── audio.py ─────────────────────────────────────────────────────────────────


def test_audio_load_slice_and_save(monkeypatch, tmp_path):
    src = tmp_path / "clip.wav"
    src.write_bytes(b"RIFF")
    mono_src = np.linspace(-0.5, 0.5, 44100, dtype=np.float32)[:, None]
    written = _fake_soundfile_module(monkeypatch, stereo_data=mono_src, sr=44100)

    stereo, sr = audio.load_audio(src, stereo=True, start=0.1, end=0.6)
    assert sr == 44100
    assert stereo.shape == (2, 22050)

    mono, _ = audio.load_audio(src, mono=True)
    assert mono.shape == (44100,)

    out_wav = tmp_path / "out.wav"
    audio.save_audio(out_wav, stereo, 44100)
    assert out_wav.is_file()
    assert written[-1][3] == 2

    out_mono = tmp_path / "out_mono.wav"
    audio.save_audio(out_mono, mono, 44100)
    assert written[-1][3] == 1

    with pytest.raises(ValueError, match="1-D or 2-D"):
        audio.save_audio(out_mono, np.zeros((1, 2, 3), dtype=np.float32), 44100)


def test_audio_saves_wav_as_float_and_flac_as_24_bit(monkeypatch, tmp_path):
    written = _fake_soundfile_module(monkeypatch)
    loud = np.full((2, 100), 1.1, dtype=np.float32)
    audio.save_audio(tmp_path / "vocals.wav", loud, 44100)
    assert written[-1][4] == "FLOAT"
    assert float(written[-1][1].max()) == pytest.approx(1.1)
    audio.save_audio(tmp_path / "vocals.flac", loud, 44100)
    assert written[-1][4] == "PCM_24"


def test_audio_validation_and_ffmpeg_fallback(monkeypatch, tmp_path):
    with pytest.raises(FileNotFoundError):
        audio.load_audio(tmp_path / "nope.wav")

    src = tmp_path / "clip.m4a"
    src.write_bytes(b"fake")
    with pytest.raises(ValueError, match="both mono and stereo"):
        audio.load_audio(src, mono=True, stereo=True)

    _fake_soundfile_module(monkeypatch, fail_read=True)
    pcm = np.zeros(200, dtype=np.float32).tobytes()
    monkeypatch.setattr(audio.shutil, "which", lambda _: "/usr/bin/ffmpeg")
    monkeypatch.setattr(
        audio.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=0, stdout=pcm, stderr=b""),
    )
    arr, sr = audio.load_audio(src, target_sr=22050, mono=True)
    assert sr == 22050 and arr.shape == (200,)

    monkeypatch.setattr(audio.shutil, "which", lambda _: None)
    with pytest.raises(RuntimeError, match="ffmpeg is not on PATH"):
        audio.load_audio(src, mono=True)


def test_slice_region_validation():
    x = np.zeros((2, 100), dtype=np.float32)
    with pytest.raises(ValueError):
        audio.slice_region(x, 100, start=-1.0)
    with pytest.raises(ValueError):
        audio.slice_region(x, 100, end=0.0)
    with pytest.raises(ValueError):
        audio.slice_region(x, 100, start=0.5, end=0.2)
    with pytest.raises(ValueError, match="empty"):
        audio.slice_region(x, 100, start=5.0)


# ── separate.py ──────────────────────────────────────────────────────────────


def test_separator_dual_input_and_file_save(monkeypatch, tmp_path):
    ir_dir = tmp_path / "htdemucs"
    ir_dir.mkdir()
    (ir_dir / "htdemucs.xml").write_text("<net/>")

    seg_len = 2048
    compiled = _FakeCompiled(
        inputs=[_FakePort((1, 2, seg_len)), _FakePort((1, 4, 2048, 2))],
        outputs=[_FakePort((1, 4, 2, seg_len)), _FakePort((1, 4, 4, 2048, 2))],
        fn=lambda feed: [
            np.repeat(feed[0][:, np.newaxis, :, :], 4, axis=1) * 0.5,
            np.repeat(feed[1][:, np.newaxis, :, :, :], 4, axis=1) * 0.5,
        ],
    )

    class _Core:
        def compile_model(self, path, device, config=None):
            return compiled

    monkeypatch.setattr(separate, "open_core", lambda device: _Core())
    _fake_soundfile_module(
        monkeypatch,
        stereo_data=np.ones((3000, 2), dtype=np.float32) * 0.2,
        sr=44100,
    )

    src = tmp_path / "song.wav"
    src.write_bytes(b"RIFF")
    out_dir = tmp_path / "stems"
    progress: list[tuple[int, int]] = []
    written = separate.separate_file(
        src,
        out_dir,
        stems=["vocals", "drums"],
        device="GPU",
        model_dir=ir_dir,
        on_progress=lambda d, t: progress.append((d, t)),
    )
    assert set(written) == {"vocals", "drums"}
    assert all(p.is_file() for p in written.values())
    assert progress and progress[-1][0] == progress[-1][1]


def test_separator_single_input_and_errors(monkeypatch, tmp_path):
    ir_dir = tmp_path / "htdemucs"
    ir_dir.mkdir()
    (ir_dir / "htdemucs.xml").write_text("<net/>")

    compiled = _FakeCompiled(
        inputs=[_FakePort((1, 2, 512))],
        outputs=[_FakePort((1, 4, 2, 512))],
        fn=lambda feed: [np.repeat(feed[0][:, np.newaxis, :, :], 4, axis=1)],
    )

    class _Core:
        def compile_model(self, path, device, config=None):
            return compiled

    monkeypatch.setattr(separate, "open_core", lambda device: _Core())

    with pytest.raises(ValueError, match="Unknown separation model"):
        separate.Separator("unknown")

    with pytest.raises(ValueError, match="htdemucs_6s has no NPU split"):
        separate.Separator("htdemucs_6s", device="NPU", model_dir=ir_dir)

    sep = separate.Separator("htdemucs", device="CPU", model_dir=ir_dir)
    out = sep.separate_array(np.ones((2, 400), dtype=np.float32))
    assert set(out) == set(separate.STEMS_4)
    assert out["vocals"].shape == (2, 400)

    with pytest.raises(ValueError, match="Overlap"):
        sep.separate_array(np.ones((2, 400), dtype=np.float32), overlap=1.0)
    with pytest.raises(ValueError, match="stereo"):
        sep.separate_array(np.ones((1, 400), dtype=np.float32))
    with pytest.raises(ValueError, match="Unknown stem"):
        separate.separate_file(tmp_path / "x.wav", tmp_path, stems=["banjo"])


def test_default_device_is_the_npu_only_where_there_is_a_split():
    assert separate.default_device("htdemucs") == "NPU"
    assert separate.default_device("htdemucs_6s") == "GPU"
    assert separate.default_device("mel_roformer") == "NPU"


def _split_core(tmp_path, available_devices):
    """A fake core whose pieces check what each is fed: the encoder's 14 outputs are
    0..13, the transformer's 100 and 101, and the decoder returns the waveform."""
    seg_len = 1024
    ir_dir = tmp_path / "ir"
    (ir_dir / "split").mkdir(parents=True)
    for piece in separate.SPLIT_PIECES:
        (ir_dir / piece).write_text("<net/>")
    fed: dict[str, list[np.ndarray]] = {}

    def piece(name, inputs, outputs, result):
        def fn(feed):
            fed[name] = list(feed)
            return result(feed)

        return _FakeCompiled(
            [_FakePort(shape) for shape in inputs], [_FakePort(shape) for shape in outputs], fn
        )

    pieces = {
        "enc.xml": piece(
            "enc",
            [(1, 2, seg_len), (1, 4, 2048, 4)],
            [(1,)] * 14,
            lambda feed: [np.full(1, float(i)) for i in range(14)],
        ),
        "mid.xml": piece(
            "mid", [(1,), (1,)], [(1,), (1,)], lambda feed: [np.full(1, 100.0), np.full(1, 101.0)]
        ),
        "dec.xml": piece(
            "dec",
            [(1,)] * 14,
            [(1, 4, 2, seg_len)],
            lambda feed: [np.zeros((1, 4, 2, seg_len), dtype=np.float32)],
        ),
    }
    compiled: list[tuple[str, str, dict[str, str]]] = []

    class _Core:
        def __init__(self):
            self.available_devices = available_devices

        def compile_model(self, path, device, config=None):
            compiled.append((Path(path).name, device, config))
            return pieces[Path(path).name]

    return ir_dir, _Core(), compiled, fed


def test_split_separator_chains_the_pieces(monkeypatch, tmp_path):
    ir_dir, core, compiled, fed = _split_core(tmp_path, ["CPU", "GPU.0", "NPU"])
    monkeypatch.setattr(separate, "open_core", lambda device: core)

    sep = separate.Separator("htdemucs", model_dir=ir_dir)
    out = sep.separate_array(np.ones((2, 1500), dtype=np.float32))

    assert compiled == [
        ("enc.xml", "NPU", {}),
        ("mid.xml", "GPU", {"INFERENCE_PRECISION_HINT": "f32"}),
        ("dec.xml", "NPU", {}),
    ]
    assert sep.segment_samples == 1024
    assert [a.shape[1:] for a in fed["enc"]][0] == (2, 1024)
    assert [float(a[0]) for a in fed["mid"]] == [0.0, 1.0]
    assert [float(a[0]) for a in fed["dec"]] == [100.0, 101.0, *map(float, range(2, 14))]
    assert set(out) == set(separate.STEMS_4)
    assert out["drums"].shape == (2, 1500)


def test_split_separator_runs_the_transformer_on_the_cpu_without_a_gpu(monkeypatch, tmp_path):
    ir_dir, core, compiled, _ = _split_core(tmp_path, ["CPU", "NPU"])
    monkeypatch.setattr(separate, "open_core", lambda device: core)

    separate.Separator("htdemucs", device="NPU", model_dir=ir_dir)

    assert [device for _, device, _ in compiled] == ["NPU", "CPU", "NPU"]


# ── notes.py ─────────────────────────────────────────────────────────────────


def test_notes_split_frontend_cpu_and_backbone_npu(monkeypatch, tmp_path):
    ir_dir = tmp_path / "bp"
    ir_dir.mkdir()
    (ir_dir / "frontend.xml").write_text("<net/>")
    (ir_dir / "backbone.xml").write_text("<net/>")

    compiled_devices: list[tuple[str, str]] = []

    def _fe_fn(feed):
        return [np.zeros((1, 172, 264, 1), dtype=np.float32)]

    def _bb_fn(feed):
        frames = np.zeros((1, 172, 88), dtype=np.float32)
        onsets = np.zeros((1, 172, 88), dtype=np.float32)
        contours = np.zeros((1, 172, 264), dtype=np.float32)
        onsets[0, 30, 48] = 0.95
        frames[0, 30:70, 48] = 0.9
        return [frames, onsets, contours]

    fe = _FakeCompiled([_FakePort((1, 43844, 1))], [_FakePort((1, 172, 264, 1))], _fe_fn)
    bb = _FakeCompiled(
        [_FakePort((1, 172, 264, 1))],
        [
            _FakePort((1, 172, 88), "note"),
            _FakePort((1, 172, 88), "onset"),
            _FakePort((1, 172, 264), "contour"),
        ],
        _bb_fn,
    )

    class _Core:
        def compile_model(self, path, device, config=None):
            compiled_devices.append((Path(path).name, device))
            return fe if "frontend" in Path(path).name else bb

    monkeypatch.setattr(notes, "open_core", lambda device: _Core())
    _fake_soundfile_module(
        monkeypatch,
        stereo_data=np.zeros((22050, 1), dtype=np.float32),
        sr=22050,
    )

    src = tmp_path / "guitar.wav"
    src.write_bytes(b"RIFF")
    out_mid = tmp_path / "guitar.mid"
    detected = notes.transcribe_notes(src, output_midi=out_mid, device="NPU", model_dir=ir_dir)

    assert compiled_devices == [("frontend.xml", "CPU"), ("backbone.xml", "NPU")]
    assert [n.pitch for n in detected] == [69]
    assert out_mid.is_file()
    assert [n.pitch for n in midi.read_midi(out_mid)] == [69]


# ── pitch.py ─────────────────────────────────────────────────────────────────


def test_pitch_parse_segment_and_track(monkeypatch, tmp_path):
    assert pitch.parse_frequency("440") == pytest.approx(440.0)
    assert pitch.parse_frequency("A4") == pytest.approx(440.0)
    with pytest.raises(ValueError):
        pitch.parse_frequency("-5")

    f0 = np.array([np.nan] * 5 + [440.0] * 15 + [523.25] * 15 + [np.nan] * 5, dtype=np.float64)
    voiced = ~np.isnan(f0)
    segmented = pitch.segment_f0(f0, voiced, sample_rate=22050, hop_length=256, min_duration_s=0.05)
    assert [n.pitch for n in segmented] == [69, 72]

    fake_librosa = ModuleType("librosa")
    fake_librosa.pyin = lambda y, fmin, fmax, sr, hop_length: (f0, voiced, np.ones_like(f0))  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "librosa", fake_librosa)
    _fake_soundfile_module(
        monkeypatch,
        stereo_data=np.zeros((22050, 1), dtype=np.float32),
        sr=22050,
    )

    src = tmp_path / "vocals.wav"
    src.write_bytes(b"RIFF")
    out_mid = tmp_path / "vocals.mid"
    got = pitch.track_pitch(src, output_midi=out_mid)
    assert [n.pitch for n in got] == [69, 72]
    assert out_mid.is_file()

    with pytest.raises(ValueError):
        pitch.track_pitch(src, fmin=500.0, fmax=100.0)


def test_pitch_missing_librosa_raises_music_dependency_error(monkeypatch):
    real_import = builtins.__import__

    def _block(name, *args, **kwargs):
        if name == "librosa":
            raise ImportError("no librosa")
        return real_import(name, *args, **kwargs)

    monkeypatch.delitem(sys.modules, "librosa", raising=False)
    monkeypatch.setattr(builtins, "__import__", _block)
    with pytest.raises(MusicDependencyError, match=r"vinospeak\[music\]"):
        pitch._require_librosa()


# ── check.py ─────────────────────────────────────────────────────────────────


def test_check_renders_original_midi_and_mix(monkeypatch, tmp_path):
    sr = 8000
    orig = np.sin(np.linspace(0, 20, sr, dtype=np.float32))
    seq = [midi.Note(start=0.1, end=0.5, pitch=69, velocity=100)]
    rendered = check.build_check_audio(orig, seq, sr, gap_s=0.25)
    # 3 sections of sr samples + 2 gaps of 0.25 * sr samples
    assert len(rendered) == 3 * sr + 2 * round(0.25 * sr)

    _fake_soundfile_module(monkeypatch, stereo_data=orig[:, None], sr=sr)
    audio_path = tmp_path / "clip.wav"
    audio_path.write_bytes(b"RIFF")
    midi_path = tmp_path / "clip.mid"
    midi.write_midi(midi_path, seq)
    out_path = tmp_path / "clip_check.wav"

    dest = check.render_check(audio_path, midi_path, out_path, start=0.0, end=0.8)
    assert dest == out_path and out_path.is_file()

    with pytest.raises(FileNotFoundError):
        check.render_check(audio_path, tmp_path / "missing.mid", out_path)


# ── slow.py ──────────────────────────────────────────────────────────────────


def test_slow_atempo_filter_and_subprocess(monkeypatch, tmp_path):
    assert slow.atempo_filter(0.75) == "atempo=0.75"
    assert slow.atempo_filter(0.25) == "atempo=0.5,atempo=0.5"
    assert slow.atempo_filter(4.0) == "atempo=2.0,atempo=2"
    with pytest.raises(ValueError):
        slow.atempo_filter(0.0)

    src = tmp_path / "riff.wav"
    src.write_bytes(b"RIFF")
    out = tmp_path / "riff_slow.wav"

    seen: list[list[str]] = []
    monkeypatch.setattr(slow.shutil, "which", lambda _: "/usr/bin/ffmpeg")

    def _run(cmd, capture_output, check):
        seen.append(cmd)
        return SimpleNamespace(returncode=0, stderr=b"")

    monkeypatch.setattr(slow.subprocess, "run", _run)
    assert slow.slow_audio(src, out, speed=0.5, start=1.0, end=5.0) == out
    assert "-ss" in seen[0] and "-to" in seen[0] and "atempo=0.5" in seen[0]

    monkeypatch.setattr(
        slow.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=1, stderr=b"boom"),
    )
    with pytest.raises(RuntimeError, match="boom"):
        slow.slow_audio(src, out)

    monkeypatch.setattr(slow.shutil, "which", lambda _: None)
    with pytest.raises(RuntimeError, match="ffmpeg"):
        slow.slow_audio(src, out)


def test_separator_compiles_gpu_in_f32(monkeypatch, tmp_path):
    ir_dir = tmp_path / "ir"
    ir_dir.mkdir()
    (ir_dir / "htdemucs_core.xml").write_text("<net/>")
    (ir_dir / "htdemucs_6s_core.xml").write_text("<net/>")
    compiled = _FakeCompiled([_FakePort((1, 2, 512))], [_FakePort((1, 4, 2, 512))], lambda f: [])
    calls: list[tuple[str, str, dict[str, str]]] = []

    class _Core:
        def compile_model(self, path, device, config=None):
            calls.append((Path(path).name, device, config))
            return compiled

    monkeypatch.setattr(separate, "open_core", lambda device: _Core())
    separate.Separator("htdemucs", device="GPU", model_dir=ir_dir)
    separate.Separator("htdemucs_6s", device="CPU", model_dir=ir_dir)
    assert calls == [
        ("htdemucs_core.xml", "GPU", {"INFERENCE_PRECISION_HINT": "f32"}),
        ("htdemucs_6s_core.xml", "CPU", {}),
    ]


def test_notes_orders_unnamed_outputs_by_tf_index():
    note = np.full((1, 4, 88), 0.1, dtype=np.float32)
    onset = np.full((1, 4, 88), 0.2, dtype=np.float32)
    contour = np.zeros((1, 4, 264), dtype=np.float32)
    ports = [
        _FakePort((1, 4, 88), "StatefulPartitionedCall:2"),
        _FakePort((1, 4, 88), "StatefulPartitionedCall:1"),
        _FakePort((1, 4, 264), "StatefulPartitionedCall:0"),
    ]
    compiled = _FakeCompiled([], ports, lambda f: [])
    frames, onsets, _ = notes._extract_posteriors(
        compiled, {ports[0]: onset, ports[1]: note, ports[2]: contour}
    )
    assert frames[0, 0] == pytest.approx(0.1)
    assert onsets[0, 0] == pytest.approx(0.2)


def test_notes_unnamed_output_port_does_not_raise():
    class _Nameless:
        @property
        def any_name(self):
            raise RuntimeError("Attempt to get a name for a Tensor without names")

    assert notes._port_name(_Nameless()) == ""


# ── roformer.py ──────────────────────────────────────────────────────────────

_FRAMES = 21  # 20 hops of 441: 8820-sample chunks


def _roformer(
    monkeypatch, tmp_path, masks_for, *, freq_indices=None, bands_per_freq=None, seen=None
):
    """A VocalSeparator over a fake IR whose masks come from `masks_for(n_bands)`."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    ir_dir = tmp_path / "melroformer"
    ir_dir.mkdir(exist_ok=True)
    (ir_dir / roformer.IR).write_text("<net/>")
    fidx = np.arange(2050) if freq_indices is None else freq_indices
    per_freq = np.ones(1025, dtype=np.int64) if bands_per_freq is None else bands_per_freq
    np.save(ir_dir / roformer.FREQ_INDICES, fidx)
    np.save(ir_dir / roformer.BANDS_PER_FREQ, per_freq)
    devices: list[tuple[str, dict[str, str]]] = []

    def net(feed):
        if seen is not None:
            seen.append(feed)
        return [masks_for(len(fidx)).reshape(1, 1, _FRAMES, -1)]

    compiled = _FakeCompiled(
        [_FakePort((1, _FRAMES, len(fidx) * 2))], [_FakePort((1, 1, _FRAMES, len(fidx) * 2))], net
    )

    class _Core:
        def compile_model(self, path, device, config=None):
            devices.append((device, config))
            return compiled

    monkeypatch.setattr(roformer, "open_core", lambda device: _Core())
    return roformer.VocalSeparator(model_dir=ir_dir), devices


def _unit_masks(n_bands):
    masks = np.zeros((_FRAMES, n_bands, 2), dtype=np.float32)
    masks[..., 0] = 1.0
    return masks


def test_roformer_unit_mask_returns_the_mix_with_overlapping_bands(monkeypatch, tmp_path):
    fidx = np.concatenate((np.arange(2050), np.arange(200)))
    per_freq = np.ones(1025, dtype=np.int64)
    per_freq[:100] = 2
    sep, devices = _roformer(
        monkeypatch, tmp_path, _unit_masks, freq_indices=fidx, bands_per_freq=per_freq
    )
    assert devices == [("NPU", {})]
    assert sep.chunk_samples == 8820
    mix = np.random.default_rng(0).uniform(-0.5, 0.5, (2, 30000)).astype(np.float32)
    progress: list[tuple[int, int]] = []
    out = sep.separate_array(mix, on_progress=lambda d, t: progress.append((d, t)))
    assert set(out) == set(roformer.STEMS)
    np.testing.assert_allclose(out["vocals"], mix, atol=1e-4)
    np.testing.assert_allclose(out["instrumental"], 0.0, atol=1e-4)
    assert progress[-1][0] == progress[-1][1]


def test_roformer_reports_only_the_first_compile(monkeypatch, tmp_path):
    _roformer(monkeypatch, tmp_path, _unit_masks)
    compiles: list[str] = []
    roformer.VocalSeparator(model_dir=tmp_path / "melroformer", on_compile=compiles.append)
    assert compiles == []  # the helper's separator already compiled for the NPU
    roformer.compiled_marker("NPU").unlink()
    roformer.VocalSeparator(model_dir=tmp_path / "melroformer", on_compile=compiles.append)
    roformer.VocalSeparator(model_dir=tmp_path / "melroformer", on_compile=compiles.append)
    assert compiles == ["NPU"]
    assert roformer.compiled_marker("NPU").parent == models.compile_cache_dir()


def test_roformer_rejects_a_bad_overlap_and_mono(monkeypatch, tmp_path):
    sep, _ = _roformer(monkeypatch, tmp_path, _unit_masks)
    with pytest.raises(ValueError, match="Overlap"):
        sep.separate_array(np.zeros((2, 100), dtype=np.float32), overlap=1.0)
    with pytest.raises(ValueError, match="stereo"):
        sep.separate_array(np.zeros(100, dtype=np.float32))


def test_roformer_keeps_left_and_right_apart(monkeypatch, tmp_path):
    def left_only(n_bands):
        masks = np.zeros((_FRAMES, n_bands, 2), dtype=np.float32)
        masks[:, 0::2, 0] = 1.0  # rows interleave (f s), so even rows are the left channel
        return masks

    sep, _ = _roformer(monkeypatch, tmp_path, left_only)
    mix = np.random.default_rng(1).uniform(-0.5, 0.5, (2, 20000)).astype(np.float32)
    vocals = sep.separate_array(mix)["vocals"]
    np.testing.assert_allclose(vocals[0], mix[0], atol=1e-4)
    np.testing.assert_allclose(vocals[1], 0.0, atol=1e-4)


def test_roformer_feeds_the_unnormalised_spectrum(monkeypatch, tmp_path):
    seen: list[np.ndarray] = []
    sep, _ = _roformer(monkeypatch, tmp_path, _unit_masks, seen=seen)
    t = np.arange(sep.chunk_samples) / 44100
    sine = np.sin(2 * np.pi * 1000 * t).astype(np.float32)
    sep.separate_array(np.stack((sine, sine)))
    # torch.stft(normalized=False) of a unit sine peaks at sum(hann(2048)) / 2 = 512.
    assert 450 < max(float(np.abs(feed).max()) for feed in seen) < 520


def test_separate_file_runs_mel_roformer(monkeypatch, tmp_path):
    sep_dir = tmp_path / "melroformer"
    _roformer(monkeypatch, tmp_path, _unit_masks)
    _fake_soundfile_module(
        monkeypatch, stereo_data=np.ones((12000, 2), dtype=np.float32) * 0.2, sr=44100
    )
    src = tmp_path / "song.wav"
    src.write_bytes(b"RIFF")
    written = separate.separate_file(
        src, tmp_path / "stems", model_name="mel_roformer", model_dir=sep_dir
    )
    assert set(written) == {"vocals", "instrumental"}
    with pytest.raises(ValueError, match="Unknown stem"):
        separate.separate_file(src, tmp_path / "stems", model_name="mel_roformer", stems=["drums"])
    with pytest.raises(ValueError, match="for HTDemucs"):
        separate.Separator("mel_roformer")
    with pytest.raises(ValueError, match="choose from htdemucs, htdemucs_6s, mel_roformer"):
        separate.separate_file(src, tmp_path / "stems", model_name="banjo")
