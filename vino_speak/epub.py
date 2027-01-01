"""An EPUB read as chapters, with zipfile and html.parser: the pages in
reading order, cut where the table of contents points. html.parser takes the
package's XML too and expands no entities, so a hostile file has none to use."""

from __future__ import annotations

import posixpath
import re
import zipfile
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

from .readable import SENTENCE_END, document

SUFFIX = ".epub"
CONTAINER = "META-INF/container.xml"
ENCRYPTION = "META-INF/encryption.xml"
# Read limits (pinned by
# `test_epub.py::test_a_page_at_the_cap_is_read_and_one_byte_over_is_refused`,
# `test_epub.py::test_pages_adding_up_to_the_total_are_read_and_one_byte_over_is_refused`).
MAX_PART_BYTES = 64 << 20
MAX_TOTAL_BYTES = 256 << 20
# Parts and their chapters, not each chapter's sections (pinned by
# `test_epub.py::test_contents_two_deep_are_chapters_and_a_third_level_is_not`).
CONTENTS_DEPTH = 2

HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
# Anything else, such as `<em>`, is part of the line it is in.
# fmt: off
BLOCKS = HEADINGS | {
    "address", "article", "aside", "blockquote", "body", "caption", "dd", "div", "dl", "dt",
    "figcaption", "figure", "footer", "header", "hr", "li", "main", "nav", "ol", "p", "pre",
    "section", "table", "tr", "ul",
}
# fmt: on
CELLS = frozenset({"td", "th"})
# Fewer lines than this linking to chapters are prose that mentions them
# (pinned by `test_epub.py::test_a_printed_contents_list_is_not_read_and_two_links_are`).
PRINTED_CONTENTS_LINES = 3
# Ruby's reading aids repeat the word they sit over.
UNSPOKEN = frozenset({"head", "script", "style", "svg", "math", "rt", "rp"})
# A note's number in the text, and a printed page's.
MARKERS = frozenset({"noteref", "doc-noteref", "pagebreak", "doc-pagebreak"})
PICTURES = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")
XML_ENCODING = re.compile(rb"\A<\?xml[^>]*encoding=[\"']([A-Za-z0-9._-]+)[\"']")


@dataclass(frozen=True)
class Section:
    title: str | None
    text: str
    # 1 for the contents' top level, 2 for an entry under one
    depth: int = 1


@dataclass(frozen=True)
class Epub:
    title: str | None
    author: str | None
    cover: bytes | None
    chapters: list[Section]


def _local(name: str) -> str:
    """A name without its namespace prefix: `dc:title` is `title`."""
    return name.rpartition(":")[2]


def _spaced(text: str) -> str:
    return " ".join(text.split())


@dataclass
class _Element:
    name: str
    attributes: dict[str, str]
    parent: _Element | None
    pieces: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return _spaced("".join(self.pieces))

    def get(self, attribute: str) -> str:
        return self.attributes.get(attribute, "")

    def ancestors(self, name: str) -> list[_Element]:
        found, above = [], self.parent
        while above is not None:
            if above.name == name:
                found.append(above)
            above = above.parent
        return found


class _Elements(HTMLParser):
    """Every element of a small XML file, in order."""

    def __init__(self) -> None:
        super().__init__()
        self.found: list[_Element] = []
        self._open: list[_Element] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {_local(name): value or "" for name, value in attrs}
        element = _Element(_local(tag), attributes, self._open[-1] if self._open else None)
        self.found.append(element)
        self._open.append(element)

    def handle_endtag(self, tag: str) -> None:
        for n in range(len(self._open) - 1, -1, -1):
            if self._open[n].name == _local(tag):
                del self._open[n:]
                return

    def handle_data(self, data: str) -> None:
        for element in self._open:
            element.pieces.append(data)


class _Page(HTMLParser):
    """A page's text, a line to each block or table row, and the line each id
    is on."""

    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []
        self.heading_lines: set[int] = set()
        self.links: dict[int, list[str]] = {}
        self.ids: dict[str, int] = {}
        self.heading: str | None = None
        self._line: list[str] = []
        self._skipping: str | None = None
        self._nested = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._skipping is not None:
            self._nested += tag == self._skipping
            return
        attributes = dict(attrs)
        if tag in BLOCKS:
            self.end_line()
        if name := attributes.get("id") or (tag == "a" and attributes.get("name")):
            self.ids.setdefault(str(name), len(self.lines))
        kinds = f"{attributes.get('epub:type') or ''} {attributes.get('role') or ''}".split()
        if tag in UNSPOKEN or not MARKERS.isdisjoint(kinds):
            self._skipping, self._nested = tag, 1
        elif tag == "br":
            self._line.append(" ")
        elif tag == "a" and attributes.get("href"):
            self.links.setdefault(len(self.lines), []).append(str(attributes["href"]))
        elif tag in CELLS and (before := _spaced("".join(self._line))):
            self._line.append(" " if SENTENCE_END.search(before) else ", ")

    def handle_endtag(self, tag: str) -> None:
        if self._skipping is not None:
            self._nested -= tag == self._skipping
            if self._nested == 0:
                self._skipping = None
            return
        if tag in HEADINGS and (heading := _spaced("".join(self._line))):
            self.heading = self.heading or heading
            self.heading_lines.add(len(self.lines))
        if tag in BLOCKS:
            self.end_line()

    def handle_data(self, data: str) -> None:
        if self._skipping is None:
            self._line.append(data)

    def end_line(self) -> None:
        line = _spaced("".join(self._line))
        if any(c.isalnum() for c in line):
            self.lines.append(line)
        self._line.clear()

    def line_of(self, fragment: str) -> int | None:
        return self.ids.get(fragment) if fragment else 0

    def drop_lists(self, listed: set[int]) -> None:
        """Blank each run of `listed` lines long enough to be a contents list,
        with the heading over it. The lines stay, so the ids hold."""
        for first in sorted(n for n in listed if n - 1 not in listed):
            last = first
            while last + 1 in listed:
                last += 1
            if last - first + 1 < PRINTED_CONTENTS_LINES:
                continue
            if first - 1 in self.heading_lines:
                first -= 1
            self.lines[first : last + 1] = [""] * (last + 1 - first)


def _decoded(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    declared = XML_ENCODING.match(data)
    try:
        return data.decode(declared.group(1).decode() if declared else "utf-8-sig", "replace")
    except LookupError:
        return data.decode("utf-8-sig", "replace")


class _Archive:
    """The EPUB's files, read up to the limits whatever their headers claim."""

    def __init__(self, archive: zipfile.ZipFile, name: str) -> None:
        self._archive = archive
        self._names = frozenset(archive.namelist())
        self._name = name
        self._left = MAX_TOTAL_BYTES

    def __contains__(self, part: str) -> bool:
        return part in self._names

    def read(self, part: str) -> bytes:
        if part not in self._names:
            raise ValueError(f"{self._name} has no {part}.")
        cap = min(MAX_PART_BYTES, self._left)
        with self._archive.open(part) as handle:
            data = handle.read(cap + 1)
        if len(data) > cap:
            raise ValueError(f"{self._name} is too large to read.")
        self._left -= len(data)
        return data

    def elements(self, part: str) -> list[_Element]:
        parser = _Elements()
        parser.feed(_decoded(self.read(part)))
        parser.close()
        return parser.found

    def page(self, part: str) -> _Page:
        page = _Page()
        page.feed(_decoded(self.read(part)))
        page.close()
        page.end_line()
        return page


def _target(base: str, href: str) -> tuple[str, str]:
    """The file and the id in it that a link in `base` leads to."""
    path, _, fragment = href.partition("#")
    joined = posixpath.join(posixpath.dirname(base), unquote(path)) if path else base
    return posixpath.normpath(joined), unquote(fragment)


@dataclass(frozen=True)
class _Entry:
    title: str
    page: str
    fragment: str
    depth: int


def _navigation(elements: list[_Element], base: str) -> list[_Entry]:
    """EPUB 3's contents: the links in `<nav epub:type="toc">`."""
    return [
        _Entry(link.text, *_target(base, link.get("href")), len(link.ancestors("ol")))
        for link in elements
        if link.name == "a"
        and link.get("href")
        and any("toc" in nav.get("type").split() for nav in link.ancestors("nav"))
    ]


def _ncx(elements: list[_Element], base: str) -> list[_Entry]:
    """EPUB 2's contents: toc.ncx's navPoints, each a label and a link."""
    titles: dict[int, str] = {}
    entries = []
    for element in elements:
        points = element.ancestors("navpoint")
        if not points:
            continue
        if element.name == "text":
            titles.setdefault(id(points[0]), element.text)
        elif element.name == "content" and element.get("src"):
            title = titles.get(id(points[0]), "")
            entries.append(_Entry(title, *_target(base, element.get("src")), len(points)))
    return entries


class _Package:
    """The .opf file: what the book is called and which files make it up."""

    def __init__(self, archive: _Archive, path: str) -> None:
        self._elements = archive.elements(path)
        self._archive = archive
        self._path = path
        self._items = {e.get("id"): e for e in self._elements if e.name == "item"}

    def _file(self, item: _Element) -> str:
        return _target(self._path, item.get("href"))[0]

    def _named(self, name: str) -> list[str]:
        return [e.text for e in self._elements if e.name == name and e.text]

    def _with_property(self, name: str) -> _Element | None:
        items = self._items.values()
        return next((i for i in items if name in i.get("properties").split()), None)

    @property
    def title(self) -> str | None:
        return next(iter(self._named("title")), None)

    @property
    def author(self) -> str | None:
        return ", ".join(self._named("creator")) or None

    def pages(self) -> list[str]:
        """The pages in reading order, but for EPUB 3's contents page."""
        navigation = self._with_property("nav")
        contents = None if navigation is None else self._file(navigation)
        order = [
            self._items.get(e.get("idref"))
            for e in self._elements
            if e.name == "itemref" and e.get("linear") != "no"
        ]
        files = [self._file(item) for item in order if item is not None]
        return [f for f in dict.fromkeys(files) if f in self._archive and f != contents]

    def contents(self) -> list[_Entry]:
        if navigation := self._with_property("nav"):
            path = self._file(navigation)
            if path in self._archive and (found := _navigation(self._archive.elements(path), path)):
                return found
        ncx = "application/x-dtbncx+xml"
        for item in self._items.values():
            if item.get("media-type") == ncx and self._file(item) in self._archive:
                return _ncx(self._archive.elements(self._file(item)), self._file(item))
        return []

    def cover(self) -> bytes | None:
        named = [e.get("content") for e in self._elements if e.get("name") == "cover"]
        item = self._with_property("cover-image") or self._items.get(next(iter(named), ""))
        if item is None or self._file(item) not in self._archive:
            return None
        picture = self._archive.read(self._file(item))
        return picture if picture.startswith(PICTURES) else None


def _drop_printed_contents(pages: dict[str, _Page], contents: list[_Entry]) -> None:
    """A printed list often links to another id on the chapter's first line
    than the contents do, so links are compared by the line they lead to."""

    def line(page: str, fragment: str) -> tuple[str, int] | None:
        n = pages[page].line_of(fragment) if page in pages else None
        return None if n is None else (page, n)

    chapters = {line(entry.page, entry.fragment) for entry in contents} - {None}
    for name, page in pages.items():
        page.drop_lists(
            {
                n
                for n, links in page.links.items()
                if n < len(page.lines)
                and any(line(*_target(name, link)) in chapters for link in links)
            }
        )


def _cut(pages: dict[str, _Page], contents: list[_Entry]) -> list[Section]:
    """The pages' lines as one run, cut at each place the contents point to.
    A page the contents don't name carries on the chapter before it (pinned by
    `test_epub.py::test_a_chapter_split_over_files_is_one_and_two_in_a_file_are_two`).
    With nothing pointed to, each page is a chapter."""
    _drop_printed_contents(pages, contents)
    lines: list[str] = []
    starts: dict[str, int] = {}
    for name, page in pages.items():
        starts[name] = len(lines)
        lines += page.lines
    cuts: dict[int, tuple[str | None, int]] = {
        starts[entry.page] + pages[entry.page].ids.get(entry.fragment, 0): (
            entry.title,
            entry.depth,
        )
        for entry in contents
        if entry.page in pages and entry.depth <= CONTENTS_DEPTH
    }
    if not cuts:
        cuts = {starts[name]: (page.heading, 1) for name, page in pages.items() if page.lines}
    opening = [page.heading for name, page in pages.items() if starts[name] < min(cuts, default=0)]
    cuts.setdefault(0, (next(filter(None, opening), None), 1))
    cut_at = sorted(cuts)
    return [
        Section(title, document("\n\n".join(filter(None, lines[start:end]))), depth)
        for start, end in zip(cut_at, [*cut_at[1:], len(lines)], strict=True)
        for title, depth in [cuts[start]]
    ]


def is_epub(path: Path) -> bool:
    return path.suffix.lower() == SUFFIX


def _refuse_protected(archive: _Archive, pages: list[str], name: str) -> None:
    """Shops lock the pages; a book with only its fonts scrambled reads fine
    (pinned by `test_epub.py::test_locked_pages_are_refused_and_scrambled_fonts_are_not`)."""
    if ENCRYPTION not in archive:
        return
    locked = {unquote(e.get("uri")) for e in archive.elements(ENCRYPTION)}
    if not locked.isdisjoint(pages):
        raise ValueError(f"{name} is copy-protected (DRM), so it can't be read.")


def load(path: Path) -> Epub:
    name = path.name
    try:
        with zipfile.ZipFile(path) as opened:
            archive = _Archive(opened, name)
            roots = [e for e in archive.elements(CONTAINER) if e.name == "rootfile"]
            if not roots:
                raise ValueError(f"{name} is not an EPUB: it names no package file.")
            package = _Package(archive, unquote(roots[0].get("full-path")))
            files = package.pages()
            _refuse_protected(archive, files, name)
            pages = {file: archive.page(file) for file in files}
            chapters = _cut(pages, package.contents())
            if not any(c.text.strip() for c in chapters):
                raise ValueError(f"{name} has no text to read.")
            return Epub(package.title, package.author, package.cover(), chapters)
    except (zipfile.BadZipFile, EOFError, NotImplementedError, RuntimeError) as error:
        raise ValueError(f"{name} is not an EPUB this can read: {error}") from None


def read(path: Path) -> str:
    """The whole book's text for speaking."""
    return "\n\n".join(c.text for c in load(path).chapters if c.text.strip())
