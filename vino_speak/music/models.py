"""Model cache, Hugging Face download and OpenVINO Core setup for `vinospeak[music]`."""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any

from .. import model, ovfetch
from ..model import compile_properties

BASIC_PITCH_REPO_ID = "arankays/basic-pitch-npu-ov"
HTDEMUCS_REPO_ID = "arankays/htdemucs-ov"
BASIC_PITCH_PINS = Path(__file__).resolve().parent / "basic_pitch_pins.json"
HTDEMUCS_PINS = Path(__file__).resolve().parent / "htdemucs_pins.json"
MELROFORMER_REPO_ID = "arankays/melroformer-vocals-ov"
MELROFORMER_PINS = Path(__file__).resolve().parent / "melroformer_pins.json"


def music_cache_dir() -> Path:
    """Cache root for music models, kept under vinoSpeak's cache directory."""
    return model.cache_dir() / "music"


def compile_cache_dir() -> Path:
    """Compiled OpenVINO blob cache for music models."""
    return music_cache_dir() / "ov-cache"


def default_model_dir(name: str) -> Path:
    return music_cache_dir() / name


def _has_ir(directory: Path) -> bool:
    return directory.is_dir() and any(directory.rglob("*.xml"))


def ensure_music_model(name: str, pins_path: Path, *, model_dir: Path | None = None) -> Path:
    """Return a directory holding the IRs for `name`.

    A `model_dir` that already holds `.xml` files is used as it is, like
    `--model-dir` for Kokoro. Otherwise the pinned revision is downloaded and
    every file checked against `pins_path`.
    """
    if model_dir is not None and _has_ir(model_dir):
        return model_dir
    target = model_dir if model_dir is not None else default_model_dir(name)
    pins = model.load_pins(pins_path)
    if all((target / filename).is_file() for filename in pins.files):
        model.check_pinned(target, pins)
    else:
        model.download_pinned(target, pins, name)
    return target


def find_ir(directory: Path, candidates: Sequence[str]) -> Path:
    """Locate an OpenVINO `.xml` model file in `directory` (flat or nested)."""
    for name in candidates:
        path = directory / name
        if path.is_file():
            return path
    xmls = sorted(directory.rglob("*.xml"))
    if len(xmls) == 1:
        return xmls[0]
    wanted = ", ".join(candidates)
    raise FileNotFoundError(f"Could not find any of ({wanted}) in {directory}.")


def compile_config(device: str) -> dict[str, str]:
    """GPU defaults to fp16, which wrecks HTDemucs's output (pinned by
    `test_music_engines.py::test_separator_compiles_gpu_in_f32`)."""
    precision = {"INFERENCE_PRECISION_HINT": "f32"} if device.upper().startswith("GPU") else {}
    return {**precision, **compile_properties(device)}


def open_core(device: str) -> Any:
    """Create an OpenVINO Core with disk compile caching and NPU preload."""
    upper = device.upper()
    if upper == "NPU" or upper.startswith("NPU."):
        ovfetch.preload()
    elif upper == "AUTO":
        with suppress(ovfetch.OvfetchError):
            ovfetch.preload()
    try:
        import openvino as ov
    except ImportError as error:
        raise RuntimeError("openvino is required to run music models.") from error
    core = ov.Core()
    cache = compile_cache_dir()
    cache.mkdir(parents=True, exist_ok=True)
    core.set_property({"CACHE_DIR": str(cache)})
    return core
