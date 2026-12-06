import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "openvino_watch.py"
spec = importlib.util.spec_from_file_location("openvino_watch", SCRIPT)
assert spec and spec.loader
watch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(watch)


def test_the_pin_is_read_from_the_real_pyproject():
    assert watch.release(watch.pinned(watch.PYPROJECT.read_text("utf-8"))) is not None


def test_only_the_exact_openvino_pin_counts():
    pyproject = """
[project]
dependencies = ["openvino-genai==2026.5.0.0", "openvino == 2026.5.0", "numpy>=1"]
"""
    assert watch.pinned(pyproject) == "2026.5.0"


def test_a_pyproject_without_the_pin_is_an_error():
    with pytest.raises(ValueError, match="openvino=="):
        watch.pinned('[project]\ndependencies = ["openvino>=2026.4"]\n')


@pytest.mark.parametrize(
    ("latest", "pin", "newer"),
    [
        ("2026.6.0", "2026.5.0", True),
        ("2026.5.1", "2026.5.0", True),
        ("2026.10.0", "2026.9.0", True),
        ("2026.5.0", "2026.5.0", False),
        ("2026.4.1", "2026.5.0", False),
        ("2026.6.0rc1", "2026.5.0", False),
        ("2026.6.0.dev20270101", "2026.5.0", False),
    ],
)
def test_only_a_newer_final_release_is_reported(latest, pin, newer):
    assert watch.is_newer(latest, pin) is newer
