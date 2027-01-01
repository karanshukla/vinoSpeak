# Usage

Run `vinospeak --help` for the full option list.

## Files and input

| Input | Parsed as |
|---|---|
| `.md`, `.markdown`, `.mdx`, `.mkd` | Markdown |
| `.vwsession` | vinoWhisper session (reads summary if present, otherwise transcript) |
| Any other file | Hard-wrapped plain text |
| `-` (stdin) | Plain text |

Use `--kind plain|markdown|document` to override suffix detection.
`document` expects text extracted by
[vinoSearch](https://github.com/karanshukla/vinoSearch), speaking each line as a
separate sentence. Non-UTF-8 files are rejected.

An `.epub` is read in order, without its contents list, page numbers and footnote
markers. Copy-protected (DRM) books are refused. `--print-chapters` prints its
chapters as JSON, each with a title, its depth in the contents and its text; the
window uses it to [turn between them](../gui/README.md#chapters).

For Markdown, headings, list items, and table rows become separate sentences;
links keep their text, images are dropped, bare URLs are read by hostname, and
fenced code blocks become `"Code skipped."`. Pass `--print-text` to inspect
spoken text and exit without loading the model.

## Translating

```bash
vinospeak --download-translation-model
vinospeak --file notes.md --translate es
vinospeak --file notes.md --translate fr-fr --print-text
vinospeak --file notes.md --translate it --output notes-it.mp3 --subtitles notes-it.srt
vinospeak --delete-translation-model
```

Translation uses [SmolLM3-3B](https://huggingface.co/HuggingFaceTB/SmolLM3-3B)
locally and is opt-in (never downloaded automatically). The model is stored in
`~/.local/share/vinowhisper/models/` (`$XDG_DATA_HOME`), sharing one copy with
vinoWhisper (including Flatpak copies); `--delete-translation-model` leaves
copies used by vinoWhisper intact.

The translation model loads on demand on the same `--device` as Kokoro and
unloads when idle. Pass plain text rather than SSML when translating; your
pronunciation lexicon is applied to the translated output.

| `--translate` | Default voice (overridden by `--voice`) |
|---|---|
| `es` | `ef_dora` |
| `fr-fr` | `ff_siwis` |
| `it` | `if_sara` |
| `pt-br` | `pf_dora` |
| `en-us`, `en-gb` | `af_heart`, `bf_emma` |

SmolLM3 does not support Hindi, and German is not a target yet. In the desktop
window, download the model from **Models → Translation** to enable the
**Translate** picker in the player bar.

## SSML

Input starting with `<speak` is parsed as XML/SSML (escape `&` as `&amp;`).
Because Kokoro has no pitch, volume, or emphasis controls, only these tags are
interpreted (other tags read their inner text):

| Element | Behavior |
|---|---|
| `<break time="500ms"/>`, `<break strength="strong"/>` | Pause up to `10 s` (`none` to `x-strong`) |
| `<prosody rate="slow">` | Adjusts speed (`x-slow` `0.5x` to `x-fast` `1.5x`, `80%`, `+20%`, or `1.2`), multiplied by `--speed` and clamped to `0.5`–`2.0` |
| `<voice name="bm_george">` | Switches voice or blend |
| `<lang xml:lang="fr-FR">`, `<speak xml:lang="en-GB">` | Overrides spoken language |
| `<sub alias="World Wide Web Consortium">W3C</sub>` | Speaks the alias text |
| `<say-as interpret-as="characters">API</say-as>` | Spells out content (`characters`, `spell-out`, `digits`, `telephone`) |
| `<p>`, `<s>` | Marks a sentence boundary |

Use `--print-text` to check parsed text and pauses before synthesizing.

## Pronunciations

Add plain-text respellings to `~/.config/vinospeak/lexicon.toml`
(`$XDG_CONFIG_HOME/vinospeak/`):

```toml
[words]
kubectl = "cube control"
NGINX = "engine x"
"Dr. Who" = "Doctor Who"
```

- Only whole words are replaced; longest match wins when entries overlap.
- Lowercase entries match case-insensitively; entries with uppercase letters match exact case.
- Pass `--lexicon FILE` to use a different file.

Kokoro ignores inline IPA phonemes, so use plain-text respellings. The GUI edits
this same file under **Speech → Pronunciations** and reloads it on save.

## Saving

```bash
vinospeak --file chapter.md --output chapter.opus            # .wav .flac .ogg .opus .mp3
vinospeak --file chapter.md --output chapter.mp3 --subtitles chapter.vtt
```

The output format is inferred from the file extension and written atomically
once complete. `--subtitles` writes timed `.srt` or `.vtt` cues (synthesizing
one sentence at a time). In the desktop window, **Save as** exports in the
background without interrupting playback, using the format and subtitle options
on the **Audio** page.

### Audiobooks

```bash
vinospeak --file book.epub --output book.m4b                 # one file, chapters marked
vinospeak --file book.epub --output book.mp3 --by-chapter    # book/01 One.mp3, book/02 Two.mp3
```

An `.m4b` needs [`ffmpeg`](install.md#ffmpeg). Without it you get a folder of
MP3s, one for each chapter, and a message saying so. `--by-chapter` writes that
folder in any other format. A folder that already has files in it is refused.

| Source | Chapters |
|---|---|
| EPUB | Its table of contents, two levels deep. Without one, each page |
| Markdown | The highest heading level used more than once. A single `#` heading is the title |
| Anything else | One |

The title and author are written as tags, and an EPUB's cover goes into the
`.m4b`. With `--subtitles`, an `.m4b` gets one file and a folder gets one for
each chapter. `--translate` translates the text and leaves chapter titles as
they are. In the desktop window, pick **Audiobook** as the **Save as** format.

## Voices

```bash
vinospeak --list-voices
vinospeak "Bonjour." --voice ff_siwis
vinospeak "Hello." --voice ff_siwis --language en-us
vinospeak "Hello." --voice "af_heart(2)+bm_george(1)"
```

Each voice ID's leading letter sets its default language (`--language` overrides
it). Voice blends combine multiple voices by weight using the first voice's
language (`af_heart+af_bella` mixes equally). In the GUI, configure blends under
**Speech → Voice**.

### German

```bash
vinospeak "Guten Tag." --voice dm_martin     # or df_victoria
vinospeak --download-voice dm_martin         # download it now, for later
vinospeak --delete-voice dm_martin           # remove it and its compiled copy
```

Each German voice is a model of its own (166 MB), downloaded the first time you
use it. The desktop window downloads and deletes them in **Speech → German
voices**, and lists a voice once it is downloaded. German needs one of these two voices, they speak only German, and they
can't be blended. `--model-dir` applies to Kokoro's other voices only.

## vinoWhisper sessions

```bash
vinospeak --file session.vwsession                   # read summary
vinospeak --file session.vwsession --part transcript # read transcript
```

## OpenAI's speech API

```bash
vinospeak --http                 # serves http://127.0.0.1:8880/v1
vinospeak --http 9000 --device CPU
```

The HTTP server implements `POST /v1/audio/speech`, `GET /v1/audio/voices`, and
`GET /v1/models`. Any API key is accepted on localhost:

```bash
curl http://127.0.0.1:8880/v1/audio/speech -H 'Content-Type: application/json' \
  -d '{"model": "tts-1", "input": "Hello.", "voice": "nova"}' -o hello.mp3
```

| Field | Behavior |
|---|---|
| `input` | Plain text or SSML, respelled with your lexicon |
| `voice` | Kokoro voice, blend, or OpenAI name (`alloy`, `nova`, `onyx`, ...) |
| `speed` | `0.5` to `2.0` (values outside return HTTP 400 rather than clamping) |
| `response_format` | `mp3` (default), `opus`, `flac`, `wav`, or `pcm` (streamed per chunk); `aac` is rejected |
| `model`, `instructions` | Accepted and ignored |

To bind off `127.0.0.1`, set `VINOSPEAK_API_KEY` and send
`Authorization: Bearer <key>` on every request; see [SECURITY.md](../SECURITY.md).
In the GUI, **General → Speech API** runs `vinospeak --http` on port `8880`
while the window is open.

## Music

The six music subcommands need extra packages (about 350 MB on disk, no PyTorch
or TensorFlow). Install them with **Install** on the window's Separate, Vocals or
Transcribe page, or with:

```bash
vinospeak --install-music
```

`vinospeak-upgrade` keeps them. If you installed with `uv tool install`, use
`uv tool install 'vinospeak[music]'` instead, so that `uv tool upgrade` keeps them too.


```bash
vinospeak separate song.mp3              # drums, bass, other, vocals into song_stems/
vinospeak separate song.mp3 --model htdemucs_6s --stems guitar,piano
vinospeak separate song.mp3 --model mel_roformer   # vocals, instrumental
vinospeak play song_stems/vocals.wav song_stems/drums.wav
vinospeak notes bass.wav -o bass.mid     # polyphonic transcription (Basic Pitch)
vinospeak pitch vocal.wav                # monophonic melody (pYIN)
vinospeak slow solo.wav --speed 0.5      # slowed clip (needs ffmpeg)
vinospeak check solo.wav mine.mid        # original, MIDI, then both together
```

`--device` is `auto` by default: the NPU, then the GPU, then the CPU, moving on
when a model doesn't load and saying so on stderr. `separate` uses NPU + GPU for
`htdemucs`, GPU for `htdemucs_6s` and the NPU for `mel_roformer`. `mel_roformer` (Mel-Band RoFormer) only splits vocals from
everything else, but it keeps screamed or heavily distorted vocals apart from
the guitars where HTDemucs mixes them up. Its model is a 913 MB download on
first use, and the first run compiles for the NPU for about 2.5 minutes.
Stems and mixes are written as 32-bit float WAV or 24-bit FLAC, so peaks above
full scale survive in WAV. `--start`
and `--end` restrict any subcommand to a time region. Put `--` before a
subcommand word if you want to speak it literally (`vinospeak -- check`). The
same goes for `doctor`: use `vinospeak -- doctor`, or
`echo doctor | vinospeak --file -`.

Music models are cached in `~/.cache/vinospeak/music/` and verified against
pinned hashes; pass `--model-dir` to use local OpenVINO IRs as-is.

## Model cache

Kokoro, the German voices and OpenVINO's compile cache live in `~/.cache/vinospeak/`
(`$XDG_CACHE_HOME/vinospeak/`).

```bash
vinospeak --model-status    # show cached files and disk usage
vinospeak --delete-model    # remove Kokoro, the German voices and the compile cache
```

Deleting the model also affects vinoPop's read-aloud feature, which shares the
same cache. A custom `--model-dir` is never verified or deleted.

## Diagnostics

Run `vinospeak doctor` (`--json` for bug reports) to check OpenVINO devices,
the selected audio player, and model hashes. It also warns when OpenVINO isn't
the release vinoSpeak pins, when vinoSpeak runs from a system-wide Python
install, and when another copy (a uv tool venv, a pip `--user` copy, or a
`vinospeak` on `PATH` that a different Python runs) is installed beside it. If
[ovfetch](https://github.com/karanshukla/ovfetch) is on `PATH`, it also checks
NPU driver compatibility; if your distro driver lacks an NPU compiler,
`ovfetch npu install` installs Intel's into `~/.local/lib/ovfetch-npu`.

## Python

```python
from vino_speak import Synthesizer

synth = Synthesizer("NPU")  # compiles once; reuse it
audio = synth.synthesize("Hello.")  # audio.samples (float32), audio.sample_rate
speech = synth.speak("A long passage.")  # plays in the background
speech.stop()  # or speech.wait()
```

`Synthesizer` is thread-safe and keeps no state between calls apart from loaded
voice embeddings. Importing `vino_speak` does not import OpenVINO or NumPy.
