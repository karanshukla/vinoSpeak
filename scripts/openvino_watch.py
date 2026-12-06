#!/usr/bin/env python3
"""Print the newest openvino on PyPI when it is newer than pyproject.toml's pin.

Prints nothing when the pin is current. The weekly OpenVINO Watch workflow
turns a printed version into an issue; the bump itself stays by hand
(CONTRIBUTING.md, "Updating OpenVINO").

    python scripts/openvino_watch.py
"""

import json
import re
import sys
import tomllib
import urllib.request
from pathlib import Path

PYPROJECT = Path(__file__).resolve().parent.parent / "pyproject.toml"
PYPI = "https://pypi.org/pypi/openvino/json"


def pinned(pyproject: str) -> str:
    for requirement in tomllib.loads(pyproject)["project"]["dependencies"]:
        match = re.fullmatch(r"openvino==([\w.]+)", requirement.replace(" ", ""))
        if match:
            return match.group(1)
    raise ValueError("pyproject.toml has no openvino==X.Y.Z dependency")


def release(version: str) -> tuple[int, ...] | None:
    """(2026, 5, 0) for a final release; None for an rc, dev or anything odder."""
    if not re.fullmatch(r"\d+(\.\d+)*", version):
        return None
    return tuple(int(part) for part in version.split("."))


def is_newer(latest: str, pin: str) -> bool:
    latest_release, pin_release = release(latest), release(pin)
    return latest_release is not None and pin_release is not None and latest_release > pin_release


def main() -> int:
    pin = pinned(PYPROJECT.read_text("utf-8"))
    with urllib.request.urlopen(PYPI, timeout=30) as response:  # nosec B310
        latest = str(json.load(response)["info"]["version"])
    if is_newer(latest, pin):
        print(latest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
