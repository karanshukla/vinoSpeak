"""Split text into the chunks that are synthesized one at a time while the
earlier ones play."""

from __future__ import annotations

import re

GERMAN_MONTHS = "Januar|Februar|März|April|Mai|Juni|Juli|August|September|Oktober|November|Dezember"
# The full stop in "24. Dezember" ends no sentence (pinned by
# `test_text.py::test_a_german_date_is_not_cut_and_a_year_still_ends_its_sentence`).
SENTENCE_BREAK = re.compile(rf"(?<=[.!?…])(?!(?<=\d\.)[ \t]+(?:{GERMAN_MONTHS})\b)\s+|\n\s*\n")
# A full stop after an abbreviation or an initial ends no sentence (pinned by
# `test_text.py::test_no_cut_after_an_abbreviation_or_an_initial`,
# `test_text.py::test_a_word_that_ends_like_an_abbreviation_still_ends_its_sentence`).
ABBREVIATION = re.compile(
    r"(?<![^\s(\[\"'“‘])(?:[eE]\.g|[iI]\.e|etc|vs|Dr|Mr|Mrs|Ms|St|No|pp?|[fF]ig|[Nn]r|bzw|[cC]a|d\.\s?h|z\.\s?B|z|(?:[A-Z]\.)*[A-Z])\.\Z"
)
CLAUSE_BREAK = re.compile(r"(?<=[,;:—–])\s+")
MAX_CHUNK_CHARS = 400
# Every synthesis call pays a fixed cost, so no chunk is cut smaller than
# this but the first, which is all the listener waits for.
MIN_CHUNK_CHARS = 100
# A long first sentence is cut at its first clause break past this (pinned by
# `test_text.py::test_a_long_first_sentence_is_cut_after_its_first_clause_past_sixty_chars`,
# `test_text.py::test_a_first_sentence_with_no_late_clause_break_goes_whole`).
FIRST_CHUNK_CHARS = 60
# Symbols that make Kokoro return an empty waveform when they end a
# non-English text (docs/architecture.md, "Symbols at the end"; pinned by
# `test_text.py::test_symbols_kokoro_cant_end_on_are_dropped_outside_english`).
UNSPEAKABLE_END = re.compile(r"[\s<>|/\\#^~_=`\"'«»“”‘’–—…]+\Z")


def _pieces(sentence: str, max_chars: int) -> list[str]:
    """A sentence longer than max_chars, cut after its clauses, and a clause
    still too long cut between words into pieces of about MIN_CHUNK_CHARS.
    Cutting small keeps the first chunk short however long the sentence is;
    chunks() joins the pieces back up to its budget."""
    if len(sentence) <= max_chars:
        return [sentence]
    out: list[str] = []
    for clause in CLAUSE_BREAK.split(sentence):
        if len(clause) <= max_chars:
            out.append(clause)
            continue
        piece = ""
        for word in clause.split(" "):
            while len(word) > max_chars:
                if piece:
                    out.append(piece)
                    piece = ""
                out.append(word[:max_chars])
                word = word[max_chars:]
            if piece and len(piece) + 1 + len(word) > MIN_CHUNK_CHARS:
                out.append(piece)
                piece = word
            else:
                piece = f"{piece} {word}" if piece else word
        if piece:
            out.append(piece)
    return out


def _breaks(text: str) -> list[re.Match[str]]:
    """Each break after a sentence and each blank line, but none after an
    abbreviation."""
    out: list[re.Match[str]] = []
    start = 0
    for match in SENTENCE_BREAK.finditer(text):
        paragraph = match.group().count("\n") > 1
        if not paragraph and ABBREVIATION.search(
            text, max(start, match.start() - 16), match.start()
        ):
            continue
        out.append(match)
        start = match.end()
    return out


def _sentences(text: str) -> list[str]:
    breaks = _breaks(text)
    starts = [0, *(m.end() for m in breaks)]
    ends = [*(m.start() for m in breaks), len(text)]
    return [text[start:end] for start, end in zip(starts, ends, strict=True)]


def sentence_spans(text: str) -> list[tuple[int, int]]:
    """Where each sentence starts and ends in the text, the whitespace around
    it left out (pinned by
    `test_text.py::test_the_spans_hold_each_sentence_without_the_space_around_it`)."""
    breaks = _breaks(text)
    starts = [0, *(m.end() for m in breaks)]
    ends = [*(m.start() for m in breaks), len(text)]
    spans = []
    for start, end in zip(starts, ends, strict=True):
        said = text[start:end]
        if said.strip():
            spans.append((start + len(said) - len(said.lstrip()), start + len(said.rstrip())))
    return spans


def sentence_start(text: str, at: int) -> int:
    """Where the sentence holding character `at` starts (pinned by
    `test_text.py::test_a_sentence_starts_after_the_break_before_it`)."""
    return max((m.end() for m in _breaks(text) if m.end() <= at), default=0)


def _first(sentence: str) -> list[str]:
    """The first sentence cut after its first clause past FIRST_CHUNK_CHARS."""
    cut = CLAUSE_BREAK.search(sentence, FIRST_CHUNK_CHARS)
    if cut is None or cut.end() == len(sentence):
        return [sentence]
    return [sentence[: cut.start()], sentence[cut.end() :]]


def sentences(text: str, max_chars: int = MAX_CHUNK_CHARS) -> list[str]:
    """The text a sentence at a time, its whitespace collapsed, with a
    sentence longer than max_chars cut after its clauses."""
    collapsed = (" ".join(piece.split()) for piece in _sentences(text))
    return [p for s in collapsed if s for p in _pieces(s, max_chars)]


def chunks(text: str, max_chars: int = MAX_CHUNK_CHARS) -> list[str]:
    """The first sentence alone, or its first clause if it is long, so
    speech starts quickly, then chunks that at most double in length
    (docs/architecture.md, "Chunking")."""
    out: list[str] = []
    budget = 0
    pieces = sentences(text, max_chars)
    pieces[:1] = _first(pieces[0]) if pieces else []
    for sentence in pieces:
        joined = len(out[-1]) + 1 + len(sentence) if out else 0
        if out and len(out[-1]) + len(sentence) <= budget and joined <= max_chars:
            out[-1] = f"{out[-1]} {sentence}"
            continue
        if out:
            budget = min(max_chars, max(2 * len(out[-1]), MIN_CHUNK_CHARS))
        out.append(sentence)
    return out


def speakable_end(text: str, language: str) -> str:
    """The text without a trailing run of symbols Kokoro can't end on; English is left as is."""
    return text if language.startswith("en") else UNSPEAKABLE_END.sub("", text)
