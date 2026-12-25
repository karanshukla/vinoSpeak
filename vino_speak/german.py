"""German, which OpenVINO GenAI's Kokoro refuses: Kokoro-82M fine-tuned on
German, run by OpenVINO itself from a static ONNX graph, with espeak-ng's
phonemes. Each voice is a model of its own (docs/architecture.md, "German").

Nothing here imports numpy or OpenVINO until a voice is loaded."""

from __future__ import annotations

import ctypes
import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import model
from .text import GERMAN_MONTHS

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

LANGUAGE = "de"
VOICES = ("df_victoria", "dm_martin")

# The graph's fixed shapes: token ids with one of padding at each end, and samples.
GRAPH_TOKENS = 128
GRAPH_SAMPLES = 120_000
# What fits the graph's 5 s at the voices' own pace, about 17 tokens a second.
PART_TOKENS = 70
MIN_PART_TOKENS = 12

ESPEAK_SYNCHRONOUS, ESPEAK_DONT_EXIT = 2, 0x8000
ESPEAK_UTF8 = 1
ESPEAK_IPA_TIED = 0x02 | 0x80 | ord("^") << 8

# misaki's folding of espeak-ng's IPA, which the voices were trained on, and
# the one short ü their dictionary writes.
FOLDED = (
    ("a^ɪ", "I"),
    ("a^ʊ", "W"),
    ("d^z", "ʣ"),
    ("d^ʒ", "ʤ"),
    ("e^ɪ", "A"),
    ("o^ʊ", "O"),
    ("ə^ʊ", "Q"),
    ("s^s", "S"),
    ("t^s", "ʦ"),
    ("t^ʃ", "ʧ"),
    ("ɔ^ɪ", "Y"),
    ("^", ""),
    ("-", ""),
    ("ʏ", "y"),
)
LANGUAGE_SWITCH = re.compile(r"\([a-z^-]+\)")
# Marks espeak-ng drops and the voices pause at, but not those inside a number
# or a date (pinned by `test_german.py::test_a_mark_inside_a_number_or_a_date_stays_with_it`).
MARKS = re.compile(
    r"(\s*(?:[;!?¡¿—…\"«»“”()]|(?<!\d)[:,.]|(?<=\d)[:,.](?!\d|\s+(?:"
    + GERMAN_MONTHS
    + r")\b))+\s*)"
)
CLOCK = re.compile(r"\b(\d{1,2}):(\d{2})\s+Uhr\b")
# Below this a sample is silence, and what is left of it on each side of a cut between words.
QUIET = 0.01
WORD_GAP_SAMPLES = 480
PART_ENDS = (".!?…", ";:,—", " ")


def model_dir(voice: str) -> Path:
    return model.cache_dir() / f"{model.GERMAN_DIR_PREFIX}{voice.partition('_')[2]}"


def pins_path(voice: str) -> Path:
    return Path(__file__).resolve().parent / f"german_{voice.partition('_')[2]}_pins.json"


def download_bytes(voice: str) -> int:
    return sum(int(pin["size"]) for pin in model.load_pins(pins_path(voice)).files.values())


def is_downloaded(voice: str) -> bool:
    """Whether the pinned voice finished downloading and was verified."""
    return model.is_stamped(model_dir(voice), model.load_pins(pins_path(voice)))


def delete(voice: str) -> int:
    """Delete the voice and its compiled copy; the bytes freed."""
    return model.delete_directory(model_dir(voice))


def ensure_voice(voice: str) -> Path:
    directory = model_dir(voice)
    pins = model.load_pins(pins_path(voice))
    if all((directory / name).is_file() for name in pins.files):
        model.check_pinned(directory, pins)
    else:
        model.download_pinned(directory, pins, f"the German voice {voice}")
    return directory


def clock_times(text: str) -> str:
    """18:30 Uhr as it is said, 18 Uhr 30."""
    return CLOCK.sub(
        lambda m: f"{m[1]} Uhr" if m[2] == "00" else f"{m[1]} Uhr {int(m[2])}",
        text,
    )


class Phonemizer:
    """espeak-ng's German. The library is GenAI's too, which sets its own
    voice at every call, as this does."""

    def __init__(self) -> None:
        import espeakng_loader

        self._espeak = ctypes.CDLL(espeakng_loader.get_library_path())
        self._espeak.espeak_Initialize.argtypes = [
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
        ]
        self._espeak.espeak_TextToPhonemes.argtypes = [
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.c_int,
            ctypes.c_int,
        ]
        self._espeak.espeak_TextToPhonemes.restype = ctypes.c_char_p
        data = str(espeakng_loader.get_data_path()).encode()
        if self._espeak.espeak_Initialize(ESPEAK_SYNCHRONOUS, 0, data, ESPEAK_DONT_EXIT) < 0:
            raise RuntimeError("espeak-ng, which German needs, did not start.")

    def _spoken(self, text: str) -> str:
        buffer = ctypes.create_string_buffer(text.encode())
        rest = ctypes.c_void_p(ctypes.addressof(buffer))
        clauses = []
        while rest.value:
            clause = self._espeak.espeak_TextToPhonemes(
                ctypes.byref(rest), ESPEAK_UTF8, ESPEAK_IPA_TIED
            )
            clauses.append((clause or b"").decode())
        return " ".join(c for c in clauses if c).strip()

    def __call__(self, text: str) -> str:
        if self._espeak.espeak_SetVoiceByName(LANGUAGE.encode()) != 0:
            raise RuntimeError("espeak-ng has no German voice.")
        pieces = MARKS.split(clock_times(text))
        return fold("".join(p if MARKS.fullmatch(p) else self._spoken(p) for p in pieces if p))


def fold(phonemes: str) -> str:
    phonemes = LANGUAGE_SWITCH.sub("", phonemes)
    for espeak, trained in FOLDED:
        phonemes = phonemes.replace(espeak, trained)
    return phonemes.strip()


def parts(phonemes: str, limit: int) -> list[str]:
    """The phonemes in pieces of at most `limit`, each cut after its last
    sentence end, or else its last clause, or else its last word."""
    out = []
    rest = phonemes.strip()
    while len(rest) > limit:
        cut = next(
            (
                at + 1
                for ends in PART_ENDS
                if (at := max(rest.rfind(end, 0, limit) for end in ends)) > 0
            ),
            limit,
        )
        out.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    return [part for part in (*out, rest) if part]


def join(spoken: list[tuple[str, NDArray[np.float32]]]) -> NDArray[np.float32]:
    """The parts' audio end to end. Each has about 0.3 s of silence at both
    ends, a pause after a mark but a stumble between two words (pinned by
    `test_german.py::test_a_cut_between_words_loses_its_silence_and_one_after_a_comma_keeps_it`)."""
    import numpy as np

    out = [np.zeros(0, np.float32)]
    mid_phrase = False
    for at, (phonemes, audio) in enumerate(spoken):
        loud = np.flatnonzero(np.abs(audio) > QUIET)
        start, end = 0, audio.size
        if loud.size and mid_phrase:
            start = max(0, int(loud[0]) - WORD_GAP_SAMPLES)
        mid_phrase = at + 1 < len(spoken) and phonemes[-1] not in PART_ENDS[0] + PART_ENDS[1]
        if loud.size and mid_phrase:
            end = min(audio.size, int(loud[-1]) + 1 + WORD_GAP_SAMPLES)
        out.append(audio[start:end])
    return np.concatenate(out)


class GermanVoice:
    """One German voice, compiled for `device`. Not thread-safe."""

    def __init__(self, voice: str, device: str, openvino: Any, phonemizer: Phonemizer) -> None:
        import numpy as np

        directory = ensure_voice(voice)
        vocabulary = json.loads((directory / "vocab_index.json").read_text(encoding="utf-8"))
        self._ids: dict[str, int] = vocabulary["vocab"]
        self._style = np.fromfile(directory / "voices" / f"{voice}.bin", np.float32)[None]
        self._phases = np.random.default_rng(0).random((1, 9)).astype(np.float32)
        self._phonemizer = phonemizer
        try:
            compiled = openvino.Core().compile_model(
                str(directory / "kokoro-e2e.onnx"), device, compile_config(device, directory)
            )
        except RuntimeError as error:
            detail = (str(error).strip().splitlines() or [str(error)])[-1]
            raise RuntimeError(
                f"The German voice {voice} did not compile for {device}; "
                f"try --device CPU. ({detail})"
            ) from error
        self._request = compiled.create_infer_request()

    def _infer(self, phonemes: str, speed: float) -> NDArray[np.float32]:
        import numpy as np

        ids = [0, *(self._ids[p] for p in phonemes if p in self._ids), 0]
        tokens = np.zeros((1, GRAPH_TOKENS), np.int64)
        mask = np.zeros((1, GRAPH_TOKENS), np.int64)
        tokens[0, : len(ids)] = ids
        mask[0, : len(ids)] = 1
        self._request.infer(
            {
                "input_ids": tokens,
                "attention_mask": mask,
                "ref_s": self._style,
                "speed": np.full(1, speed, np.float32),
                "random_phases": self._phases,
            }
        )
        length = int(self._request.get_tensor("audio_length_samples").data.reshape(-1)[0])
        audio = self._request.get_tensor("audio").data.reshape(-1)[:length]
        return np.array(audio, dtype=np.float32)

    def _speak(
        self, phonemes: str, speed: float, limit: int
    ) -> list[tuple[str, NDArray[np.float32]]]:
        """A part that fills the graph was cut off, so it is said again in
        halves (pinned by `test_german.py::test_a_part_that_fills_the_graph_is_said_in_halves`)."""
        out = []
        for part in parts(phonemes, limit):
            audio = self._infer(part, speed)
            if audio.size >= GRAPH_SAMPLES and len(part) > MIN_PART_TOKENS:
                out += self._speak(part, speed, max(MIN_PART_TOKENS, len(part) // 2))
            else:
                out.append((part, audio))
        return out

    def synthesize(self, text: str, speed: float) -> NDArray[np.float32]:
        limit = round(PART_TOKENS * min(speed, 1.0))
        return join(self._speak(self._phonemizer(text), speed, limit))


def compile_config(device: str, directory: Path) -> dict[str, str]:
    """The GPU rounds to fp16 unless told not to, as GenAI tells it for Kokoro. The
    compiled copy is kept with its voice, so deleting the voice takes it along (pinned by
    `test_german.py::test_deleting_a_voice_takes_its_compiled_copy_and_leaves_the_other`)."""
    precision = {"INFERENCE_PRECISION_HINT": "f32"} if "GPU" in device.upper() else {}
    properties = model.pipeline_properties(device)
    if "CACHE_DIR" in properties:
        properties["CACHE_DIR"] = str(directory / "ov-cache")
    return {**precision, **properties}
