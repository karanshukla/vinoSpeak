import epubs

from vino_speak import book


def test_an_epub_keeps_its_chapters_and_names_the_untitled(tmp_path):
    path = epubs.write(
        tmp_path / "b.epub",
        {"a.xhtml": "<p>For you.</p>", "b.xhtml": "<h1>One</h1>", "c.xhtml": "<p>x</p>"},
    )
    found = book.load(path)
    assert (found.title, found.author) == ("The Book", "A. Writer")
    assert [chapter.title for chapter in found.chapters] == ["Opening", "One", "Chapter 3"]


def test_markdown_is_a_book_named_by_its_title_or_its_file(tmp_path):
    path = tmp_path / "notes.md"
    path.write_text("# Notes\n\n## A\n\nOne.\n\n## B\n\nTwo.\n")
    found = book.load(path)
    assert (found.title, [c.title for c in found.chapters]) == ("Notes", ["A", "B"])
    path.write_text("Just text.")
    found = book.load(path)
    assert (found.title, [c.title for c in found.chapters]) == ("notes", ["Opening"])


def test_translating_a_book_leaves_its_titles():
    found = book.of_text("hello", "Title").translated(str.upper)
    assert found.chapters == (book.Chapter("Title", "HELLO"),)


def test_only_epub_and_markdown_have_chapters(tmp_path):
    names = ("a.epub", "a.EPUB", "a.md", "a.txt")
    assert [book.has_chapters(tmp_path / n) for n in names] == [True, True, True, False]
