"""`vinospeak --install-music`: the `vinospeak[music]` packages, added to the
environment vinospeak runs from."""

from __future__ import annotations

import importlib
import os
import shutil
import subprocess
import sys
from importlib import metadata, util
from pathlib import Path

PACKAGES = ("librosa", "scipy")
NO_ENVIRONMENT = (
    "vinoSpeak runs from a Python it shares with other programs, so it won't install "
    "packages there. Reinstall it with its release installer (docs/install.md), then try again."
)
NO_INSTALLER = (
    "Neither uv nor pip was found. Install uv (https://docs.astral.sh/uv/) and try again."
)


def installed() -> bool:
    return all(util.find_spec(name) is not None for name in PACKAGES)


def requirements() -> list[str]:
    """Everything `vinospeak[music]` needs, not the extra alone, so that the resolver
    can't move numpy to a release the pinned OpenVINO refuses
    (pinned by `test_music_install.py::test_the_base_requirements_are_passed_along`)."""
    return [line.partition(";")[0].strip() for line in metadata.requires("vinospeak") or []]


def _uv() -> str | None:
    """uv on PATH, or where install.sh puts it: an app menu's PATH may lack ~/.local/bin."""
    if found := shutil.which("uv"):
        return found
    bin_dir = os.environ.get("XDG_BIN_HOME") or str(Path.home() / ".local" / "bin")
    return shutil.which("uv", path=bin_dir)


def command() -> list[str]:
    if sys.prefix == sys.base_prefix:
        raise RuntimeError(NO_ENVIRONMENT)
    if uv := _uv():
        return [uv, "pip", "install", "--python", sys.executable, *requirements()]
    if util.find_spec("pip") is not None:
        return [sys.executable, "-m", "pip", "install", *requirements()]
    raise RuntimeError(NO_INSTALLER)


def install() -> None:
    """Install the packages, or raise RuntimeError with the installer's own reason on one line."""
    result = subprocess.run(
        command(), stdin=subprocess.DEVNULL, stdout=sys.stderr, stderr=subprocess.PIPE, text=True
    )
    if result.returncode != 0:
        reason = " ".join(result.stderr.split())
        raise RuntimeError(f"Could not install the music packages: {reason or result.returncode}")
    importlib.invalidate_caches()
    if not installed():
        raise RuntimeError("The music packages were installed, but vinospeak can't find them.")
