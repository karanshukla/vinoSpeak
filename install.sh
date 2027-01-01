#!/usr/bin/env bash
# Install or upgrade vinoSpeak from a GitHub release, for this user:
#
#   curl -fsSL https://github.com/karanshukla/vinoSpeak/releases/latest/download/install.sh | bash
#
# Options go after `bash -s --`, e.g. `| bash -s -- --no-gui`; --help lists them.
#
# It downloads the release's SHA256SUMS, then the wheel (and the window's
# tarball) and refuses anything not listed there or not matching. The wheel
# goes in with `uv tool install` (uv itself comes from its own release,
# checked against a hash pinned below, if it isn't installed). The window
# goes in ~/.local/bin with its app menu entry. It also keeps a checked copy
# of this script as vinospeak-upgrade, which the window's Update button runs
# with VINO_UPDATE_TAG set.
#
# No sudo: everything goes in your home. From a checkout, see docs/install.md.

# Everything is in main, called on the last line: piped into bash, a download
# cut short must not run half a script.
set -euo pipefail

REPO="karanshukla/vinoSpeak"
GUI_ASSET="vinospeak-gui-x86_64-linux.tar.gz"
# OpenVINO 2026.4.1 has no 3.15 wheels; the same pin as docs/install.md.
PYTHON="3.14"

# Bumped by hand, in a reviewed commit, as in vinoWhisper's installer: the
# binary it fetches is run as you. Bump: gh api repos/astral-sh/uv/releases/tags/$UV_VERSION \
#   -q '.assets[]|select(.name|test("linux-musl.tar.gz$"))|"\(.digest) \(.name)"'
UV_VERSION="0.12.20"
UV_SHA256_X86_64="14114d66a094f1907af0fcbc863f34226bbb7f5e430e13dce6676ba40dcc6891"

BIN="${XDG_BIN_HOME:-$HOME/.local/bin}"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/vinospeak"
DESKTOP="$DATA/applications/dev.vinospeak.Listen.desktop"
ICON="$DATA/icons/hicolor/scalable/apps/dev.vinospeak.Listen.svg"

say() { printf '== %s\n' "$*"; }
die() { printf '✗ %s\n' "$*" >&2; exit 1; }

refresh_menu() {
    update-desktop-database -q "$DATA/applications" 2>/dev/null || true
    kbuildsycoca6 >/dev/null 2>&1 || kbuildsycoca5 >/dev/null 2>&1 || true
}

install_uv() {
    [ "$(uname -m)" = x86_64 ] || die "no pinned uv for $(uname -m); install uv (https://docs.astral.sh/uv/) and re-run"
    local name="uv-x86_64-unknown-linux-musl"
    say "Installing uv $UV_VERSION into $BIN"
    curl -fLsS --proto '=https' --tlsv1.2 -o "$WORK/uv.tar.gz" \
        "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/$name.tar.gz" \
        || die "could not download uv $UV_VERSION"
    printf '%s  %s\n' "$UV_SHA256_X86_64" "$WORK/uv.tar.gz" | sha256sum --check --status \
        || die "uv $UV_VERSION doesn't match its pinned sha256; installed nothing"
    tar -xzf "$WORK/uv.tar.gz" -C "$WORK"
    install -Dm755 "$WORK/$name/uv" "$BIN/uv"
    install -Dm755 "$WORK/$name/uvx" "$BIN/uvx"
}

# fetch NAME: download a release asset into $WORK and check it against SHA256SUMS,
# where it must be listed exactly once.
fetch() {
    curl -fsSL --retry 5 --retry-delay 2 --retry-all-errors --connect-timeout 20 \
        -o "$WORK/$1" "$BASE/$1" || die "download failed: $BASE/$1"
    (cd "$WORK" \
        && awk -v f="$1" '$2 == f || $2 == "./" f || $2 == "*" f { print $1 "  " f }' SHA256SUMS > "want-$1" \
        && [ "$(wc -l < "want-$1")" -eq 1 ] \
        && sha256sum --check --strict --quiet "want-$1") \
        || die "$1 doesn't match the release's SHA256SUMS. Nothing more was installed."
}

# Whether the install being replaced has what `vinospeak --install-music` added: uv
# rebuilds the environment, so the new one must ask for it again.
has_music_packages() {
    local tools
    tools="$(uv tool dir 2>/dev/null)" || return 1
    compgen -G "$tools/vinospeak/lib/python*/site-packages/librosa" >/dev/null
}

# Not read from the header above: piped into bash, $0 is the shell.
usage() {
    cat <<'EOF'
Usage: vinospeak-upgrade [OPTIONS]
       curl -fsSL https://github.com/karanshukla/vinoSpeak/releases/latest/download/install.sh | bash -s -- [OPTIONS]

Installs or upgrades vinoSpeak from a GitHub release, for this user.

  vN           that release instead of the newest
  --no-gui     only the commands: no window, removing it if it's there
  --gui        add the window to an install that left it out
               With neither, a new install gets it and an upgrade keeps
               what's there.
  --uninstall  remove vinospeak, the window, this script's copy and the
               downloaded model (vinoPop's read-aloud downloads it again)
  -h, --help   print this and change nothing
EOF
}

main() {
    local tag="${VINO_UPDATE_TAG:-}" gui="" uninstall=0 arg
    for arg in "$@"; do
        case "$arg" in
            v[0-9]*) tag="$arg" ;;
            --gui) gui=1 ;;
            --no-gui) gui=0 ;;
            --uninstall) uninstall=1 ;;
            -h|--help) usage; exit 0 ;;
            *) die "unknown option: $arg" ;;
        esac
    done
    if [ -n "$tag" ] && ! [[ "$tag" =~ ^v[0-9]+(\.[0-9]+)*$ ]]; then
        die "not a release tag: '$tag'"
    fi
    [ "$(id -u)" -ne 0 ] || die "run this as yourself, not root: vinoSpeak installs into your home"

    if [ "$uninstall" = 1 ]; then
        local uv
        uv="$(command -v uv || echo "$BIN/uv")"
        [ -x "$uv" ] && "$uv" tool uninstall vinospeak 2>/dev/null || true
        rm -f "$BIN/vinospeak-gui" "$BIN/vinospeak-upgrade" "$DESKTOP" "$ICON"
        # Only the downloaded model and OpenVINO's compiled copy live here.
        rm -rf "$CACHE"
        refresh_menu
        echo "vinoSpeak removed, with its model in $CACHE (uv is kept)"
        exit 0
    fi

    local tool
    for tool in curl tar sha256sum awk; do
        command -v "$tool" >/dev/null || die "missing $tool: install it, then run this again"
    done
    # A source build of the window counts as having it.
    local cargo_gui="${CARGO_HOME:-$HOME/.cargo}/bin/vinospeak-gui"
    if [ -z "$gui" ]; then
        gui=1
        if [ "$(uname -m)" != x86_64 ]; then
            gui=0
            echo "No window: its release binary is x86_64 only. Build it from a checkout (gui/install.sh)."
        elif [ -e "$BIN/vinospeak" ] && [ ! -x "$BIN/vinospeak-gui" ] && [ ! -x "$cargo_gui" ]; then
            gui=0
        fi
    fi
    if [ "$gui" = 1 ] && [ "$(uname -m)" != x86_64 ]; then
        die "the window's release binary is x86_64 only; build it from a checkout (gui/install.sh)"
    fi
    # uv's Python and the window are glibc-dynamic: without this (NixOS without nix-ld)
    # they fail with a bare "No such file or directory" after a half-install.
    local ld=""
    case "$(uname -m)" in
        x86_64) ld=/lib64/ld-linux-x86-64.so.2 ;;
        aarch64) ld=/lib/ld-linux-aarch64.so.1 ;;
    esac
    [ -z "$ld" ] || [ -e "$ld" ] ||
        die "$ld is missing: this needs a standard dynamic linker (on NixOS, enable programs.nix-ld)"

    # Where the assets are: a mirror, or CI's file:// fake release.
    if [ -n "${VINOSPEAK_RELEASE_BASE:-}" ]; then
        BASE="$VINOSPEAK_RELEASE_BASE"
    elif [ -n "$tag" ]; then
        BASE="https://github.com/$REPO/releases/download/$tag"
    else
        BASE="https://github.com/$REPO/releases/latest/download"
    fi
    WORK="$(mktemp -d)"
    # shellcheck disable=SC2064 # expand now
    trap "rm -rf '$WORK'" EXIT

    say "Downloading ${tag:-the latest release} from $BASE"
    curl -fsSL --retry 5 --retry-delay 2 --retry-all-errors --connect-timeout 20 \
        -o "$WORK/SHA256SUMS" "$BASE/SHA256SUMS" || die "download failed: $BASE/SHA256SUMS"
    local wheel
    wheel="$(awk '{ sub(/^[*.\/]+/, "", $2); print $2 }' "$WORK/SHA256SUMS" \
        | grep -E '^vinospeak-[0-9][0-9.]*-py3-none-any\.whl$' | head -1 || true)"
    [ -n "$wheel" ] || die "the release's SHA256SUMS lists no vinospeak wheel"
    fetch "$wheel"
    fetch install.sh
    [ "$gui" = 1 ] && fetch "$GUI_ASSET"
    echo "checksums verified"

    local user_path="$PATH"
    if ! command -v uv >/dev/null && [ ! -x "$BIN/uv" ]; then
        install_uv
    fi
    export PATH="$BIN:$PATH"

    say "Installing ${wheel%-py3-none-any.whl}"
    local package="$WORK/$wheel"
    if has_music_packages; then
        package="vinospeak[music] @ file://$WORK/$wheel"
    fi
    # uv's own Python, by the env var an older uv also reads (docs/install.md).
    UV_PYTHON_PREFERENCE=only-managed uv tool install --force --python "$PYTHON" "$package"

    if [ "$gui" = 1 ]; then
        say "Installing the window"
        tar -xzf "$WORK/$GUI_ASSET" -C "$WORK"
        install -Dm755 "$WORK/vinospeak-gui/vinospeak-gui" "$BIN/vinospeak-gui"
        mkdir -p "$(dirname "$DESKTOP")" "$(dirname "$ICON")"
        # The entry runs the binary by its path: an app menu's PATH may lack ~/.local/bin.
        EXEC="$BIN/vinospeak-gui" awk '$0 == "Exec=@EXEC@" { print "Exec=" ENVIRON["EXEC"]; next } { print }' \
            "$WORK/vinospeak-gui/dev.vinospeak.Listen.desktop" > "$DESKTOP"
        install -m644 "$WORK/vinospeak-gui/dev.vinospeak.Listen.svg" "$ICON"
        refresh_menu
        # A source build of the window would shadow this one on PATH.
        if [ -e "$cargo_gui" ]; then
            cargo uninstall vinospeak-gui 2>/dev/null || rm -f "$cargo_gui"
            echo "removed the source build $cargo_gui"
        fi
    elif [ -e "$BIN/vinospeak-gui" ] || [ -e "$cargo_gui" ]; then
        say "Removing the window"
        rm -f "$BIN/vinospeak-gui" "$DESKTOP" "$ICON"
        if [ -e "$cargo_gui" ]; then
            cargo uninstall vinospeak-gui 2>/dev/null || rm -f "$cargo_gui"
        fi
        refresh_menu
    fi

    install -Dm755 "$WORK/install.sh" "$BIN/vinospeak-upgrade"
    say "Installed. Try: vinospeak \"Hello.\""
    case ":$user_path:" in *":$BIN:"*) ;; *) echo "Add $BIN to your PATH to run vinospeak by name." ;; esac
}

main "$@"
