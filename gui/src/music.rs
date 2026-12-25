//! The `vinospeak[music]` CLI bridge: stem separation (`separate`),
//! polyphonic/monophonic transcription (`notes` / `pitch`), and interactive
//! stereo stem playback (`play --serve`).

use std::io::{BufRead, BufReader, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, mpsc};
use std::time::Duration;

use anyhow::{Context, Result, anyhow, bail};
use serde_json::{Map, Value, json};

use crate::speech::NOT_RUNNABLE;

/// Canonical stem display order for HTDemucs 4-stem and 6-stem models.
const STEM_ORDER: [&str; 6] = ["drums", "bass", "other", "vocals", "guitar", "piano"];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum StemModel {
    Four,
    Six,
    /// Mel-Band RoFormer: vocals and instrumental.
    Vocals,
}

impl StemModel {
    pub fn cli_name(self) -> &'static str {
        match self {
            StemModel::Four => "htdemucs",
            StemModel::Six => "htdemucs_6s",
            StemModel::Vocals => "mel_roformer",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TranscribeMode {
    Polyphonic,
    Monophonic,
}

impl TranscribeMode {
    pub fn subcommand(self) -> &'static str {
        match self {
            TranscribeMode::Polyphonic => "notes",
            TranscribeMode::Monophonic => "pitch",
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct StemTrack {
    pub name: String,
    pub path: PathBuf,
    pub gain: f32,
    pub solo: bool,
    pub muted: bool,
}

impl StemTrack {
    pub fn label(&self) -> String {
        let mut chars = self.name.chars();
        match chars.next() {
            Some(first) => first.to_uppercase().collect::<String>() + chars.as_str(),
            None => String::new(),
        }
    }
}

#[derive(Debug, Clone)]
pub struct SeparateResult {
    pub model: String,
    pub output_dir: PathBuf,
    pub stems: Vec<StemTrack>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct DetectedNote {
    pub start: f64,
    pub end: f64,
    pub pitch: u8,
    pub name: String,
    pub velocity: u8,
}

#[derive(Debug, Clone)]
pub enum MixerEvent {
    Ready {
        duration: f64,
    },
    Progress {
        position: f64,
        duration: f64,
        playing: bool,
    },
    Done,
    Exported(PathBuf),
    Error(String),
}

/// Effective per-stem playback gains: if any stem is soloed, only soloed stems
/// are audible; otherwise every unmuted stem is scaled by its gain slider.
pub fn effective_gains(stems: &[StemTrack]) -> Vec<(String, f32)> {
    let any_solo = stems.iter().any(|s| s.solo);
    stems
        .iter()
        .map(|s| {
            let active = if any_solo { s.solo } else { !s.muted };
            let gain = if active { s.gain.clamp(0.0, 1.0) } else { 0.0 };
            (s.name.clone(), gain)
        })
        .collect()
}

/// Parse an optional region timestamp (`""`, `"12.5"`, or `"1:23.4"`).
pub fn parse_time(raw: &str) -> Result<Option<f64>> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return Ok(None);
    }
    let seconds = if let Some((mins, secs)) = trimmed.split_once(':') {
        let m: f64 = mins
            .trim()
            .parse()
            .map_err(|_| anyhow!("Invalid time '{trimmed}' (use seconds or m:ss)."))?;
        let s: f64 = secs
            .trim()
            .parse()
            .map_err(|_| anyhow!("Invalid time '{trimmed}' (use seconds or m:ss)."))?;
        if m < 0.0 || s < 0.0 || s >= 60.0 {
            bail!("Invalid time '{trimmed}'.");
        }
        m * 60.0 + s
    } else {
        trimmed
            .parse::<f64>()
            .map_err(|_| anyhow!("Invalid time '{trimmed}' (use seconds or m:ss)."))?
    };
    if !seconds.is_finite() || seconds < 0.0 {
        bail!("Time must be non-negative.");
    }
    Ok(Some(seconds))
}

/// Validate a `(start, end)` region pair from text fields.
pub fn parse_region(start_raw: &str, end_raw: &str) -> Result<(Option<f64>, Option<f64>)> {
    let start = parse_time(start_raw)?;
    let end = parse_time(end_raw)?;
    if let (Some(s), Some(e)) = (start, end)
        && e <= s
    {
        bail!("End time must be greater than start time.");
    }
    Ok((start, end))
}

/// Format seconds as `m:ss` for transport clocks.
pub fn format_clock(seconds: f64) -> String {
    let total = seconds.max(0.0).round() as u64;
    format!("{}:{:02}", total / 60, total % 60)
}

/// Format seconds as `m:ss.t` for note timestamps.
pub fn format_note_time(seconds: f64) -> String {
    let clamped = seconds.max(0.0);
    let mins = (clamped / 60.0).floor() as u64;
    let rem = clamped - (mins as f64) * 60.0;
    if mins > 0 {
        format!("{mins}:{rem:04.1}")
    } else {
        format!("{rem:.2}s")
    }
}

fn stem_sort_key(name: &str) -> (usize, &str) {
    let idx = STEM_ORDER
        .iter()
        .position(|&s| s == name)
        .unwrap_or(STEM_ORDER.len());
    (idx, name)
}

fn parse_progress_line(line: &str) -> Option<(usize, usize)> {
    let val: Value = serde_json::from_str(line).ok()?;
    if val.get("event")?.as_str()? != "progress" {
        return None;
    }
    let done = val.get("done")?.as_u64()? as usize;
    let total = val.get("total")?.as_u64()? as usize;
    Some((done, total))
}

fn parse_separate_json(stdout: &str) -> Result<SeparateResult> {
    let val: Value =
        serde_json::from_str(stdout).context("Could not parse stem separation output")?;
    let model = val
        .get("model")
        .and_then(Value::as_str)
        .unwrap_or("htdemucs")
        .to_owned();
    let output_dir = val
        .get("output_dir")
        .and_then(Value::as_str)
        .map(PathBuf::from)
        .unwrap_or_default();
    let stems_obj = val
        .get("stems")
        .and_then(Value::as_object)
        .context("Missing stems map in separation output")?;
    let mut stems: Vec<StemTrack> = stems_obj
        .iter()
        .filter_map(|(name, path)| {
            path.as_str().map(|p| StemTrack {
                name: name.clone(),
                path: PathBuf::from(p),
                gain: 1.0,
                solo: false,
                muted: false,
            })
        })
        .collect();
    stems.sort_by(|a, b| stem_sort_key(&a.name).cmp(&stem_sort_key(&b.name)));
    Ok(SeparateResult {
        model,
        output_dir,
        stems,
    })
}

fn parse_notes_json(stdout: &str) -> Result<Vec<DetectedNote>> {
    let items: Vec<Value> =
        serde_json::from_str(stdout).context("Could not parse transcription output")?;
    let mut notes = Vec::with_capacity(items.len());
    for item in items {
        let start = item.get("start").and_then(Value::as_f64).unwrap_or(0.0);
        let end = item.get("end").and_then(Value::as_f64).unwrap_or(start);
        let pitch = item.get("pitch").and_then(Value::as_u64).unwrap_or(60) as u8;
        let name = item
            .get("name")
            .and_then(Value::as_str)
            .unwrap_or("?")
            .to_owned();
        let velocity = item.get("velocity").and_then(Value::as_u64).unwrap_or(80) as u8;
        notes.push(DetectedNote {
            start,
            end,
            pitch,
            name,
            velocity,
        });
    }
    Ok(notes)
}

fn run_with_progress(
    mut cmd: Command,
    cancel: Arc<AtomicBool>,
    on_progress: impl Fn(usize, usize) + Send + 'static,
) -> Result<String> {
    let mut child = cmd
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .context(NOT_RUNNABLE)?;
    let stderr = child.stderr.take();
    let err_thread = std::thread::spawn(move || {
        let mut last_err = String::new();
        if let Some(err) = stderr {
            for line in BufReader::new(err).lines().map_while(Result::ok) {
                if let Some((done, total)) = parse_progress_line(&line) {
                    on_progress(done, total);
                } else if !line.trim().is_empty() {
                    last_err = line;
                }
            }
        }
        last_err
    });
    let stdout = child.stdout.take();
    let out_thread = std::thread::spawn(move || {
        let mut buf = String::new();
        if let Some(mut out) = stdout {
            let _ = out.read_to_string(&mut buf);
        }
        buf
    });

    let status = loop {
        if cancel.load(Ordering::Relaxed) {
            let _ = child.kill();
            let _ = child.wait();
            let _ = err_thread.join();
            let _ = out_thread.join();
            bail!("Cancelled.");
        }
        if let Some(status) = child.try_wait()? {
            break status;
        }
        std::thread::sleep(Duration::from_millis(30));
    };

    let last_err = err_thread.join().unwrap_or_default();
    let stdout = out_thread.join().unwrap_or_default();
    if !status.success() {
        let detail = last_err
            .strip_prefix("vinospeak: error: ")
            .unwrap_or(&last_err)
            .trim();
        if detail.is_empty() {
            bail!("vinospeak exited with {status}");
        }
        bail!("{detail}");
    }
    Ok(stdout)
}

/// `htdemucs_6s` doesn't run on the NPU and vinospeak refuses the pair, so an
/// NPU picked in Settings leaves that model to vinospeak's own choice.
fn separate_device(model: StemModel, device: &str) -> String {
    if model == StemModel::Six && device.to_ascii_uppercase().starts_with("NPU") {
        crate::settings::DEFAULT_DEVICE.to_owned()
    } else {
        device.to_owned()
    }
}

/// Run `vinospeak separate` and stream JSON progress updates.
#[allow(clippy::too_many_arguments)]
pub fn run_separate(
    vinospeak: &Path,
    input: &Path,
    output_dir: &Path,
    model: StemModel,
    device: &str,
    start: Option<f64>,
    end: Option<f64>,
    cancel: Arc<AtomicBool>,
    on_progress: impl Fn(usize, usize) + Send + 'static,
) -> Result<SeparateResult> {
    let mut cmd = Command::new(vinospeak);
    cmd.arg("separate")
        .arg(input)
        .arg("-o")
        .arg(output_dir)
        .args([
            "--model",
            model.cli_name(),
            "--device",
            &separate_device(model, &crate::speech::resolved_device(device)),
            "--json",
        ]);
    if let Some(s) = start {
        cmd.args(["--start", &s.to_string()]);
    }
    if let Some(e) = end {
        cmd.args(["--end", &e.to_string()]);
    }
    let stdout = run_with_progress(cmd, cancel, on_progress)?;
    parse_separate_json(&stdout)
}

/// Run `vinospeak notes` or `vinospeak pitch`, optionally writing a MIDI file.
#[allow(clippy::too_many_arguments)]
pub fn run_transcribe(
    vinospeak: &Path,
    input: &Path,
    mode: TranscribeMode,
    device: &str,
    output_midi: Option<&Path>,
    start: Option<f64>,
    end: Option<f64>,
    cancel: Arc<AtomicBool>,
    on_progress: impl Fn(usize, usize) + Send + 'static,
) -> Result<Vec<DetectedNote>> {
    let mut cmd = Command::new(vinospeak);
    cmd.arg(mode.subcommand()).arg(input).arg("--json");
    if mode == TranscribeMode::Polyphonic {
        cmd.args(["--device", &crate::speech::resolved_device(device)]);
    }
    if let Some(midi) = output_midi {
        cmd.arg("-o").arg(midi);
    }
    if let Some(s) = start {
        cmd.args(["--start", &s.to_string()]);
    }
    if let Some(e) = end {
        cmd.args(["--end", &e.to_string()]);
    }
    let stdout = run_with_progress(cmd, cancel, on_progress)?;
    parse_notes_json(&stdout)
}

fn parse_mixer_event(line: &str) -> Option<MixerEvent> {
    let val: Value = serde_json::from_str(line).ok()?;
    let kind = val.get("event")?.as_str()?;
    match kind {
        "ready" => {
            let duration = val.get("duration").and_then(Value::as_f64).unwrap_or(0.0);
            Some(MixerEvent::Ready { duration })
        }
        "progress" => Some(MixerEvent::Progress {
            position: val.get("position").and_then(Value::as_f64).unwrap_or(0.0),
            duration: val.get("duration").and_then(Value::as_f64).unwrap_or(0.0),
            playing: val.get("playing").and_then(Value::as_bool).unwrap_or(false),
        }),
        "done" => Some(MixerEvent::Done),
        "exported" => Some(MixerEvent::Exported(PathBuf::from(
            val.get("output")
                .and_then(Value::as_str)
                .unwrap_or_default(),
        ))),
        "error" => Some(MixerEvent::Error(
            val.get("message")
                .and_then(Value::as_str)
                .unwrap_or("Playback error")
                .to_owned(),
        )),
        _ => None,
    }
}

/// A running `vinospeak play --serve` process for interactive stem mixing and
/// audio region auditioning.
pub struct StemMixer {
    child: Child,
    stdin: Option<ChildStdin>,
}

impl StemMixer {
    pub fn spawn(
        vinospeak: &Path,
        inputs: &[(String, PathBuf)],
        audio_device: Option<&str>,
        volume: f32,
        start: Option<f64>,
        end: Option<f64>,
    ) -> Result<(Self, mpsc::Receiver<MixerEvent>)> {
        let mut cmd = Command::new(vinospeak);
        cmd.args(["play", "--serve", "--volume", &format!("{volume:.3}")]);
        if let Some(dev) = audio_device {
            cmd.args(["--audio-device", dev]);
        }
        if let Some(s) = start {
            cmd.args(["--start", &s.to_string()]);
        }
        if let Some(e) = end {
            cmd.args(["--end", &e.to_string()]);
        }
        for (name, path) in inputs {
            cmd.arg(format!("{name}={}", path.display()));
        }
        let mut child = cmd
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .context(NOT_RUNNABLE)?;
        let stdin = child.stdin.take();
        let stdout = child.stdout.take();
        let stderr = child.stderr.take();
        let (tx, rx) = mpsc::channel();
        let err_tx = tx.clone();
        std::thread::spawn(move || {
            if let Some(out) = stdout {
                for line in BufReader::new(out).lines().map_while(Result::ok) {
                    if let Some(event) = parse_mixer_event(&line) {
                        let _ = tx.send(event);
                    }
                }
            }
        });
        std::thread::spawn(move || {
            if let Some(err) = stderr {
                let mut last = String::new();
                for line in BufReader::new(err).lines().map_while(Result::ok) {
                    if !line.trim().is_empty() {
                        last = line;
                    }
                }
                if !last.is_empty() {
                    let msg = last.strip_prefix("vinospeak: error: ").unwrap_or(&last);
                    let _ = err_tx.send(MixerEvent::Error(msg.trim().to_owned()));
                }
            }
        });
        Ok((Self { child, stdin }, rx))
    }

    fn send(&mut self, value: &Value) {
        if let Some(stdin) = &mut self.stdin {
            let _ = writeln!(stdin, "{value}");
            let _ = stdin.flush();
        }
    }

    pub fn play(&mut self) {
        self.send(&json!({"op": "play"}));
    }

    pub fn pause(&mut self) {
        self.send(&json!({"op": "pause"}));
    }

    pub fn stop(&mut self) {
        self.send(&json!({"op": "stop"}));
    }

    pub fn seek(&mut self, position: f64) {
        self.send(&json!({"op": "seek", "position": position}));
    }

    pub fn set_volume(&mut self, volume: f32) {
        self.send(&json!({"op": "volume", "volume": volume}));
    }

    pub fn set_loop(&mut self, enabled: bool) {
        self.send(&json!({"op": "loop", "enabled": enabled}));
    }

    pub fn set_gains(&mut self, gains: &[(String, f32)]) {
        let mut map = Map::new();
        for (name, gain) in gains {
            map.insert(name.clone(), json!(gain));
        }
        self.send(&json!({"op": "gains", "gains": map}));
    }

    pub fn export(&mut self, output: &Path, gains: &[(String, f32)]) {
        let mut map = Map::new();
        for (name, gain) in gains {
            map.insert(name.clone(), json!(gain));
        }
        self.send(&json!({
            "op": "export",
            "output": output.to_string_lossy(),
            "gains": map,
        }));
    }
}

impl Drop for StemMixer {
    fn drop(&mut self) {
        self.send(&json!({"op": "quit"}));
        self.stdin.take();
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// Run `vinospeak slow` to create a pitch-preserving slowed practice clip.
pub fn run_slow(
    vinospeak: &Path,
    input: &Path,
    output: &Path,
    speed: f32,
    start: Option<f64>,
    end: Option<f64>,
) -> Result<PathBuf> {
    let mut cmd = Command::new(vinospeak);
    cmd.arg("slow")
        .arg(input)
        .arg("-o")
        .arg(output)
        .args(["--speed", &format!("{speed:.2}")]);
    if let Some(s) = start {
        cmd.args(["--start", &s.to_string()]);
    }
    if let Some(e) = end {
        cmd.args(["--end", &e.to_string()]);
    }
    let _ = run_with_progress(cmd, Arc::new(AtomicBool::new(false)), |_, _| {})?;
    Ok(output.to_path_buf())
}

/// Run `vinospeak check` to render original -> synthesized MIDI -> both together.
pub fn run_check(
    vinospeak: &Path,
    audio: &Path,
    midi: &Path,
    output: &Path,
    start: Option<f64>,
    end: Option<f64>,
) -> Result<PathBuf> {
    let mut cmd = Command::new(vinospeak);
    cmd.arg("check").arg(audio).arg(midi).arg("-o").arg(output);
    if let Some(s) = start {
        cmd.args(["--start", &s.to_string()]);
    }
    if let Some(e) = end {
        cmd.args(["--end", &e.to_string()]);
    }
    let _ = run_with_progress(cmd, Arc::new(AtomicBool::new(false)), |_, _| {})?;
    Ok(output.to_path_buf())
}

/// Format detected notes as standard 6-string EADGBE guitar tablature.
/// Notes within 50 ms of each other are grouped into a single chord column;
/// returns `None` if no notes fall in guitar range (E2..=C6, MIDI 40..=84).
pub fn format_guitar_tab(notes: &[DetectedNote]) -> Option<String> {
    // High e (index 0) down to low E (index 5).
    const STRINGS: [(&str, u8); 6] = [
        ("e", 64),
        ("B", 59),
        ("G", 55),
        ("D", 50),
        ("A", 45),
        ("E", 40),
    ];
    const MAX_FRET: u8 = 20;
    const CHORD_WINDOW_S: f64 = 0.05;
    const MAX_COLS: usize = 60;

    let mut playable: Vec<&DetectedNote> = notes
        .iter()
        .filter(|n| n.pitch >= 40 && n.pitch <= 64 + MAX_FRET)
        .collect();
    if playable.is_empty() {
        return None;
    }
    playable.sort_by(|a, b| {
        a.start
            .total_cmp(&b.start)
            .then_with(|| a.pitch.cmp(&b.pitch))
    });

    // Group simultaneous notes into chord columns.
    let mut columns: Vec<[Option<u8>; 6]> = Vec::new();
    let mut idx = 0;
    while idx < playable.len() {
        let anchor = playable[idx].start;
        let mut col = [None; 6];
        while idx < playable.len() && playable[idx].start - anchor <= CHORD_WINDOW_S {
            let pitch = playable[idx].pitch;
            // Pick the lowest-fret unused string for this pitch.
            let best = STRINGS
                .iter()
                .enumerate()
                .filter(|(s, (_, open))| {
                    col[*s].is_none() && pitch >= *open && pitch - *open <= MAX_FRET
                })
                .min_by_key(|(_, (_, open))| pitch - *open);
            if let Some((s, (_, open))) = best {
                col[s] = Some(pitch - *open);
            }
            idx += 1;
        }
        if col.iter().any(Option::is_some) {
            columns.push(col);
        }
    }
    if columns.is_empty() {
        return None;
    }

    let mut staves: Vec<String> = Vec::new();
    let mut lines: [String; 6] = std::array::from_fn(|s| format!("{}|-", STRINGS[s].0));
    for col in columns {
        let width = col
            .iter()
            .filter_map(|f| f.map(|n| if n >= 10 { 2 } else { 1 }))
            .max()
            .unwrap_or(1)
            + 1;
        if lines[0].len() + width + 1 > MAX_COLS {
            for line in &mut lines {
                line.push('|');
            }
            staves.push(lines.join("\n"));
            lines = std::array::from_fn(|s| format!("{}|-", STRINGS[s].0));
        }
        for (s, fret) in col.iter().enumerate() {
            match fret {
                Some(n) => {
                    let text = n.to_string();
                    lines[s].push_str(&text);
                    for _ in text.len()..width {
                        lines[s].push('-');
                    }
                }
                None => {
                    for _ in 0..width {
                        lines[s].push('-');
                    }
                }
            }
        }
    }
    for line in &mut lines {
        line.push('|');
    }
    staves.push(lines.join("\n"));
    Some(staves.join("\n\n"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_time_accepts_blank_seconds_and_minutes() {
        assert_eq!(parse_time("").unwrap(), None);
        assert_eq!(parse_time("12.5").unwrap(), Some(12.5));
        assert_eq!(parse_time("1:23.5").unwrap(), Some(83.5));
        assert!(parse_time("-1").is_err());
        assert!(parse_time("1:75").is_err());
    }

    #[test]
    fn the_six_stem_model_is_never_sent_to_the_npu() {
        assert_eq!(separate_device(StemModel::Six, "NPU"), "auto");
        assert_eq!(separate_device(StemModel::Six, "CPU"), "CPU");
        assert_eq!(separate_device(StemModel::Four, "NPU"), "NPU");
    }

    #[test]
    fn effective_gains_solo_overrides_mute() {
        let mut stems = vec![
            StemTrack {
                name: "drums".into(),
                path: PathBuf::from("drums.wav"),
                gain: 0.75,
                solo: false,
                muted: true,
            },
            StemTrack {
                name: "vocals".into(),
                path: PathBuf::from("vocals.wav"),
                gain: 0.5,
                solo: false,
                muted: false,
            },
        ];
        assert_eq!(
            effective_gains(&stems),
            vec![("drums".into(), 0.0), ("vocals".into(), 0.5)]
        );
        stems[0].solo = true;
        assert_eq!(
            effective_gains(&stems),
            vec![("drums".into(), 0.75), ("vocals".into(), 0.0)]
        );
    }

    #[test]
    fn parse_separate_json_orders_stems_canonically() {
        let raw = r#"{"model":"htdemucs","output_dir":"/tmp/out","stems":{"vocals":"/tmp/out/vocals.wav","drums":"/tmp/out/drums.wav"}}"#;
        let res = parse_separate_json(raw).unwrap();
        assert_eq!(res.model, "htdemucs");
        let names: Vec<&str> = res.stems.iter().map(|s| s.name.as_str()).collect();
        assert_eq!(names, vec!["drums", "vocals"]);
    }

    #[test]
    fn parse_notes_json_reads_note_fields() {
        let raw = r#"[{"start":0.5,"end":1.2,"pitch":69,"name":"A4","velocity":95}]"#;
        let notes = parse_notes_json(raw).unwrap();
        assert_eq!(
            notes,
            vec![DetectedNote {
                start: 0.5,
                end: 1.2,
                pitch: 69,
                name: "A4".into(),
                velocity: 95,
            }]
        );
    }

    #[test]
    fn format_guitar_tab_renders_open_e_and_a4_and_skips_out_of_range() {
        assert!(
            format_guitar_tab(&[DetectedNote {
                start: 0.0,
                end: 0.5,
                pitch: 28,
                name: "E1".into(),
                velocity: 80,
            }])
            .is_none()
        );
        let tab = format_guitar_tab(&[
            DetectedNote {
                start: 0.0,
                end: 0.5,
                pitch: 40,
                name: "E2".into(),
                velocity: 90,
            },
            DetectedNote {
                start: 0.5,
                end: 1.0,
                pitch: 69,
                name: "A4".into(),
                velocity: 95,
            },
        ])
        .unwrap();
        assert!(tab.contains("e|---5-|"));
        assert!(tab.contains("E|-0---|"));
    }
}
