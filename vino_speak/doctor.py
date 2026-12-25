"""`vinospeak doctor` (or `vinospeak-doctor`): what text-to-speech needs from this machine.

Modelled on vinowhisper-doctor and `vinopop --doctor`. Reads, never changes
anything, and works over SSH and in a bug report (`--json`).
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import shutil
import site
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from . import __version__, ovfetch, playback
from .model import default_model_dir, model_is_ready, verify

OK, WARN, FAIL, UNKNOWN = "ok", "warn", "FAIL", "??"


@dataclass
class Result:
    status: str
    label: str
    detail: str = ""


def _distribution(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def _pinned(dist: str) -> str | None:
    """The exact version vinospeak's metadata requires of `dist`, if it pins one with `==`."""
    try:
        requires = importlib.metadata.requires("vinospeak") or []
    except importlib.metadata.PackageNotFoundError:
        return None
    for requirement in requires:
        name, pinned, version = requirement.partition("==")
        if pinned and ";" not in version and name.strip().lower() == dist:
            return version.strip()
    return None


def _packages() -> list[Result]:
    results = []
    for dist, needed_for in (
        ("openvino", "every device"),
        ("openvino-genai", "the Kokoro pipeline"),
        ("espeakng-loader", "phonemes"),
        ("soundfile", "writing WAV files"),
        ("huggingface-hub", "the one-time model download"),
    ):
        version = _distribution(dist)
        pinned = _pinned(dist)
        if version is None:
            results.append(Result(FAIL, dist, f"missing, needed for {needed_for}"))
        elif pinned is not None and version != pinned:
            results.append(
                Result(
                    WARN,
                    dist,
                    f"{version}, but vinospeak {__version__} pins {pinned}; "
                    "vinoWhisper and vinoPop on the same NPU expect the pinned release",
                )
            )
        else:
            results.append(Result(OK, dist, version))
    return results


UV_TOOL_HINT = "prefer `uv tool install vinospeak`"


def _environment(here: Path, prefix: Path, base_prefix: Path, user_site: Path) -> Result:
    if prefix != base_prefix:
        return Result(OK, "install", f"venv {prefix}")
    if here.is_relative_to(user_site):
        return Result(
            OK,
            "install",
            f"pip --user in {user_site} (how vinoPop's AI setup installs it); a distro "
            "Python upgrade orphans it",
        )
    return Result(WARN, "install", f"system Python {prefix}; {UV_TOOL_HINT}")


def _shebang(script: Path) -> Path | None:
    try:
        with script.open("rb") as handle:
            first = handle.readline(512)
    except OSError:
        return None
    if not first.startswith(b"#!"):
        return None
    words = first[2:].decode(errors="replace").split()
    return Path(words[0]) if words else None


def _other_installs(
    *,
    here: Path,
    prefix: Path,
    executable: Path,
    user_site: Path,
    tool_venv: Path,
    on_path: Path | None,
) -> Result:
    """Other copies of vinospeak, and a `vinospeak` on PATH that another Python runs
    (pinned by `test_doctor.py::test_a_pip_user_copy_beside_a_uv_tool_venv_is_reported`)."""
    others = []
    if not here.is_relative_to(user_site) and any(user_site.glob("vinospeak-*.dist-info")):
        others.append(f"pip --user copy in {user_site} (`pip uninstall --user vinospeak`)")
    if tool_venv.is_dir() and prefix.resolve() != tool_venv.resolve():
        others.append(f"uv tool venv {tool_venv} (`uv tool uninstall vinospeak`)")
    interpreter = _shebang(on_path) if on_path is not None else None
    if interpreter is not None and interpreter.parent.resolve() != executable.parent.resolve():
        others.append(
            f"`vinospeak` on PATH is {on_path}, which runs {interpreter}, not {executable}"
        )
    if not others:
        return Result(OK, "other installs", "none")
    return Result(WARN, "other installs", "; ".join(others))


def _uv_tool_dir() -> Path:
    if configured := os.environ.get("UV_TOOL_DIR"):
        return Path(configured)
    data = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(data) / "uv" / "tools"


def _installs() -> list[Result]:
    here = Path(__file__).resolve().parent
    user_site = Path(site.getusersitepackages()).resolve()
    prefix = Path(sys.prefix)
    on_path = shutil.which("vinospeak")
    return [
        _environment(here, prefix, Path(sys.base_prefix), user_site),
        _other_installs(
            here=here,
            prefix=prefix,
            executable=Path(sys.executable),
            user_site=user_site,
            tool_venv=_uv_tool_dir() / "vinospeak",
            on_path=Path(on_path) if on_path else None,
        ),
    ]


def _devices() -> list[Result]:
    results: list[Result] = []
    try:
        import openvino as ov

        try:
            ovfetch.preload()
        except ovfetch.OvfetchError as exc:
            results.append(Result(WARN, "ovfetch prefix", str(exc)))
        found = list(ov.Core().available_devices)
    except Exception as exc:  # noqa: BLE001 - reported, not raised
        return [*results, Result(FAIL, "devices", f"OpenVINO did not start: {exc}")]
    results.append(Result(OK, "devices", ", ".join(found) or "none"))
    if not any(d.startswith("NPU") for d in found):
        results.append(
            Result(WARN, "npu", "not enumerated by OpenVINO; pass --device CPU or --device GPU")
        )
    return results


def _ovfetch(has_npu: bool) -> list[Result]:
    if not has_npu:
        return []
    try:
        status = ovfetch.detect()
    except ovfetch.OvfetchError as exc:
        return [Result(WARN, "ovfetch", str(exc))]
    if status is None:
        return [
            Result(
                UNKNOWN,
                "ovfetch",
                f"not installed; `{ovfetch.INSTALL_HINT}` adds Intel's per-platform NPU driver data",
            )
        ]
    return [
        Result(_advisory_status(note), note.label, note.detail)
        for note in ovfetch.notes(status, _distribution("openvino"))
    ]


def _advisory_status(note: ovfetch.Note) -> str:
    """ovfetch's bounds are pessimistic on purpose, so its worst is a WARN."""
    if note.ok is None:
        return UNKNOWN
    return OK if note.ok else WARN


def _playback() -> list[Result]:
    player = playback.find_player()
    if player is None:
        return [
            Result(
                WARN,
                "playback",
                f"no {', '.join(playback.PLAYERS)} that can stream; only --output works",
            )
        ]
    detail = player
    old = shutil.which("pw-play")
    if old is not None and old != player:
        detail += " (this pw-play is too old to stream raw audio)"
    return [Result(OK, "playback", detail)]


def _model() -> list[Result]:
    model_dir = default_model_dir()
    if not model_is_ready(model_dir):
        return [
            Result(
                UNKNOWN,
                "model",
                f"not downloaded yet (first run fetches into {model_dir})",
            )
        ]
    problems = verify(model_dir)
    if problems:
        return [Result(FAIL, "model", f"{model_dir}: {'; '.join(problems[:3])}")]
    return [Result(OK, "model", f"{model_dir}, every file matches its pinned sha256")]


def collect() -> list[Result]:
    py = sys.version_info
    results = [
        Result(OK, "vinospeak", __version__),
        Result(OK, "python", f"{py.major}.{py.minor}.{py.micro}"),
    ]
    results += _installs()
    results += _packages()
    devices = _devices() if _distribution("openvino") else []
    results += devices
    has_npu = any(r.label == "devices" and "NPU" in r.detail for r in devices)
    results += _ovfetch(has_npu)
    results += _playback()
    results += _model()
    return results


def main(argv: Sequence[str] | None = None, prog: str | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=prog, description="Check system requirements and diagnostics for vinoSpeak."
    )
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    arguments = parser.parse_args(argv)

    results = collect()
    failed = [r.label for r in results if r.status == FAIL]
    if arguments.json:
        print(json.dumps({"checks": [asdict(r) for r in results], "failed": failed}, indent=2))
        return 1 if failed else 0
    width = max(len(r.label) for r in results)
    for r in results:
        print(f"  [{r.status:>4}] {r.label:<{width}}  {r.detail}")
    tally = {s: sum(r.status == s for r in results) for s in (OK, WARN, UNKNOWN)}
    print(f"\n{tally[OK]} ok, {tally[WARN]} warn, {tally[UNKNOWN]} unknown, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
