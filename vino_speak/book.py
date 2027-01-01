"""A file as chapters, for an audiobook: an EPUB's own, a Markdown file's
headings, and any other text as one chapter."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from . import epub, readable

OPENING = "Opening"


@dataclass(frozen=True)
class Chapter:
    title: str
    text: str
    # How deep in the contents it is: 2 for a chapter listed under a part
    depth: int = 1


@dataclass(frozen=True)
class Book:
    title: str
    chapters: tuple[Chapter, ...]
    author: str | None = None
    # A JPEG or PNG file's bytes
    cover: bytes | None = None

    def translated(self, translate: Callable[[str], str]) -> Book:
        """The same book with its text translated; the titles stay as written."""
        return replace(
            self, chapters=tuple(replace(c, text=translate(c.text)) for c in self.chapters)
        )


def of_text(text: str, title: str) -> Book:
    return Book(title, (Chapter(title, text),))


def _titled(chapters: list[tuple[str | None, str, int]]) -> tuple[Chapter, ...]:
    """Each chapter with something to say, named; text before the first title
    is the opening."""
    said = [(title, text, depth) for title, text, depth in chapters if text.strip()]
    return tuple(
        Chapter(title or (OPENING if n == 1 else f"Chapter {n}"), text, depth)
        for n, (title, text, depth) in enumerate(said, 1)
    )


def has_chapters(path: Path) -> bool:
    """Whether `load` can find chapters in this kind of file."""
    return epub.is_epub(path) or path.suffix.lower() in readable.MARKDOWN_SUFFIXES


def load(path: Path) -> Book:
    """An EPUB or Markdown file with its chapters, or ValueError saying why not."""
    if epub.is_epub(path):
        found = epub.load(path)
        sections = _titled([(c.title, c.text, c.depth) for c in found.chapters])
        return Book(found.title or path.stem, sections, found.author, found.cover)
    title, chapters = readable.markdown_chapters(readable.decoded(path))
    return Book(title or path.stem, _titled([(t, text, 1) for t, text in chapters]))
