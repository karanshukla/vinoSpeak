import subprocess
import sys

import pytest

from vino_speak import cli
from vino_speak.music import install

REQUIRES = ["numpy>=1.24.0", "openvino==2026.5.1", 'librosa>=0.10.2; extra == "music"']
PACKAGES = ["numpy>=1.24.0", "openvino==2026.5.1", "librosa>=0.10.2"]


@pytest.fixture
def venv(monkeypatch):
    monkeypatch.setattr(sys, "prefix", "/venv")
    monkeypatch.setattr(sys, "base_prefix", "/usr")
    monkeypatch.setattr(sys, "executable", "/venv/bin/python")
    monkeypatch.setattr(install.metadata, "requires", lambda name: REQUIRES)
    monkeypatch.setattr(install, "_uv", lambda: "/bin/uv")


@pytest.fixture
def installer(monkeypatch, venv):
    """The packages are missing until the faked installer exits with 0."""
    state = {"installed": False, "code": 0, "stderr": "", "delivers": True}

    def run(command, **_):
        state["command"] = command
        state["installed"] = state["code"] == 0 and state["delivers"]
        return subprocess.CompletedProcess(command, state["code"], None, state["stderr"])

    monkeypatch.setattr(install.subprocess, "run", run)
    monkeypatch.setattr(install, "installed", lambda: state["installed"])
    return state


def test_the_base_requirements_are_passed_along(venv):
    assert install.requirements() == PACKAGES


def test_uv_installs_into_the_running_environment(venv):
    assert install.command() == [
        "/bin/uv", "pip", "install", "--python", "/venv/bin/python", *PACKAGES
    ]  # fmt: skip


def test_pip_is_used_without_uv(venv, monkeypatch):
    monkeypatch.setattr(install, "_uv", lambda: None)
    monkeypatch.setattr(install.util, "find_spec", lambda name: object())
    assert install.command() == ["/venv/bin/python", "-m", "pip", "install", *PACKAGES]


def test_without_uv_or_pip_it_says_so(venv, monkeypatch):
    monkeypatch.setattr(install, "_uv", lambda: None)
    monkeypatch.setattr(install.util, "find_spec", lambda name: None)
    with pytest.raises(RuntimeError, match="Neither uv nor pip"):
        install.command()


def test_a_shared_python_is_left_alone(venv, monkeypatch):
    monkeypatch.setattr(sys, "prefix", "/usr")
    with pytest.raises(RuntimeError, match="shares with other programs"):
        install.command()


def test_uv_is_found_where_the_installer_puts_it(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("XDG_BIN_HOME", str(tmp_path))
    assert install._uv() is None
    (tmp_path / "uv").touch(mode=0o755)
    assert install._uv() == str(tmp_path / "uv")


def test_installed_needs_every_package(monkeypatch):
    found = {"librosa", "scipy"}
    monkeypatch.setattr(install.util, "find_spec", lambda name: name if name in found else None)
    assert install.installed()
    found.remove("scipy")
    assert not install.installed()


def test_install_music_installs_once(installer, capsys):
    cli.main(["--music-status"])
    assert capsys.readouterr().out == "not installed\n"
    cli.main(["--install-music"])
    assert "Installed" in capsys.readouterr().out
    assert installer.pop("command")[0] == "/bin/uv"
    cli.main(["--music-status"])
    assert capsys.readouterr().out == "installed\n"
    cli.main(["--install-music"])
    assert "already installed" in capsys.readouterr().out
    assert "command" not in installer


def test_a_failed_install_gives_the_whole_reason_on_the_last_line(installer, capsys):
    installer.update(code=1, stderr="  × Failed to fetch\n  ╰─▶ dns error\n")
    with pytest.raises(SystemExit):
        cli.main(["--install-music"])
    last = capsys.readouterr().err.splitlines()[-1]
    assert "× Failed to fetch ╰─▶ dns error" in last


def test_packages_that_dont_turn_up_are_an_error(installer, capsys):
    installer["delivers"] = False
    with pytest.raises(SystemExit):
        cli.main(["--install-music"])
    assert "can't find them" in capsys.readouterr().err


def test_install_music_takes_no_text(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--install-music", "Hello."])
    assert "take no text" in capsys.readouterr().err
