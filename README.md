<p align="center">
  <img src="https://raw.githubusercontent.com/karanshukla/vinoSpeak/main/docs/assets/vinospeak.svg" width="112" alt="The vinoSpeak mark: a white speaker with two green sound waves on the dark vino tile">
</p>

# vinoSpeak

[![PyPI](https://img.shields.io/pypi/v/vinospeak?logo=pypi&logoColor=white)](https://pypi.org/project/vinospeak/)
[![Python](https://img.shields.io/pypi/pyversions/vinospeak)](https://pypi.org/project/vinospeak/)
[![License](https://img.shields.io/badge/license-MIT-blue)](https://github.com/karanshukla/vinoSpeak/blob/main/LICENSE)
[![CI](https://github.com/karanshukla/vinoSpeak/actions/workflows/ci.yml/badge.svg)](https://github.com/karanshukla/vinoSpeak/actions/workflows/ci.yml)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)

Local text-to-speech on Intel NPU, GPU, or CPU using Kokoro-82M INT8 on OpenVINO,
plus optional stem separation and note transcription (`vinospeak[music]`).
OpenVINO telemetry is disabled.

- Reads plain text, stdin, Markdown, PDFs/DOCX/slides (via [vinoSearch](https://github.com/karanshukla/vinoSearch)), and [vinoWhisper](https://github.com/karanshukla/vinoWhisper) `.vwsession` files.
- Streams the first sentence while synthesizing the rest, with voice blending, speed control, SSML, and a TOML pronunciation lexicon.
- Plays through PipeWire, PulseAudio, or ALSA, or writes WAV, FLAC, OGG, Opus, or MP3 files with `.srt`/`.vtt` subtitles.
- Optional local translation via SmolLM3-3B (shared with vinoWhisper) into Spanish, French, Italian, Portuguese, or English.
- Optional music tools (`vinospeak[music]`): HTDemucs stem separation, Mel-Band RoFormer vocal separation on the NPU, Basic Pitch and pYIN transcription, live stem mixing, and MIDI verification.
- Includes an OpenAI-compatible `/v1/audio/speech` HTTP server (`--http`), a [desktop window](gui/), and a Python API.

<p align="center"><img src="docs/assets/gui.svg" width="800" alt="The vinoSpeak desktop window showing a search via vinoSearch, reading it aloud in the player bar, and a vinoWhisper session."></p>

## Install

Install into your home directory without `sudo`:

```bash
curl -fsSL https://github.com/karanshukla/vinoSpeak/releases/latest/download/install.sh | bash
vinospeak "Hello."
```

Pass `-s -- --gui` after `bash` to install the desktop window too. Run
`vinospeak-upgrade` to update or `vinospeak-upgrade --uninstall` to remove
vinoSpeak and its cached model.

With [uv](https://docs.astral.sh/uv/) (Python 3.11 or newer):

```bash
uv tool install vinospeak
```

See [docs/install.md](docs/install.md) for source builds, the desktop window,
distro notes, and audio players.

## Requirements

- Linux: `uv` manages Python, and the wheels bundle `espeak-ng` and `libsndfile`.
- Audio player: `pw-play`, `paplay`, or `aplay` for speaker playback (not needed with `--output`).
- Accelerator: `--device NPU` (default) requires the Intel NPU driver; `--device CPU` works with no extra driver.

Models are cached in `~/.cache/vinospeak/` (and `~/.local/share/vinowhisper/models/` if you enable translation).

## Usage

```bash
vinospeak "Hello from vinoSpeak."                  # play aloud
vinospeak "Hello." --output hello.wav              # save audio (.wav .flac .ogg .opus .mp3)
vinospeak --file notes.md --output notes.mp3 --subtitles notes.srt
vinospeak --file notes.md                          # read Markdown aloud
vinospeak --file notes.md --print-text             # preview spoken text without loading the model
some-command | vinospeak --file -                  # plain text from stdin
vinospeak --file session.vwsession                 # read a vinoWhisper session summary
vinospeak '<speak>Wait.<break time="1s"/><voice name="bm_george">Done.</voice></speak>'
vinospeak "Hola." --voice ef_dora --speed 1.2 --device CPU
vinospeak --file notes.md --translate fr-fr        # requires --download-translation-model
vinospeak "Hello." --voice "af_heart(2)+bm_george(1)"
```

| Option | Description |
|---|---|
| `--voice`, `--speed` | Voice ID (default `af_heart`) or blend (`af_heart(2)+bm_george(1)`); speed `0.5`–`2.0` |
| `--list-voices` | List voices with language and accent |
| `--language` | Override the voice's default language |
| `--output`, `--subtitles` | Save audio (format from extension) and optional `.srt` / `.vtt` subtitles |
| `--device` | `NPU` (default), `GPU`, or `CPU` |
| `--audio-device` | PipeWire/PulseAudio sink name or ALSA device |
| `--kind` | Override file detection (`plain`, `markdown`, or `document`) |
| `--translate`, `--download-translation-model` | Translate locally (`es`, `fr-fr`, `it`, `pt-br`, `en-us`, `en-gb`) |
| `--lexicon` | Custom TOML lexicon (default `~/.config/vinospeak/lexicon.toml`) |
| `--part` | `summary` or `transcript` for a `.vwsession` file |
| `--http [HOST:]PORT` | Serve OpenAI's `/v1/audio/speech` API (default `127.0.0.1:8880`) |
| `--model-status`, `--delete-model` | Inspect or delete the cached Kokoro model |
| `--model-dir` | Load an unverified local model directory |

Run `vinospeak --help` for all options, or `vinospeak-doctor` to check your setup (`--json` for bug reports).

### Python API

```python
from vino_speak import Synthesizer

synth = Synthesizer("NPU")  # compiles once; reuse it
audio = synth.synthesize("Hello.")  # audio.samples (float32), audio.sample_rate
```

## Documentation

- [docs/install.md](docs/install.md) — installation, desktop window, distro notes, and audio players
- [docs/usage.md](docs/usage.md) — file formats, translation, SSML, lexicons, HTTP API, music tools, and Python API
- [docs/architecture.md](docs/architecture.md) — module layout and design notes
- [gui/README.md](gui/README.md) — desktop window controls, settings, and headless testing
- [SECURITY.md](SECURITY.md) — privacy, HTTP server safeguards, and model verification
- [CONTRIBUTING.md](CONTRIBUTING.md) — development setup, tests, and releases
