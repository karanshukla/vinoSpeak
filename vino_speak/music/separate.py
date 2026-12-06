"""Stem separation with HTDemucs / htdemucs_6s on OpenVINO without PyTorch.

STFT, iSTFT and complex-as-channels (CaC) packing stay in NumPy (`stft.py`) so
OpenVINO only runs the real-valued network. Defaults to GPU because HTDemucs
does not compile cleanly on the NPU.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .audio import load_audio, save_audio
from .models import (
    HTDEMUCS_REPO_ID,
    ensure_music_model,
    find_ir,
    open_core,
)
from .stft import channels_to_complex, complex_to_channels, htdemucs_ispec, htdemucs_spec

if TYPE_CHECKING:
    import numpy as np

SAMPLE_RATE = 44100
DEFAULT_DEVICE = "GPU"
DEFAULT_MODEL = "htdemucs"
DEFAULT_SEGMENT_S = 7.8
DEFAULT_OVERLAP = 0.25

STEMS_4 = ("drums", "bass", "other", "vocals")
STEMS_6 = ("drums", "bass", "other", "vocals", "guitar", "piano")

MODELS: dict[str, tuple[tuple[str, ...], str]] = {
    "htdemucs": (STEMS_4, HTDEMUCS_REPO_ID),
    "htdemucs_6s": (STEMS_6, HTDEMUCS_REPO_ID),
}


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


def _compile_config(device: str) -> dict[str, str]:
    """GPU defaults to fp16, which wrecks HTDemucs's output (pinned by
    `test_music_engines.py::test_separator_compiles_gpu_in_f32`)."""
    return {"INFERENCE_PRECISION_HINT": "f32"} if device.upper().startswith("GPU") else {}


class Separator:
    """Loaded HTDemucs OpenVINO pipeline for 4- or 6-stem separation."""

    def __init__(
        self,
        model_name: str = DEFAULT_MODEL,
        *,
        device: str = DEFAULT_DEVICE,
        model_dir: Path | None = None,
        repo_id: str | None = None,
        segment_s: float = DEFAULT_SEGMENT_S,
    ) -> None:
        if model_name not in MODELS:
            known = ", ".join(MODELS)
            raise ValueError(f"Unknown separation model {model_name!r}; choose from {known}.")
        if device.upper() == "NPU":
            print(
                "Warning: HTDemucs is slow or fails to compile on NPU; GPU is recommended.",
                file=sys.stderr,
            )
        self.model_name = model_name
        self.stems, default_repo = MODELS[model_name]
        resolved_dir = ensure_music_model(
            "htdemucs-ov",
            repo_id or default_repo,
            model_dir=model_dir,
        )
        ir_path = find_ir(resolved_dir, _ir_candidates(model_name))
        core = open_core(device)
        self._compiled = core.compile_model(str(ir_path), device, _compile_config(device))
        self._dual_input = len(self._compiled.inputs) >= 2
        fallback_samples = round(segment_s * SAMPLE_RATE)
        self.segment_samples = _static_segment_samples(self._compiled, fallback_samples)

    def _run_segment(self, segment: np.ndarray) -> np.ndarray:
        """Run one `(2, segment_samples)` stereo chunk through OpenVINO + NumPy iSTFT."""
        import numpy

        batch_wave = segment[numpy.newaxis, :, :].astype(numpy.float32, copy=False)
        if not self._dual_input:
            raw = self._compiled([batch_wave])
            out = numpy.asarray(raw[self._compiled.output(0)], dtype=numpy.float32)
            return numpy.asarray(out[0], dtype=numpy.float32)

        spec = htdemucs_spec(batch_wave)
        cac = complex_to_channels(spec)
        # Match input order by rank: 3-D is waveform (B, 2, L), 4-D is spectrogram (B, 4, F, T).
        first_rank = len(self._compiled.inputs[0].get_partial_shape())
        inputs = [batch_wave, cac] if first_rank == 3 else [cac, batch_wave]
        outputs = self._compiled(inputs)

        wave_out: np.ndarray | None = None
        spec_out: np.ndarray | None = None
        for idx in range(len(self._compiled.outputs)):
            arr = numpy.asarray(outputs[self._compiled.output(idx)], dtype=numpy.float32)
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
    device: str = DEFAULT_DEVICE,
    model_dir: Path | None = None,
    repo_id: str | None = None,
    overlap: float = DEFAULT_OVERLAP,
    start: float | None = None,
    end: float | None = None,
    on_progress: Progress | None = None,
) -> dict[str, Path]:
    """Separate `input_path` into stem audio files inside `output_dir`."""
    suffix = audio_format if audio_format.startswith(".") else f".{audio_format}"
    available_stems = MODELS.get(model_name, ((), ""))[0]
    if stems is not None:
        unknown = [s for s in stems if s not in available_stems]
        if unknown:
            raise ValueError(
                f"Unknown stem(s) {', '.join(unknown)} for {model_name}; "
                f"available: {', '.join(available_stems)}."
            )
    mix, _ = load_audio(input_path, target_sr=SAMPLE_RATE, stereo=True, start=start, end=end)
    separator = Separator(
        model_name,
        device=device,
        model_dir=model_dir,
        repo_id=repo_id,
    )
    separated = separator.separate_array(mix, overlap=overlap, on_progress=on_progress)
    wanted = set(stems) if stems is not None else set(separated)
    written: dict[str, Path] = {}
    for name, audio in separated.items():
        if name not in wanted:
            continue
        dest = output_dir / f"{name}{suffix}"
        save_audio(dest, audio, SAMPLE_RATE)
        written[name] = dest
    return written
