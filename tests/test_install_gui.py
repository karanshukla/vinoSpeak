"""install.sh's --gui and --no-gui, run for real from a file:// release into a
scratch home; uv is faked."""

import hashlib
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "install.sh"
GUI_TARBALL = "vinospeak-gui-x86_64-linux.tar.gz"
WINDOW = (
    ".local/bin/vinospeak-gui",
    ".local/share/applications/dev.vinospeak.Listen.desktop",
    ".local/share/icons/hicolor/scalable/apps/dev.vinospeak.Listen.svg",
)

# Leaves the command a real `uv tool install` would.
UV = """
if [ "$1 $2" = "tool dir" ]; then echo "$HOME/tools"; exit; fi
echo "$*" >> "$HOME/uv-calls"
mkdir -p "$HOME/.local/bin" && touch "$HOME/.local/bin/vinospeak"
"""

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")


@pytest.fixture
def install(tmp_path):
    release = tmp_path / "release"
    window = tmp_path / "vinospeak-gui"
    release.mkdir()
    window.mkdir()
    (window / "vinospeak-gui").write_text("#!/bin/sh\n")
    (window / "dev.vinospeak.Listen.desktop").write_text("[Desktop Entry]\nExec=@EXEC@\n")
    (window / "dev.vinospeak.Listen.svg").write_text("<svg/>")
    with tarfile.open(release / GUI_TARBALL, "w:gz") as tar:
        tar.add(window, arcname=window.name)
    (release / "vinospeak-9.9.9-py3-none-any.whl").write_text("wheel")
    shutil.copy(SCRIPT, release / "install.sh")
    sums = [
        f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n"
        for p in sorted(release.iterdir())
    ]
    (release / "SHA256SUMS").write_text("".join(sums))

    home = tmp_path / "home"
    stubs = tmp_path / "stubs"
    home.mkdir()
    stubs.mkdir()
    for tool, body in {"uv": UV, "uname": "echo x86_64", "id": "echo 1000"}.items():
        (stubs / tool).write_text(f"#!/bin/sh\n{body}\n")
        (stubs / tool).chmod(0o755)

    def run(*args: str) -> Path:
        result = subprocess.run(
            ["bash", str(SCRIPT), *args],
            env={
                "HOME": str(home),
                "PATH": f"{stubs}:/usr/bin:/bin",
                "VINOSPEAK_RELEASE_BASE": f"file://{release}",
            },
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr
        assert (home / ".local/bin/vinospeak-upgrade").is_file()
        return home

    return run


def has_window(home: Path) -> bool:
    found = {(home / name).exists() for name in WINDOW}
    assert len(found) == 1, "only part of the window is installed"
    return found.pop()


def test_a_new_no_gui_install_has_no_window(install):
    assert not has_window(install("--no-gui"))


def test_a_new_install_has_the_window_by_default(install):
    assert has_window(install())


def test_an_upgrade_keeps_the_window_or_its_absence(install):
    install("--no-gui")
    assert not has_window(install())
    install("--gui")
    assert has_window(install())


def test_no_gui_removes_the_window(install):
    install("--gui")
    assert not has_window(install("--no-gui"))


def test_an_upgrade_keeps_the_music_packages_or_their_absence(install):
    home = install()
    assert "vinospeak[music]" not in (home / "uv-calls").read_text()
    (home / "tools/vinospeak/lib/python3.14/site-packages/librosa").mkdir(parents=True)
    install()
    assert "vinospeak[music] @ file://" in (home / "uv-calls").read_text()
