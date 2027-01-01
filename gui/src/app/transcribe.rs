//! The Transcribe page: pick an audio file and optional time region, detect
//! polyphonic notes (`vinospeak notes`) or monophonic pitch (`vinospeak pitch`),
//! inspect note names on a piano roll and table, and export MIDI.

use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, mpsc};

use vino_ui::a11y;
use vino_ui::eframe::egui::{self, Pos2, Rect, Sense, Stroke, vec2};
use vino_ui::icons::Icon;
use vino_ui::theme;
use vino_ui::widgets::{self, Button, Row, Tone};

use super::{App, Page, Reply, controls, save};
use crate::music::{
    self, DetectedNote, MixerEvent, StemMixer, TranscribeMode, format_guitar_tab, format_note_time,
    parse_region,
};
use crate::open;

pub(super) const TITLE: &str = "Transcribe";

const MODES: [(TranscribeMode, &str); 2] = [
    (TranscribeMode::Polyphonic, "Polyphonic"),
    (TranscribeMode::Monophonic, "Monophonic"),
];
const SLOW_SPEEDS: [(f32, &str); 2] = [(0.5, "0.5×"), (0.75, "0.75×")];
const RESULT_VIEWS: [(ResultView, &str); 2] = [
    (ResultView::Notes, "Notes"),
    (ResultView::GuitarTab, "Guitar tab"),
];
const TIME_WIDTH: f32 = 88.0;
const PIANO_ROLL_HEIGHT: f32 = 120.0;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(super) enum ResultView {
    Notes,
    GuitarTab,
}

pub(super) struct TranscribeState {
    pub(super) file: Option<PathBuf>,
    pub(super) mode: TranscribeMode,
    pub(super) slow_speed: f32,
    pub(super) view: ResultView,
    pub(super) start_text: String,
    pub(super) end_text: String,
    pub(super) generation: u64,
    pub(super) running: bool,
    pub(super) cancel: Option<Arc<AtomicBool>>,
    pub(super) exporting: bool,
    pub(super) slowing: bool,
    pub(super) checking: bool,
    pub(super) progress: Option<(usize, usize)>,
    pub(super) notes: Vec<DetectedNote>,
    pub(super) has_result: bool,
    pub(super) mixer: Option<(StemMixer, mpsc::Receiver<MixerEvent>)>,
    pub(super) playing: bool,
    pub(super) looping: bool,
    pub(super) position: f64,
    pub(super) preview_offset: f64,
    pub(super) status: Option<String>,
    pub(super) error: Option<String>,
}

impl Default for TranscribeState {
    fn default() -> Self {
        Self {
            file: None,
            mode: TranscribeMode::Polyphonic,
            slow_speed: 0.75,
            view: ResultView::Notes,
            start_text: String::new(),
            end_text: String::new(),
            generation: 0,
            running: false,
            cancel: None,
            exporting: false,
            slowing: false,
            checking: false,
            progress: None,
            notes: Vec::new(),
            has_result: false,
            mixer: None,
            playing: false,
            looping: false,
            position: 0.0,
            preview_offset: 0.0,
            status: None,
            error: None,
        }
    }
}

fn file_label(path: &Path) -> String {
    path.file_name()
        .unwrap_or_default()
        .to_string_lossy()
        .into_owned()
}

/// Interactive piano-roll strip painting detected notes by time (x) and MIDI
/// pitch (y), with hover note readouts and a live playback playhead.
fn piano_roll(ui: &mut egui::Ui, notes: &[DetectedNote], playhead: Option<f64>) {
    if notes.is_empty() {
        return;
    }
    let p = theme::palette(ui.ctx());
    let width = ui.available_width().max(120.0);
    let (rect, resp) = ui.allocate_exact_size(vec2(width, PIANO_ROLL_HEIGHT), Sense::hover());
    resp.widget_info(|| {
        egui::WidgetInfo::labeled(
            egui::Role::Image,
            true,
            format!("Piano roll: {} notes", notes.len()),
        )
    });
    if !ui.is_rect_visible(rect) {
        return;
    }
    let painter = ui.painter();
    painter.rect_filled(rect, theme::shape::SMALL, p.field);
    painter.rect_stroke(
        rect,
        theme::shape::SMALL,
        Stroke::new(1.0_f32, p.rule),
        egui::StrokeKind::Inside,
    );

    let min_t = notes.iter().map(|n| n.start).fold(f64::INFINITY, f64::min);
    let max_t = notes
        .iter()
        .map(|n| n.end)
        .fold(f64::NEG_INFINITY, f64::max);
    let span_t = (max_t - min_t).max(0.1);

    let min_p = notes
        .iter()
        .map(|n| n.pitch)
        .min()
        .unwrap_or(48)
        .saturating_sub(2);
    let max_p = notes
        .iter()
        .map(|n| n.pitch)
        .max()
        .unwrap_or(72)
        .saturating_add(2);
    let span_p = (max_p.saturating_sub(min_p)).max(12) as f32;

    let inner = rect.shrink(6.0);
    let note_h = (inner.height() / span_p).clamp(3.0, 10.0);
    let pointer = resp.hover_pos();
    let mut hovered_note: Option<&DetectedNote> = None;
    for note in notes {
        let x0 = inner.left() + (((note.start - min_t) / span_t) as f32) * inner.width();
        let x1 = (inner.left() + (((note.end - min_t) / span_t) as f32) * inner.width())
            .max(x0 + 3.0)
            .min(inner.right());
        let y_frac = (note.pitch.saturating_sub(min_p) as f32) / span_p;
        let y_center = inner.bottom() - y_frac * inner.height();
        let bar = Rect::from_min_max(
            Pos2::new(x0, (y_center - note_h / 2.0).max(inner.top())),
            Pos2::new(x1, (y_center + note_h / 2.0).min(inner.bottom())),
        );
        let is_hovered = pointer.is_some_and(|pos| bar.expand(2.0).contains(pos));
        if is_hovered {
            hovered_note = Some(note);
        }
        painter.rect_filled(bar, 2.0, if is_hovered { p.text } else { p.accent });
    }

    if let Some(pos) = playhead
        && pos >= min_t
        && pos <= max_t
    {
        let x = inner.left() + (((pos - min_t) / span_t) as f32) * inner.width();
        painter.vline(x, inner.y_range(), Stroke::new(1.5_f32, p.text));
    }

    if let Some(note) = hovered_note {
        let dur = (note.end - note.start).max(0.0);
        resp.on_hover_text(format!(
            "{} (MIDI {}) · {} – {} ({dur:.2}s)",
            note.name,
            note.pitch,
            format_note_time(note.start),
            format_note_time(note.end),
        ));
    }
}

impl App {
    pub(super) fn set_transcribe_file(&mut self, path: PathBuf) {
        if let Some(parent) = path.parent() {
            self.last_audio_dir = Some(parent.to_path_buf());
        }
        self.transcribe.mixer = None;
        self.transcribe.playing = false;
        self.transcribe.position = 0.0;
        self.transcribe.notes.clear();
        self.transcribe.has_result = false;
        self.transcribe.error = None;
        self.transcribe.status = None;
        self.transcribe.file = Some(path);
    }

    pub(super) fn transcribe_page(&mut self, ui: &mut egui::Ui, bar: bool) {
        let mut ask_file = false;
        let mut start_transcribe = false;
        let mut cancel_transcribe = false;
        let mut toggle_preview = false;
        let mut loop_changed = false;
        let mut export_midi = false;
        let mut save_slow = false;
        let mut run_check = false;

        widgets::page_scroll(ui, TITLE, widgets::CONTENT_MAX, |ui| {
            if !bar {
                let title = widgets::title(ui, TITLE);
                a11y::heading(&title, TITLE, 2);
            }

            self.music_packages_banner(ui);
            if let Some(err) = self.transcribe.error.clone() {
                widgets::banner(ui, Tone::Error, &err, |_| {});
                ui.add_space(10.0);
            }

            widgets::group_label(ui, "Audio");
            widgets::group_help(
                ui,
                "Detect polyphonic notes (Basic Pitch) or monophonic pitch (pYIN).",
            );
            widgets::group(ui, |ui| {
                let (file_title, file_help) = match &self.transcribe.file {
                    Some(path) => (file_label(path), path.display().to_string()),
                    None => (
                        "No audio file selected".to_owned(),
                        "Choose or drop an audio file (or send a stem from Separate).".to_owned(),
                    ),
                };
                Row::new(&file_title).help(&file_help).show(ui, |ui, _| {
                    if ui
                        .add_enabled(
                            !self.transcribe.running,
                            Button::secondary("Choose audio…").icon(Icon::Folder),
                        )
                        .clicked()
                    {
                        ask_file = true;
                    }
                });

                Row::new("Mode")
                    .help("Polyphonic for chords/instruments; Monophonic for vocals or bass.")
                    .show(ui, |ui, _| {
                        ui.add_enabled_ui(!self.transcribe.running, |ui| {
                            widgets::segmented(
                                ui,
                                "Transcription mode",
                                &mut self.transcribe.mode,
                                &MODES,
                            );
                        });
                    });

                Row::new("Region (optional)")
                    .help("Seconds or m:ss; leave blank for the whole file.")
                    .show(ui, |ui, _| {
                        ui.add_enabled_ui(!self.transcribe.running, |ui| {
                            controls::in_order(ui, |ui| {
                                ui.spacing_mut().item_spacing.x = 8.0;
                                let start = ui.add(widgets::field(
                                    &mut self.transcribe.start_text,
                                    "Start",
                                    TIME_WIDTH,
                                ));
                                ui.ctx().accesskit_node_builder(start.id, |node| {
                                    node.set_label("Region start");
                                });
                                widgets::muted(ui, "to");
                                let end = ui.add(widgets::field(
                                    &mut self.transcribe.end_text,
                                    "End",
                                    TIME_WIDTH,
                                ));
                                ui.ctx().accesskit_node_builder(end.id, |node| {
                                    node.set_label("Region end");
                                });
                                let can_preview = self.transcribe.file.is_some();
                                let label = if self.transcribe.playing {
                                    "Stop"
                                } else {
                                    "Preview"
                                };
                                let icon = if self.transcribe.playing {
                                    Icon::Stop
                                } else {
                                    Icon::Play
                                };
                                if ui
                                    .add_enabled(
                                        can_preview,
                                        Button::secondary(label).icon(icon).small(),
                                    )
                                    .clicked()
                                {
                                    toggle_preview = true;
                                }
                                let prev_loop = self.transcribe.looping;
                                widgets::toggle_chip(
                                    ui,
                                    &mut self.transcribe.looping,
                                    "Loop",
                                    None,
                                );
                                if self.transcribe.looping != prev_loop {
                                    loop_changed = true;
                                }
                            });
                        });
                    });

                Row::new("Practice clip")
                    .help("Save a pitch-preserving slowed clip of this region (needs ffmpeg).")
                    .show(ui, |ui, _| {
                        controls::in_order(ui, |ui| {
                            ui.spacing_mut().item_spacing.x = 8.0;
                            ui.add_enabled_ui(!self.transcribe.slowing, |ui| {
                                widgets::segmented(
                                    ui,
                                    "Slow speed",
                                    &mut self.transcribe.slow_speed,
                                    &SLOW_SPEEDS,
                                );
                            });
                            let label = if self.transcribe.slowing {
                                "Slowing…"
                            } else {
                                "Save slow clip…"
                            };
                            let ready = self.transcribe.file.is_some();
                            if ui
                                .add_enabled(
                                    ready,
                                    Button::secondary(label)
                                        .small()
                                        .busy(self.transcribe.slowing),
                                )
                                .clicked()
                            {
                                save_slow = true;
                            }
                        });
                    });

                let run_help = if self.transcribe.running {
                    match self.transcribe.progress {
                        Some((done, total)) if total > 0 => {
                            format!("Transcribing window {done} of {total}…")
                        }
                        _ => "Running note transcription…".to_owned(),
                    }
                } else if let Some(status) = &self.transcribe.status {
                    status.clone()
                } else {
                    "Finds the notes in the region.".to_owned()
                };
                Row::new("Run").help(&run_help).show(ui, |ui, _| {
                    if self.transcribe.running {
                        controls::in_order(ui, |ui| {
                            ui.spacing_mut().item_spacing.x = 8.0;
                            if let Some((done, total)) = self.transcribe.progress
                                && total > 0
                            {
                                widgets::progress(ui, done as f32 / total as f32, 120.0);
                            } else {
                                widgets::spinner(ui);
                            }
                            if ui.add(Button::secondary("Cancel").small()).clicked() {
                                cancel_transcribe = true;
                            }
                        });
                    } else {
                        let ready =
                            self.transcribe.file.is_some() && !self.music_packages.block_runs();
                        if ui
                            .add_enabled(ready, Button::primary("Transcribe"))
                            .clicked()
                        {
                            start_transcribe = true;
                        }
                    }
                });
            });

            if self.transcribe.has_result {
                ui.add_space(16.0);
                widgets::group_label(ui, "Notes");
                let count = self.transcribe.notes.len();
                let summary = match count {
                    0 => "No notes detected in this region.".to_owned(),
                    1 => "1 note detected".to_owned(),
                    n => format!("{n} notes detected"),
                };
                let guitar_tab = format_guitar_tab(&self.transcribe.notes);
                widgets::group(ui, |ui| {
                    Row::new("Detected notes").help(&summary).show(ui, |ui, _| {
                        controls::in_order(ui, |ui| {
                            ui.spacing_mut().item_spacing.x = 8.0;
                            let check_label = if self.transcribe.checking {
                                "Rendering…"
                            } else {
                                "Verify by ear"
                            };
                            if ui
                                .add_enabled(
                                    count > 0,
                                    Button::secondary(check_label)
                                        .icon(Icon::Headphones)
                                        .small()
                                        .busy(self.transcribe.checking),
                                )
                                .clicked()
                            {
                                run_check = true;
                            }
                            let label = if self.transcribe.exporting {
                                "Exporting…"
                            } else {
                                "Export MIDI…"
                            };
                            if ui
                                .add_enabled(
                                    count > 0,
                                    Button::tonal(label)
                                        .icon(Icon::Download)
                                        .busy(self.transcribe.exporting),
                                )
                                .clicked()
                            {
                                export_midi = true;
                            }
                        });
                    });

                    if count > 0 {
                        widgets::group_section(ui, |ui| {
                            let playhead = self.transcribe.playing.then_some(
                                self.transcribe.preview_offset + self.transcribe.position,
                            );
                            piano_roll(ui, &self.transcribe.notes, playhead);
                            if guitar_tab.is_some() {
                                ui.add_space(4.0);
                                ui.horizontal(|ui| {
                                    ui.spacing_mut().item_spacing.x = 8.0;
                                    widgets::segmented(
                                        ui,
                                        "Result view",
                                        &mut self.transcribe.view,
                                        &RESULT_VIEWS,
                                    );
                                    if self.transcribe.view == ResultView::GuitarTab
                                        && let Some(tab) = &guitar_tab
                                    {
                                        widgets::copy_button(ui, tab, "Copy tab");
                                    }
                                });
                            }
                            ui.add_space(4.0);
                            if self.transcribe.view == ResultView::GuitarTab
                                && let Some(tab) = &guitar_tab
                            {
                                egui::ScrollArea::both()
                                    .id_salt("transcribe-guitar-tab")
                                    .max_height(260.0)
                                    .show(ui, |ui| {
                                        widgets::mono(ui, tab);
                                    });
                            } else {
                                egui::ScrollArea::vertical()
                                    .id_salt("transcribe-notes-list")
                                    .max_height(260.0)
                                    .show(ui, |ui| {
                                        ui.spacing_mut().item_spacing.y = 4.0;
                                        for note in &self.transcribe.notes {
                                            ui.horizontal(|ui| {
                                                ui.spacing_mut().item_spacing.x = 10.0;
                                                widgets::tag(ui, Tone::Neutral, &note.name);
                                                widgets::mono(
                                                    ui,
                                                    &format!(
                                                        "{} – {}",
                                                        format_note_time(note.start),
                                                        format_note_time(note.end)
                                                    ),
                                                );
                                                widgets::small(
                                                    ui,
                                                    format!(
                                                        "MIDI {} · vel {}",
                                                        note.pitch, note.velocity
                                                    ),
                                                );
                                            });
                                        }
                                    });
                            }
                        });
                    }
                });
            }

            if let Some(status) = &self.transcribe.status
                && !self.transcribe.running
            {
                ui.add_space(8.0);
                a11y::live(&widgets::small(ui, status));
            }
        });

        let ctx = ui.ctx().clone();
        if ask_file {
            self.ask_for_audio_file(&ctx, Page::Transcribe);
        }
        if toggle_preview {
            self.toggle_transcribe_preview();
        }
        if loop_changed && let Some((mixer, _)) = &mut self.transcribe.mixer {
            mixer.set_loop(self.transcribe.looping);
        }
        if save_slow {
            self.ask_where_to_save_slow(&ctx);
        }
        if start_transcribe {
            self.start_transcription(&ctx, None);
        }
        if cancel_transcribe {
            self.cancel_transcription();
        }
        if run_check {
            self.start_verify_check(&ctx);
        }
        if export_midi {
            self.ask_where_to_export_midi(&ctx);
        }
    }

    fn cancel_transcription(&mut self) {
        if let Some(cancel) = self.transcribe.cancel.take() {
            cancel.store(true, Ordering::Relaxed);
        }
        self.transcribe.generation += 1;
        self.transcribe.running = false;
        self.transcribe.exporting = false;
        self.transcribe.progress = None;
        self.transcribe.status = Some("Cancelled.".to_owned());
    }

    fn toggle_transcribe_preview(&mut self) {
        if self.transcribe.playing {
            self.transcribe.mixer = None;
            self.transcribe.playing = false;
            self.transcribe.position = 0.0;
            return;
        }
        let Some(path) = self.transcribe.file.clone() else {
            return;
        };
        let (start, end) =
            match parse_region(&self.transcribe.start_text, &self.transcribe.end_text) {
                Ok(region) => region,
                Err(err) => {
                    self.transcribe.error = Some(err.to_string());
                    return;
                }
            };
        self.transcribe.error = None;
        let vol = if self.muted { 0.0 } else { self.volume };
        let inputs = vec![("audio".to_owned(), path)];
        match StemMixer::spawn(
            &self.vinospeak,
            &inputs,
            self.output.as_deref(),
            vol,
            start,
            end,
        ) {
            Ok((mut mixer, rx)) => {
                if self.transcribe.looping {
                    mixer.set_loop(true);
                }
                mixer.play();
                self.transcribe.mixer = Some((mixer, rx));
                self.transcribe.playing = true;
                self.transcribe.position = 0.0;
                self.transcribe.preview_offset = start.unwrap_or(0.0);
            }
            Err(err) => {
                self.transcribe.error = Some(err.to_string());
            }
        }
    }

    fn start_transcription(&mut self, ctx: &egui::Context, output_midi: Option<PathBuf>) {
        let Some(input) = self.transcribe.file.clone() else {
            return;
        };
        let (start, end) =
            match parse_region(&self.transcribe.start_text, &self.transcribe.end_text) {
                Ok(region) => region,
                Err(err) => {
                    self.transcribe.error = Some(err.to_string());
                    return;
                }
            };
        if let Some(prev) = self.transcribe.cancel.take() {
            prev.store(true, Ordering::Relaxed);
        }
        let cancel = Arc::new(AtomicBool::new(false));
        self.transcribe.cancel = Some(cancel.clone());
        self.transcribe.error = None;
        if output_midi.is_some() {
            self.transcribe.exporting = true;
        } else {
            self.transcribe.running = true;
            self.transcribe.progress = None;
            self.transcribe.status = None;
        }
        self.transcribe.generation += 1;

        let generation = self.transcribe.generation;
        let mode = self.transcribe.mode;
        let vinospeak = self.vinospeak.clone();
        let device = self.device.clone();
        let (tx, ctx) = (self.tx.clone(), ctx.clone());
        let prog_tx = tx.clone();
        let prog_ctx = ctx.clone();

        std::thread::spawn(move || {
            let res = music::run_transcribe(
                &vinospeak,
                &input,
                mode,
                &device,
                output_midi.as_deref(),
                start,
                end,
                cancel,
                move |done, total| {
                    let _ = prog_tx.send(Reply::TranscribeProgress(generation, done, total));
                    prog_ctx.request_repaint();
                },
            );
            let _ = tx.send(Reply::Transcribed(generation, output_midi, res));
            ctx.request_repaint();
        });
    }

    pub(super) fn on_transcribe_progress(&mut self, generation: u64, done: usize, total: usize) {
        if generation == self.transcribe.generation {
            self.transcribe.progress = Some((done, total));
        }
    }

    pub(super) fn on_transcribed(
        &mut self,
        generation: u64,
        output_midi: Option<PathBuf>,
        result: anyhow::Result<Vec<DetectedNote>>,
    ) {
        if generation != self.transcribe.generation {
            return;
        }
        self.transcribe.running = false;
        self.transcribe.cancel = None;
        self.transcribe.exporting = false;
        self.transcribe.progress = None;
        match result {
            Ok(notes) => {
                let count = notes.len();
                self.transcribe.notes = notes;
                self.transcribe.has_result = true;
                self.transcribe.status = match output_midi {
                    Some(dest) => Some(format!("Exported {count} notes to {}", dest.display())),
                    None => Some(format!("Found {count} notes")),
                };
            }
            Err(err) => {
                self.transcribe.error = Some(err.to_string());
            }
        }
    }

    fn ask_where_to_export_midi(&self, ctx: &egui::Context) {
        let base = self
            .transcribe
            .file
            .as_deref()
            .and_then(Path::file_stem)
            .map(|s| s.to_string_lossy().into_owned())
            .unwrap_or_else(|| "notes".to_owned());
        let name = format!("{base}.mid");
        let (tx, ctx) = (self.tx.clone(), ctx.clone());
        std::thread::spawn(move || {
            let _ = tx.send(Reply::ExportMidiTo(open::save_midi_dialog(&name)));
            ctx.request_repaint();
        });
    }

    pub(super) fn on_export_midi_to(
        &mut self,
        ctx: &egui::Context,
        chosen: anyhow::Result<Option<PathBuf>>,
    ) {
        match chosen {
            Ok(Some(dest)) => {
                let dest = save::with_suffix(dest, "mid");
                self.start_transcription(ctx, Some(dest));
            }
            Ok(None) => {}
            Err(err) => self.transcribe.error = Some(err.to_string()),
        }
    }

    fn ask_where_to_save_slow(&self, ctx: &egui::Context) {
        let base = self
            .transcribe
            .file
            .as_deref()
            .and_then(Path::file_stem)
            .map(|s| s.to_string_lossy().into_owned())
            .unwrap_or_else(|| "clip".to_owned());
        let name = format!("{base}_slow.wav");
        let (tx, ctx) = (self.tx.clone(), ctx.clone());
        std::thread::spawn(move || {
            let _ = tx.send(Reply::SaveSlowTo(open::save_dialog(&name, "WAV")));
            ctx.request_repaint();
        });
    }

    pub(super) fn on_save_slow_to(
        &mut self,
        ctx: &egui::Context,
        chosen: anyhow::Result<Option<PathBuf>>,
    ) {
        let dest = match chosen {
            Ok(Some(dest)) => save::with_suffix(dest, "wav"),
            Ok(None) => return,
            Err(err) => {
                self.transcribe.error = Some(err.to_string());
                return;
            }
        };
        let Some(input) = self.transcribe.file.clone() else {
            return;
        };
        let (start, end) =
            match parse_region(&self.transcribe.start_text, &self.transcribe.end_text) {
                Ok(region) => region,
                Err(err) => {
                    self.transcribe.error = Some(err.to_string());
                    return;
                }
            };
        self.transcribe.error = None;
        self.transcribe.slowing = true;
        let speed = self.transcribe.slow_speed;
        let vinospeak = self.vinospeak.clone();
        let (tx, ctx) = (self.tx.clone(), ctx.clone());
        std::thread::spawn(move || {
            let res = music::run_slow(&vinospeak, &input, &dest, speed, start, end);
            let _ = tx.send(Reply::Slowed(res));
            ctx.request_repaint();
        });
    }

    pub(super) fn on_slowed(&mut self, result: anyhow::Result<PathBuf>) {
        self.transcribe.slowing = false;
        match result {
            Ok(dest) => {
                self.transcribe.status = Some(format!("Saved slowed clip to {}", dest.display()));
            }
            Err(err) => self.transcribe.error = Some(err.to_string()),
        }
    }

    fn start_verify_check(&mut self, ctx: &egui::Context) {
        let Some(input) = self.transcribe.file.clone() else {
            return;
        };
        let (start, end) =
            match parse_region(&self.transcribe.start_text, &self.transcribe.end_text) {
                Ok(region) => region,
                Err(err) => {
                    self.transcribe.error = Some(err.to_string());
                    return;
                }
            };
        self.transcribe.error = None;
        self.transcribe.checking = true;
        let mode = self.transcribe.mode;
        let vinospeak = self.vinospeak.clone();
        let device = self.device.clone();
        let (tx, ctx) = (self.tx.clone(), ctx.clone());
        let pid = std::process::id();
        std::thread::spawn(move || {
            let tmp_midi = std::env::temp_dir().join(format!("vinospeak-check-{pid}.mid"));
            let tmp_wav = std::env::temp_dir().join(format!("vinospeak-check-{pid}.wav"));
            let res = music::run_transcribe(
                &vinospeak,
                &input,
                mode,
                &device,
                Some(&tmp_midi),
                start,
                end,
                Arc::new(AtomicBool::new(false)),
                |_, _| {},
            )
            .and_then(|_| music::run_check(&vinospeak, &input, &tmp_midi, &tmp_wav, start, end));
            let _ = tx.send(Reply::CheckRendered(res));
            ctx.request_repaint();
        });
    }

    pub(super) fn on_check_rendered(&mut self, result: anyhow::Result<PathBuf>) {
        self.transcribe.checking = false;
        match result {
            Ok(wav) => {
                let vol = if self.muted { 0.0 } else { self.volume };
                let inputs = vec![("check".to_owned(), wav)];
                match StemMixer::spawn(
                    &self.vinospeak,
                    &inputs,
                    self.output.as_deref(),
                    vol,
                    None,
                    None,
                ) {
                    Ok((mut mixer, rx)) => {
                        mixer.play();
                        self.transcribe.mixer = Some((mixer, rx));
                        self.transcribe.playing = true;
                        self.transcribe.position = 0.0;
                        self.transcribe.preview_offset = 0.0;
                        self.transcribe.status =
                            Some("Playing original, MIDI, then both together.".to_owned());
                    }
                    Err(err) => self.transcribe.error = Some(err.to_string()),
                }
            }
            Err(err) => self.transcribe.error = Some(err.to_string()),
        }
    }

    pub(super) fn poll_transcribe_mixer(&mut self, ctx: &egui::Context) {
        let Some((_, rx)) = &self.transcribe.mixer else {
            return;
        };
        let mut events = Vec::new();
        while let Ok(ev) = rx.try_recv() {
            events.push(ev);
        }
        for ev in events {
            match ev {
                MixerEvent::Progress {
                    position, playing, ..
                } => {
                    self.transcribe.position = position;
                    self.transcribe.playing = playing;
                }
                MixerEvent::Done => {
                    self.transcribe.playing = false;
                    self.transcribe.position = 0.0;
                    self.transcribe.mixer = None;
                }
                MixerEvent::Error(msg) => {
                    self.transcribe.playing = false;
                    self.transcribe.position = 0.0;
                    self.transcribe.mixer = None;
                    self.transcribe.error = Some(msg);
                }
                _ => {}
            }
        }
        if self.transcribe.playing {
            ctx.request_repaint_after(std::time::Duration::from_millis(100));
        }
    }
}
