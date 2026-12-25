import fcntl
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from vino_speak import german, model

IDS = {c: i for i, c in enumerate(" abcdefghijklmnopqrstuvwxyz.,;!?", start=1)}


@pytest.fixture
def espeak(monkeypatch):
    """A Phonemizer whose espeak-ng says each piece as [piece]."""
    phonemizer = object.__new__(german.Phonemizer)
    phonemizer._espeak = SimpleNamespace(espeak_SetVoiceByName=lambda name: 0)
    monkeypatch.setattr(german.Phonemizer, "_spoken", lambda self, text: f"[{text}]")
    return phonemizer


def test_marks_between_words_are_kept_for_the_voice_to_pause_at(espeak):
    assert espeak("Ja, gut. Nein!") == "[Ja], [gut]. [Nein]!"


@pytest.mark.parametrize("text", ["3,50 Euro", "1.250 Euro", "am 24. Dezember"])
def test_a_mark_inside_a_number_or_a_date_stays_with_it(espeak, text):
    assert espeak(text) == f"[{text}]"


def test_a_full_stop_after_a_year_is_a_mark(espeak):
    assert espeak("Im Jahr 1999. Dann") == "[Im Jahr 1999]. [Dann]"


@pytest.mark.parametrize(
    ("written", "said"),
    [("18:30 Uhr", "18 Uhr 30"), ("8:05 Uhr", "8 Uhr 5"), ("9:00 Uhr", "9 Uhr"), ("2:1", "2:1")],
)
def test_a_clock_time_has_its_uhr_in_the_middle(written, said):
    assert german.clock_times(written) == said


def test_phonemes_are_folded_as_the_voices_were_trained():
    assert german.fold("t^sˈa^ɪt") == "ʦˈIt"
    assert german.fold("kˈʏɾt^sɜ") == "kˈyɾʦɜ"
    assert german.fold("(e^n)kˈɔːti(d^e)") == "kˈɔːti"


def test_no_german_voice_in_espeak_is_an_error(espeak):
    espeak._espeak.espeak_SetVoiceByName = lambda name: 1
    with pytest.raises(RuntimeError, match="no German voice"):
        espeak("Ja")


def test_parts_are_cut_after_a_sentence_then_a_clause_then_a_word():
    assert german.parts("aa. bb, cc dd", 9) == ["aa.", "bb, cc dd"]
    assert german.parts("aa bb, cc dd", 9) == ["aa bb,", "cc dd"]
    assert german.parts("aa bb cc dd", 9) == ["aa bb cc", "dd"]


def test_a_word_longer_than_a_part_is_cut_and_nothing_is_lost():
    assert german.parts("abcdefghij", 4) == ["abcd", "efgh", "ij"]


def test_no_phonemes_make_no_parts():
    assert german.parts("  ", 9) == []


class FakeRequest:
    """Says each token as 100 samples, or as `samples_per_token`."""

    samples_per_token = 100

    def __init__(self):
        self.calls = []

    def infer(self, inputs):
        self.calls.append(inputs)
        tokens = int(inputs["attention_mask"].sum()) - 2
        self.length = min(german.GRAPH_SAMPLES, tokens * self.samples_per_token)

    def get_tensor(self, name):
        if name == "audio_length_samples":
            return SimpleNamespace(data=np.array([self.length]))
        return SimpleNamespace(data=np.full((1, 1, german.GRAPH_SAMPLES), 0.5, np.float32))


class FakeCore:
    compiled: list[tuple[str, str, dict]] = []
    error: str | None = None

    def compile_model(self, path, device, config):
        if self.error:
            raise RuntimeError(self.error)
        FakeCore.compiled.append((path, device, config))
        return SimpleNamespace(create_infer_request=FakeRequest)


@pytest.fixture
def directory(monkeypatch, tmp_path):
    FakeCore.compiled = []
    (tmp_path / "voices").mkdir()
    (tmp_path / "vocab_index.json").write_text(json.dumps({"vocab": IDS}))
    np.zeros(256, np.float32).tofile(tmp_path / "voices/dm_martin.bin")
    monkeypatch.setattr(german, "ensure_voice", lambda voice: tmp_path)
    return tmp_path


def load(device="CPU"):
    return german.GermanVoice(
        "dm_martin", device, SimpleNamespace(Core=FakeCore), lambda text: text
    )


def test_text_becomes_padded_token_ids_and_the_audio_is_trimmed(directory):
    voice = load()
    audio = voice.synthesize("ab", 1.5)
    [call] = voice._request.calls
    assert call["input_ids"][0, :5].tolist() == [0, IDS["a"], IDS["b"], 0, 0]
    assert call["input_ids"].shape == call["attention_mask"].shape == (1, german.GRAPH_TOKENS)
    assert call["speed"].tolist() == [1.5]
    assert audio.size == 200


def test_text_with_nothing_to_say_is_silent(directory):
    assert load().synthesize(" ", 1.0).size == 0


def test_a_slow_reading_is_cut_into_shorter_parts(directory):
    voice = load()
    text = " ".join(["abcd"] * 13)
    voice.synthesize(text, 1.0)
    assert len(voice._request.calls) == 1
    voice.synthesize(text, 0.5)
    assert len(voice._request.calls) == 3


def test_a_part_that_fills_the_graph_is_said_in_halves(directory, monkeypatch):
    monkeypatch.setattr(FakeRequest, "samples_per_token", 3000)
    voice = load()
    audio = voice.synthesize("abcd " * 9 + "abcd", 1.0)
    whole, *halves = [int(call["attention_mask"].sum()) - 2 for call in voice._request.calls]
    assert whole * 3000 > german.GRAPH_SAMPLES
    assert all(half * 3000 < german.GRAPH_SAMPLES for half in halves)
    assert audio.size == sum(halves) * 3000


def test_a_part_just_short_of_the_graph_is_said_once(directory, monkeypatch):
    monkeypatch.setattr(FakeRequest, "samples_per_token", 2400)
    voice = load()
    voice.synthesize("abcd " * 9 + "abcd", 1.0)
    assert len(voice._request.calls) == 1


def test_a_voice_that_does_not_compile_names_the_way_out(directory, monkeypatch):
    monkeypatch.setattr(FakeCore, "error", "Exception from src\nunsupported op")
    with pytest.raises(RuntimeError, match=r"for NPU; try --device CPU. \(unsupported op\)"):
        load("NPU")


def test_a_voice_that_does_not_compile_handles_an_empty_error(directory, monkeypatch):
    monkeypatch.setattr(FakeCore, "error", " ")
    with pytest.raises(RuntimeError, match=r"for NPU; try --device CPU\. \( \)"):
        load("NPU")


def test_only_the_gpu_is_told_to_keep_full_precision(directory):
    load("GPU")
    load("NPU")
    precisions = [config.get("INFERENCE_PRECISION_HINT") for _, _, config in FakeCore.compiled]
    assert precisions == ["f32", None]


def test_a_voice_is_downloaded_once_then_checked(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    done = []
    monkeypatch.setattr(model, "download_pinned", lambda d, pins, what: done.append(("get", d)))
    monkeypatch.setattr(model, "check_pinned", lambda d, pins: done.append(("check", d)))
    directory = german.ensure_voice("dm_martin")
    assert directory == tmp_path / "vinospeak/kokoro-82m-german-martin"
    for name in model.load_pins(german.pins_path("dm_martin")).files:
        (directory / name).parent.mkdir(parents=True, exist_ok=True)
        (directory / name).touch()
    german.ensure_voice("dm_martin")
    assert done == [("get", directory), ("check", directory)]


@pytest.mark.parametrize("voice", german.VOICES)
def test_the_pins_hold_what_a_voice_loads(voice):
    files = model.load_pins(german.pins_path(voice)).files
    assert set(files) == {
        "kokoro-e2e.onnx",
        "kokoro-e2e.onnx.data",
        "vocab_index.json",
        f"voices/{voice}.bin",
    }


def test_a_cut_between_words_loses_its_silence_and_one_after_a_comma_keeps_it():
    audio = np.concatenate([np.zeros(6000), np.full(1000, 0.5), np.zeros(6000)]).astype(np.float32)
    gap = german.WORD_GAP_SAMPLES
    assert german.join([("ab,", audio), ("cd", audio)]).size == 2 * audio.size
    joined = german.join([("ab", audio), ("cd", audio)])
    assert joined.size == 2 * audio.size - 2 * (6000 - gap)
    assert not joined[:6000].any() and not joined[-6000:].any()


def test_a_silent_part_joins_whole():
    silent = np.zeros(100, np.float32)
    assert german.join([("ab", silent), ("cd", silent)]).size == 200


def test_the_window_knows_the_voices_their_folders_and_sizes():
    shared = json.loads((Path(__file__).parent / "fixtures/shared_with_window.json").read_text())
    table = shared["german"]
    assert table["download_bytes"] == {v: german.download_bytes(v) for v in german.VOICES}
    assert table["dir_prefix"] == model.GERMAN_DIR_PREFIX
    assert table["stamp"] == model.STAMP


def test_a_voice_is_downloaded_only_once_it_is_verified(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    directory = german.model_dir("dm_martin")
    directory.mkdir(parents=True)
    assert not german.is_downloaded("dm_martin")
    model._stamp(directory, model.load_pins(german.pins_path("dm_martin")))
    assert german.is_downloaded("dm_martin")


def test_deleting_a_voice_takes_its_compiled_copy_and_leaves_the_other(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    martin, victoria = (german.model_dir(v) for v in ("dm_martin", "df_victoria"))
    for directory in (martin, victoria):
        compiled = Path(german.compile_config("CPU", directory)["CACHE_DIR"])
        compiled.mkdir(parents=True)
        (compiled / "x.blob").write_bytes(b"x" * 7)
    assert german.delete("dm_martin") == 7
    assert not martin.exists() and (victoria / "ov-cache/x.blob").exists()
    assert german.delete("dm_martin") == 0


def test_a_voice_is_not_deleted_during_a_download(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    german.model_dir("dm_martin").mkdir(parents=True)
    with model._locked(fcntl.LOCK_SH), pytest.raises(model.ModelBusyError):
        german.delete("dm_martin")
