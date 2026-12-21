import json
from pathlib import Path

import pytest

from vino_speak import doctor, ovfetch, playback
from vino_speak.model import MODEL_FILES


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    monkeypatch.setattr(doctor, "_distribution", lambda name: "1.0")
    monkeypatch.setattr(doctor, "_pinned", lambda dist: None)
    monkeypatch.setattr(
        doctor, "_devices", lambda: [doctor.Result(doctor.OK, "devices", "CPU, NPU")]
    )
    monkeypatch.setattr(playback, "streams_raw", lambda player: True)
    monkeypatch.setattr(doctor.shutil, "which", lambda name: f"/usr/bin/{name}")


def by_label(results, label):
    return next(r for r in results if r.label == label)


# Captured before the autouse fixture replaces it.
_real_devices = doctor._devices
_real_distribution = doctor._distribution
_real_pinned = doctor._pinned


def test_a_prefix_that_will_not_load_is_a_warning_and_devices_still_list(monkeypatch):
    import sys
    from types import ModuleType, SimpleNamespace

    fake = ModuleType("openvino")
    fake.Core = lambda: SimpleNamespace(available_devices=["CPU", "NPU"])  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "openvino", fake)

    def broken():
        raise ovfetch.OvfetchError("loading libnpu_driver_compiler.so: no such file")

    monkeypatch.setattr(ovfetch, "preload", broken)
    results = _real_devices()
    assert by_label(results, "ovfetch prefix").status == doctor.WARN
    assert "libnpu_driver_compiler.so" in by_label(results, "ovfetch prefix").detail
    assert by_label(results, "devices").detail == "CPU, NPU"


def test_a_missing_package_is_a_failure(monkeypatch):
    monkeypatch.setattr(doctor, "_distribution", lambda name: None)
    assert by_label(doctor._packages(), "openvino-genai").status == doctor.FAIL


def test_a_model_not_yet_downloaded_is_unknown_not_failed():
    assert by_label(doctor._model(), "model").status == doctor.UNKNOWN


def test_a_stale_model_fails(monkeypatch, tmp_path):
    for name in MODEL_FILES:
        path = tmp_path / "vinospeak" / "kokoro-82m-int8-ov" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"stale")
    assert by_label(doctor._model(), "model").status == doctor.FAIL


def test_the_player_speech_will_use_is_reported():
    assert by_label(doctor._playback(), "playback").detail == "/usr/bin/pw-play"


def test_an_old_pw_play_is_reported_beside_the_player_used_instead(monkeypatch):
    monkeypatch.setattr(playback, "streams_raw", lambda player: not player.endswith("pw-play"))
    result = by_label(doctor._playback(), "playback")
    assert result.status == doctor.OK
    assert result.detail.startswith("/usr/bin/paplay")
    assert "pw-play" in result.detail


def test_no_player_is_a_warning_since_output_still_works(monkeypatch):
    monkeypatch.setattr(doctor.shutil, "which", lambda name: None)
    assert by_label(doctor._playback(), "playback").status == doctor.WARN


def test_ovfetch_is_only_consulted_with_an_npu(monkeypatch):
    monkeypatch.setattr(ovfetch, "detect", lambda: pytest.fail("no NPU, so no ovfetch"))
    assert doctor._ovfetch(has_npu=False) == []


def test_a_missing_ovfetch_is_unknown_with_an_install_hint(monkeypatch):
    monkeypatch.setattr(ovfetch, "detect", lambda: None)
    (result,) = doctor._ovfetch(has_npu=True)
    assert result.status == doctor.UNKNOWN
    assert ovfetch.INSTALL_HINT in result.detail


def test_a_broken_ovfetch_is_a_warning_never_a_failure(monkeypatch):
    def broken():
        raise ovfetch.OvfetchError("ovfetch detect exited 2: boom")

    monkeypatch.setattr(ovfetch, "detect", broken)
    (result,) = doctor._ovfetch(has_npu=True)
    assert result.status == doctor.WARN


def test_ovfetch_notes_become_results_and_never_fail(monkeypatch):
    status = {
        "devices": [{"kind": "npu"}],
        "openvino_ceiling": "2025.4",
        "platforms": [],
        "npu_driver": "1.32.0",
    }
    monkeypatch.setattr(ovfetch, "detect", lambda: status)
    monkeypatch.setattr(doctor, "_distribution", lambda name: "2026.4.1")
    results = doctor._ovfetch(has_npu=True)
    assert by_label(results, "npu: openvino range").status == doctor.WARN
    assert all(r.status != doctor.FAIL for r in results)


def test_an_ovfetch_note_with_nothing_to_judge_by_is_unknown(monkeypatch):
    monkeypatch.setattr(ovfetch, "detect", lambda: {"devices": []})
    (result,) = doctor._ovfetch(has_npu=True)
    assert result.status == doctor.UNKNOWN


def test_json_output_and_exit_status(capsys, monkeypatch):
    monkeypatch.setattr(doctor, "_ovfetch", lambda has_npu: [])
    code = doctor.main(["--json"])
    report = json.loads(capsys.readouterr().out)
    assert code == 0
    assert report["failed"] == []
    assert by_label([doctor.Result(**c) for c in report["checks"]], "vinospeak").status == doctor.OK


def test_exit_status_is_1_when_something_failed(capsys, monkeypatch):
    monkeypatch.setattr(doctor, "_distribution", lambda name: None)
    assert doctor.main([]) == 1
    assert "failed" in capsys.readouterr().out


def fake_openvino(monkeypatch, core):
    import sys
    from types import ModuleType

    fake = ModuleType("openvino")
    fake.Core = core  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "openvino", fake)


def test_openvino_that_will_not_start_is_a_failure(monkeypatch):
    def broken_core():
        raise RuntimeError("libtbb.so.12: cannot open shared object file")

    fake_openvino(monkeypatch, broken_core)
    [result] = _real_devices()
    assert (result.status, result.label) == (doctor.FAIL, "devices")
    assert "OpenVINO did not start: libtbb" in result.detail


def test_no_npu_is_a_warning_that_names_the_other_devices(monkeypatch):
    from types import SimpleNamespace

    fake_openvino(monkeypatch, lambda: SimpleNamespace(available_devices=["CPU"]))
    results = _real_devices()
    assert by_label(results, "devices").detail == "CPU"
    assert by_label(results, "npu").status == doctor.WARN
    assert "--device CPU" in by_label(results, "npu").detail


def test_installed_versions_come_from_package_metadata():
    from importlib.metadata import version

    assert _real_distribution("pytest") == version("pytest")
    assert _real_distribution("vinospeak-no-such-package") is None


def test_openvino_off_the_pin_is_a_warning_naming_the_pin(monkeypatch):
    monkeypatch.setattr(doctor, "_distribution", lambda name: "2026.5.0")
    monkeypatch.setattr(doctor, "_pinned", lambda dist: "2026.5.1" if dist == "openvino" else None)
    results = doctor._packages()
    assert by_label(results, "openvino").status == doctor.WARN
    assert "pins 2026.5.1" in by_label(results, "openvino").detail
    assert by_label(results, "soundfile").status == doctor.OK


def test_openvino_on_the_pin_is_ok(monkeypatch):
    monkeypatch.setattr(doctor, "_pinned", lambda dist: "1.0")
    assert by_label(doctor._packages(), "openvino").status == doctor.OK


def test_pins_are_read_from_vinospeaks_exact_requirements(monkeypatch):
    requires = ["openvino==2026.5.1", "numpy>=1.24.0", 'scipy==1.13.0; extra == "music"']
    monkeypatch.setattr(doctor.importlib.metadata, "requires", lambda name: requires)
    assert _real_pinned("openvino") == "2026.5.1"
    assert _real_pinned("numpy") is None
    assert _real_pinned("scipy") is None


def site_layout(tmp_path):
    user_site = tmp_path / "user-site"
    tool_venv = tmp_path / "uv" / "tools" / "vinospeak"
    return user_site, tool_venv


def test_a_venv_install_is_ok(tmp_path):
    user_site, tool_venv = site_layout(tmp_path)
    result = doctor._environment(
        tool_venv / "lib" / "vino_speak", tool_venv, Path("/usr"), user_site
    )
    assert result.status == doctor.OK


def test_a_pip_user_install_is_ok_since_vinopop_installs_that_way(tmp_path):
    user_site, _ = site_layout(tmp_path)
    result = doctor._environment(user_site / "vino_speak", Path("/usr"), Path("/usr"), user_site)
    assert result.status == doctor.OK
    assert "vinoPop" in result.detail


def write_script(path, interpreter):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{interpreter}\nfrom vino_speak.cli import main\n")
    return path


def test_a_pip_user_copy_beside_a_uv_tool_venv_is_reported(tmp_path):
    user_site, tool_venv = site_layout(tmp_path)
    (user_site / "vinospeak-1.3.1.dist-info").mkdir(parents=True)
    (tool_venv / "bin").mkdir(parents=True)
    on_path = write_script(tmp_path / "bin" / "vinospeak", "/usr/bin/python3")
    result = doctor._other_installs(
        here=tool_venv / "lib" / "vino_speak",
        prefix=tool_venv,
        executable=tool_venv / "bin" / "python",
        user_site=user_site,
        tool_venv=tool_venv,
        on_path=on_path,
    )
    assert result.status == doctor.WARN
    assert "pip --user copy" in result.detail
    assert "runs /usr/bin/python3" in result.detail
    assert "uv tool venv" not in result.detail


def test_a_leftover_uv_tool_venv_is_reported_from_a_pip_user_install(tmp_path):
    user_site, tool_venv = site_layout(tmp_path)
    (user_site / "vinospeak-1.3.1.dist-info").mkdir(parents=True)
    (tool_venv / "bin").mkdir(parents=True)
    result = doctor._other_installs(
        here=user_site / "vino_speak",
        prefix=Path("/usr"),
        executable=Path("/usr/bin/python3"),
        user_site=user_site,
        tool_venv=tool_venv,
        on_path=write_script(tmp_path / "bin" / "vinospeak", "/usr/bin/python3"),
    )
    assert result.status == doctor.WARN
    assert "uv tool uninstall vinospeak" in result.detail
    assert "pip --user copy" not in result.detail


def test_a_single_install_is_ok(tmp_path):
    user_site, tool_venv = site_layout(tmp_path)
    result = doctor._other_installs(
        here=tool_venv / "lib" / "vino_speak",
        prefix=tool_venv,
        executable=tool_venv / "bin" / "python",
        user_site=user_site,
        tool_venv=tool_venv,
        on_path=write_script(tmp_path / "bin" / "vinospeak", tool_venv / "bin" / "python"),
    )
    assert (result.status, result.detail) == (doctor.OK, "none")


def test_an_install_reached_through_a_symlinked_home_is_not_a_second_one(tmp_path):
    (tmp_path / "var" / "home").mkdir(parents=True)
    (tmp_path / "home").symlink_to(tmp_path / "var" / "home")
    user_site, tool_venv = site_layout(tmp_path / "home")
    (tool_venv / "bin").mkdir(parents=True)
    real_venv = tool_venv.resolve()
    result = doctor._other_installs(
        here=real_venv / "lib" / "vino_speak",
        prefix=real_venv,
        executable=real_venv / "bin" / "python",
        user_site=user_site,
        tool_venv=tool_venv,
        on_path=write_script(tmp_path / "bin" / "vinospeak", tool_venv / "bin" / "python"),
    )
    assert (result.status, result.detail) == (doctor.OK, "none")


def test_a_script_without_a_shebang_is_not_judged(tmp_path):
    script = tmp_path / "vinospeak"
    script.write_bytes(b"\x7fELF")
    assert doctor._shebang(script) is None
    assert doctor._shebang(tmp_path / "missing") is None


def test_the_uv_tool_dir_follows_uv_tool_dir_then_xdg(monkeypatch, tmp_path):
    monkeypatch.setenv("UV_TOOL_DIR", str(tmp_path / "tools"))
    assert doctor._uv_tool_dir() == tmp_path / "tools"
    monkeypatch.delenv("UV_TOOL_DIR")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    assert doctor._uv_tool_dir() == tmp_path / "data" / "uv" / "tools"


def test_install_checks_never_fail():
    assert all(r.status != doctor.FAIL for r in doctor._installs())
