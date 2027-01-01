import json
import os
import shutil
import struct
import subprocess
import sys
import zlib
from types import ModuleType

import pytest
from conftest import FakeSoundFile
from test_save import FakeSynthesizer

from vino_speak import audiobook
from vino_speak.book import Book, Chapter

BOOK = Book("The Book", (Chapter("One", "First."), Chapter("Two: a/b", "Second.")), "A. Writer")

# Keeps what it was given beside itself and writes its input's size out.
FFMPEG = f"""#!{sys.executable}
import json, pathlib, sys
here = pathlib.Path(__file__).parent
calls = here / "calls.jsonl"
given = sys.stdin.buffer.read() if "pipe:0" in sys.argv else b""
inputs = [sys.argv[n + 1] for n, a in enumerate(sys.argv) if a == "-i"]
marks = next((pathlib.Path(i).read_text() for i in inputs if i.endswith(".txt")), "")
with calls.open("a") as out:
    out.write(json.dumps({{"args": sys.argv[1:], "bytes": len(given), "marks": marks}}) + "\\n")
if (here / "fail").read_text() == ("encode" if given else "mark"):
    sys.exit("line one\\nit broke")
pathlib.Path(sys.argv[-1]).write_bytes(b"M4B")
"""


@pytest.fixture(autouse=True)
def fake_soundfile(monkeypatch):
    FakeSoundFile.opened.clear()
    soundfile = ModuleType("soundfile")
    soundfile.SoundFile = FakeSoundFile
    monkeypatch.setitem(sys.modules, "soundfile", soundfile)


@pytest.fixture
def ffmpeg(tmp_path, monkeypatch):
    folder = tmp_path / "bin"
    folder.mkdir()
    (folder / "fail").write_text("")
    program = folder / "ffmpeg"
    program.write_text(FFMPEG)
    program.chmod(0o755)
    monkeypatch.setenv("PATH", str(folder))
    return folder


@pytest.fixture
def no_ffmpeg(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "nothing"))


def calls(folder):
    return [json.loads(line) for line in (folder / "calls.jsonl").read_text().splitlines()]


def save(to, book=BOOK, synthesizer=None, subtitles_to=None, on_progress=None):
    return audiobook.save_book(
        synthesizer or FakeSynthesizer(),
        book,
        to,
        "af_heart",
        None,
        1.0,
        subtitles_to,
        on_progress,
    )


def names(folder):
    return sorted(path.name for path in folder.iterdir())


def test_an_m4b_is_encoded_then_marked_at_each_chapter(tmp_path, ffmpeg):
    output, progress = tmp_path / "out" / "b.m4b", []
    seconds = save(audiobook.target(output), on_progress=lambda *at: progress.append(at))
    # A second each, and the pause between them
    assert seconds == 3.0
    assert progress == [(1, 2), (2, 2), (2, 2)]
    assert output.read_bytes() == b"M4B" and names(output.parent) == ["b.m4b"]
    encode, mark = calls(ffmpeg)
    assert encode["bytes"] == 3 * 24000 * 2
    assert "START=0\nEND=2000\ntitle=One\n" in mark["marks"]
    assert "START=2000\nEND=3000\ntitle=Two: a/b\n" in mark["marks"]
    assert "artist=A. Writer\n" in mark["marks"] and "attached_pic" not in mark["args"]


def test_a_cover_goes_in_as_a_picture(tmp_path, ffmpeg):
    book = Book("B", BOOK.chapters, cover=b"\x89PNG\r\n\x1a\n")
    save(audiobook.target(tmp_path / "b.m4b"), book)
    assert "attached_pic" in calls(ffmpeg)[1]["args"]


def test_subtitles_of_an_m4b_run_on_through_its_chapters(tmp_path, ffmpeg):
    subtitles = tmp_path / "b.srt"
    save(audiobook.target(tmp_path / "b.m4b"), subtitles_to=subtitles)
    assert "00:00:02,000 --> 00:00:03,000\nSecond." in subtitles.read_text()


@pytest.mark.parametrize("stage", ["encode", "mark"])
def test_an_ffmpeg_failure_leaves_nothing_and_gives_its_reason(tmp_path, ffmpeg, stage):
    (ffmpeg / "fail").write_text(stage)
    out = tmp_path / "out"
    with pytest.raises(RuntimeError, match="it broke"):
        save(audiobook.target(out / "b.m4b"))
    assert names(out) == []


def test_ffmpeg_dying_under_way_is_reported_and_not_waited_for(tmp_path, ffmpeg):
    (ffmpeg / "ffmpeg").write_text("#!/bin/sh\necho no encoder >&2\nexit 1\n")
    book = Book("B", tuple(Chapter(str(n), "Text.") for n in range(40)))
    with pytest.raises(RuntimeError, match="no encoder"):
        save(audiobook.target(tmp_path / "out" / "b.m4b"), book)
    assert names(tmp_path / "out") == []


def test_ctrl_c_in_the_terminal_does_not_reach_ffmpeg(tmp_path, ffmpeg):
    with audiobook._Encoder(tmp_path / "a.m4a") as encoder:
        assert os.getpgid(encoder._process.pid) != os.getpgid(0)


def test_speech_failing_partway_leaves_nothing(tmp_path, ffmpeg):
    out = tmp_path / "out"
    with pytest.raises(RuntimeError, match="synthesis failed"):
        save(audiobook.target(out / "b.m4b"), synthesizer=FakeSynthesizer(fail_on="Second."))
    assert names(out) == []


def test_without_ffmpeg_an_m4b_becomes_a_folder_of_mp3s(tmp_path, no_ffmpeg):
    to = audiobook.target(tmp_path / "book.m4b")
    assert to == audiobook.Target(tmp_path / "book", ".mp3") and to.is_folder
    assert save(to, subtitles_to=tmp_path / "x.vtt") == 2.0
    assert names(to.path) == ["01 One.mp3", "01 One.vtt", "02 Two a b.mp3", "02 Two a b.vtt"]
    assert names(tmp_path) == ["book"]
    first, second = FakeSoundFile.opened
    assert (first.title, first.album, first.artist, first.tracknumber) == (
        "One",
        "The Book",
        "A. Writer",
        "1",
    )
    assert second.tracknumber == "2"


def test_by_chapter_keeps_the_format_asked_for(tmp_path, ffmpeg):
    assert audiobook.target(tmp_path / "b.flac", by_chapter=True).suffix == ".flac"
    with pytest.raises(ValueError, match="holds every chapter"):
        audiobook.target(tmp_path / "b.m4b", by_chapter=True)
    with pytest.raises(ValueError, match="saved as one of"):
        audiobook.target(tmp_path / "b.txt", by_chapter=True)


def test_a_folder_with_something_in_it_is_refused_and_an_empty_one_used(tmp_path, no_ffmpeg):
    folder = tmp_path / "book"
    folder.mkdir()
    save(audiobook.target(tmp_path / "book.m4b"))
    with pytest.raises(ValueError, match="already exists"):
        audiobook.target(tmp_path / "book.m4b")


def test_a_chapter_failing_leaves_no_folder(tmp_path, no_ffmpeg):
    with pytest.raises(RuntimeError, match="synthesis failed"):
        save(
            audiobook.target(tmp_path / "book.m4b"),
            synthesizer=FakeSynthesizer(fail_on="Second."),
        )
    assert names(tmp_path) == []


def test_file_names_sort_and_fit():
    assert audiobook.file_name(3, 120, "A") == "003 A"
    assert audiobook.file_name(1, 2, "../..") == "01"
    assert audiobook.file_name(1, 2, "What?  Yes.") == "01 What Yes"
    assert len(audiobook.file_name(1, 2, "é" * 200).encode()) <= audiobook.MAX_NAME_BYTES + 3


def test_metadata_escapes_what_ffmpeg_reads_as_its_own():
    marks = audiobook.metadata(Book("a=b;c#d\\e", ()), [])
    assert r"title=a\=b\;c\#d\\e" in marks


def one_pixel_png():
    def chunk(kind, data):
        whole = kind + data
        return struct.pack(">I", len(data)) + whole + struct.pack(">I", zlib.crc32(whole))

    header = chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    pixels = chunk(b"IDAT", zlib.compress(b"\0\xff\0\0"))
    return b"\x89PNG\r\n\x1a\n" + header + pixels + chunk(b"IEND", b"")


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs ffmpeg")
def test_the_real_ffmpeg_writes_chapters_players_can_read(tmp_path):
    output = tmp_path / "b.m4b"
    save(audiobook.target(output), Book("A = B; #1", BOOK.chapters, "A. Writer", one_pixel_png()))
    shown = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-of",
            "json",
            "-show_chapters",
            "-show_format",
            "-show_streams",
            str(output),
        ],
        capture_output=True,
        check=True,
    )
    found = json.loads(shown.stdout)
    assert [c["tags"]["title"] for c in found["chapters"]] == ["One", "Two: a/b"]
    assert [float(c["start_time"]) for c in found["chapters"]] == [0.0, 2.0]
    assert found["format"]["tags"]["title"] == "A = B; #1"
    assert any(s["disposition"]["attached_pic"] for s in found["streams"])
