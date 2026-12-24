#!/usr/bin/env python3
"""Regenerate a model's pins for a Hugging Face revision.

Deliberately a script and not automatic: the diff is a list of hashes, and it
is meant to be read in review.

    python scripts/update_pins.py                # Kokoro, the repository's current head
    python scripts/update_pins.py REVISION       # Kokoro, a specific commit
    python scripts/update_pins.py --model htdemucs [REVISION]

--model is kokoro (vino_speak/model_pins.json), german-martin or
german-victoria (vino_speak/german_*_pins.json, ~166 MB each), basic-pitch, htdemucs or
mel-roformer (vino_speak/music/*_pins.json). Downloads the pinned files of the
revision (~160 MB for Kokoro, ~225 MB for HTDemucs, ~915 MB for Mel-Band
RoFormer) to a scratch directory under
~/.cache, hashes every file, and cross-checks the LFS files against the sha256
the Hub API reports for them.
"""

from __future__ import annotations

import json
import shutil
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from huggingface_hub import HfApi, snapshot_download  # noqa: E402

from vino_speak import german  # noqa: E402
from vino_speak.model import MODEL_ID, PINS_PATH, sha256_file  # noqa: E402
from vino_speak.music import models as music_models  # noqa: E402

NOT_USED_BY_THE_PIPELINE = {".gitattributes", "README.md"}

# model: (Hub repository, pins file, path prefixes the code never loads)
GERMAN_UNUSED = ("config.json", "dict_de.json", "kokoro-e2e-realtime.onnx")
TARGETS: dict[str, tuple[str, Path, tuple[str, ...]]] = {
    "kokoro": (MODEL_ID, PINS_PATH, ()),
    "german-martin": (
        "soniqo/Kokoro-82M-German-Martin-ONNX",
        german.pins_path("dm_martin"),
        GERMAN_UNUSED,
    ),
    "german-victoria": (
        "soniqo/Kokoro-82M-German-Victoria-ONNX",
        german.pins_path("df_victoria"),
        GERMAN_UNUSED,
    ),
    "basic-pitch": (music_models.BASIC_PITCH_REPO_ID, music_models.BASIC_PITCH_PINS, ()),
    "htdemucs": (music_models.HTDEMUCS_REPO_ID, music_models.HTDEMUCS_PINS, ()),
    "mel-roformer": (music_models.MELROFORMER_REPO_ID, music_models.MELROFORMER_PINS, ()),
}


def _used(path: str, skipped: tuple[str, ...]) -> bool:
    return path not in NOT_USED_BY_THE_PIPELINE and not path.startswith(skipped)


def main(argv: list[str]) -> int:
    target = "kokoro"
    if argv[:1] == ["--model"]:
        if len(argv) < 2 or argv[1] not in TARGETS:
            raise SystemExit(f"--model takes one of: {', '.join(TARGETS)}")
        target, argv = argv[1], argv[2:]
    model_id, pins_path, skipped = TARGETS[target]
    api = HfApi()
    revision = argv[0] if argv else api.model_info(model_id).sha
    if not revision:
        raise SystemExit(f"The Hub reported no revision for {model_id}.")
    infos = {
        entry.path: entry
        for entry in api.list_repo_tree(model_id, revision=revision, recursive=True)
        if hasattr(entry, "size") and _used(entry.path, skipped)
    }

    scratch = Path.home() / ".cache" / "vinospeak" / "pin-scratch"
    shutil.rmtree(scratch, ignore_errors=True)
    snapshot_download(
        repo_id=model_id,
        revision=revision,
        local_dir=str(scratch),
        allow_patterns=list(infos),
    )

    files = {}
    for name in sorted(infos):
        path = scratch / name
        digest = sha256_file(path)
        hub = getattr(getattr(infos[name], "lfs", None), "sha256", None)
        if hub and hub != digest:
            raise SystemExit(f"{name}: downloaded sha256 {digest} != Hub LFS sha256 {hub}")
        if path.stat().st_size != infos[name].size:
            raise SystemExit(f"{name}: size differs from the Hub listing")
        files[name] = {"sha256": digest, "size": path.stat().st_size}
    shutil.rmtree(scratch)

    record = {
        "schema": 1,
        "generated_by": "scripts/update_pins.py, generated data, do not edit by hand",
        "model_id": model_id,
        "revision": revision,
        "recorded": date.today().isoformat(),
        "files": files,
    }
    pins_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(f"pinned {len(files)} files at {revision}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
