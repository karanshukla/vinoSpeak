"""Same-pitch time-stretched audio clips via `ffmpeg`."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

DEFAULT_SPEED = 0.75


def atempo_filter(speed: float) -> str:
    """Build an ffmpeg `atempo` filter chain for any positive `speed` ratio.

    ffmpeg's `atempo` filter accepts `[0.5, 2.0]` per stage, so slower or faster
    factors are chained (e.g. `0.25` -> `atempo=0.5,atempo=0.5`).
    """
    if speed <= 0.0:
        raise ValueError(f"Speed must be positive, got {speed}.")
    stages: list[str] = []
    remaining = float(speed)
    while remaining < 0.5:
        stages.append("atempo=0.5")
        remaining /= 0.5
    while remaining > 2.0:
        stages.append("atempo=2.0")
        remaining /= 2.0
    stages.append(f"atempo={remaining:.6g}")
    return ",".join(stages)


def slow_audio(
    input_path: Path,
    output_path: Path,
    *,
    speed: float = DEFAULT_SPEED,
    start: float | None = None,
    end: float | None = None,
) -> Path:
    """Render a pitch-preserving slowed (or sped-up) clip using `ffmpeg`."""
    if not input_path.is_file():
        raise FileNotFoundError(f"Audio file not found: {input_path}")
    if start is not None and start < 0.0:
        raise ValueError(f"Start time must be non-negative, got {start}.")
    if end is not None and end <= 0.0:
        raise ValueError(f"End time must be positive, got {end}.")
    if start is not None and end is not None and end <= start:
        raise ValueError(f"End time ({end}s) must be greater than start time ({start}s).")

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise RuntimeError("ffmpeg is required for 'vinospeak slow' but was not found on PATH.")

    filter_expr = atempo_filter(speed)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    command = [ffmpeg, "-nostdin", "-y", "-v", "error"]
    if start is not None:
        command.extend(["-ss", f"{start:.6g}"])
    if end is not None:
        command.extend(["-to", f"{end:.6g}"])
    command.extend(["-i", str(input_path), "-filter:a", filter_expr, str(output_path)])

    result = subprocess.run(command, capture_output=True, check=False)
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg failed ({result.returncode}): {detail or 'unknown error'}")
    return output_path
