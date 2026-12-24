import hashlib
import json
import re
import sys
from pathlib import Path
from types import ModuleType

import pytest

from vino_speak import model


def make_pins(tmp_path, files):
    """Pins for `files` ({name: bytes}); writes nothing."""
    return model.Pins(
        "org/repo",
        "a" * 40,
        {
            name: {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
            for name, data in files.items()
        },
    )


def write(directory, files):
    for name, data in files.items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


FILES = {name: name.encode() for name in model.MODEL_FILES}


def same_size_wrong_bytes(name):
    """Passes the size check; only the hash catches it."""
    return b"X" * len(FILES[name])


def test_shipped_pins_are_well_formed():
    pins = model.load_pins()
    assert pins.model_id == model.MODEL_ID
    assert re.fullmatch(r"[0-9a-f]{40}", pins.revision)
    assert set(model.MODEL_FILES) <= set(pins.files)
    for name, pin in pins.files.items():
        assert re.fullmatch(r"[0-9a-f]{64}", pin["sha256"]), name
        assert isinstance(pin["size"], int), name


def test_shipped_pins_are_in_the_package_data():
    assert json.loads(model.PINS_PATH.read_text(encoding="utf-8"))["schema"] == 1


def test_every_data_file_is_in_the_wheel():
    import tomllib

    root = Path(__file__).parent.parent
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    shipped = set(project["tool"]["setuptools"]["package-data"]["vino_speak"])
    data = {p.name for p in (root / "vino_speak").iterdir() if p.is_file() and p.suffix != ".py"}
    assert data <= shipped, f"not in package-data: {sorted(data - shipped)}"


def test_default_model_dir_follows_xdg_cache_home(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    assert model.default_model_dir() == tmp_path / "vinospeak" / "kokoro-82m-int8-ov"


CACHE_RULES = json.loads((Path(__file__).parent / "fixtures/shared_with_window.json").read_text())


@pytest.mark.parametrize("case", CACHE_RULES["cache_dirs"])
def test_the_cache_is_where_the_window_looks_for_it(monkeypatch, case):
    """The shared table gui/src/model_cache.rs is tested against too."""
    monkeypatch.setenv("HOME", case["home"])
    if case["xdg_cache_home"] is None:
        monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    else:
        monkeypatch.setenv("XDG_CACHE_HOME", case["xdg_cache_home"])
    assert model.cache_dir() == Path(case["cache_dir"])
    assert model.default_model_dir() == Path(case["cache_dir"]) / CACHE_RULES["model_dir"]


def test_disk_usage_counts_files_at_any_depth_but_not_what_a_link_points_to(tmp_path):
    write(tmp_path / "tree", {"one": b"x" * 10, "a/b/two": b"x" * 5})
    write(tmp_path / "outside", {"big": b"x" * 1000})
    (tmp_path / "tree/link-to-file").symlink_to(tmp_path / "outside/big")
    assert model.disk_usage(tmp_path / "tree") == 15


def test_model_readiness_requires_all_pipeline_assets(tmp_path):
    assert not model.model_is_ready(tmp_path)
    write(tmp_path, FILES)
    assert model.model_is_ready(tmp_path)


def test_verify_accepts_the_pinned_bytes(tmp_path):
    write(tmp_path, FILES)
    assert model.verify(tmp_path, make_pins(tmp_path, FILES)) == []


def test_verify_names_missing_resized_and_altered_files(tmp_path):
    pins = make_pins(tmp_path, FILES)
    write(
        tmp_path, {**FILES, "config.json": b"longer than pinned", "openvino_model.bin": b"X" * 20}
    )
    (tmp_path / "voices" / "af_heart.bin").unlink()

    problems = model.verify(tmp_path, pins)

    assert any("config.json has" in p for p in problems)
    assert any("voices/af_heart.bin is missing" in p for p in problems)
    assert any("openvino_model.bin" in p for p in problems)


def test_a_same_size_change_needs_the_full_check(tmp_path):
    pins = make_pins(tmp_path, FILES)
    write(tmp_path, {**FILES, "config.json": same_size_wrong_bytes("config.json")})

    assert model.verify(tmp_path, pins, full=False) == []
    assert model.verify(tmp_path, pins) == ["config.json does not match its pinned sha256"]


@pytest.fixture
def fake_hub(monkeypatch, tmp_path):
    pins = make_pins(tmp_path, FILES)
    monkeypatch.setattr(model, "load_pins", lambda: pins)
    calls = []
    hub = ModuleType("huggingface_hub")

    def snapshot_download(**kwargs):
        calls.append(kwargs)
        write(Path(kwargs["local_dir"]), hub.contents)

    hub.snapshot_download = snapshot_download
    hub.contents = FILES
    hub.calls = calls
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)
    return hub


def test_ensure_model_downloads_the_pinned_revision_when_missing(fake_hub, tmp_path):
    target = tmp_path / "kokoro"

    assert model.ensure_model(target) == target

    (call,) = fake_hub.calls
    assert call["repo_id"] == "org/repo"
    assert call["revision"] == "a" * 40
    assert sorted(call["allow_patterns"]) == sorted(FILES)


def test_ensure_model_rejects_a_download_that_does_not_match(fake_hub, tmp_path):
    fake_hub.contents = {**FILES, "config.json": b"tampered!"}
    with pytest.raises(model.ModelIntegrityError, match="failed verification"):
        model.ensure_model(tmp_path / "kokoro")


def test_ensure_model_does_not_download_a_model_already_there(fake_hub, tmp_path):
    write(tmp_path, FILES)
    model.ensure_model(tmp_path)
    assert fake_hub.calls == []


def test_ensure_model_refuses_a_stale_cache(fake_hub, tmp_path):
    write(tmp_path, {**FILES, "openvino_model.bin": b"an older, longer export"})
    with pytest.raises(model.ModelIntegrityError, match="not the pinned revision"):
        model.ensure_model(tmp_path)
    assert fake_hub.calls == []


def test_a_directory_you_supply_is_used_as_given(fake_hub, tmp_path):
    write(tmp_path, {name: b"your own export" for name in model.MODEL_FILES})
    assert model.ensure_model(tmp_path, trusted=True) == tmp_path
    assert fake_hub.calls == []


def test_an_empty_directory_you_supply_still_gets_the_pinned_model(fake_hub, tmp_path):
    model.ensure_model(tmp_path / "mine", trusted=True)
    assert len(fake_hub.calls) == 1


def fail_a_download(fake_hub, target):
    fake_hub.contents = {**FILES, "config.json": same_size_wrong_bytes("config.json")}
    with pytest.raises(model.ModelIntegrityError, match="removed"):
        model.ensure_model(target)


def test_a_download_that_fails_its_hash_is_removed(fake_hub, tmp_path):
    target = tmp_path / "kokoro"
    fail_a_download(fake_hub, target)
    assert not (target / "config.json").exists()


def test_a_failed_download_is_not_used_on_the_next_run(fake_hub, tmp_path):
    target = tmp_path / "kokoro"
    fail_a_download(fake_hub, target)
    fake_hub.contents = FILES
    assert model.ensure_model(target) == target
    assert len(fake_hub.calls) == 2
    assert (target / "config.json").read_bytes() == FILES["config.json"]


def test_an_unstamped_model_is_hashed_in_full(fake_hub, tmp_path):
    write(tmp_path, {**FILES, "config.json": same_size_wrong_bytes("config.json")})
    with pytest.raises(model.ModelIntegrityError, match="not the pinned revision"):
        model.ensure_model(tmp_path)
    assert not (tmp_path / model.STAMP).exists()


def test_a_verified_model_is_stamped_then_size_checked(fake_hub, tmp_path, monkeypatch):
    write(tmp_path, FILES)
    model.ensure_model(tmp_path)
    assert (tmp_path / model.STAMP).is_file()

    hashed = []
    real = model.sha256_file
    monkeypatch.setattr(model, "sha256_file", lambda p: hashed.append(p) or real(p))
    model.ensure_model(tmp_path)
    assert hashed == []


def test_new_pins_invalidate_the_stamp(fake_hub, tmp_path):
    write(tmp_path, FILES)
    model.ensure_model(tmp_path)
    pins = make_pins(tmp_path, FILES)
    assert model.is_stamped(tmp_path, pins)
    assert not model.is_stamped(tmp_path, model.Pins(pins.model_id, "b" * 40, pins.files))


def test_a_download_without_huggingface_hub_says_what_is_missing(fake_hub, tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "huggingface_hub", None)
    with pytest.raises(RuntimeError, match="huggingface-hub is required"):
        model.ensure_model(tmp_path / "kokoro")
    assert not (tmp_path / "kokoro").exists()


@pytest.fixture
def cache(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    return tmp_path / "vinospeak"


def test_delete_cached_removes_the_model_and_the_compile_cache(cache):
    write(model.default_model_dir(), FILES)
    write(model.compile_cache_dir(), {"blob.cache": b"x" * 100})
    expected = sum(len(data) for data in FILES.values()) + 100
    assert sum(model.cached().values()) == expected

    assert model.delete_cached() == expected
    assert not cache.exists()
    assert model.cached() == {}
    assert model.delete_cached() == 0


def test_delete_cached_keeps_what_isnt_ours(cache):
    write(model.default_model_dir(), FILES)
    write(cache, {"someone-elses.txt": b"keep"})
    model.delete_cached()
    assert [p.name for p in cache.iterdir()] == ["someone-elses.txt"]


def test_delete_cached_refuses_during_a_download(cache, fake_hub):
    def delete_mid_download(**kwargs):
        with pytest.raises(model.ModelBusyError, match="downloading"):
            model.delete_cached()
        write(Path(kwargs["local_dir"]), FILES)

    fake_hub.snapshot_download = delete_mid_download
    assert model.ensure_model(model.default_model_dir()) == model.default_model_dir()
    assert model.delete_cached() > 0


def test_a_stale_default_cache_says_how_to_delete_it(cache, fake_hub):
    write(model.default_model_dir(), {**FILES, "openvino_model.bin": b"an older, longer export"})
    with pytest.raises(model.ModelIntegrityError, match="vinospeak --delete-model"):
        model.ensure_model(model.default_model_dir())


_real_efficiency_cores_only = model.efficiency_cores_only


def test_cpu_lists_parse_like_sysfs():
    assert model._cpu_list("0-1,4,6-7\n") == {0, 1, 4, 6, 7}


def p_cores(tmp_path, text):
    path = tmp_path / "cpus"
    path.write_text(text)
    return path


def test_efficiency_cores_only_reads_the_p_cores_and_this_process_affinity(monkeypatch, tmp_path):
    monkeypatch.setattr(model.os, "sched_getaffinity", lambda pid: {2, 3, 4, 5})
    assert _real_efficiency_cores_only(p_cores(tmp_path, "0-1\n"))
    monkeypatch.setattr(model.os, "sched_getaffinity", lambda pid: {1, 2, 3})
    assert not _real_efficiency_cores_only(p_cores(tmp_path, "0-1\n"))


def test_one_cpu_or_a_chip_that_is_not_hybrid_needs_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(model.os, "sched_getaffinity", lambda pid: {3})
    assert not _real_efficiency_cores_only(p_cores(tmp_path, "0-1\n"))
    monkeypatch.setattr(model.os, "sched_getaffinity", lambda pid: {0, 1})
    assert not _real_efficiency_cores_only(tmp_path / "no-cpu_core")


def test_the_gpu_workaround_needs_a_gpu_and_no_p_core(monkeypatch):
    monkeypatch.setattr(model, "efficiency_cores_only", lambda: True)
    assert model.compile_properties("GPU") == {"COMPILATION_NUM_THREADS": "1"}
    assert model.compile_properties("gpu.1") == {"COMPILATION_NUM_THREADS": "1"}
    assert model.compile_properties("NPU") == {}
    assert model.compile_properties("CPU") == {}
    monkeypatch.setattr(model, "efficiency_cores_only", lambda: False)
    assert model.compile_properties("GPU") == {}


def test_a_gpu_pipeline_on_efficiency_cores_skips_the_cache(monkeypatch):
    cache = {"CACHE_DIR": str(model.compile_cache_dir())}
    monkeypatch.setattr(model, "efficiency_cores_only", lambda: True)
    assert model.pipeline_properties("GPU") == {"COMPILATION_NUM_THREADS": "1"}
    assert model.pipeline_properties("NPU") == cache
    monkeypatch.setattr(model, "efficiency_cores_only", lambda: False)
    assert model.pipeline_properties("GPU") == cache


def test_german_voices_are_counted_and_deleted_with_the_model(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    cache = tmp_path / "vinospeak"
    write(cache / "kokoro-82m-german-martin", {"kokoro-e2e.onnx": b"x" * 10})
    write(cache / "music", {"kept": b"x"})
    assert model.cached() == {cache / "kokoro-82m-german-martin": 10}
    assert model.delete_cached() == 10
    assert not (cache / "kokoro-82m-german-martin").exists()
    assert (cache / "music/kept").exists()
