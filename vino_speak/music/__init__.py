"""Optional stem separation and note transcription (`vinospeak[music]`).

Importing this package stays light: numpy, scipy, librosa, openvino and
huggingface_hub are imported only when a music command actually runs.
"""

from __future__ import annotations

SUBCOMMANDS = ("separate", "notes", "pitch", "check", "slow", "play")

MISSING_MUSIC_EXTRA = (
    "Music features need packages that aren't installed. Install them with: "
    "vinospeak --install-music"
)


class MusicDependencyError(RuntimeError):
    """An optional `vinospeak[music]` dependency is missing."""


__all__ = ["MISSING_MUSIC_EXTRA", "MusicDependencyError", "SUBCOMMANDS"]
