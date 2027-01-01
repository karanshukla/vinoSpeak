"""Command-line Kokoro TTS powered by OpenVINO GenAI."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from . import (
    __version__,
    api_server,
    audiobook,
    book,
    epub,
    german,
    lexicon,
    model,
    readable,
    script,
    serve,
    session,
    ssml,
    subtitles,
    translate,
    voices,
)
from .model import default_model_dir
from .tts import (
    DEFAULT_DEVICE,
    DEFAULT_VOICE,
    LANGUAGES,
    Synthesizer,
    check_translatable,
    speak,
    synthesize,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vinospeak",
        description="Local text-to-speech on OpenVINO.",
        epilog="'vinospeak doctor [--json]' checks the install. "
        "Music subcommands (vinospeak[music]): separate, notes, pitch, check, slow, play. "
        "Run 'vinospeak <subcommand> --help' for options. To speak a subcommand word by itself, "
        "use 'vinospeak -- doctor' or pipe it to 'vinospeak --file -'.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("text", nargs="?", help="Text to synthesize.")
    parser.add_argument(
        "--file",
        type=Path,
        help="Read a text file or stdin (-). Strips Markdown and code blocks.",
    )
    parser.add_argument(
        "--kind",
        choices=readable.KINDS,
        help="Override file detection ('document' reads one sentence per line).",
    )
    parser.add_argument(
        "--part",
        choices=session.PARTS,
        help="Part of a .vwsession file to read (default: summary).",
    )
    parser.add_argument(
        "--serve",
        action="store_true",
        help="Run as a JSON-lines worker on stdin/stdout (used by the GUI).",
    )
    parser.add_argument(
        "--http",
        metavar="[HOST:]PORT",
        nargs="?",
        const=str(api_server.DEFAULT_PORT),
        help="Serve OpenAI-compatible /v1/audio/speech API "
        f"(default: 127.0.0.1:{api_server.DEFAULT_PORT}; non-loopback requires "
        f"{api_server.API_KEY_VARIABLE}).",
    )
    parser.add_argument(
        "--model-status",
        action="store_true",
        help=f"Show cached models and disk usage in {model.cache_dir()}.",
    )
    parser.add_argument(
        "--delete-model",
        action="store_true",
        help="Delete the cached Kokoro model and compile cache (shared with vinoPop). "
        "Custom --model-dir paths are never deleted.",
    )
    parser.add_argument(
        "--lexicon",
        type=Path,
        help=f"TOML pronunciation file (default: {lexicon.default_path()}).",
    )
    parser.add_argument(
        "--print-text",
        action="store_true",
        help="Print spoken text and exit without loading the model.",
    )
    parser.add_argument(
        "--print-chapters",
        action="store_true",
        help="Print an EPUB's chapters and their spoken text as JSON (used by the GUI).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Write audio to a file (.wav, .flac, .ogg, .opus, .mp3, or .m4b, an audiobook "
        "with chapters; without ffmpeg, a folder of MP3s).",
    )
    parser.add_argument(
        "--by-chapter",
        action="store_true",
        help="With --output book.mp3, write a folder named book with a file for each chapter.",
    )
    parser.add_argument(
        "--subtitles",
        type=Path,
        help="Write timed subtitles (.srt or .vtt) with --output.",
    )
    parser.add_argument(
        "--audio-device",
        help="Output sink name (PipeWire/PulseAudio) or ALSA device.",
    )
    parser.add_argument(
        "--voice",
        help=f"Voice ID or blend (e.g. af_heart(2)+bm_george(1); default: {DEFAULT_VOICE}).",
    )
    parser.add_argument(
        "--translate",
        metavar="LANGUAGE",
        choices=translate.TARGETS,
        help=f"Translate locally before speaking ({', '.join(translate.TARGETS)}). "
        "Requires --download-translation-model.",
    )
    parser.add_argument(
        "--download-translation-model",
        action="store_true",
        help=f"Download the translation model into {translate.native_model_dir()} "
        "(shared with vinoWhisper).",
    )
    parser.add_argument(
        "--delete-translation-model",
        action="store_true",
        help="Delete the translation model cache (keeps copies used by vinoWhisper).",
    )
    parser.add_argument(
        "--download-voice",
        choices=german.VOICES,
        help="Download a German voice now instead of at its first use.",
    )
    parser.add_argument(
        "--delete-voice",
        choices=german.VOICES,
        help="Delete a downloaded German voice and its compiled copy.",
    )
    parser.add_argument(
        "--install-music",
        action="store_true",
        help="Install the packages the music subcommands need into vinospeak's own environment.",
    )
    parser.add_argument(
        "--music-status",
        action="store_true",
        help="Print whether those packages are installed.",
    )
    parser.add_argument(
        "--list-voices", action="store_true", help="List available voices and their languages."
    )
    parser.add_argument(
        "--language",
        choices=LANGUAGES,
        help="Override spoken language (default: inferred from voice).",
    )
    parser.add_argument(
        "--speed", type=float, default=1.0, help="Speaking speed from 0.5 to 2.0 (default: 1.0)."
    )
    parser.add_argument(
        "--device",
        default=DEFAULT_DEVICE,
        help=f"OpenVINO device: auto, NPU, GPU, or CPU (default: {DEFAULT_DEVICE}).",
    )
    parser.add_argument(
        "--model-dir",
        type=Path,
        help=f"Use a local model directory without hash verification (default: {default_model_dir()}).",
    )
    return parser


def size(byte_count: int) -> str:
    if byte_count >= 1_000_000_000:
        return f"{byte_count / 1e9:.1f} GB"
    if byte_count >= 1_000_000:
        return f"{byte_count / 1e6:.0f} MB"
    return f"{byte_count / 1e3:.0f} kB"


def model_status() -> None:
    found = model.cached()
    if not found:
        print(f"No model downloaded; first run downloads into {model.cache_dir()}")
        return
    for directory, used in found.items():
        print(f"{size(used):>8}  {directory}")
    if translate.is_downloaded():
        print(f"{size(translate.disk_usage()):>8}  {translate.model_dir()} (translation)")


def delete_model(parser: argparse.ArgumentParser) -> None:
    try:
        freed = model.delete_cached()
    except (OSError, model.ModelBusyError) as error:
        parser.error(str(error))
    if not freed:
        print(f"Nothing to delete in {model.cache_dir()}")
        return
    print(
        f"Deleted the model and its compiled cache ({size(freed)}) from {model.cache_dir()}. "
        "The next run downloads it again."
    )


def translation_model(parser: argparse.ArgumentParser, arguments: argparse.Namespace) -> None:
    """--download-translation-model or --delete-translation-model, alone."""
    if arguments.text is not None or arguments.file is not None or arguments.translate:
        parser.error("--download- and --delete-translation-model take no text")
    if arguments.delete_translation_model:
        freed, kept = translate.delete()
        if kept:
            print(
                f"Kept the translation model in {translate.model_dir()}: vinoWhisper uses it too. "
                f"Deleted its compiled copy ({size(freed)})."
            )
        else:
            print(
                f"Deleted the translation model ({size(freed)})." if freed else "Nothing to delete."
            )
        return
    if translate.is_downloaded():
        print(f"The translation model is already in {translate.model_dir()}")
        return
    print(
        f"Downloading {translate.LABEL} ({size(translate.download_bytes())}) "
        f"into {translate.native_model_dir()}",
        file=sys.stderr,
    )
    try:
        translate.download()
    except (OSError, RuntimeError) as error:
        parser.error(str(error))
    print(f"Downloaded. Read in another language with --translate {', '.join(translate.TARGETS)}")


def announce_voice_download(voice: str) -> None:
    print(
        f"Downloading the German voice {voice} ({size(german.download_bytes(voice))}) "
        f"into {german.model_dir(voice)}",
        file=sys.stderr,
    )


def german_voice(parser: argparse.ArgumentParser, arguments: argparse.Namespace) -> None:
    """--download-voice or --delete-voice, alone."""
    if arguments.text is not None or arguments.file is not None:
        parser.error("--download-voice and --delete-voice take no text")
    if arguments.download_voice and arguments.delete_voice:
        parser.error("give --download-voice or --delete-voice, not both")
    try:
        if voice := arguments.delete_voice:
            freed = german.delete(voice)
            print(f"Deleted {voice} ({size(freed)})." if freed else "Nothing to delete.")
            return
        voice = arguments.download_voice
        if german.is_downloaded(voice):
            print(f"{voice} is already in {german.model_dir(voice)}")
            return
        announce_voice_download(voice)
        german.ensure_voice(voice)
    except (OSError, RuntimeError) as error:
        parser.error(str(error))
    print(f"Downloaded {voice}.")


def music_packages(parser: argparse.ArgumentParser, arguments: argparse.Namespace) -> None:
    """--install-music or --music-status, alone."""
    from .music import install

    if arguments.text is not None or arguments.file is not None:
        parser.error("--install-music and --music-status take no text")
    if arguments.music_status:
        print("installed" if install.installed() else "not installed")
        return
    if install.installed():
        print("The music packages are already installed.")
        return
    print("Installing the music packages…", file=sys.stderr)
    try:
        install.install()
    except (OSError, RuntimeError) as error:
        parser.error(str(error))
    print("Installed the music packages.")


def list_voices() -> None:
    for voice in voices.available():
        default = "  (default)" if voice.id == DEFAULT_VOICE else ""
        print(f"{voice.id:<14}{voice.language:<7}{voice.gender:<8}{voice.accent}{default}")


def manage_model(parser: argparse.ArgumentParser, arguments: argparse.Namespace) -> None:
    others = (arguments.text, arguments.file, arguments.output, arguments.model_dir)
    if any(o is not None for o in others) or arguments.serve or arguments.print_text:
        parser.error("--model-status and --delete-model take no other options")
    if arguments.delete_model:
        delete_model(parser)
    else:
        model_status()


def downloaded_translator(device: str) -> translate.Translator:
    """A translator, once its model is downloaded; it loads at its first use."""
    if not translate.is_downloaded():
        raise ValueError(translate.NOT_DOWNLOADED)
    return translate.Translator(device)


def serve_requests(parser: argparse.ArgumentParser, arguments: argparse.Namespace) -> None:
    others = (arguments.text, arguments.file, arguments.output, arguments.audio_device)
    if any(o is not None for o in others) or arguments.print_text:
        parser.error("--serve takes its text on stdin; give it only --device and --model-dir")
    respellings = load_lexicon(parser, arguments)
    serve.main(
        lambda: Synthesizer(arguments.device, arguments.model_dir, respellings),
        lambda: downloaded_translator(arguments.device),
        lambda: lexicon.load(arguments.lexicon),
    )


def text_to_speak(parser: argparse.ArgumentParser, arguments: argparse.Namespace) -> str:
    """The positional text, or --file read as its kind or as a session's part."""
    if (arguments.text is None) == (arguments.file is None):
        parser.error("provide either text to speak or --file, not both")
    if arguments.kind and arguments.file is None:
        parser.error("--kind requires --file")
    is_session = arguments.file is not None and session.is_session(arguments.file)
    if arguments.part and not is_session:
        parser.error("--part applies only to vinoWhisper sessions (--file x.vwsession)")
    if is_session and arguments.kind:
        parser.error("--kind does not apply to a vinoWhisper session")
    is_epub = arguments.file is not None and epub.is_epub(arguments.file)
    if is_epub and arguments.kind:
        parser.error("--kind does not apply to an EPUB")
    try:
        if arguments.file is None:
            text: str = arguments.text
        elif is_session:
            text = session.read(arguments.file, arguments.part)
        elif is_epub:
            text = epub.read(arguments.file)
        else:
            text = readable.read(arguments.file, arguments.kind)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    return text


def progress_reporter() -> Callable[[int, int], None] | None:
    """A progress line on stderr while saving, when someone is watching it."""
    if not sys.stderr.isatty():
        return None

    def report(done: int, total: int) -> None:
        end = "\n" if done == total else ""
        print(f"\rSaving: {done} of {total} chunks", end=end, file=sys.stderr, flush=True)

    return report


def serve_http(parser: argparse.ArgumentParser, arguments: argparse.Namespace) -> None:
    others = (arguments.text, arguments.file, arguments.output, arguments.audio_device)
    if any(o is not None for o in others) or arguments.print_text or arguments.serve:
        parser.error(
            "--http takes its text from requests; give it only --device, --model-dir, --lexicon"
        )
    respellings = load_lexicon(parser, arguments)
    try:
        api_server.main(
            arguments.http,
            lambda: Synthesizer(arguments.device, arguments.model_dir, respellings),
        )
    except (OSError, RuntimeError, ValueError) as error:
        parser.error(str(error))


def load_lexicon(parser: argparse.ArgumentParser, arguments: argparse.Namespace) -> lexicon.Lexicon:
    try:
        return lexicon.load(arguments.lexicon)
    except ValueError as error:
        parser.error(str(error))


def print_text(
    parser: argparse.ArgumentParser,
    arguments: argparse.Namespace,
    text: str,
    respellings: lexicon.Lexicon,
) -> None:
    """What would be spoken: the text respelled, or SSML's text and pauses."""
    if not ssml.is_ssml(text):
        print(respellings.apply(text))
        return
    try:
        steps = script.plan(text, arguments.voice, arguments.language, arguments.speed, respellings)
    except ValueError as error:
        parser.error(str(error))
    print(script.spoken(steps))


def print_chapters(parser: argparse.ArgumentParser, arguments: argparse.Namespace) -> None:
    """What --print-text prints, cut into chapters: their texts joined by a
    blank line are the same text (pinned by
    `test_cli.py::test_an_epubs_chapters_join_into_the_text_it_prints`)."""
    path = arguments.file
    if path is None or not epub.is_epub(path):
        parser.error("--print-chapters requires an EPUB (--file book.epub)")
    respellings = load_lexicon(parser, arguments)
    try:
        chapters = book.load(path).chapters
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(
        json.dumps(
            [
                {"title": c.title, "depth": c.depth, "text": respellings.apply(c.text)}
                for c in chapters
            ]
        )
    )


def play_or_save(
    parser: argparse.ArgumentParser,
    arguments: argparse.Namespace,
    text: str,
    respellings: lexicon.Lexicon,
) -> None:
    options = {
        "lexicon": respellings,
        "voice": arguments.voice,
        "language": arguments.language,
        "speed": arguments.speed,
        "device": arguments.device,
        "model_dir": arguments.model_dir,
    }
    try:
        if arguments.output is None:
            speak(text, audio_device=arguments.audio_device, **options)
            return
        synthesize(
            text,
            arguments.output,
            subtitles=arguments.subtitles,
            on_progress=progress_reporter(),
            **options,
        )
    except (OSError, RuntimeError, ValueError) as error:
        parser.error(str(error))
    except KeyboardInterrupt:
        raise SystemExit(130) from None
    print(f"Speech saved to {arguments.output}")
    if arguments.subtitles is not None:
        print(f"Subtitles saved to {arguments.subtitles}")


def saves_a_book(arguments: argparse.Namespace) -> bool:
    output = arguments.output
    return output is not None and (arguments.by_chapter or audiobook.is_audiobook(output))


def book_to_save(arguments: argparse.Namespace, text: str) -> book.Book:
    """--file's chapters if it is a kind that has them, else its text as one."""
    path = arguments.file
    if path is not None and arguments.kind is None and book.has_chapters(path):
        return book.load(path)
    named = path is not None and str(path) != "-"
    return book.of_text(text, path.stem if named else arguments.output.stem)


def save_audiobook(
    parser: argparse.ArgumentParser,
    arguments: argparse.Namespace,
    text: str,
    respellings: lexicon.Lexicon,
    translated: Callable[[str], str] | None = None,
) -> None:
    try:
        to = audiobook.target(arguments.output, arguments.by_chapter)
        if arguments.subtitles is not None:
            subtitles.check_suffix(arguments.subtitles)
        found = book_to_save(arguments, text)
        if to.is_folder and not arguments.by_chapter:
            print(
                f"ffmpeg isn't installed, so this saves an MP3 for each chapter in {to.path}",
                file=sys.stderr,
            )
        if translated is not None:
            found = found.translated(translated)
        synthesizer = Synthesizer(
            arguments.device, arguments.model_dir, respellings, arguments.voice
        )
        audiobook.save_book(
            synthesizer,
            found,
            to,
            arguments.voice,
            arguments.language,
            arguments.speed,
            arguments.subtitles,
            progress_reporter(),
        )
    except (OSError, RuntimeError, ValueError) as error:
        parser.error(str(error))
    except KeyboardInterrupt:
        raise SystemExit(130) from None
    count = len(found.chapters)
    print(f"Speech saved to {to.path} ({count} {'chapter' if count == 1 else 'chapters'})")
    if arguments.subtitles is not None:
        print(f"Subtitles saved {'beside each' if to.is_folder else f'to {arguments.subtitles}'}")


def translate_and_read(
    parser: argparse.ArgumentParser,
    arguments: argparse.Namespace,
    text: str,
    respellings: lexicon.Lexicon,
) -> None:
    """--translate: the model is checked for, never downloaded, then the text
    is translated and printed, saved or spoken a piece at a time."""
    target = arguments.translate
    if arguments.language is not None:
        parser.error("--language cannot be combined with --translate")
    arguments.voice = translate.voice_for(target, arguments.voice)
    try:
        check_translatable(text, arguments.voice, arguments.speed, target)
    except ValueError as error:
        parser.error(str(error))
    if not translate.is_downloaded():
        parser.error(translate.NOT_DOWNLOADED)
    translator = translate.Translator(arguments.device)
    try:
        if arguments.print_text:
            print(translator.translate(text, target))
            return
        if arguments.output is not None:
            arguments.language = target
            if saves_a_book(arguments):
                save_audiobook(
                    parser, arguments, text, respellings, lambda t: translator.translate(t, target)
                )
                return
            text = translator.translate(text, target)
        else:
            speak(
                text,
                voice=arguments.voice,
                speed=arguments.speed,
                device=arguments.device,
                model_dir=arguments.model_dir,
                audio_device=arguments.audio_device,
                lexicon=respellings,
                translate_to=target,
                translator=translator,
            )
            return
    except (OSError, RuntimeError, ValueError) as error:
        parser.error(str(error))
    except KeyboardInterrupt:
        raise SystemExit(130) from None
    play_or_save(parser, arguments, text, respellings)


def main(argv: Sequence[str] | None = None) -> None:
    from .music import SUBCOMMANDS

    raw = list(sys.argv[1:] if argv is None else argv)
    if raw and raw[0] == "doctor":
        from . import doctor

        if code := doctor.main(raw[1:], prog="vinospeak doctor"):
            raise SystemExit(code)
        return
    if raw and raw[0] in SUBCOMMANDS:
        from .music import cli as music_cli

        music_cli.main(raw)
        return
    parser = build_parser()
    arguments = parser.parse_args(raw)
    if arguments.list_voices:
        list_voices()
        return
    if arguments.download_translation_model or arguments.delete_translation_model:
        translation_model(parser, arguments)
        return
    if arguments.install_music or arguments.music_status:
        music_packages(parser, arguments)
        return
    if arguments.download_voice or arguments.delete_voice:
        german_voice(parser, arguments)
        return
    if arguments.model_status or arguments.delete_model:
        manage_model(parser, arguments)
        return
    if arguments.http is not None:
        serve_http(parser, arguments)
        return
    if arguments.serve:
        serve_requests(parser, arguments)
        return
    if arguments.print_chapters:
        print_chapters(parser, arguments)
        return
    text = text_to_speak(parser, arguments)
    if arguments.subtitles is not None and arguments.output is None:
        parser.error("--subtitles requires --output")
    if arguments.by_chapter and arguments.output is None:
        parser.error("--by-chapter requires --output")
    if arguments.audio_device and arguments.output is not None:
        parser.error("--audio-device cannot be used with --output")
    respellings = load_lexicon(parser, arguments)
    if arguments.translate:
        translate_and_read(parser, arguments, text, respellings)
        return
    arguments.voice = arguments.voice or DEFAULT_VOICE
    if arguments.print_text:
        print_text(parser, arguments, text, respellings)
        return
    if arguments.voice in german.VOICES and not german.is_downloaded(arguments.voice):
        announce_voice_download(arguments.voice)
    if saves_a_book(arguments):
        save_audiobook(parser, arguments, text, respellings)
        return
    play_or_save(parser, arguments, text, respellings)


if __name__ == "__main__":
    main()
