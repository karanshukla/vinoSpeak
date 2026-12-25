"""Polyphonic note transcription using split Basic Pitch OpenVINO IRs.

Basic Pitch's log-CQT front end underflows in fp16 on NPU/GPU, so the graph is
split after `normalized_log`: the front end always runs on CPU and the backbone
runs on the requested device (NPU by default).
"""

from __future__ import annotations

import math
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import devices
from ..model import compile_properties
from .audio import load_audio
from .midi import Note, write_midi
from .models import BASIC_PITCH_PINS, ensure_music_model, find_ir, open_core
from .note_creation import (
    ANNOT_N_FRAMES,
    ANNOTATIONS_N_SEMITONES,
    AUDIO_N_SAMPLES,
    AUDIO_SAMPLE_RATE,
    CONTOURS_BINS_PER_SEMITONE,
    FFT_HOP,
    min_note_length_frames,
    output_to_notes_polyphonic,
)

if TYPE_CHECKING:
    import numpy as np

DEFAULT_DEVICE = devices.AUTO_DEVICE
DEFAULT_ONSET_THRESHOLD = 0.5
DEFAULT_FRAME_THRESHOLD = 0.3
DEFAULT_MIN_NOTE_LENGTH_MS = 127.70

OVERLAP_FRAMES = 30
OVERLAP_SAMPLES = OVERLAP_FRAMES * FFT_HOP
HOP_SAMPLES = AUDIO_N_SAMPLES - OVERLAP_SAMPLES

_FRONTEND_CANDIDATES = (
    "frontend.xml",
    "cqt.xml",
    "basic_pitch_frontend.xml",
    "frontend/openvino_model.xml",
    "cqt/openvino_model.xml",
)
_BACKBONE_CANDIDATES = (
    "backbone.xml",
    "basic_pitch_backbone.xml",
    "backbone/openvino_model.xml",
    "openvino_model.xml",
)

Progress = Callable[[int, int], None]


def window_audio(audio: np.ndarray) -> tuple[np.ndarray, int]:
    """Slice 1-D 22050 Hz mono audio into overlapping `(n_windows, AUDIO_N_SAMPLES)` chunks."""
    import numpy

    arr = numpy.asarray(audio, dtype=numpy.float32)
    orig_len = int(arr.shape[0])
    padded = numpy.concatenate([numpy.zeros(OVERLAP_SAMPLES // 2, dtype=numpy.float32), arr])
    windows: list[np.ndarray] = []
    for start in range(0, len(padded), HOP_SAMPLES):
        chunk = padded[start : start + AUDIO_N_SAMPLES]
        if len(chunk) < AUDIO_N_SAMPLES:
            chunk = numpy.pad(chunk, (0, AUDIO_N_SAMPLES - len(chunk)), mode="constant")
        windows.append(chunk)
    return numpy.stack(windows, axis=0), orig_len


def unwrap_output(output: np.ndarray, audio_original_length: int) -> np.ndarray:
    """Stitch overlapping `(n_windows, ANNOT_N_FRAMES, bins)` predictions into `(T, bins)`."""
    import numpy

    n_olap = OVERLAP_FRAMES // 2
    trimmed = output[:, n_olap : output.shape[1] - n_olap, :]
    unwrapped = trimmed.reshape(-1, output.shape[-1])
    n_output_frames = int(math.floor(audio_original_length * (ANNOT_N_FRAMES / AUDIO_N_SAMPLES)))
    return numpy.asarray(unwrapped[:n_output_frames], dtype=numpy.float32)


def _port_name(port: Any) -> str:
    try:
        return str(port.any_name or "")
    except RuntimeError:  # OpenVINO raises for a tensor with no names
        return ""


def _output_index(label: str, position: int) -> int:
    """TF exports Basic Pitch's outputs as `StatefulPartitionedCall:N`, N in key order
    contour, note, onset, whatever order the IR lists them (pinned by
    `test_music_engines.py::test_notes_orders_unnamed_outputs_by_tf_index`)."""
    _, colon, suffix = label.rpartition(":")
    return int(suffix) if colon and suffix.isdigit() else position


def _extract_posteriors(
    compiled: Any,
    raw_outputs: Any,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Map compiled backbone outputs to `(frames, onsets, contours)` regardless of order."""
    import numpy

    named: dict[str, np.ndarray] = {}
    by_shape_88: list[tuple[int, np.ndarray]] = []
    contours: np.ndarray | None = None

    for idx, port in enumerate(compiled.outputs):
        arr = numpy.asarray(raw_outputs[compiled.output(idx)], dtype=numpy.float32)
        if arr.ndim == 3:
            arr = arr[0]
        label = _port_name(port).lower()
        if (
            "contour" in label
            or arr.shape[-1] == ANNOTATIONS_N_SEMITONES * CONTOURS_BINS_PER_SEMITONE
        ):
            contours = arr
        elif "onset" in label:
            named["onset"] = arr
        elif "note" in label or "frame" in label:
            named["note"] = arr
        elif arr.shape[-1] == ANNOTATIONS_N_SEMITONES:
            by_shape_88.append((_output_index(label, idx), arr))

    unnamed = [arr for _, arr in sorted(by_shape_88, key=lambda pair: pair[0])]
    frames = named.get("note")
    onsets = named.get("onset")
    if frames is None and unnamed:
        frames = unnamed.pop(0)
    if onsets is None and unnamed:
        onsets = unnamed.pop(0)
    if frames is None or onsets is None:
        raise RuntimeError("Basic Pitch backbone did not return frame and onset posteriors.")
    if contours is None:
        contours = numpy.zeros(
            (frames.shape[0], ANNOTATIONS_N_SEMITONES * CONTOURS_BINS_PER_SEMITONE),
            dtype=numpy.float32,
        )
    return frames, onsets, contours


class NoteTranscriber:
    """Loaded split Basic Pitch OpenVINO pipeline (CPU front end + NPU/device backbone)."""

    def __init__(
        self,
        *,
        device: str = DEFAULT_DEVICE,
        model_dir: Path | None = None,
    ) -> None:
        requested = (device or DEFAULT_DEVICE).strip()
        resolved = ensure_music_model("basic-pitch-npu-ov", BASIC_PITCH_PINS, model_dir=model_dir)
        core = open_core(requested)

        try:
            frontend_ir = find_ir(resolved, _FRONTEND_CANDIDATES)
            backbone_ir = find_ir(resolved, _BACKBONE_CANDIDATES)
        except FileNotFoundError:
            frontend_ir = None
            backbone_ir = find_ir(resolved, _BACKBONE_CANDIDATES)

        if frontend_ir is not None and frontend_ir != backbone_ir:
            # Front end stays on CPU: fp16 on NPU/GPU underflows log-CQT.
            self._frontend: Any = core.compile_model(str(frontend_ir), "CPU")
        else:
            self._frontend = None

        avail = getattr(core, "available_devices", None)
        last_error: RuntimeError | None = None
        for candidate in devices.candidates(requested, available_devices=avail):
            try:
                self._backbone: Any = core.compile_model(
                    str(backbone_ir), candidate, compile_properties(candidate)
                )
            except RuntimeError as error:
                last_error = error
                continue
            self.device = candidate
            break
        else:
            assert last_error is not None
            raise last_error

    def _infer_window(self, chunk: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        import numpy

        batch = chunk[numpy.newaxis, :, numpy.newaxis].astype(numpy.float32, copy=False)
        if self._frontend is not None:
            fe_rank = len(self._frontend.inputs[0].get_partial_shape())
            fe_in = batch if fe_rank == 3 else batch[:, :, 0]
            fe_out = self._frontend([fe_in])[self._frontend.output(0)]
            raw = self._backbone([fe_out])
        else:
            bb_rank = len(self._backbone.inputs[0].get_partial_shape())
            bb_in = batch if bb_rank == 3 else batch[:, :, 0]
            raw = self._backbone([bb_in])
        return _extract_posteriors(self._backbone, raw)

    def predict(
        self,
        audio: np.ndarray,
        *,
        on_progress: Progress | None = None,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Run Basic Pitch on 22050 Hz mono audio and return `(frames, onsets, contours)`."""
        import numpy

        windows, orig_len = window_audio(audio)
        frames_list: list[np.ndarray] = []
        onsets_list: list[np.ndarray] = []
        contours_list: list[np.ndarray] = []

        for done, chunk in enumerate(windows, 1):
            f, o, c = self._infer_window(chunk)
            frames_list.append(f)
            onsets_list.append(o)
            contours_list.append(c)
            if on_progress is not None:
                on_progress(done, len(windows))

        frames = unwrap_output(numpy.stack(frames_list, axis=0), orig_len)
        onsets = unwrap_output(numpy.stack(onsets_list, axis=0), orig_len)
        contours = unwrap_output(numpy.stack(contours_list, axis=0), orig_len)
        return frames, onsets, contours


def transcribe_notes(
    input_path: Path,
    *,
    output_midi: Path | None = None,
    device: str = DEFAULT_DEVICE,
    model_dir: Path | None = None,
    onset_threshold: float = DEFAULT_ONSET_THRESHOLD,
    frame_threshold: float = DEFAULT_FRAME_THRESHOLD,
    min_note_length_ms: float = DEFAULT_MIN_NOTE_LENGTH_MS,
    min_freq: float | None = None,
    max_freq: float | None = None,
    start: float | None = None,
    end: float | None = None,
    on_progress: Progress | None = None,
) -> list[Note]:
    """Transcribe polyphonic notes from `input_path` and optionally save MIDI."""
    audio, _ = load_audio(input_path, target_sr=AUDIO_SAMPLE_RATE, mono=True, start=start, end=end)
    transcriber = NoteTranscriber(device=device, model_dir=model_dir)
    frames, onsets, contours = transcriber.predict(audio, on_progress=on_progress)
    notes = output_to_notes_polyphonic(
        frames,
        onsets,
        contours,
        onset_threshold=onset_threshold,
        frame_threshold=frame_threshold,
        min_note_len=min_note_length_frames(min_note_length_ms),
        min_freq=min_freq,
        max_freq=max_freq,
    )
    if output_midi is not None:
        write_midi(output_midi, notes)
    return notes
