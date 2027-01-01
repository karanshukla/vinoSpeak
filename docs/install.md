# Install

## Release installer

Install into your home directory without `sudo`:

```bash
curl -fsSL https://github.com/karanshukla/vinoSpeak/releases/latest/download/install.sh | bash
vinospeak "Hello."
```

The desktop window comes with it on `x86_64`. Add `-s -- --no-gui` after `bash`
to leave it out. An upgrade keeps what you have, and `vinospeak-upgrade --gui`
or `--no-gui` adds or removes the window. The script
verifies release wheels against `SHA256SUMS` and installs with a managed Python
via [uv](https://docs.astral.sh/uv/).

- Update: `vinospeak-upgrade` (or **Check for updates** on the GUI's About page). The General page can also remind you once a day, or install updates by itself; both are off by default
- Uninstall (including the model, keeping `uv`): `vinospeak-upgrade --uninstall`

## With uv

Requires Python 3.11 or newer:

```bash
uv tool install vinospeak
```

`vinospeak --version` prints the release version for PyPI or installer
installs, or `vinospeak dev` for source checkouts. Run
`vinospeak --delete-model` before `uv tool uninstall vinospeak` if you also want
to remove the cached model.

Keep one install. vinoPop's AI setup installs vinoSpeak with
`pip install --user`, and that and `uv tool install` both put `vinospeak` in
`~/.local/bin`, so whichever installed last wins. `vinospeak doctor` warns when
it finds both and names the command that removes one.

## From source

```bash
git clone https://github.com/karanshukla/vinoSpeak && cd vinoSpeak
uv sync --locked
uv run vinospeak "Hello."
```

To install a checkout onto `PATH` with the locked dependency versions:

```bash
uv export --locked --no-dev --no-emit-project --no-hashes -o constraints.txt
uv tool install --constraints constraints.txt .
```

## Desktop window

The release installer downloads the prebuilt `x86_64` binary.
To build from a checkout instead, install [Rust](https://rustup.rs) and run
`gui/install.sh`:

```bash
gui/install.sh                                # --uninstall removes it
VINOSPEAK=.venv/bin/vinospeak gui/install.sh  # use the checkout's vinospeak
```

File search inside the window requires [vinoSearch](https://github.com/karanshukla/vinoSearch).
See [gui/README.md](../gui/README.md) for details.

## Distro notes

- **Fedora Atomic / openSUSE Aeon:** No host packages need layering for
  vinoSpeak itself (`uv` manages Python, and wheels bundle `espeak-ng` and
  `libsndfile`). Only the Intel NPU driver (for `--device NPU`) and an audio
  player come from the host.
- **NixOS:** Enable `programs.nix-ld` for `uv`'s Python and the desktop window.

## Audio players

vinoSpeak checks `pw-play`, `paplay`, and `aplay` in order and skips `pw-play`
if PipeWire is 1.0 or older (no `--raw` support). If none are installed,
install a player below or write files with `--output`:

| Distro | `pw-play` | `paplay` |
|---|---|---|
| Fedora | `pipewire-utils` | `pulseaudio-utils` |
| Ubuntu / Debian | `pipewire-bin` | `pulseaudio-utils` |
| Arch | `pipewire` | `libpulse` |
| openSUSE | `pipewire-tools` | `pulseaudio-utils` |

Run `vinospeak doctor` to see which player vinoSpeak selected.

## ffmpeg

Optional. vinoSpeak uses it to write `.m4b` audiobooks; every other format works
without it. It needs the `aac` encoder, which distro builds include.
