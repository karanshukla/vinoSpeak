<p align="center"><img src="https://raw.githubusercontent.com/karanshukla/vinoSpeak/main/docs/assets/vinospeak.svg" width="96" height="96" alt="vinoSpeak logo"></p>

<h1 align="center">vinoSpeak</h1>

<p align="center">Text-to-speech for Linux, running locally on your Intel NPU.</p>

<p align="center"><img src="https://raw.githubusercontent.com/karanshukla/vinoSpeak/main/docs/assets/gui.svg" width="800" alt="The vinoSpeak window: searching for a file, reading it aloud in the player bar, then reading a vinoWhisper session"></p>

vinoSpeak reads your files aloud, from the terminal or a desktop window. It runs Kokoro-82M on OpenVINO, and your text stays on your machine. OpenVINO's telemetry is blocked.

## What it does

- Reads text, Markdown, EPUB and [vinoWhisper](https://github.com/karanshukla/vinoWhisper) sessions. PDFs, DOCX and slides work through [vinoSearch](https://github.com/karanshukla/vinoSearch).
- Starts on the first sentence while it works on the rest.
- Saves to WAV, FLAC, OGG, Opus or MP3, with subtitles.
- Turns an EPUB or Markdown file into an audiobook with chapters.
- Speaks English, Spanish, French, Italian, Portuguese, Hindi and German.
- Blends voices, changes speed, and takes SSML and your own pronunciations.
- Translates before reading, with a local model.
- Splits songs into stems and transcribes notes (`vinospeak[music]`).
- Serves OpenAI's `/v1/audio/speech` API, so tools written for OpenAI can use it.

## Install

```bash
curl -fsSL https://github.com/karanshukla/vinoSpeak/releases/latest/download/install.sh | bash
```

No `sudo` needed. You get the window too. For the terminal command without it, add `-s -- --no-gui` after `bash`.

| To | Run |
|---|---|
| Install with uv instead | `uv tool install vinospeak` (Python 3.11 or newer) |
| Check the install | `vinospeak doctor` |
| Upgrade | `vinospeak-upgrade` |
| Add or drop the window later | `vinospeak-upgrade --gui` or `vinospeak-upgrade --no-gui` |
| Uninstall | `vinospeak-upgrade --uninstall` (removes the model too) |

## Requirements

- An Intel NPU with its driver. Without one it runs on the GPU or CPU.
- `pw-play`, `paplay` or `aplay` to hear it. Saving to a file needs none of them.

## Usage

```bash
vinospeak "Hello."
vinospeak --file notes.md
vinospeak --file notes.md --output notes.mp3 --subtitles notes.srt
vinospeak --file book.epub --output book.m4b             # an audiobook; needs ffmpeg
some-command | vinospeak --file -
vinospeak "Hola." --voice ef_dora --speed 1.2
vinospeak "Hello." --voice "af_heart(2)+bm_george(1)"    # blend two voices
vinospeak --file notes.md --translate fr-fr              # run --download-translation-model first
vinospeak --http 8880                                    # serve the API on 127.0.0.1
```

`--list-voices` lists the voices, `--audio-device` picks the output, and `--help` has the rest.

From Python:

```python
from vino_speak import Synthesizer

synth = Synthesizer("NPU")  # compiles once; reuse it
audio = synth.synthesize("Hello.")  # audio.samples (float32), audio.sample_rate
```

## Docs

[Installing](https://github.com/karanshukla/vinoSpeak/blob/main/docs/install.md) · [Usage](https://github.com/karanshukla/vinoSpeak/blob/main/docs/usage.md) · [Desktop window](https://github.com/karanshukla/vinoSpeak/blob/main/gui/README.md) · [Architecture](https://github.com/karanshukla/vinoSpeak/blob/main/docs/architecture.md) · [Contributing](https://github.com/karanshukla/vinoSpeak/blob/main/CONTRIBUTING.md) · [Security](https://github.com/karanshukla/vinoSpeak/blob/main/SECURITY.md) · [Changelog](https://github.com/karanshukla/vinoSpeak/blob/main/CHANGELOG.md)

## License

[MIT](https://github.com/karanshukla/vinoSpeak/blob/main/LICENSE). Part of [vinoPilot](https://vinopilot.ca): Copilot+ PC features for Linux, running locally on an Intel NPU.
