# vinospeak-gui

Desktop window for vinoSpeak (`Read`, `Separate`, `Vocals`, and `Transcribe`). All
inference and playback run through the `vinospeak` CLI.

- **Read:** Search files with [vinoSearch](https://github.com/karanshukla/vinoSearch)
  (or open/drop files and vinoWhisper sessions), preview spoken text, and read
  aloud or export audio.
- **Separate:** Split audio into stems with HTDemucs (`vinospeak[music]`),
  audition with live **Solo** / **Mute** and level sliders via
  `vinospeak play --serve`, export stems or the mix, or send a stem to
  Transcribe.
- **Vocals:** Split audio into vocals and instrumental with Mel-Band RoFormer
  on the NPU (`separate --model mel_roformer`), with the same playback and
  export as Separate. It keeps screamed or distorted vocals apart from the
  guitars.
- **Transcribe:** Transcribe polyphonic notes (`notes`) or monophonic pitch
  (`pitch`) over an optional region, inspect piano roll, note list, or guitar
  tab, audition `check` / `slow` clips, and export MIDI.

Separate, Vocals and Transcribe need the `vinospeak[music]` packages. Without
them, those pages show an **Install** button that runs `vinospeak --install-music`.

## Running and installing

```bash
cargo run --release                                    # uses vinospeak from PATH or ~/.local/bin
VINOSPEAK=../.venv/bin/vinospeak cargo run --release   # uses a checkout's vinospeak
VINOSPEAK=../.venv/bin/vinospeak ./install.sh          # adds menu entry (--uninstall removes it)
```

On Fedora Atomic or openSUSE Aeon, pass `--gui` to the top-level installer to
fetch the prebuilt release binary without Cargo:

```bash
curl -fsSL https://github.com/karanshukla/vinoSpeak/releases/latest/download/install.sh | bash
```

To build from a checkout on an image-based distro, run `install.sh` inside a
matching toolbox or distrobox (`~/.cargo/bin` and `~/.local/share` are shared
with the host).

## File sources and reading

[vinoSearch](https://github.com/karanshukla/vinoSearch) is optional. Without it,
search is disabled and the window lists vinoWhisper sessions from
`~/.local/share/vinowhisper/transcripts` and
`~/.var/app/io.github.karanshukla.vinowhisper/data/...`; you can still open
files via **Open file…**, drag-and-drop, or `vinospeak-gui FILE`. With
vinoSearch running, sessions appear alongside recent files, and PDFs/documents
use vinoSearch's extracted text. EPUBs open without it. Spreadsheets and source code are omitted from
the GUI lists.

For vinoWhisper sessions, a **Summary / Transcript** toggle switches parts
(**Summary** stays disabled until vinoWhisper generates one).

## Player controls

- Voice, blend, speed, volume, translation target, save format, subtitle
  export, and the Speech API toggle persist in `~/.config/vinospeak/gui.json`
  (`$XDG_CONFIG_HOME`). Mute state is not persisted.
- Volume applies only to vinoSpeak. Changing **Translate**, **Voice**,
  **Speed**, **Output**, **Blend with**, or **Mix** restarts playback from the
  current sentence once released (staying paused if paused).
- **Save as** exports in the background without interrupting playback, using the
  format and subtitle options from the **Audio** page. Canceling removes partial files.
  **Audiobook** writes an `.m4b` with an EPUB's or Markdown file's chapters, or a
  folder of MP3s if `ffmpeg` isn't installed.
- The sentence being spoken is tinted, and the text scrolls along with it. Scroll
  it out of sight and the text stays where you put it.
- A file stopped partway shows **Continue**, which goes back to the sentence it
  was left on, and **Start over**. Finishing a file forgets its place. The last
  100 places are kept in `~/.local/state/vinospeak/positions.json`
  (`$XDG_STATE_HOME`), readable only by you; **Clear** on the **Audio** page
  removes them.
- Clicking, dragging, or using arrow keys on the progress bar restarts from
  that sentence.
- Pressing `Space` pauses and resumes playback (outside the search box). The
  window also exposes an MPRIS player (`org.mpris.MediaPlayer2.vinospeak`) on
  the session bus; position and length are estimated from text (see
  [docs/architecture.md](../docs/architecture.md#media-controls)).

## Chapters

An EPUB is shown a chapter at a time. The contents list, **Previous** and **Next**
above the text turn to another chapter; typing in the open list jumps to a title.
**Read aloud** starts at the chapter shown and carries on through the book, and the
page turns along with it. Turning to a chapter during a reading moves the
reading there, still paused if it was. A book opens at the chapter it was left
off in. From another chapter, **Continue where you left off** goes back, and
**Restart chapter** replaces **Start over**.

## Settings pages

What is set once has its own pages in the sidebar, below the audio modes:

| Page | What it does |
|---|---|
| Speech | **Blend with** and **Mix** blend a second voice into the primary voice. **German voices** downloads and deletes Victoria and Martin. **Pronunciations** edits `~/.config/vinospeak/lexicon.toml` ([docs/usage.md](../docs/usage.md#pronunciations)) and reloads it in the worker on save. |
| Audio | **Output** selects the audio sink. **Reading positions** clears where files were left off. **Format** (MP3, Opus, Ogg Vorbis, FLAC, WAV, Audiobook) and **Subtitles** (`.srt`) are what **Save as** uses. |
| Models | **Device** picks the hardware. Also shows the `vinospeak` path and cached model sizes, with delete controls (see [Model management](#model-management)) and the [translation](#translation) model's download. |
| General | **Speech API** runs `vinospeak --http 8880` while the window is open (loads a separate model instance). **Updates** sets reminders and automatic updates. |

The **About** page shows app details, update controls, and links to other vinoPilot apps.

## Translation

Download or delete SmolLM3-3B from **Models → Translation** (shared with
vinoWhisper; not deleted if vinoWhisper uses it). Clicking **Translate…** in the
player before downloading opens that row. Once downloaded, choosing a
language filters voices to that language and streams translated pieces as they
arrive, with a **Translation / Original** toggle above the text. The worker
loads the translation model on demand and unloads it after inactivity.

## Model management

**Speech → German voices** downloads and deletes Victoria and Martin
(`vinospeak --download-voice` and `--delete-voice`), 166 MB each. The Voice picker
lists the ones downloaded; **Get German voices…** at its end opens that group.

**Models** shows disk usage for the Kokoro cache and music models and
provides delete buttons (`vinospeak --delete-model` for Kokoro, stopping active
readings and the worker first). The next run re-downloads as needed.

## Headless testing and automation

- `VINOSPEAK_GUI_QUERY`: run a search query on startup.
- `VINOSPEAK_GUI_SCREENSHOT=out.png`: save a screenshot after the first preview loads, then exit.
- `VINOSPEAK_GUI_SPEAK=1`: start reading before capturing (values > 1 set seconds to read).
- `VINOSPEAK_GUI_SETTINGS=models`: open a settings page by name (`=delete` opens Models at the delete confirmation).
- `VINOSPEAK_GUI_ABOUT=1`: open About.

`cargo test` runs headless [egui_kittest](https://crates.io/crates/egui_kittest)
tests against a fake vinoSearch index and fake `vinospeak` script.
