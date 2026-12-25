"""Text to speech with Kokoro-82M on an OpenVINO device."""

from __future__ import annotations

import os
import threading
from collections import OrderedDict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import devices, german, ovfetch, script, ssml, voices
from .lexicon import Lexicon
from .model import default_model_dir, ensure_model, pipeline_properties
from .playback import Speech, require_player
from .text import speakable_end

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

    from .translate import Translator

LANGUAGES = ("en-us", "en-gb", "de", "es", "fr-fr", "hi", "it", "pt-br")
DEFAULT_LANGUAGE = "en-us"
DEFAULT_VOICE = "af_heart"
DEFAULT_DEVICE = devices.AUTO_DEVICE
MIN_SPEED, MAX_SPEED = 0.5, 2.0
MAX_CACHED_VOICES = 64
# Kokoro's output rate, known up front so a player can start before the first
# chunk exists (pinned by
# `test_playback.py::test_with_the_rate_known_the_player_starts_before_the_first_chunk`).
SAMPLE_RATE = 24000
MISSING_DEPENDENCIES = "Install vinoSpeak's dependencies with 'uv sync'."


def is_npu(device: str) -> bool:
    return device.startswith("NPU")


@dataclass(frozen=True)
class Audio:
    samples: NDArray[np.float32]
    sample_rate: int
    # How far through the reading's text this chunk starts and ends, 0 to 1.
    progress: tuple[float, float] | None = None


def check_translatable(text: str, voice: str, speed: float, translate_to: str) -> None:
    from .translate import target_name

    target_name(translate_to)
    validate_inputs(text, voice, speed, translate_to)
    if ssml.is_ssml(text):
        raise ValueError("SSML can't be translated; give plain text to translate.")


def language_for(voice: str, language: str | None) -> str:
    """The language asked for, or else the one the voice speaks."""
    return language or voices.language_of(voice) or DEFAULT_LANGUAGE


def validate_inputs(text: str, voice: str, speed: float, language: str | None = None) -> None:
    if not text.strip():
        raise ValueError("Text must not be empty.")
    voices.parse(voice)
    if not MIN_SPEED <= speed <= MAX_SPEED:
        raise ValueError(f"Speed must be between {MIN_SPEED} and {MAX_SPEED}.")
    if language is not None and language not in LANGUAGES:
        raise ValueError(f"Unsupported language '{language}'.")
    voices.check_language(voice, language)


def read_voice(voice_path: Path, expected_shape: Any) -> NDArray[np.float32]:
    import numpy as np

    values = np.fromfile(voice_path, dtype=np.float32)
    shape = tuple(int(dimension) for dimension in expected_shape)
    expected_size = int(np.prod(shape))
    if values.size != expected_size:
        raise ValueError(
            f"Voice embedding has {values.size} values, but the model expects "
            f"{expected_size} for shape {shape}."
        )
    return values.reshape(shape)


def load_voice_embedding(voice_path: Path, expected_shape: Any, openvino: Any) -> Any:
    return openvino.Tensor(read_voice(voice_path, expected_shape))


def blend(parts: list[tuple[NDArray[np.float32], float]]) -> NDArray[np.float32]:
    """The weighted mean of voice embeddings, Kokoro's way of mixing voices
    (pinned by `test_tts.py::test_a_blend_is_the_weighted_mean_of_its_voices`)."""
    import numpy as np

    mixed = np.zeros_like(parts[0][0])
    for embedding, weight in parts:
        mixed += np.float32(weight) * embedding
    return mixed


def get_audio_data(speech: Any, openvino: Any) -> NDArray[np.float32]:
    import numpy as np

    try:
        audio = np.asarray(speech.data, dtype=np.float32).reshape(-1)
    except RuntimeError:
        host_tensor = openvino.Tensor(speech.element_type, speech.shape)
        speech.copy_to(host_tensor)
        audio = np.asarray(host_tensor.data, dtype=np.float32).reshape(-1)
    return checked(audio)


def checked(audio: NDArray[np.float32]) -> NDArray[np.float32]:
    import numpy as np

    if audio.size == 0 or not np.isfinite(audio).all():
        raise RuntimeError("The generated waveform is empty or contains non-finite values.")
    return audio


def _preload_npu_compiler(device: str) -> None:
    """Must run before the NPU is opened; a prefix that won't load is fatal
    only when the NPU is the device asked for."""
    try:
        ovfetch.preload()
    except ovfetch.OvfetchError:
        if is_npu(device):
            raise


class Synthesizer:
    """A loaded Kokoro pipeline. Compiling for the NPU takes seconds, so
    create one and reuse it. Calls are serialized: the pipeline is not
    thread-safe. The model that speaks `voice` loads now; the others, each
    German voice being one, at their first use."""

    def __init__(
        self,
        device: str = DEFAULT_DEVICE,
        model_dir: Path | None = None,
        lexicon: Lexicon | None = None,
        voice: str = DEFAULT_VOICE,
    ):
        trusted = model_dir is not None
        self.model_dir = model_dir or default_model_dir()
        if not voices.is_german(voice):
            ensure_model(self.model_dir, trusted=trusted)

        try:
            import espeakng_loader
            import openvino as ov
            import openvino_genai as ov_genai
        except ImportError as error:
            raise RuntimeError(MISSING_DEPENDENCIES) from error

        os.environ.setdefault("MISAKI_ESPEAK_LIBRARY", espeakng_loader.get_library_path())
        os.environ.setdefault("ESPEAK_DATA_PATH", espeakng_loader.get_data_path())

        self._requested_device = device
        self.device = device
        self._trusted = trusted
        self.lexicon = lexicon
        self._ov = ov
        self._genai = ov_genai
        _preload_npu_compiler(device)
        self._pipeline: Any = None
        self._phonemizer: german.Phonemizer | None = None
        self._german: dict[str, german.GermanVoice] = {}
        self._voices: OrderedDict[str, Any] = OrderedDict()
        if voices.is_german(voice):
            self._german_voice(voice)
        else:
            self._pipeline = self._load()
        self._lock = threading.Lock()

    def _pipeline_for(self, device: str | None = None, **properties: str) -> Any:
        target = device or self.device
        return self._genai.Text2SpeechPipeline(
            self.model_dir, target, **pipeline_properties(target), **properties
        )

    def _load(self) -> Any:
        last_error: RuntimeError | None = None
        for candidate in devices.candidates(self._requested_device):
            try:
                pipeline = self._pipeline_for(candidate)
            except RuntimeError as error:
                last_error = error
                continue
            self.device = candidate
            return pipeline
        assert last_error is not None
        raise last_error

    def _german_voice(self, voice: str) -> german.GermanVoice:
        voice = voice.strip()
        if voice not in german.VOICES:
            raise ValueError(f"Voice '{voice}' isn't one of {', '.join(german.VOICES)}.")
        if voice not in self._german:
            self._phonemizer = self._phonemizer or german.Phonemizer()
            last_error: RuntimeError | None = None
            for candidate in devices.candidates(self._requested_device):
                try:
                    loaded = german.GermanVoice(voice, candidate, self._ov, self._phonemizer)
                except RuntimeError as error:
                    last_error = error
                    continue
                self.device = candidate
                self._german[voice] = loaded
                break
            else:
                assert last_error is not None
                raise last_error
        return self._german[voice]

    def _generate(self, text: str, voice: str, language: str, speed: float) -> Audio:
        if voices.is_german(voice):
            return Audio(checked(self._german_voice(voice).synthesize(text, speed)), SAMPLE_RATE)
        if self._pipeline is None:
            ensure_model(self.model_dir, trusted=self._trusted)
            self._pipeline = self._load()
        result = self._pipeline.generate(
            text, self._voice(voice), language=language, speed=float(speed)
        )
        if not result.speeches:
            raise RuntimeError("OpenVINO GenAI did not return any speech.")
        samples = get_audio_data(result.speeches[0], self._ov)
        return Audio(samples, int(result.output_sample_rate))

    def _voice(self, voice: str) -> Any:
        key = voices.canonical(voice)
        if key in self._voices:
            self._voices.move_to_end(key)
            return self._voices[key]
        shape = self._pipeline.get_speaker_embedding_shape()
        parts = []
        for voice_id, weight in voices.parse(voice):
            voice_path = self.model_dir / "voices" / f"{voice_id}.bin"
            if not voice_path.is_file():
                raise ValueError(f"Voice '{voice_id}' was not found in {voice_path.parent}.")
            parts.append((read_voice(voice_path, shape), weight))
        self._voices[key] = self._ov.Tensor(blend(parts))
        while len(self._voices) > MAX_CACHED_VOICES:
            self._voices.popitem(last=False)
        return self._voices[key]

    def synthesize(
        self,
        text: str,
        voice: str = DEFAULT_VOICE,
        language: str | None = None,
        speed: float = 1.0,
    ) -> Audio:
        validate_inputs(text, voice, speed, language)
        language = language_for(voice, language)
        text = speakable_end(text, language)
        if not text:
            import numpy as np

            return Audio(np.zeros(0, np.float32), SAMPLE_RATE)
        with self._lock:
            return self._generate(text, voice, language, speed)

    def plan(
        self,
        text: str,
        voice: str = DEFAULT_VOICE,
        language: str | None = None,
        speed: float = 1.0,
        by_sentence: bool = False,
    ) -> list[script.Step]:
        """The synthesis calls for plain text or SSML, respelled by the lexicon."""
        validate_inputs(text, voice, speed, language)
        return script.plan(text, voice, language, speed, self.lexicon, by_sentence)

    def render(self, step: script.Step) -> Audio:
        if not step.text:
            import numpy as np

            return Audio(np.zeros(round(step.silence * SAMPLE_RATE), np.float32), SAMPLE_RATE)
        return self.synthesize(step.text, step.voice, step.language, step.speed)

    def stream(
        self,
        text: str,
        voice: str = DEFAULT_VOICE,
        language: str | None = None,
        speed: float = 1.0,
        translate_to: str | None = None,
        translator: Translator | None = None,
    ) -> Iterator[Audio]:
        """The text (plain or SSML) a chunk at a time, synthesized as it is
        consumed. The lock is held per chunk, so other callers can interleave.
        With `translate_to`, plain text is translated a piece at a time first,
        and each piece read in that language as soon as it is ready."""
        if translate_to is None:
            return self._rendered(self.plan(text, voice, language, speed), 0.0, 1.0)
        if translator is None:
            raise ValueError("translate_to needs a Translator.")
        check_translatable(text, voice, speed, translate_to)
        return self._translated(text, voice, speed, translate_to, translator)

    def _rendered(self, steps: list[script.Step], start: float, span: float) -> Iterator[Audio]:
        """Each step's audio, with the share of [start, start + span] its text
        takes (pinned by `test_tts.py::test_each_chunk_says_how_far_through_the_text_it_is`)."""
        total = sum(len(step.text) for step in steps) or 1
        done = 0
        for step in steps:
            audio = self.render(step)
            begin = start + span * done / total
            done += len(step.text)
            yield replace(audio, progress=(begin, start + span * done / total))

    def _translated(
        self, text: str, voice: str, speed: float, language: str, translator: Translator
    ) -> Iterator[Audio]:
        """Each translated piece read in turn, its progress the share of the
        source text its piece takes."""
        from .translate import spans

        for (start, end), piece in zip(
            spans(text), translator.stream(text, language), strict=False
        ):
            if piece.strip():
                steps = self.plan(piece, voice, language, speed)
                yield from self._rendered(steps, start, end - start)

    def speak(
        self,
        text: str,
        voice: str = DEFAULT_VOICE,
        language: str | None = None,
        speed: float = 1.0,
        audio_device: str | None = None,
        on_first_audio: Callable[[], None] | None = None,
        volume: float = 1.0,
        translate_to: str | None = None,
        translator: Translator | None = None,
        on_progress: Callable[[float], None] | None = None,
    ) -> Speech:
        """Start playing the text on the speakers (or `audio_device`) and
        return at once. `on_first_audio` is called once the first samples
        are with the player, `on_progress` with how far through the text
        playback is (0 to 1); `volume` (0 to 1) can be changed on the Speech."""
        return Speech(
            self.stream(text, voice, language, speed, translate_to, translator),
            audio_device=audio_device,
            sample_rate=SAMPLE_RATE,
            on_first_audio=on_first_audio,
            volume=volume,
            on_progress=on_progress,
        )


def synthesize(
    text: str,
    output: Path,
    voice: str = DEFAULT_VOICE,
    language: str | None = None,
    speed: float = 1.0,
    device: str = DEFAULT_DEVICE,
    model_dir: Path | None = None,
    subtitles: Path | None = None,
    on_progress: Callable[[int, int], None] | None = None,
    lexicon: Lexicon | None = None,
) -> Path:
    """One-shot: speak text (plain or SSML) into a WAV, FLAC, OGG, Opus or MP3 file (by its
    suffix), and SubRip or WebVTT subtitles if asked for. `on_progress` is
    called with (chunks done, chunks in all)."""
    from .save import check_output, require_soundfile, save
    from .subtitles import check_suffix

    validate_inputs(text, voice, speed, language)
    check_output(output)
    require_soundfile()
    if subtitles is not None:
        check_suffix(subtitles)
    script.plan(text, voice, language, speed, lexicon)
    synthesizer = Synthesizer(device, model_dir, lexicon, voice)
    save(synthesizer, text, output, voice, language, speed, subtitles, on_progress)
    return output


def speak(
    text: str,
    voice: str = DEFAULT_VOICE,
    language: str | None = None,
    speed: float = 1.0,
    device: str = DEFAULT_DEVICE,
    model_dir: Path | None = None,
    audio_device: str | None = None,
    lexicon: Lexicon | None = None,
    translate_to: str | None = None,
    translator: Translator | None = None,
) -> None:
    """One-shot: speak text on the speakers (or `audio_device`) and return
    when it has finished; with `translate_to`, translated first by `translator`."""
    if translate_to is None:
        validate_inputs(text, voice, speed, language)
        script.plan(text, voice, language, speed, lexicon)
    else:
        check_translatable(text, voice, speed, translate_to)
    player = require_player()
    synthesizer = Synthesizer(device, model_dir, lexicon, voice)
    audio = synthesizer.stream(text, voice, language, speed, translate_to, translator)
    speech = Speech(audio, player, audio_device, SAMPLE_RATE)
    try:
        speech.wait()
    finally:
        speech.stop()
