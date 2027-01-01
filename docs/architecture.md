# Architecture

Design notes for vinoSpeak.

## Layout

| Module | Responsibility |
|---|---|
| `vino_speak/tts.py` | `Synthesizer` and one-shot `synthesize()` / `speak()` |
| `vino_speak/text.py` | `chunks()` sentence and clause splitting |
| `vino_speak/german.py` | German voices, run by OpenVINO directly |
| `vino_speak/playback.py` | `Speech` thread pipeline into `pw-play`/`paplay`/`aplay` |
| `vino_speak/model.py` | Cache layout, pinned downloads, and SHA-256 verification |
| `vino_speak/readable.py` | Markdown, extracted document, and plain-text normalization |
| `vino_speak/epub.py` | EPUB text, cut into chapters at its table of contents |
| `vino_speak/book.py` | A file as titled chapters |
| `vino_speak/audiobook.py` | `.m4b` through ffmpeg, or a folder with a file for each chapter |
| `vino_speak/session.py` | Reads vinoWhisper `.vwsession` bundles |
| `vino_speak/serve.py` | `vinospeak --serve` JSON-lines worker for the GUI |
| `vino_speak/api_server.py` | `vinospeak --http` OpenAI-compatible HTTP server |
| `vino_speak/translate.py` | Opt-in local translation with SmolLM3-3B |
| `vino_speak/music/` | `vinospeak[music]` stem separation, note transcription, and playback |
| `vino_speak/cli.py`, `doctor.py` | `vinospeak` and `vinospeak doctor` entry points |
| `vino_speak/ovfetch.py` | Parses `ovfetch detect` and preloads the NPU compiler |
| `gui/` | Desktop window (Rust, egui); see [gui/README.md](../gui/README.md) |

Importing `vino_speak` does not import OpenVINO, NumPy, or `huggingface_hub`;
heavy imports happen inside `Synthesizer.__init__` and `ensure_model()`.

## Telemetry

OpenVINO bundles `openvino_telemetry`, loaded when `openvino` is imported. If
`~/intel/openvino_telemetry` is absent, OpenVINO treats that as opt-in consent
and sends analytics.

`vino_speak/__init__.py` sets `sys.modules["openvino_telemetry"] = None` before
any OpenVINO import so `ovc` falls back to its no-op stub, leaving the user's
global consent file untouched for other tools (`tests/test_telemetry.py`).

## NPU compiler preload & compile cache

If the system NPU driver omits a compiler, `ovfetch npu install` installs
Intel's into `~/.local/lib/ovfetch-npu`. `ovfetch.preload()` `dlopen`s each
library in `ovfetch-preload.txt` with `RTLD_GLOBAL` in file order before the
first OpenVINO `Core()` or pipeline (loading the driver before the Level Zero
loader crashes). Failure is fatal only when targeting the NPU.

Every pipeline sets `CACHE_DIR` to `ov-cache/` alongside the model files so
subsequent runs reuse compiled blobs. `vinospeak --serve` also synthesizes and
discards `"Ready."` at startup to pay the first-call warmup ahead of time.

## GPU compiles with the P-cores parked

When the process may run only on LP E-cores, OpenVINO's streams table for the
GPU plugin's threads comes out empty, and `compile_model` segfaults in
`IStreamsExecutor::Config::update_executor_config`
([openvino#39088](https://github.com/openvinotoolkit/openvino/issues/39088),
fix in review as #39258). intel_lpmd causes exactly that on the Wildcat Lake
laptop (Core 5 320): while idle it parks the P-cores (CPUs 0-1) in
`user.slice`'s cpuset, so a GPU compile that starts from idle crashes.

`model.gpu_workaround()` is true for a GPU device when this process's affinity
spans several CPUs and none is in `/sys/devices/cpu_core/cpus`. Then every GPU
compile gets `COMPILATION_NUM_THREADS=1`, and Kokoro also skips `CACHE_DIR`:
loading its GPU kernel cache (`.cl_cache`) crashed even on one thread. The
caches for SmolLM3 (translation) and htdemucs load fine on one thread, so they
stay. With a P-core in reach nothing changes.

Measured 2026-12-20, OpenVINO 2026.5.1, `taskset -c 2-5`:

| Compile | Default | Workaround |
|---|---|---|
| htdemucs `split/mid.xml` on GPU | crashed 3 of 3 | 5 of 5 ok |
| Kokoro on GPU | crashed 2 of 2 | 3 of 3 ok |
| Kokoro on GPU, one thread, from `CACHE_DIR` | crashed 2 of 3 | (cache skipped) |
| SmolLM3 on GPU (warm `CACHE_DIR` with the workaround) | segfault | 2 of 2 ok |

The cost applies only while the P-cores are parked. One thread adds about 0.1 s
to a cold htdemucs transformer compile (1.35 s to 1.49 s). Skipping the cache
makes Kokoro's GPU load about 4 s instead of 0.5 s. The NPU and CPU compile
fine under the same mask. Tracked in #146; remove this once the pinned release
has the fix.

## ovfetch

`ovfetch detect` reports the OpenVINO version range tested with the host's NPU
driver. Because those bounds are conservative ("untested" rather than "known to
fail"), `vinospeak doctor` reports mismatches as warnings and never blocks NPU
execution. vinoSpeak installs OpenVINO GenAI from pip rather than ONNX Runtime,
so it never runs `ovfetch install`.

## Chunking and text normalization

`chunks()` isolates the first sentence (or first clause on long sentences), then
grows subsequent chunks up to the chunk limit to minimize pipeline calls while
staying ahead of audio playback. Abbreviations and initials (`e.g.`, `Dr.`) do
not split chunks so Kokoro does not drop pitch mid-sentence.

Outside English, Kokoro returns an empty waveform when text ends with certain
punctuation or symbols (such as quotes, dashes, or `< > | _ ~`).
`speakable_end()` strips trailing runs of those characters for non-English text
while keeping symbols Kokoro pronounces normally (`%`, `&`, `+`).

Inline Markdown regexes in `readable.py` stop at the next opening delimiter so
unclosed markup stays linear (`test_unclosed_inline_markup_is_linear`). In
extracted documents (`--kind document`), hyphenated line breaks rejoin only when
both halves are lowercase.

## Voices and SSML

Voice embeddings are combined as a weighted mean and cached by canonical key
(`voices.canonical`). Japanese and Mandarin voices are omitted because OpenVINO
GenAI's Kokoro pipeline rejects `ja` and `zh`.

All spoken input passes through `script.plan()`, which parses SSML segments,
applies plain-text lexicon respellings (OpenVINO GenAI ignores inline IPA
phonemes), and splits chunks before loading the model so syntax or lexicon
errors fail immediately.

## German

Kokoro-82M has no German voice and GenAI's pipeline refuses `de`, but Kokoro has
been fine-tuned on German. `german.py` runs two of those voices, Martin and
Victoria (kikiri-tts, Apache-2.0), from soniqo's ONNX exports, which OpenVINO
reads without converting.

- **Separate models.** The fine-tune changes every weight, so each voice is a
  model of its own, loads at its first use, and can't be blended.
- **Phonemes.** espeak-ng's German IPA with misaki's folding, as in training,
  except that short ü is written `y`. It gives the exports' own dictionary
  spelling for 99.7% of 2,000 random words (2026-12-24).
- **Static graph.** 128 tokens in, 5 s out. `parts()` cuts the phonemes to fit,
  and a part that fills the 5 s is said again in halves. A clause too long for
  one part is cut between words; the silence there is trimmed, but the voice's
  melody still restarts.
- **NPU.** Static shapes are what the NPU needs, but no one has run these voices
  on one yet. A failed compile moves on to the GPU, then the CPU.

On the linuxlab VM's CPU (2026-12-24, one thread, other work running), Whisper
small misheard 1 word of 104 for each voice, and 6 for Piper's Thorsten. A second of speech took about 4.5 s
to make, against 2 to 4 s for Kokoro's English. The compiled copy is
about 340 MB a voice there. It sits in the voice's own folder, so
`--delete-voice` removes it too.

Models considered for German (#85), 2026-12-24:

| Model | German weights | Why (not) |
|---|---|---|
| Kokoro, Martin and Victoria | Apache-2.0 | Used: Kokoro's architecture, loads in OpenVINO |
| Kokoro, Anna and Kerstin exports | Apache-2.0 | OpenVINO 2026.5.1 can't convert their ONNX (`SplitToSequence`, `Conv`) |
| Piper, Thorsten | voice data CC0 | Runs in OpenVINO and is about 8x faster on the CPU; a different architecture. The fallback if the NPU refuses Kokoro |
| Supertonic 3 | OpenRAIL-M | 31 languages in 400 MB of ONNX; not run here. The one to look at next for more languages |
| Pocket TTS | CC BY 4.0 | Generates step by step with a KV cache, on PyTorch or its own Rust CPU runtime; no OpenVINO export |
| Phonon 40M | CC BY-NC 4.0, gated | Non-commercial, needs a Hugging Face login, own runtime; its Apache-2.0 31M model is English only |

## Translation

`--translate` runs SmolLM3-3B through OpenVINO GenAI's `LLMPipeline` with
greedy decoding and `/no_think`, matching vinoWhisper's export and pins. It loads
lazily on the first translation and unloads after an idle timeout. Text is
split with `chunks()` and streamed piece by piece on a background thread,
translating one piece ahead while the previous piece plays.

- **Shared storage:** Stored in `$XDG_DATA_HOME/vinowhisper/models/SmolLM3-3B-int4-cw-ov/`
  so vinoWhisper and vinoSpeak share one copy.
- **Deletion:** `--delete-translation-model` preserves any copy marked as used
  by vinoWhisper (`.vinowhisper-verified`) and deletes only vinoSpeak's compiled
  cache in `$XDG_DATA_HOME/vinospeak/translation/`.
- **Flatpak fallback:** If no native copy exists, vinoSpeak can read from
  vinoWhisper's Flatpak data directory after verifying file hashes once and
  caching file metadata (`size`, `mtime`, `ctime`, `inode`).
- **Prompting:** Prompts wrap the source text in `<text>` tags and repeat the
  target language in both system and user messages; `tidy()` strips reasoning
  blocks and anything after a closing `</text>`.

## Playback

Players are probed in order: `pw-play` (only if `--raw` is supported),
`paplay`, then `aplay`. `Speech` uses separate synthesis and playback threads
connected by a single-chunk queue so audio stays continuous without buffering
far ahead if stopped. Volume scaling happens on float32 samples before writing
to the player pipe, and progress is tracked by character share of the source
text.

## The sentence being spoken

`vinospeak --serve` sends a `sentence` event as playback enters each one, in
characters of the text it was sent, so the window needs no sentence rules of its
own. `Sentences` in `serve.py` weighs each sentence by its respelled length, as
progress does. Inside a chunk (up to 400 characters) the position is still
estimated from character share, so the mark can change a little early or late
mid-chunk; it is right again at the next chunk.

The window keeps the sentence's first 120 characters with the position. If the
file changes, it looks for that sentence and takes the copy nearest to the old
position, or the old position itself when the sentence is gone. SSML has no
positions, since it can only be read from the start.

## Chapters in the window

`vinospeak --print-chapters` gives the window an EPUB's chapters with their text.
The window joins them with a blank line, which is exactly what `--print-text`
prints, so the worker, the kept positions and saving still see one text, and a
chapter is only an offset into it. A chapter is asked for at the middle of its
first character because the request's `from` is a rounded share. If the option
fails (an older vinospeak), the window falls back to `--print-text` and shows
the book without chapters.

## Model verification and sessions

Downloads are pinned to a Hugging Face commit with per-file SHA-256 digests. A
`.vinospeak-verified` stamp allows subsequent runs to skip full re-hashing when
file sizes match; a file lock coordinates downloads and deletion.

`.vwsession` bundles are read directly with `zipfile` after validating the
`mimetype` header, entry count, and bounded read limits (`tests/test_session.py`).
Transcript date headings use an English month list so host process locales do
not feed non-English month names into an English voice.

## Audiobooks

libsndfile can't write AAC, so an `.m4b` goes through the system's `ffmpeg`. It
runs twice: once to encode the speech as it is synthesized, and once to copy
that with the chapter marks, since a chapter's length is known only after it has
been spoken. Without `ffmpeg` each chapter becomes an MP3 in a folder. Both are
built in a hidden folder beside the destination and moved there when whole.

`epub.py` reads the package, contents and pages with `html.parser`, which
expands no XML entities, and caps what it reads from the zip
(`tests/test_epub.py`).

## Shared with the window

The Rust GUI and Python CLI share a layout and formatting contract tested
against `tests/fixtures/shared_with_window.json`:

- **Cache path:** `$XDG_CACHE_HOME/vinospeak` (fallback `~/.cache/vinospeak`),
  containing `kokoro-82m-int8-ov/` and `ov-cache/`.
- **Disk usage:** Regular file sizes at any depth, without following symlinks.
- **Size formatting:** Decimal units (`kB`, `MB`, `GB`), half-to-even rounding.
- **Skipped code marker:** `"Code skipped."` (`readable.CODE_SKIPPED`).

`vinospeak --model-status` reports model and compile caches separately; the GUI
shows the combined cache total.

## Media controls

The GUI registers `org.mpris.MediaPlayer2.vinospeak` on the D-Bus session bus
and writes the app icon to `$XDG_RUNTIME_DIR` for `mpris:artUrl`. Track duration
and position are estimated from character count divided by Kokoro's average
speaking rate scaled by playback speed, and `Seeked` is only emitted on new
readings or meaningful position divergence to avoid desktop widget jitter.

## Music

`vinospeak[music]` runs OpenVINO exports of HTDemucs (stems) and Basic Pitch
(notes) without PyTorch or TensorFlow:

- **HTDemucs:** `stft.py` runs the complex STFT and masking in NumPy, packing
  channels as `[Re c0, Im c0, Re c1, Im c1]`. The GPU executes in `f32` because
  default `fp16` degrades separation quality. For `htdemucs`, `--device NPU`
  uses split IRs (encoder/decoder on NPU, cross-transformer on GPU); `htdemucs_6s`
  runs on GPU.
- **Mel-Band RoFormer (`mel_roformer`):** Kimberley Jensen's vocal model (MIT),
  exported by vinoSpeak to `arankays/melroformer-vocals-ov`. The IR is the band
  split, the transformer layers and the mask estimator; `roformer.py` does the
  STFT, the gather into 60 overlapping mel bands, the mask averaging and the
  iSTFT in NumPy. The IR takes 2.5 s chunks (251 frames), not the 8 s the model
  was trained on, because the 8 s graph doesn't compile for the NPU: on
  2026-12-20 (Wildcat Lake, 15 GB, OpenVINO 2026.5.1) it ran 14 min, reached
  5.1 GB and was killed by the kernel for memory. The 2.5 s graph compiles in
  146 s under 7 GB and separates a 1 min 45 s song in 57 s with 50% overlap,
  against 5 min 46 s for PyTorch on the CPU. Its vocals correlate at 0.992 with
  PyTorch's 8 s chunks and differ by −18 dB, spread evenly with no peaks at chunk
  seams; each stem's share of every band agreed to within 0.7 points. The song
  has screamed vocals over downtuned guitars. By ear RoFormer separated them
  far better than HTDemucs, though the band statistics of the two models'
  vocal stems were close, so that judgement is from listening, not a metric.
- **Basic Pitch:** Output tensors are mapped explicitly by node order (contour,
  note, onset) rather than position.
- **pYIN (`pitch`):** Uses an `E1` lower bound so low bass notes are not octave-clamped.

