import zipfile

import epubs
import pytest
from epubs import entry

from vino_speak import epub

PNG = b"\x89PNG\r\n\x1a\n picture"


def chapters(path):
    return [(c.title, c.text) for c in epub.load(path).chapters]


def test_pages_are_read_in_order_with_the_contents_titles(tmp_path):
    path = epubs.write(
        tmp_path / "b.epub",
        {"a.xhtml": "<h1>One</h1><p>First.</p>", "b.xhtml": "<p>Second.</p>"},
        entry("a.xhtml", "Chapter One") + entry("b.xhtml", "Chapter Two"),
    )
    found = epub.load(path)
    assert (found.title, found.author, found.cover) == ("The Book", "A. Writer", None)
    assert [title for title, _ in chapters(path)] == ["Chapter One", "Chapter Two"]
    assert "One" in found.chapters[0].text and "First." in found.chapters[0].text
    assert found.chapters[1].text.strip() == "Second."
    assert "Contents" not in epub.read(path)


def test_a_chapter_split_over_files_is_one_and_two_in_a_file_are_two(tmp_path):
    path = epubs.write(
        tmp_path / "b.epub",
        {
            "a.xhtml": "<p>Begins.</p>",
            "a2.xhtml": "<p>Goes on.</p>",
            "b.xhtml": '<h2 id="x">Two</h2><p>Second.</p><h2 id="y">Three</h2><p>Third.</p>',
        },
        entry("a.xhtml", "One") + entry("b.xhtml#x", "Two") + entry("b.xhtml#y", "Three"),
    )
    found = dict(chapters(path))
    assert list(found) == ["One", "Two", "Three"]
    assert "Begins." in found["One"] and "Goes on." in found["One"]
    assert "Second." in found["Two"] and "Third." not in found["Two"]
    assert "Third." in found["Three"]


def test_contents_two_deep_are_chapters_and_a_third_level_is_not(tmp_path):
    inner = entry("b.xhtml", "Chapter", entry("c.xhtml", "Section"))
    pages = {f"{n}.xhtml": f"<p>Text {n}.</p>" for n in "abc"}
    path = epubs.write(tmp_path / "b.epub", pages, entry("a.xhtml", "Part", inner))
    assert [(c.title, c.depth) for c in epub.load(path).chapters] == [("Part", 1), ("Chapter", 2)]


def test_an_epub_2_is_cut_by_its_ncx(tmp_path):
    def point(title, src, inner=""):
        return (
            f"<navPoint><navLabel><text>{title}</text></navLabel>"
            f'<content src="{src}"/>{inner}</navPoint>'
        )

    deep = point("Chapter", "b.xhtml", point("Section", "c.xhtml"))
    pages = {f"{n}.xhtml": f"<p>Text {n}.</p>" for n in "abc"}
    path = epubs.write(tmp_path / "b.epub", pages, ncx=point("Part", "a.xhtml", deep))
    assert [title for title, _ in chapters(path)] == ["Part", "Chapter"]


def test_without_contents_each_page_is_a_chapter_named_by_its_heading(tmp_path):
    pages = {"a.xhtml": "<h1>One</h1><p>x</p>", "b.xhtml": "<img/>", "c.xhtml": "<p>y</p>"}
    path = epubs.write(tmp_path / "b.epub", pages)
    assert [title for title, _ in chapters(path)] == ["One", None]


@pytest.mark.parametrize(
    ("front", "title"), [("<p>For you.</p>", None), ("<h1>Dedication</h1><p>x</p>", "Dedication")]
)
def test_text_before_the_first_contents_entry_is_kept_named_by_its_heading(tmp_path, front, title):
    pages = {"front.xhtml": front, "a.xhtml": "<p>x</p>"}
    path = epubs.write(tmp_path / "b.epub", pages, entry("a.xhtml", "One"))
    assert [name for name, _ in chapters(path)] == [title, "One"]


def test_only_the_prose_of_a_page_is_read(tmp_path):
    body = (
        "<script>var a = 1;</script><p>It <em>rai</em>ned&#160;&amp; poured"
        '<a epub:type="noteref" href="#n">12</a>.<br/>All day.</p>'
        '<span epub:type="pagebreak">77</span><ruby>word<rt>reading</rt></ruby>'
    )
    path = epubs.write(tmp_path / "b.epub", {"a.xhtml": body})
    text = epub.read(path)
    assert "It rained & poured. All day." in text
    assert not any(unread in text for unread in ("var", "12", "77", "reading", "Head"))


def rows(*links):
    cells = "".join(f'<tr><td><a href="{link}">I.</a></td><td>Name</td></tr>' for link in links)
    return f'<p>Kept.</p><h2 id="toc">Printed</h2><table>{cells}</table><p id="after">After.</p>'


def test_a_printed_contents_list_is_not_read_and_two_links_are(tmp_path):
    names = [f"{n}.xhtml" for n in "abc"]
    contents = "".join(entry(name, name) for name in names)

    def opening(*links):
        pages = {"front.xhtml": rows(*links)} | {name: "<p>x</p>" for name in names}
        return chapters(epubs.write(tmp_path / "b.epub", pages, contents))[0][1]

    assert opening(*names).split() == ["Kept.", "After."]
    assert "Printed" in opening(*names[:2]) and "I. Name." in opening(*names[:2])


def test_a_contents_list_linking_beside_the_headings_is_not_read(tmp_path):
    names = [f"{n}.xhtml" for n in "abc"]
    chapter = '<h1 id="toc-id"><a id="printed-id"></a>One</h1><p>x</p>'
    pages = {"front.xhtml": rows(*(f"{name}#printed-id" for name in names))}
    path = epubs.write(
        tmp_path / "b.epub",
        pages | {name: chapter for name in names},
        "".join(entry(f"{name}#toc-id", name) for name in names),
    )
    assert chapters(path)[0][1].split() == ["Kept.", "After."]


def test_notes_linking_back_into_chapters_are_read(tmp_path):
    notes = "".join(f'<p><a href="a.xhtml#r{n}">{n}</a> A note.</p>' for n in range(5))
    pages = {"a.xhtml": "<p>x</p>", "notes.xhtml": notes}
    path = epubs.write(tmp_path / "b.epub", pages, entry("a.xhtml", "One"))
    assert epub.read(path).count("A note.") == 5


def test_a_table_row_is_a_line_and_a_row_of_stars_is_nothing(tmp_path):
    body = "<table><tr><th>Name</th><td>12</td></tr></table><p>* * *</p><p>“Yes!”</p>"
    path = epubs.write(tmp_path / "b.epub", {"a.xhtml": body})
    assert epub.read(path).split("\n\n") == ["Name, 12.", "“Yes!”"]


def test_a_link_with_spaces_and_dots_finds_its_page(tmp_path):
    path = epubs.write(
        tmp_path / "b.epub",
        {"a%20b.xhtml": "<p>Here.</p>"},
        entry("../OEBPS/a%20b.xhtml", "Spaced"),
    )
    assert [title for title, _ in chapters(path)] == ["Spaced"]


@pytest.mark.parametrize(
    ("items", "metadata"),
    [
        ('<item id="c" href="c.png" properties="cover-image"/>', None),
        ('<item id="c" href="c.png"/>', '<meta name="cover" content="c"/>'),
    ],
)
def test_the_cover_is_found_both_ways_epubs_name_it(tmp_path, items, metadata):
    extra = {"OEBPS/c.png": PNG}
    path = epubs.write(
        tmp_path / "b.epub", {"a.xhtml": "<p>x</p>"}, items=items, metadata=metadata, extra=extra
    )
    assert epub.load(path).cover == PNG


def test_a_cover_that_is_no_jpeg_or_png_is_left_out(tmp_path):
    items = '<item id="c" href="c.svg" properties="cover-image"/>'
    extra = {"OEBPS/c.svg": b"<svg/>"}
    path = epubs.write(tmp_path / "b.epub", {"a.xhtml": "<p>x</p>"}, items=items, extra=extra)
    assert epub.load(path).cover is None


def encryption(uri):
    return {
        "META-INF/encryption.xml": "<encryption><enc:EncryptedData><enc:CipherData>"
        f'<enc:CipherReference URI="{uri}"/></enc:CipherData></enc:EncryptedData></encryption>'
    }


def test_locked_pages_are_refused_and_scrambled_fonts_are_not(tmp_path):
    pages = {"a.xhtml": "<p>Text.</p>"}
    fonts = epubs.write(tmp_path / "f.epub", pages, extra=encryption("OEBPS/f.otf"))
    assert "Text." in epub.read(fonts)
    locked = epubs.write(tmp_path / "l.epub", pages, extra=encryption("OEBPS/a.xhtml"))
    with pytest.raises(ValueError, match="copy-protected"):
        epub.load(locked)


def test_a_page_at_the_cap_is_read_and_one_byte_over_is_refused(tmp_path, monkeypatch):
    path = epubs.write(tmp_path / "b.epub", {"a.xhtml": f"<p>{'word ' * 400}</p>"})
    with zipfile.ZipFile(path) as book:
        size = book.getinfo("OEBPS/a.xhtml").file_size
    monkeypatch.setattr(epub, "MAX_PART_BYTES", size)
    assert "word" in epub.read(path)
    monkeypatch.setattr(epub, "MAX_PART_BYTES", size - 1)
    with pytest.raises(ValueError, match="too large"):
        epub.load(path)


def test_pages_adding_up_to_the_total_are_read_and_one_byte_over_is_refused(tmp_path, monkeypatch):
    path = epubs.write(tmp_path / "b.epub", {"a.xhtml": "<p>a</p>", "b.xhtml": "<p>b</p>"})
    with zipfile.ZipFile(path) as book:
        size = sum(part.file_size for part in book.infolist())
    monkeypatch.setattr(epub, "MAX_TOTAL_BYTES", size)
    assert len(chapters(path)) == 2
    monkeypatch.setattr(epub, "MAX_TOTAL_BYTES", size - 1)
    with pytest.raises(ValueError, match="too large"):
        epub.load(path)


def test_what_is_no_epub_is_refused_by_name(tmp_path):
    text = tmp_path / "text.epub"
    text.write_text("not a zip")
    with pytest.raises(ValueError, match=r"text\.epub is not an EPUB"):
        epub.load(text)
    empty = tmp_path / "empty.epub"
    with zipfile.ZipFile(empty, "w") as book:
        book.writestr("other", "x")
    with pytest.raises(ValueError, match=r"has no META-INF/container\.xml"):
        epub.load(empty)
    with zipfile.ZipFile(empty, "w") as book:
        book.writestr("META-INF/container.xml", "<container/>")
    with pytest.raises(ValueError, match="names no package file"):
        epub.load(empty)
    pictures = epubs.write(tmp_path / "pictures.epub", {"a.xhtml": "<img/>"})
    with pytest.raises(ValueError, match="no text to read"):
        epub.load(pictures)


@pytest.mark.parametrize(
    "data",
    [
        "<p>né</p>".encode("utf-16"),
        b'<?xml version="1.0" encoding="iso-8859-1"?><p>n\xe9</p>',
        '<?xml version="1.0" encoding="made-up"?><p>né</p>'.encode(),
    ],
)
def test_a_page_is_decoded_as_it_declares(tmp_path, data):
    path = epubs.write(tmp_path / "b.epub", {"a.xhtml": ""}, extra=None)
    with zipfile.ZipFile(path) as book:
        parts = {name: book.read(name) for name in book.namelist()}
    with zipfile.ZipFile(path, "w") as book:
        for name, part in (parts | {"OEBPS/a.xhtml": data}).items():
            book.writestr(name, part)
    assert "né" in epub.read(path)
