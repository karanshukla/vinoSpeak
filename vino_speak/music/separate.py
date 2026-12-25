"""Stem separation with HTDemucs / htdemucs_6s on OpenVINO without PyTorch.

STFT, iSTFT and complex-as-channels (CaC) packing stay in NumPy (`stft.py`) so
OpenVINO only runs the real-valued network. htdemucs defaults to the NPU as
three pieces: encoder and decoder on the NPU, the cross-transformer (which
doesn't compile for it) on the GPU. htdemucs_6s has no split and defaults to the GPU.
`mel_roformer` (vocals and instrumental only) is in `roformer.py`.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import devices
from . import roformer
from .audio import load_audio, save_audio
from .models import (
    HTDEMUCS_PINS,
    compile_config,
    ensure_music_model,
    find_ir,
    open_core,
)
from .stft import channels_to_complex, complex_to_channels, htdemucs_ispec, htdemucs_spec

if TYPE_CHECKING:
    import numpy as np

SAMPLE_RATE = 44100
DEFAULT_MODEL = "htdemucs"
DEFAULT_DEVICE = devices.AUTO_DEVICE
DEFAULT_SEGMENT_S = 7.8
DEFAULT_OVERLAP = 0.25

STEMS_4 = ("drums", "bass", "other", "vocals")
STEMS_6 = ("drums", "bass", "other", "vocals", "guitar", "piano")

HTDEMUCS_MODELS: dict[str, tuple[str, ...]] = {
    "htdemucs": STEMS_4,
    "htdemucs_6s": STEMS_6,
}
ROFORMER = "mel_roformer"
MODELS: dict[str, tuple[str, ...]] = {**HTDEMUCS_MODELS, ROFORMER: roformer.STEMS}
SPLIT_MODELS = frozenset({"htdemucs"})
SPLIT_PIECES = ("split/enc.xml", "split/mid.xml", "split/dec.xml")


def _ir_candidates(model_name: str) -> tuple[str, ...]:
    return (
        f"{model_name}_core.xml",
        f"{model_name}.xml",
        f"{model_name}/openvino_model.xml",
        f"{model_name}/model.xml",
        "openvino_model.xml",
        "model.xml",
    )


Progress = Callable[[int, int], None]


def _static_segment_samples(compiled: Any, fallback: int) -> int:
    """Read the waveform input's fixed length from the IR when it is static."""
    for inp in compiled.inputs:
        partial = inp.get_partial_shape()
        if len(partial) == 3 and partial[2].is_static:
            return int(partial[2].get_length())
    return fallback


def _triangular_weight(length: int, power: float = 1.0) -> np.ndarray:
    import numpy as np

    half = length // 2
    ramp_up = np.arange(1, half + 1, dtype=np.float32)
    ramp_down = np.arange(length - half, 0, -1, dtype=np.float32)
    weight = np.concatenate((ramp_up, ramp_down))
    weight = (weight / float(np.max(weight))) ** power
    return np.asarray(weight, dtype=np.float32)


def default_device(model_name: str) -> str:
    """NPU where the whole model compiles for it or has a split, GPU otherwise."""
    return "NPU" if model_name in SPLIT_MODELS or model_name == ROFORMER else "GPU"


def device_order(model_name: str) -> tuple[str, ...]:
    """Fallback order for `model_name` (`htdemucs_6s` has no NPU split)."""
    return (
        devices.DEFAULT_ORDER
        if model_name in SPLIT_MODELS or model_name == ROFORMER
        else ("GPU", "CPU")
    )


def _transformer_device(core: Any) -> str:
    """The cross-transformer doesn't compile for the NPU; it goes to the GPU, or the CPU without one."""
    return "GPU" if any(d.startswith("GPU") for d in core.available_devices) else "CPU"


Forward = Callable[["np.ndarray"], list["np.ndarray"]]


def _outputs(compiled: Any, raw: Any) -> list[np.ndarray]:
    return [raw[port] for port in compiled.outputs]


def _feed(compiled: Any, batch_wave: np.ndarray) -> list[np.ndarray]:
    """The waveform and its complex-as-channels spectrogram, in the IR's input order:
    3-D is the waveform `(B, 2, L)`, 4-D the spectrogram `(B, 4, F, T)`."""
    if len(compiled.inputs) < 2:
        return [batch_wave]
    cac = complex_to_channels(htdemucs_spec(batch_wave))
    first_rank = len(compiled.inputs[0].get_partial_shape())
    return [batch_wave, cac] if first_rank == 3 else [cac, batch_wave]


def _whole_graph(compiled: Any) -> Forward:
    return lambda batch_wave: _outputs(compiled, compiled(_feed(compiled, batch_wave)))


def _split_graph(encoder: Any, transformer: Any, decoder: Any) -> Forward:
    """The decoder takes the transformer's two outputs, then the rest of the encoder's
    (pinned by `test_music_engines.py::test_split_separator_chains_the_pieces`)."""

    def forward(batch_wave: np.ndarray) -> list[np.ndarray]:
        encoded = _outputs(encoder, encoder(_feed(encoder, batch_wave)))
        mixed = _outputs(transformer, transformer(encoded[:2]))
        return _outputs(decoder, decoder(mixed + encoded[2:]))

    return forward


class Separator:
    """Loaded HTDemucs OpenVINO pipeline for 4- or 6-stem separation."""

    def __init__(
        self,
        model_name: str = DEFAULT_MODEL,
        *,
        device: str | None = None,
        model_dir: Path | None = None,
        segment_s: float = DEFAULT_SEGMENT_S,
    ) -> None:
        if model_name not in HTDEMUCS_MODELS:
            known = ", ".join(HTDEMUCS_MODELS)
            raise ValueError(
                f"Unknown separation model {model_name!r} for HTDemucs; choose from {known}."
            )
        requested = (device or DEFAULT_DEVICE).strip()
        if requested.upper().startswith("NPU") and model_name not in SPLIT_MODELS:
            raise ValueError(
                f"{model_name} has no NPU split, and its whole graph doesn't compile for the NPU; "
                "use --device GPU or CPU."
            )
        self.model_name = model_name
        self.stems = MODELS[model_name]
        resolved_dir = ensure_music_model("htdemucs-ov", HTDEMUCS_PINS, model_dir=model_dir)
        core = open_core(requested)
        order = device_order(model_name)
        avail = getattr(core, "available_devices", None)
        last_error: RuntimeError | None = None
        shaped: Any = None
        for candidate in devices.candidates(requested, order=order, available_devices=avail):
            try:
                if candidate.upper().startswith("NPU"):
                    transformer_device = _transformer_device(core)
                    encoder, transformer, decoder = (
                        core.compile_model(str(resolved_dir / piece), dev, compile_config(dev))
                        for piece, dev in zip(
                            SPLIT_PIECES, ("NPU", transformer_device, "NPU"), strict=True
                        )
                    )
                    self._forward = _split_graph(encoder, transformer, decoder)
                    shaped = encoder
                else:
                    ir_path = find_ir(resolved_dir, _ir_candidates(model_name))
                    shaped = core.compile_model(str(ir_path), candidate, compile_config(candidate))
                    self._forward = _whole_graph(shaped)
            except RuntimeError as error:
                last_error = error
                continue
            self.device = candidate
            break
        else:
            assert last_error is not None
            raise last_error
        fallback_samples = round(segment_s * SAMPLE_RATE)
        self.segment_samples = _static_segment_samples(shaped, fallback_samples)

    def _run_segment(self, segment: np.ndarray) -> np.ndarray:
        """Run one `(2, segment_samples)` stereo chunk through OpenVINO + NumPy iSTFT."""
        import numpy

        batch_wave = segment[numpy.newaxis, :, :].astype(numpy.float32, copy=False)
        wave_out: np.ndarray | None = None
        spec_out: np.ndarray | None = None
        for raw in self._forward(batch_wave):
            arr = numpy.asarray(raw, dtype=numpy.float32)
            if arr.ndim == 4:
                wave_out = arr[0]
            elif arr.ndim == 5:
                spec_out = arr[0]

        if spec_out is not None:
            freq_complex = channels_to_complex(spec_out)
            freq_wave = htdemucs_ispec(freq_complex, segment.shape[-1])
            return numpy.asarray(
                freq_wave if wave_out is None else wave_out + freq_wave,
                dtype=numpy.float32,
            )
        if wave_out is not None:
            return numpy.asarray(wave_out, dtype=numpy.float32)
        raise RuntimeError("HTDemucs IR returned neither waveform (4-D) nor spectrogram (5-D).")

    def separate_array(
        self,
        mix: np.ndarray,
        *,
        overlap: float = DEFAULT_OVERLAP,
        on_progress: Progress | None = None,
    ) -> dict[str, np.ndarray]:
        """Separate a stereo `(2, N)` float32 mix into `{stem_name: (2, N)}` arrays."""
        if not 0.0 <= overlap < 1.0:
            raise ValueError(f"Overlap must be in [0, 1), got {overlap}.")
        import numpy as np

        arr = np.asarray(mix, dtype=np.float32)
        if arr.ndim != 2 or arr.shape[0] != 2:
            raise ValueError(f"Expected stereo audio (2, N), got shape {arr.shape}.")

        length = int(arr.shape[1])
        seg_len = self.segment_samples
        stride = max(1, int(round((1.0 - overlap) * seg_len)))
        weight = _triangular_weight(seg_len)

        offsets = list(range(0, max(1, length - seg_len + 1), stride))
        if offsets[-1] + seg_len < length:
            offsets.append(max(0, length - seg_len))

        out = np.zeros((len(self.stems), 2, length), dtype=np.float32)
        sum_weight = np.zeros(length, dtype=np.float32)

        for done, offset in enumerate(offsets, 1):
            chunk = arr[:, offset : offset + seg_len]
            actual = chunk.shape[1]
            if actual < seg_len:
                chunk = np.pad(chunk, ((0, 0), (0, seg_len - actual)), mode="constant")
            # Normalize per segment like Demucs to preserve dynamic range in fp16/bf16.
            ref = chunk.mean(axis=0)
            mean = float(ref.mean())
            std = float(ref.std())
            norm = (chunk - mean) / (std + 1e-8)

            stems_chunk = self._run_segment(norm)
            stems_chunk = stems_chunk * (std + 1e-8) + mean

            w = weight[:actual]
            out[:, :, offset : offset + actual] += stems_chunk[:, :, :actual] * w
            sum_weight[offset : offset + actual] += w
            if on_progress is not None:
                on_progress(done, len(offsets))

        out /= np.maximum(sum_weight, 1e-8)
        return {name: out[idx] for idx, name in enumerate(self.stems)}


def separate_file(
    input_path: Path,
    output_dir: Path,
    *,
    model_name: str = DEFAULT_MODEL,
    stems: Sequence[str] | None = None,
    audio_format: str = ".wav",
    device: str | None = None,
    model_dir: Path | None = None,
    overlap: float | None = None,
    start: float | None = None,
    end: float | None = None,
    on_progress: Progress | None = None,
) -> dict[str, Path]:
    """Separate `input_path` into stem audio files inside `output_dir`."""
    suffix = audio_format if audio_format.startswith(".") else f".{audio_format}"
    if model_name not in MODELS:
        raise ValueError(
            f"Unknown separation model {model_name!r}; choose from {', '.join(MODELS)}."
        )
    available_stems = MODELS[model_name]
    if stems is not None:
        unknown = [s for s in stems if s not in available_stems]
        if unknown:
            raise ValueError(
                f"Unknown stem(s) {', '.join(unknown)} for {model_name}; "
                f"available: {', '.join(available_stems)}."
            )
    mix, _ = load_audio(input_path, target_sr=SAMPLE_RATE, stereo=True, start=start, end=end)
    tuning = {} if overlap is None else {"overlap": overlap}
    separator: Separator | roformer.VocalSeparator
    if model_name == ROFORMER:
        separator = roformer.VocalSeparator(device=device, model_dir=model_dir)
    else:
        separator = Separator(model_name, device=device, model_dir=model_dir)
    separated = separator.separate_array(mix, on_progress=on_progress, **tuning)
    wanted = set(stems) if stems is not None else set(separated)
    written: dict[str, Path] = {}
    for name, audio in separated.items():
        if name not in wanted:
            continue
        dest = output_dir / f"{name}{suffix}"
        save_audio(dest, audio, SAMPLE_RATE)
        written[name] = dest
    return written
