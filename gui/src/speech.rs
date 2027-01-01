//! The vinospeak CLI: run for a file with `--print-text` for the preview,
//! and kept running as `vinospeak --serve` to speak it. One reading at a time.

use std::io::{BufRead, BufReader, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStderr, ChildStdin, ChildStdout, Command, Stdio};
use std::sync::{Arc, mpsc};
use std::time::{Duration, Instant};

use anyhow::{Context, Result, bail};

/// What a failure to start vinospeak is put down to.
pub const NOT_RUNNABLE: &str = "Couldn't start vinospeak (install with: uv tool install vinospeak)";

/// How long the worker has to stop a reading, or to exit, before it is killed.
pub const STOP_GRACE: Duration = Duration::from_secs(2);

/// `$VINOSPEAK`, else `vinospeak` on PATH, else `~/.local/bin/vinospeak`
/// (where `uv tool install` puts it).
pub fn binary() -> PathBuf {
    if let Some(bin) = std::env::var_os("VINOSPEAK").filter(|b| !b.is_empty()) {
        return bin.into();
    }
    let on_path = std::env::var_os("PATH").and_then(|path| {
        std::env::split_paths(&path)
            .filter(|dir| dir.is_absolute())
            .map(|dir| dir.join("vinospeak"))
            .find(|bin| bin.is_file())
    });
    let local =
        || std::env::var_os("HOME").map(|home| Path::new(&home).join(".local/bin/vinospeak"));
    on_path.or_else(local).unwrap_or_else(|| "vinospeak".into())
}

/// What vinospeak reads: a file it opens itself (markdown is cleaned up by
/// its suffix), or a document's text from vinoSearch, piped in and read as
/// one heading, paragraph or table cell a line.
#[derive(Clone)]
pub enum Source {
    File(PathBuf),
    Text(String),
    /// A vinoWhisper session, which vinospeak opens itself.
    Session(PathBuf, Part),
}

/// What to save and where.
pub struct Save<'a> {
    pub text: &'a str,
    /// Where the text came from, for an audiobook's chapters.
    pub file: Option<&'a Path>,
    /// Its suffix names the format.
    pub output: &'a Path,
    pub subtitles: Option<&'a Path>,
}

/// Which part of a vinoWhisper session to read.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Part {
    Summary,
    Transcript,
}

impl Part {
    fn arg(self) -> &'static str {
        match self {
            Part::Summary => "summary",
            Part::Transcript => "transcript",
        }
    }
}

fn command(vinospeak: &Path, source: &Source) -> Command {
    let mut cmd = Command::new(vinospeak);
    match source {
        Source::File(path) => cmd.arg("--file").arg(path),
        Source::Text(_) => cmd.args(["--file", "-", "--kind", "document"]),
        Source::Session(path, part) => cmd.arg("--file").arg(path).args(["--part", part.arg()]),
    };
    cmd.stdin(match source {
        Source::Text(_) => Stdio::piped(),
        _ => Stdio::null(),
    });
    cmd
}

/// Feed a piped source from a thread, so a long document can't stall the caller.
fn feed(child: &mut Child, source: &Source) {
    if let (Source::Text(text), Some(mut stdin)) = (source, child.stdin.take()) {
        let text = text.clone();
        std::thread::spawn(move || {
            let _ = stdin.write_all(text.as_bytes());
        });
    }
}

/// The text vinospeak would speak, with the model never loaded.
pub fn preview(vinospeak: &Path, source: &Source) -> Result<String> {
    let mut child = command(vinospeak, source)
        .arg("--print-text")
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .context(NOT_RUNNABLE)?;
    feed(&mut child, source);
    let out = child.wait_with_output()?;
    if !out.status.success() {
        bail!("{}", last_line(&String::from_utf8_lossy(&out.stderr)));
    }
    Ok(String::from_utf8_lossy(&out.stdout).into_owned())
}

/// An EPUB's text with its chapters, or plain where vinospeak can't give them:
/// one older than `--print-chapters`, or a book it refuses, whose reason
/// `--print-text` gives.
pub fn book_preview(vinospeak: &Path, file: &Path) -> Result<Preview> {
    chapters(vinospeak, file)
        .or_else(|_| preview(vinospeak, &Source::File(file.to_owned())).map(Preview::new))
}

fn chapters(vinospeak: &Path, file: &Path) -> Result<Preview> {
    let out = Command::new(vinospeak)
        .arg("--file")
        .arg(file)
        .arg("--print-chapters")
        .stdin(Stdio::null())
        .output()
        .context(NOT_RUNNABLE)?;
    if !out.status.success() {
        bail!("{}", last_line(&String::from_utf8_lossy(&out.stderr)));
    }
    let chapters: Vec<serde_json::Value> = serde_json::from_slice(&out.stdout)?;
    let chapters = chapters.iter().map(printed_chapter).collect::<Option<_>>();
    Ok(Preview::of_chapters(
        chapters.context("vinospeak's chapters weren't understood")?,
    ))
}

fn printed_chapter(printed: &serde_json::Value) -> Option<PrintedChapter> {
    Some(PrintedChapter {
        title: printed.get("title")?.as_str()?.to_owned(),
        depth: usize::try_from(printed.get("depth")?.as_u64()?).ok()?,
        text: printed.get("text")?.as_str()?.to_owned(),
    })
}

/// The preview as paragraphs, each on one line: vinospeak keeps the file's
/// line breaks, which mean nothing once spoken.
pub fn paragraphs(text: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut current = String::new();
    for line in text.lines() {
        if line.trim().is_empty() {
            if !current.is_empty() {
                out.push(std::mem::take(&mut current));
            }
            continue;
        }
        for word in line.split_whitespace() {
            if !current.is_empty() {
                current.push(' ');
            }
            current.push_str(word);
        }
    }
    if !current.is_empty() {
        out.push(current);
    }
    out
}

/// A file's text as vinospeak gives it: what the worker is sent to say, and
/// what the reader shows.
pub struct Preview {
    pub text: String,
    pub paragraphs: Vec<String>,
    /// A book's, in order; empty for any other file.
    pub chapters: Vec<Chapter>,
    characters: usize,
}

/// A chapter as `vinospeak --print-chapters` gives it.
pub struct PrintedChapter {
    pub title: String,
    pub depth: usize,
    pub text: String,
}

/// A chapter's place in its book's text.
pub struct Chapter {
    pub title: String,
    /// 1, or 2 under a part.
    pub depth: usize,
    /// Its first character.
    start: usize,
    pub paragraphs: std::ops::Range<usize>,
}

const BETWEEN_CHAPTERS: &str = "\n\n";

/// A sentence of a preview's text, in characters of it.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Sentence {
    pub start: usize,
    pub end: usize,
}

/// Where a sentence is shown: the paragraph, and the bytes of it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Place {
    pub paragraph: usize,
    pub bytes: std::ops::Range<usize>,
}

/// The characters that say something, which `paragraphs` keeps all of.
fn inked(text: &str) -> impl Iterator<Item = (usize, char)> {
    text.char_indices().filter(|(_, c)| !c.is_whitespace())
}

impl Preview {
    pub fn new(text: String) -> Self {
        Self {
            paragraphs: paragraphs(&text),
            chapters: Vec::new(),
            characters: text.chars().count(),
            text,
        }
    }

    pub fn of_chapters(printed: Vec<PrintedChapter>) -> Self {
        let mut book = Self::new(String::new());
        for PrintedChapter { title, depth, text } in printed {
            if !book.chapters.is_empty() {
                book.text.push_str(BETWEEN_CHAPTERS);
                book.characters += BETWEEN_CHAPTERS.len();
            }
            let first = book.paragraphs.len();
            book.paragraphs.extend(paragraphs(&text));
            book.chapters.push(Chapter {
                title,
                depth,
                start: book.characters,
                paragraphs: first..book.paragraphs.len(),
            });
            book.characters += text.chars().count();
            book.text.push_str(&text);
        }
        book
    }

    /// The chapter `at` (0 to 1) into the text falls in; 0 without chapters.
    pub fn chapter_at(&self, at: f32) -> usize {
        let character = (f64::from(at) * self.characters as f64) as usize;
        self.chapters
            .partition_point(|c| c.start <= character)
            .saturating_sub(1)
    }

    /// Where a chapter starts, 0 to 1 into the text: the middle of its first
    /// character, which no rounding moves into the chapter before (pinned by
    /// `speech::tests::every_chapter_of_a_long_book_starts_in_itself`).
    pub fn chapter_start(&self, chapter: usize) -> f32 {
        match self.chapters.get(chapter) {
            Some(c) if c.start > 0 => ((c.start as f64 + 0.5) / self.characters as f64) as f32,
            _ => 0.0,
        }
    }

    fn byte(&self, character: usize) -> usize {
        self.text
            .char_indices()
            .nth(character)
            .map_or(self.text.len(), |(byte, _)| byte)
    }

    pub fn said(&self, sentence: Sentence) -> &str {
        let (start, end) = (self.byte(sentence.start), self.byte(sentence.end));
        self.text.get(start..end).unwrap_or_default()
    }

    /// Whether nothing but space comes before the sentence.
    pub fn starts_with(&self, sentence: Sentence) -> bool {
        self.text
            .chars()
            .take(sentence.start)
            .all(char::is_whitespace)
    }

    /// The middle of the sentence, 0 to 1 into the text: inside it however
    /// the share is rounded, where its start could fall to the one before.
    pub fn share(&self, sentence: Sentence) -> f32 {
        let middle = (sentence.start + sentence.end) as f32 / 2.0;
        (middle / self.text.chars().count().max(1) as f32).min(1.0)
    }

    /// Where the sentence is shown, found by counting the characters that
    /// aren't space (pinned by
    /// `speech::tests::a_sentence_is_placed_in_its_paragraph_whatever_the_space_between`).
    pub fn place(&self, sentence: Sentence) -> Option<Place> {
        let mut before = inked(&self.text[..self.byte(sentence.start)]).count();
        let length = inked(self.said(sentence)).count();
        for (paragraph, text) in self.paragraphs.iter().enumerate() {
            let inside = inked(text).count();
            if before >= inside {
                before -= inside;
                continue;
            }
            let (start, _) = inked(text).nth(before)?;
            let (last, c) = inked(text).skip(before).take(length).last()?;
            return Some(Place {
                paragraph,
                bytes: start..last + c.len_utf8(),
            });
        }
        None
    }
}

/// The last thing vinospeak said on stderr, without argparse's prefix.
pub fn last_line(stderr: &str) -> String {
    let line = stderr
        .lines()
        .rev()
        .find(|l| !l.trim().is_empty())
        .unwrap_or("vinospeak failed");
    line.trim_start_matches("vinospeak: error: ").to_owned()
}

/// What the worker reports, by the id of the reading it is about.
#[derive(Debug, PartialEq)]
pub enum Event {
    /// The model is loaded and warmed up.
    Ready,
    /// The first samples are with the player, `ms` after the worker read the request.
    FirstAudio {
        id: u64,
        ms: u64,
    },
    /// How far through the text playback is, 0 to 1.
    Progress {
        id: u64,
        done: f32,
    },
    /// The sentence now playing.
    Sentence {
        id: u64,
        sentence: Sentence,
    },
    /// A piece of the text, translated.
    Translated {
        id: u64,
        piece: Piece,
    },
    /// How much of a save is synthesized, 0 to 1.
    Saving {
        id: u64,
        done: f32,
    },
    /// The save is whole on disk, `seconds` long.
    Saved {
        id: u64,
        seconds: f32,
        /// Where an audiobook's chapters went when there was no ffmpeg to
        /// make one file of them.
        folder: Option<PathBuf>,
    },
    /// The save was cancelled and left nothing behind.
    SaveCancelled {
        id: u64,
    },
    Done {
        id: u64,
    },
    /// `id` is None for an error that is about no reading (a load that failed).
    Error {
        id: Option<u64>,
        message: String,
    },
    /// The worker is gone; its last words on stderr.
    Exited(String),
}

fn event(line: &str) -> Option<Event> {
    let v: serde_json::Value = serde_json::from_str(line).ok()?;
    let id = v.get("id").and_then(serde_json::Value::as_u64);
    Some(match v.get("event")?.as_str()? {
        "ready" => Event::Ready,
        "first-audio" => Event::FirstAudio {
            id: id?,
            ms: v.get("ms").and_then(serde_json::Value::as_u64).unwrap_or(0),
        },
        "progress" => Event::Progress {
            id: id?,
            done: v
                .get("done")
                .and_then(serde_json::Value::as_f64)?
                .clamp(0.0, 1.0) as f32,
        },
        "sentence" => {
            let at = |key| {
                v.get(key)
                    .and_then(serde_json::Value::as_u64)
                    .and_then(|n| usize::try_from(n).ok())
            };
            Event::Sentence {
                id: id?,
                sentence: Sentence {
                    start: at("start")?,
                    end: at("end")?,
                },
            }
        }
        "translated" => {
            let share = |key| {
                v.get(key)
                    .and_then(serde_json::Value::as_f64)
                    .map(|x| x.clamp(0.0, 1.0) as f32)
            };
            Event::Translated {
                id: id?,
                piece: Piece {
                    text: v.get("text")?.as_str()?.to_owned(),
                    start: share("start")?,
                    end: share("end")?,
                },
            }
        }
        "saving" => Event::Saving {
            id: id?,
            done: v
                .get("done")
                .and_then(serde_json::Value::as_f64)?
                .clamp(0.0, 1.0) as f32,
        },
        "saved" => Event::Saved {
            id: id?,
            seconds: v
                .get("seconds")
                .and_then(serde_json::Value::as_f64)
                .unwrap_or(0.0) as f32,
            folder: v
                .get("folder")
                .and_then(serde_json::Value::as_str)
                .map(PathBuf::from),
        },
        "save-cancelled" => Event::SaveCancelled { id: id? },
        "done" => Event::Done { id: id? },
        "error" => Event::Error {
            id,
            message: v
                .get("message")
                .and_then(serde_json::Value::as_str)
                .unwrap_or("vinospeak failed")
                .to_owned(),
        },
        _ => return None,
    })
}

/// All of stderr, read as it comes so a chatty worker can't fill the pipe
/// and stall.
fn drain(mut stderr: Option<ChildStderr>) -> std::thread::JoinHandle<String> {
    std::thread::spawn(move || {
        let mut text = String::new();
        if let Some(pipe) = &mut stderr {
            let _ = pipe.read_to_string(&mut text);
        }
        text
    })
}

/// Send each event the worker prints, then `Exited` with its last words on
/// stderr once stdout closes; `wake` is called after each.
fn forward_events(
    stdout: Option<ChildStdout>,
    stderr: Option<ChildStderr>,
    tx: mpsc::Sender<Event>,
    wake: impl Fn() + Send + 'static,
) {
    let stderr = drain(stderr);
    std::thread::spawn(move || {
        if let Some(stdout) = stdout {
            for line in BufReader::new(stdout).lines().map_while(Result::ok) {
                if let Some(event) = event(&line) {
                    let _ = tx.send(event);
                    wake();
                }
            }
        }
        let stderr = stderr.join().unwrap_or_default();
        let _ = tx.send(Event::Exited(last_line(&stderr)));
        wake();
    });
}

/// `vinospeak --serve`: one process for the window's lifetime that keeps
/// the model loaded, so only the first reading pays for loading and
/// compiling it.
pub struct Worker {
    child: Child,
    stdin: Option<ChildStdin>,
    events: mpsc::Receiver<Event>,
    next_id: u64,
}

/// `VINOSPEAK_GUI_DEVICE` if set and non-empty, else `device` (or `"auto"`).
pub fn resolved_device(device: &str) -> String {
    std::env::var("VINOSPEAK_GUI_DEVICE")
        .ok()
        .filter(|d| !d.trim().is_empty())
        .unwrap_or_else(|| {
            let trimmed = device.trim();
            if trimmed.is_empty() {
                crate::settings::DEFAULT_DEVICE.to_owned()
            } else {
                trimmed.to_owned()
            }
        })
}

impl Worker {
    /// Start it loading; `wake` is called for each event, to repaint.
    /// `VINOSPEAK_GUI_DEVICE` overrides `device` (`"auto"` by default).
    pub fn start(vinospeak: &Path, device: &str, wake: impl Fn() + Send + 'static) -> Result<Self> {
        let mut cmd = Command::new(vinospeak);
        cmd.arg("--serve")
            .arg("--device")
            .arg(resolved_device(device));
        let mut child = cmd
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .context(NOT_RUNNABLE)?;
        let (tx, events) = mpsc::channel();
        forward_events(child.stdout.take(), child.stderr.take(), tx, wake);
        Ok(Self {
            stdin: child.stdin.take(),
            child,
            events,
            next_id: 0,
        })
    }

    fn send(&mut self, request: &serde_json::Value) -> Result<()> {
        let stdin = self.stdin.as_mut().context("vinospeak has stopped")?;
        writeln!(stdin, "{request}")
            .and_then(|()| stdin.flush())
            .context("vinospeak has stopped")
    }

    /// Read `text` aloud at `volume` (0 to 1) from the sentence `from` of
    /// the way into it (0 to 1), stopping whatever was playing, translated
    /// first into `translate` (vinospeak's name for a language) if given;
    /// its id for the events.
    #[allow(clippy::too_many_arguments)]
    pub fn speak(
        &mut self,
        text: &str,
        voice: &Spoken,
        speed: f32,
        output: Option<&str>,
        volume: f32,
        translate: Option<&str>,
        from: f32,
    ) -> Result<u64> {
        self.next_id += 1;
        self.send(&serde_json::json!({
            "op": "speak",
            "id": self.next_id,
            "text": text,
            "voice": voice.spec,
            "language": if translate.is_some() { None } else { Some(voice.language) },
            "speed": speed,
            "audio_device": output,
            "volume": volume,
            "translate": translate,
            "from": from,
        }))?;
        Ok(self.next_id)
    }

    /// Save beside any reading; a save under way is cancelled first. Its id
    /// for the events.
    pub fn save(
        &mut self,
        save: &Save,
        voice: &Spoken,
        speed: f32,
        translate: Option<&str>,
    ) -> Result<u64> {
        self.next_id += 1;
        self.send(&serde_json::json!({
            "op": "save",
            "id": self.next_id,
            "text": save.text,
            "file": save.file,
            "voice": voice.spec,
            "language": if translate.is_some() { None } else { Some(voice.language) },
            "speed": speed,
            "translate": translate,
            "output": save.output,
            "subtitles": save.subtitles,
        }))?;
        Ok(self.next_id)
    }

    pub fn cancel_save(&mut self) -> Result<()> {
        self.send(&serde_json::json!({"op": "cancel-save"}))
    }

    /// Read lexicon.toml again, for the next reading.
    pub fn reload_lexicon(&mut self) -> Result<()> {
        self.send(&serde_json::json!({"op": "lexicon"}))
    }

    /// The reading under way, if any, plays on at `volume` (0 to 1).
    pub fn set_volume(&mut self, volume: f32) -> Result<()> {
        self.send(&serde_json::json!({"op": "volume", "volume": volume}))
    }

    /// Hold the reading under way where it is, or let it go on.
    pub fn pause(&mut self, paused: bool) -> Result<()> {
        let op = if paused { "pause" } else { "resume" };
        self.send(&serde_json::json!({ "op": op }))
    }

    pub fn stop(&mut self) -> Result<()> {
        self.send(&serde_json::json!({"op": "stop"}))
    }

    pub fn events(&self) -> Vec<Event> {
        self.events.try_iter().collect()
    }
}

impl Drop for Worker {
    /// Closing stdin is the worker's cue to stop playing and exit.
    fn drop(&mut self) {
        self.stdin = None;
        let deadline = Instant::now() + STOP_GRACE;
        while Instant::now() < deadline {
            if let Ok(Some(_)) = self.child.try_wait() {
                return;
            }
            std::thread::sleep(Duration::from_millis(20));
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// A translated piece of the text, and where its source lies in the text as
/// progress counts it, 0 to 1.
#[derive(Debug, Clone, PartialEq)]
pub struct Piece {
    pub text: String,
    pub start: f32,
    pub end: f32,
}

/// What a translated reading has been translated into so far, kept after it
/// ends until the next reading.
pub struct Translated {
    /// The reading it came from.
    pub id: u64,
    pub file: PathBuf,
    pub part: Part,
    pub into: crate::translation::Target,
    pub pieces: Vec<Piece>,
}

/// A reading the worker was asked for.
pub struct Reading {
    pub id: u64,
    pub file: PathBuf,
    pub part: Part,
    pub preview: Arc<Preview>,
    /// The sentence playing, and where it is shown; None until the first is
    /// heard, and throughout a translated reading.
    pub sentence: Option<Sentence>,
    pub place: Option<Place>,
    /// When its position was last written down.
    pub noted: Instant,
    pub started: Instant,
    pub stop_sent: Option<Instant>,
    /// The language it is being translated into, if any.
    pub translated_into: Option<crate::translation::Target>,
    /// Whether its first audio has reached the speakers.
    pub heard: bool,
    /// How far through the text playback is, 0 to 1.
    pub done: f32,
    /// When it was paused, if it is.
    pub paused_at: Option<Instant>,
    /// How long the whole text should take to say, as the desktop's media
    /// controls are told: speech has no length until it is synthesized.
    pub length: Duration,
    /// The settings it was started with.
    pub chosen: Chosen,
}

/// The voice as vinospeak takes it: one id, or a blend such as
/// `af_heart(7)+bm_george(3)`, and the language it reads in, the first voice's.
#[derive(Debug, Clone, PartialEq)]
pub struct Spoken {
    pub spec: String,
    pub language: &'static str,
}

/// The settings a reading is spoken with, but the volume, which a reading
/// takes as it plays.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct Chosen {
    pub voice: String,
    pub speed: f32,
    pub output: Option<String>,
    /// The language it is translated into, if any.
    pub translate: Option<&'static str>,
}

/// Kokoro's speaking rate at 1.0×, in characters a second: 15.4 to 16.8
/// across af_heart, ef_dora and ff_siwis (docs/architecture.md, "Media controls").
const CHARS_PER_SECOND: f32 = 15.5;

/// About how long `text` takes to say at `speed`.
pub fn spoken_length(text: &str, speed: f32) -> Duration {
    Duration::from_secs_f32(text.chars().count() as f32 / (CHARS_PER_SECOND * speed.max(0.1)))
}

impl Reading {
    /// Where to read from again to go on with what is playing.
    pub fn at(&self) -> f32 {
        self.sentence
            .map_or(self.done, |sentence| self.preview.share(sentence))
    }

    /// How long it has played, not counting a pause.
    pub fn played(&self) -> Duration {
        self.paused_at.unwrap_or_else(Instant::now) - self.started
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn paragraphs_join_their_lines_and_drop_blank_runs() {
        let text = "\n\nTitle.\n\n\nOne line\nand the next.\n\n";
        assert_eq!(paragraphs(text), ["Title.", "One line and the next."]);
    }

    fn printed(title: &str, text: String) -> PrintedChapter {
        PrintedChapter {
            title: title.to_owned(),
            depth: 1,
            text,
        }
    }

    #[test]
    fn a_book_is_its_chapters_a_blank_line_apart() {
        let book = Preview::of_chapters(vec![
            printed("One", "Été.\n\nFirst.".to_owned()),
            printed("Two", "Second.".to_owned()),
        ]);
        assert_eq!(book.text, "Été.\n\nFirst.\n\nSecond.");
        assert_eq!(book.paragraphs, paragraphs(&book.text));
        assert_eq!(book.chapters[0].paragraphs, 0..2);
        assert_eq!(book.chapters[1].paragraphs, 2..3);
        assert_eq!(book.chapters[1].start, 14);
    }

    #[test]
    fn every_chapter_of_a_long_book_starts_in_itself() {
        let chapters = (1..=900).map(|n| printed("", "word. ".repeat(n)));
        let book = Preview::of_chapters(chapters.collect());
        assert!(book.characters > 2_000_000);
        for (n, chapter) in book.chapters.iter().enumerate() {
            let at = book.chapter_start(n);
            assert_eq!(book.chapter_at(at), n);
            let sent = f64::from(at) * book.characters as f64;
            assert_eq!(sent as usize, chapter.start, "as serve.py places it");
        }
    }

    #[test]
    fn a_sentence_is_placed_in_its_paragraph_whatever_the_space_between() {
        let preview = Preview::new("\n\nÉté one.\n\n \nTwo  is\nlong. Three.\n".to_owned());
        let shown = |said: &str| {
            let start = preview.text[..preview.text.find(said).unwrap()]
                .chars()
                .count();
            let end = start + said.chars().count();
            let sentence = Sentence { start, end };
            assert_eq!(preview.said(sentence), said);
            let place = preview.place(sentence).unwrap();
            (
                place.paragraph,
                preview.paragraphs[place.paragraph][place.bytes].to_owned(),
            )
        };
        assert_eq!(shown("Été one."), (0, "Été one.".to_owned()));
        assert_eq!(shown("Two  is\nlong."), (1, "Two is long.".to_owned()));
        assert_eq!(shown("Three."), (1, "Three.".to_owned()));
    }

    #[test]
    fn a_sentence_past_the_text_is_nowhere() {
        let preview = Preview::new("One.".to_owned());
        let past = Sentence { start: 40, end: 50 };
        assert_eq!(preview.said(past), "");
        assert_eq!(preview.place(past), None);
        assert_eq!(preview.place(Sentence { start: 3, end: 1 }), None);
    }

    #[test]
    fn worker_events_are_read_from_json_lines() {
        assert_eq!(
            event(r#"{"event": "sentence", "id": 2, "start": 4, "end": 9}"#),
            Some(Event::Sentence {
                id: 2,
                sentence: Sentence { start: 4, end: 9 }
            })
        );
        assert_eq!(
            event(r#"{"event": "ready", "load_ms": 1}"#),
            Some(Event::Ready)
        );
        assert_eq!(
            event(r#"{"event": "first-audio", "id": 2, "ms": 812}"#),
            Some(Event::FirstAudio { id: 2, ms: 812 })
        );
        assert_eq!(
            event(r#"{"event": "progress", "id": 2, "done": 0.42}"#),
            Some(Event::Progress { id: 2, done: 0.42 })
        );
        assert_eq!(
            event(r#"{"event": "progress", "id": 2, "done": 1.7}"#),
            Some(Event::Progress { id: 2, done: 1.0 })
        );
        assert_eq!(
            event(r#"{"event": "done", "id": 2, "stopped": true}"#),
            Some(Event::Done { id: 2 })
        );
        assert_eq!(
            event(r#"{"event": "error", "id": null, "message": "no NPU"}"#),
            Some(Event::Error {
                id: None,
                message: "no NPU".to_owned()
            })
        );
        assert_eq!(
            event(r#"{"event": "translated", "id": 2, "text": "Hola.", "start": 0, "end": 0.25}"#),
            Some(Event::Translated {
                id: 2,
                piece: Piece {
                    text: "Hola.".to_owned(),
                    start: 0.0,
                    end: 0.25
                }
            })
        );
        assert_eq!(
            event(r#"{"event": "saving", "id": 3, "done": 0.4}"#),
            Some(Event::Saving { id: 3, done: 0.4 })
        );
        assert_eq!(
            event(r#"{"event": "saved", "id": 3, "seconds": 12.5}"#),
            Some(Event::Saved {
                id: 3,
                seconds: 12.5,
                folder: None
            })
        );
        assert_eq!(
            event(r#"{"event": "saved", "id": 3, "seconds": 1, "folder": "/a/b"}"#),
            Some(Event::Saved {
                id: 3,
                seconds: 1.0,
                folder: Some(PathBuf::from("/a/b"))
            })
        );
        assert_eq!(
            event(r#"{"event": "save-cancelled", "id": 3}"#),
            Some(Event::SaveCancelled { id: 3 })
        );
        assert_eq!(event(r#"{"event": "started", "id": 2}"#), None);
        assert_eq!(event("Traceback (most recent call last):"), None);
    }

    #[test]
    fn the_error_is_the_last_line_without_the_prefix() {
        let stderr = "usage: vinospeak ...\nvinospeak: error: /a.bin is not a UTF-8 text file.\n";
        assert_eq!(last_line(stderr), "/a.bin is not a UTF-8 text file.");
    }
}
