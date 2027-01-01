"""A book saved as one .m4b with its chapters marked, through ffmpeg, or as a
folder with an audio file to each chapter, which needs nothing installed."""

from __future__ import annotations

import contextlib
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from . import subtitles
from .book import Book
from .save import Progress, Synthesizes, Tags, check_output, rendered, save_steps
from .script import Step
from .tts import SAMPLE_RATE

SUFFIX = ".m4b"
# What a chapter is saved as when there is no ffmpeg to make the .m4b.
WITHOUT_FFMPEG = ".mp3"
CHAPTER_PAUSE = 1.0
# Mono speech at 24 kHz, as audiobook shops encode it.
AAC_BITRATE = "64k"
# A file name's limit is 255 bytes; this leaves room for the number and suffix.
MAX_NAME_BYTES = 120
NOT_IN_A_NAME = re.compile(r'[\x00-\x1f/\\:*?"<>|]+')
METADATA_SPECIAL = re.compile(r"([=;#\\\n])")


@dataclass(frozen=True)
class Target:
    """Where a book goes: one .m4b file, or a folder of `suffix` files."""

    path: Path
    suffix: str

    @property
    def is_folder(self) -> bool:
        return self.suffix != SUFFIX


def is_audiobook(output: Path) -> bool:
    return output.suffix.lower() == SUFFIX


def target(output: Path, by_chapter: bool = False) -> Target:
    """What `output` comes to, refused before any model loads. Without ffmpeg
    an .m4b becomes a folder (pinned by
    `test_audiobook.py::test_without_ffmpeg_an_m4b_becomes_a_folder_of_mp3s`)."""
    if is_audiobook(output) and by_chapter:
        raise ValueError("An .m4b holds every chapter; for a file each, name another format.")
    if is_audiobook(output) and shutil.which("ffmpeg"):
        return Target(output, SUFFIX)
    suffix = WITHOUT_FFMPEG if is_audiobook(output) else output.suffix
    check_output(output.with_suffix(suffix))
    folder = output.with_suffix("")
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        raise ValueError(f"{folder} already exists; the chapters need a folder of their own.")
    return Target(folder, suffix)


def file_name(number: int, count: int, title: str) -> str:
    """`01 The title`, padded so the files sort in order."""
    clean = " ".join(NOT_IN_A_NAME.sub(" ", title).split())
    short = clean.encode()[:MAX_NAME_BYTES].decode(errors="ignore").rstrip(" .")
    return f"{number:0{max(2, len(str(count)))}} {short}".rstrip()


def _escaped(text: str) -> str:
    return METADATA_SPECIAL.sub(r"\\\1", text)


def metadata(book: Book, ends: list[float]) -> str:
    """The book's tags and chapter marks as ffmpeg reads them."""
    lines = [";FFMETADATA1", f"title={_escaped(book.title)}", f"album={_escaped(book.title)}"]
    if book.author:
        lines.append(f"artist={_escaped(book.author)}")
    lines.append("genre=Audiobook")
    for chapter, start, end in zip(book.chapters, [0.0, *ends], ends, strict=False):
        lines += [
            "[CHAPTER]",
            "TIMEBASE=1/1000",
            f"START={round(start * 1000)}",
            f"END={round(end * 1000)}",
            f"title={_escaped(chapter.title)}",
        ]
    return "\n".join(lines) + "\n"


def _said(errors: IO[bytes]) -> str:
    errors.seek(0)
    lines = errors.read().decode(errors="replace").strip().splitlines()
    return lines[-1] if lines else "no reason given"


class _Encoder:
    """ffmpeg encoding the speech written to it into `output`."""

    def __init__(self, output: Path) -> None:
        raw = ["-f", "s16le", "-ar", str(SAMPLE_RATE), "-ac", "1", "-i", "pipe:0"]
        encoded = ["-c:a", "aac", "-b:a", AAC_BITRATE, "-f", "ipod", str(output)]
        command = ["ffmpeg", "-v", "error", *raw, *encoded]
        self._errors: IO[bytes] = tempfile.TemporaryFile()  # noqa: SIM115
        self._process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=self._errors,
            # Ctrl-C is for vinospeak to act on, and then stop ffmpeg (pinned by
            # `test_audiobook.py::test_ctrl_c_in_the_terminal_does_not_reach_ffmpeg`).
            start_new_session=True,
        )

    def __enter__(self) -> _Encoder:
        return self

    def __exit__(self, *_: object) -> None:
        if self._process.poll() is None:
            self._process.kill()
            self._process.wait()
        if self._process.stdin is not None and not self._process.stdin.closed:
            with contextlib.suppress(BrokenPipeError):
                self._process.stdin.close()
        self._errors.close()

    def write(self, samples: object) -> None:
        import numpy as np

        pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()  # type: ignore[call-overload]
        try:
            self._stdin().write(pcm)
        except BrokenPipeError:
            self._process.wait()
            raise RuntimeError(f"ffmpeg stopped: {_said(self._errors)}") from None

    def finish(self) -> None:
        with contextlib.suppress(BrokenPipeError):
            self._stdin().close()
        if self._process.wait():
            raise RuntimeError(f"ffmpeg failed: {_said(self._errors)}")

    def _stdin(self) -> IO[bytes]:
        stdin = self._process.stdin
        if stdin is None:
            raise RuntimeError("ffmpeg has no input.")
        return stdin


def _marked(speech: Path, book: Book, ends: list[float], work: Path) -> Path:
    """The encoded speech copied with its chapters, tags and cover."""
    marks, output = work / "metadata.txt", work / f"marked{SUFFIX}"
    marks.write_text(metadata(book, ends), encoding="utf-8")
    inputs = ["-i", str(speech), "-f", "ffmetadata", "-i", str(marks)]
    maps = ["-map", "0:a", "-map_metadata", "1", "-map_chapters", "1"]
    if book.cover is not None:
        cover = work / "cover"
        cover.write_bytes(book.cover)
        inputs += ["-i", str(cover)]
        maps += ["-map", "2:v", "-disposition:v:0", "attached_pic"]
    command = ["ffmpeg", "-nostdin", "-v", "error", *inputs, *maps, "-c", "copy"]
    done = subprocess.run(
        [*command, "-movflags", "+faststart", "-f", "ipod", str(output)],
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
    )
    if done.returncode:
        reason = (done.stderr.strip().splitlines() or ["no reason given"])[-1]
        raise RuntimeError(f"ffmpeg couldn't add the chapters: {reason}")
    return output


Steps = list[list[Step]]
OnStep = Callable[[], None]


def _save_m4b(
    synthesizer: Synthesizes,
    book: Book,
    planned: Steps,
    output: Path,
    work: Path,
    subtitles_to: Path | None,
    on_step: OnStep,
) -> float:
    at, ends, cues = 0.0, [], []
    speech = work / "speech.m4a"
    with _Encoder(speech) as encoder:
        for n, steps in enumerate(planned, 1):
            if n < len(planned):
                last = steps[-1]
                steps = [*steps, Step("", last.voice, last.language, last.speed, CHAPTER_PAUSE)]
            at, said = rendered(synthesizer, steps, encoder.write, at, on_step)
            ends.append(at)
            cues += said
        encoder.finish()
    _marked(speech, book, ends, work).replace(output)
    if subtitles_to is not None:
        subtitles.write(subtitles_to, cues)
    return at


def _save_folder(
    synthesizer: Synthesizes,
    book: Book,
    planned: Steps,
    to: Target,
    work: Path,
    subtitles_to: Path | None,
    on_step: OnStep,
) -> float:
    chapters = work / "chapters"
    chapters.mkdir()
    seconds = 0.0
    for n, (chapter, steps) in enumerate(zip(book.chapters, planned, strict=True), 1):
        name = file_name(n, len(planned), chapter.title)
        beside = None if subtitles_to is None else chapters / f"{name}{subtitles_to.suffix}"
        tags = Tags(chapter.title, book.title, book.author, n)
        seconds += save_steps(
            synthesizer, steps, chapters / f"{name}{to.suffix}", beside, on_step, tags
        )
    chapters.replace(to.path)
    return seconds


def save_book(
    synthesizer: Synthesizes,
    book: Book,
    to: Target,
    voice: str,
    language: str | None,
    speed: float,
    subtitles_to: Path | None = None,
    on_progress: Progress | None = None,
) -> float:
    """Synthesize the book into `to` and return its length in seconds. Nothing
    appears there until it is whole. In a folder each chapter gets subtitles
    of its own, in the format `subtitles_to` names."""
    if subtitles_to is not None:
        subtitles.check_suffix(subtitles_to)
    by_sentence = subtitles_to is not None
    planned = [
        synthesizer.plan(chapter.text, voice, language, speed, by_sentence=by_sentence)
        for chapter in book.chapters
    ]
    total, done = sum(map(len, planned)), 0

    def on_step() -> None:
        nonlocal done
        done = min(done + 1, total)
        if on_progress is not None:
            on_progress(done, total)

    to.path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{to.path.name[:40]}-", dir=to.path.parent) as work:
        if to.is_folder:
            return _save_folder(synthesizer, book, planned, to, Path(work), subtitles_to, on_step)
        return _save_m4b(synthesizer, book, planned, to.path, Path(work), subtitles_to, on_step)
