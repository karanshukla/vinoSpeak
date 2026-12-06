"""Model cache, Hugging Face download and OpenVINO Core setup for `vinospeak[music]`."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from .. import model, ovfetch

BASIC_PITCH_REPO_ID = "arankays/basic-pitch-npu-ov"
HTDEMUCS_REPO_ID = "arankays/htdemucs-ov"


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


def ensure_music_model(
    name: str,
    repo_id: str,
    *,
    model_dir: Path | None = None,
    revision: str | None = None,
) -> Path:
    """Return a directory holding OpenVINO IRs for `name`, downloading from Hub if needed.

    A caller-supplied `model_dir` that already contains `.xml` files is used as-is.
    """
    target = model_dir if model_dir is not None else default_model_dir(name)
    if _has_ir(target):
        return target
    try:
        from huggingface_hub import snapshot_download
    except ImportError as error:
        raise RuntimeError(f"huggingface-hub is required to download {name}.") from error

    target.mkdir(parents=True, exist_ok=True)
    snapshot_download(
        repo_id=repo_id,
        revision=revision,
        local_dir=str(target),
        allow_patterns=["*.xml", "*.bin", "*.json", "**/*.xml", "**/*.bin", "**/*.json"],
    )
    if not _has_ir(target):
        raise RuntimeError(f"Downloaded {repo_id} into {target}, but found no OpenVINO .xml files.")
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


def open_core(device: str) -> Any:
    """Create an OpenVINO Core with disk compile caching and NPU preload."""
    if device.upper() == "NPU":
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
