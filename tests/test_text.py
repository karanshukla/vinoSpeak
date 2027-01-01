import pytest

from vino_speak.text import (
    MAX_CHUNK_CHARS,
    chunks,
    sentence_spans,
    sentence_start,
    sentences,
    speakable_end,
)

SENTENCE = "This sentence is here to be about one hundred characters long so the chunk sizes are easy to read."


def test_the_first_sentence_goes_alone_then_chunks_double():
    text = " ".join([SENTENCE] * 7)
    assert [len(c) // len(SENTENCE) for c in chunks(text, max_chars=1000)] == [1, 2, 4]


def test_chunks_never_pass_the_cap():
    text = " ".join([SENTENCE] * 30)
    assert all(len(c) <= MAX_CHUNK_CHARS for c in chunks(text))
    assert " ".join(chunks(text)) == text


def test_short_sentences_are_merged_after_the_first():
    assert chunks("Hi. Yes. No. Maybe so.") == ["Hi.", "Yes. No. Maybe so."]


def test_paragraph_breaks_split_and_whitespace_collapses():
    assert chunks("  A title\n\nThen   the\nbody  ") == ["A title", "Then the body"]


def test_text_without_punctuation_is_one_chunk():
    assert chunks("no punctuation at all here") == ["no punctuation at all here"]


def test_blank_text_has_no_chunks():
    assert chunks(" \n\n ") == []


CLAUSE = "and then it went on past the last clause without stopping"


def test_a_sentence_too_long_for_a_chunk_is_cut_after_its_clauses():
    text = ", ".join([CLAUSE] * 20) + "."
    out = chunks(text)
    assert len(out) > 1
    assert len(out[0]) < 2 * len(CLAUSE), "the first chunk should be about one clause"
    assert all(len(c) <= MAX_CHUNK_CHARS for c in out)
    assert " ".join(out) == text


def test_a_long_run_without_punctuation_is_cut_between_words():
    text = " ".join(["word"] * 500)
    out = chunks(text)
    assert len(out[0]) <= 100
    assert all(len(c) <= MAX_CHUNK_CHARS for c in out)
    assert " ".join(out) == text


def test_a_word_longer_than_a_chunk_is_cut():
    text = "x" * 1000
    out = chunks(text)
    assert all(len(c) <= MAX_CHUNK_CHARS for c in out)
    assert "".join(out) == text


def test_a_word_too_long_for_a_chunk_ends_the_piece_before_it():
    long_word = "x" * (MAX_CHUNK_CHARS + 5)
    assert chunks(f"short {long_word} tail") == [
        "short",
        "x" * MAX_CHUNK_CHARS,
        "xxxxx tail",
    ]


def test_no_cut_after_an_abbreviation_or_an_initial():
    text = "Cache it, e.g. here. Dr. Okafor and J. R. Smith came. The U.S. grew. See fig. 3 vs. 4."
    assert chunks(text) == [
        "Cache it, e.g. here.",
        "Dr. Okafor and J. R. Smith came. The U.S. grew. See fig. 3 vs. 4.",
    ]


def test_a_sentence_starts_after_the_break_before_it():
    text = "One here. Dr. Two is long.\n\nThree."
    two = text.index("Dr.")
    three = text.index("Three")
    assert [sentence_start(text, at) for at in (0, two - 1, two, text.index("long"))] == [
        0,
        0,
        two,
        two,
    ]
    assert sentence_start(text, three) == sentence_start(text, len(text)) == three


def test_the_spans_hold_each_sentence_without_the_space_around_it():
    text = "\n One here.  Dr. Two\nis long.\n\n\nThree \n"
    said = [text[start:end] for start, end in sentence_spans(text)]
    assert said == ["One here.", "Dr. Two\nis long.", "Three"]
    assert sentence_spans(" \n\n ") == []


def test_a_word_that_ends_like_an_abbreviation_still_ends_its_sentence():
    assert chunks("It was Prof. Stop.") == ["It was Prof.", "Stop."]
    assert chunks("Ask the doctor. Dr. No.") == ["Ask the doctor.", "Dr. No."]
    assert chunks("Do it first. Next step.") == ["Do it first.", "Next step."]


def test_a_blank_line_after_an_abbreviation_still_splits():
    assert chunks("Oil, lamps, etc.\n\nNext") == ["Oil, lamps, etc.", "Next"]


def test_a_long_first_sentence_is_cut_after_its_first_clause_past_sixty_chars():
    first = "Short, then a clause that runs on past sixty characters in all, and then the rest."
    assert chunks(f"{first} Second sentence.") == [
        "Short, then a clause that runs on past sixty characters in all,",
        "and then the rest. Second sentence.",
    ]


def test_a_first_sentence_with_no_late_clause_break_goes_whole():
    long = "A first sentence that runs well past sixty characters without any clause break."
    assert chunks(f"{long} Next.") == [long, "Next."]
    assert chunks("Short, and sweet.") == ["Short, and sweet."]


def test_sentences_are_not_joined_into_chunks():
    text = "One. Two is here. Three, with a clause."
    assert sentences(text) == ["One.", "Two is here.", "Three, with a clause."]
    assert len(chunks(text)) < 3


@pytest.mark.parametrize(
    "end", ["<", ">", "|", "_", '"', "'", "«", "»", "–", "—", "…", "»…", " — "]
)
def test_symbols_kokoro_cant_end_on_are_dropped_outside_english(end):
    assert speakable_end(f"Hola amigos.{end}", "es") == "Hola amigos."
    assert speakable_end(f"Hello friends.{end}", "en-us") == f"Hello friends.{end}"


def test_symbols_kokoro_reads_are_kept_at_the_end():
    for kept in ("50%", "Hola (amigos)", "A & B", "1 + 1", "Hola amigos."):
        assert speakable_end(kept, "fr-fr") == kept
    assert speakable_end("Hola <b> amigos.", "es") == "Hola <b> amigos.", "only the end"


def test_a_german_date_is_not_cut_and_a_year_still_ends_its_sentence():
    assert chunks("Wir kommen am 24. Dezember. Bis dann.")[0] == "Wir kommen am 24. Dezember."
    assert chunks("Das war 1999. Danach kam mehr.")[0] == "Das war 1999."


def test_no_cut_after_a_german_abbreviation():
    assert chunks("Er mag Obst, z. B. Birnen.") == ["Er mag Obst, z. B. Birnen."]
