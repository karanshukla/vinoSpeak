//! The Separate and Vocals pages: split an audio file into 4 or 6 stems with
//! HTDemucs, or into vocals and instrumental with Mel-Band RoFormer, audition
//! them with per-stem Solo / Mute via `vinospeak play --serve`, export
//! individual stems or the current mix, or send a stem to Transcribe.

use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, mpsc};

use vino_ui::a11y;
use vino_ui::eframe::egui;
use vino_ui::icons::Icon;
use vino_ui::widgets::{self, Button, Row, Slider, Tone};

use super::{App, Page, Reply, controls, save};
use crate::music::{
    self, MixerEvent, SeparateResult, StemMixer, StemModel, effective_gains, format_clock,
    parse_region,
};
use crate::open;

pub(super) const TITLE: &str = "Separate";
pub(super) const VOCALS_TITLE: &str = "Vocals";

/// Which page a `SeparateState` belongs to. `App::separate` holds the shown
/// page's state and `App::other_separate` the other's (pinned by
/// `app::tests::the_vocals_page_keeps_its_own_stems`).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum Kind {
    Stems,
    Vocals,
}

impl Kind {
    pub(super) fn for_page(page: Page) -> Option<Self> {
        match page {
            Page::Separate => Some(Kind::Stems),
            Page::Vocals => Some(Kind::Vocals),
            _ => None,
        }
    }

    pub(super) fn page(self) -> Page {
        match self {
            Kind::Stems => Page::Separate,
            Kind::Vocals => Page::Vocals,
        }
    }

    pub(super) fn title(self) -> &'static str {
        match self {
            Kind::Stems => TITLE,
            Kind::Vocals => VOCALS_TITLE,
        }
    }

    fn help(self) -> &'static str {
        match self {
            Kind::Stems => "Split audio into stems with HTDemucs on OpenVINO.",
            Kind::Vocals => {
                "Split vocals from everything else with Mel-Band RoFormer on the NPU. \
                 Keeps screamed or distorted vocals apart from the guitars."
            }
        }
    }

    fn run_label(self) -> &'static str {
        match self {
            Kind::Stems => "Separate stems",
            Kind::Vocals => "Separate vocals",
        }
    }

    fn loading(self) -> &'static str {
        match self {
            Kind::Stems => "Loading HTDemucs and separating…",
            Kind::Vocals => {
                "Loading Mel-Band RoFormer. The first run downloads and compiles it, \
                 which takes several minutes…"
            }
        }
    }

    fn before_run(self) -> &'static str {
        match self {
            Kind::Stems => "Saves the stems in a folder beside the audio file.",
            Kind::Vocals => {
                "The first run downloads a 913 MB model and \
                 compiles it, which takes several minutes."
            }
        }
    }

    /// Where this page's media-control track ids start (pinned by
    /// `app::tests::the_vocals_page_keeps_its_own_stems`).
    pub(super) fn track_ids(self) -> u64 {
        match self {
            Kind::Stems => 100_000,
            Kind::Vocals => 300_000,
        }
    }
}

const MODELS: [(StemModel, &str); 2] = [(StemModel::Four, "4 stems"), (StemModel::Six, "6 stems")];
const TIME_WIDTH: f32 = 88.0;

pub(super) struct SeparateState {
    pub(super) kind: Kind,
    pub(super) file: Option<PathBuf>,
    pub(super) model: StemModel,
    pub(super) start_text: String,
    pub(super) end_text: String,
    pub(super) generation: u64,
    pub(super) running: bool,
    pub(super) cancel: Option<Arc<AtomicBool>>,
    pub(super) progress: Option<(usize, usize)>,
    pub(super) result: Option<SeparateResult>,
    pub(super) mixer: Option<(StemMixer, mpsc::Receiver<MixerEvent>)>,
    pub(super) playing: bool,
    pub(super) looping: bool,
    pub(super) position: f64,
    pub(super) duration: f64,
    pub(super) volume_pct: u8,
    pub(super) muted: bool,
    pub(super) status: Option<String>,
    pub(super) error: Option<String>,
}

impl SeparateState {
    pub(super) fn new(kind: Kind) -> Self {
        Self {
            kind,
            file: None,
            model: match kind {
                Kind::Stems => StemModel::Four,
                Kind::Vocals => StemModel::Vocals,
            },
            start_text: String::new(),
            end_text: String::new(),
            generation: 0,
            running: false,
            cancel: None,
            progress: None,
            result: None,
            mixer: None,
            playing: false,
            looping: false,
            position: 0.0,
            duration: 0.0,
            volume_pct: 100,
            muted: false,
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

fn stem_output_dir(input: &Path, model: StemModel) -> PathBuf {
    let stem = input
        .file_stem()
        .unwrap_or_default()
        .to_string_lossy()
        .into_owned();
    let suffix = match model {
        StemModel::Four => "stems",
        StemModel::Six => "stems_6s",
        StemModel::Vocals => "vocals",
    };
    input.with_file_name(format!("{stem}_{suffix}"))
}

impl App {
    /// Put `kind`'s state in `self.separate` for its page, pausing the page it hides.
    pub(super) fn show_separate(&mut self, kind: Kind) {
        if self.separate.kind != kind {
            if self.separate.playing {
                self.toggle_separate_playback();
            }
            std::mem::swap(&mut self.separate, &mut self.other_separate);
        }
    }

    /// Run `f` with `kind`'s state in `self.separate`, then put the shown page's back.
    pub(super) fn with_separate<R>(&mut self, kind: Kind, f: impl FnOnce(&mut Self) -> R) -> R {
        let swap = self.separate.kind != kind;
        if swap {
            std::mem::swap(&mut self.separate, &mut self.other_separate);
        }
        let out = f(self);
        if swap {
            std::mem::swap(&mut self.separate, &mut self.other_separate);
        }
        out
    }

    /// Refused during a run, whose stems would show under the new file's name (pinned by
    /// `app::tests::a_file_dropped_during_a_separation_is_refused`).
    pub(super) fn set_separate_file(&mut self, path: PathBuf) {
        if self.separate.running {
            self.separate.error =
                Some("Wait for the separation to finish, or cancel it, to change files.".into());
            return;
        }
        if let Some(parent) = path.parent() {
            self.last_audio_dir = Some(parent.to_path_buf());
        }
        self.separate.mixer = None;
        self.separate.playing = false;
        self.separate.position = 0.0;
        self.separate.duration = 0.0;
        self.separate.result = None;
        self.separate.error = None;
        self.separate.status = None;
        self.separate.file = Some(path);
    }

    pub(super) fn separate_page(&mut self, ui: &mut egui::Ui, bar: bool) {
        let mut ask_file = false;
        let mut start_sep = false;
        let mut cancel_sep = false;
        let mut toggle_play = false;
        let mut stop_play = false;
        let mut loop_changed = false;
        let mut seek_to: Option<f64> = None;
        let mut export_mix = false;
        let mut export_stem: Option<(String, PathBuf)> = None;
        let mut transcribe_stem: Option<PathBuf> = None;
        let mut gains_changed = false;
        let mut volume_changed = false;

        let kind = self.separate.kind;
        widgets::page_scroll(ui, kind.title(), widgets::CONTENT_MAX, |ui| {
            if !bar {
                let title = widgets::title(ui, kind.title());
                a11y::heading(&title, kind.title(), 2);
            }

            self.music_packages_banner(ui);
            if let Some(err) = self.separate.error.clone() {
                widgets::banner(ui, Tone::Error, &err, |_| {});
                ui.add_space(10.0);
            }

            widgets::group_label(ui, "Audio");
            widgets::group_help(ui, kind.help());
            widgets::group(ui, |ui| {
                let (file_title, file_help) = match &self.separate.file {
                    Some(path) => (file_label(path), path.display().to_string()),
                    None => (
                        "No audio file selected".to_owned(),
                        "Choose or drop an audio file (.mp3, .wav, .flac, .ogg).".to_owned(),
                    ),
                };
                Row::new(&file_title).help(&file_help).show(ui, |ui, _| {
                    if ui
                        .add_enabled(
                            !self.separate.running,
                            Button::secondary("Choose audio…").icon(Icon::Folder),
                        )
                        .clicked()
                    {
                        ask_file = true;
                    }
                });

                if kind == Kind::Stems {
                    Row::new("Model")
                        .help("6 stems adds guitar and piano.")
                        .show(ui, |ui, _| {
                            ui.add_enabled_ui(!self.separate.running, |ui| {
                                widgets::segmented(
                                    ui,
                                    "Stem model",
                                    &mut self.separate.model,
                                    &MODELS,
                                );
                            });
                        });
                }

                Row::new("Region (optional)")
                    .help("Seconds or m:ss; leave blank for the whole file.")
                    .show(ui, |ui, _| {
                        ui.add_enabled_ui(!self.separate.running, |ui| {
                            controls::in_order(ui, |ui| {
                                ui.spacing_mut().item_spacing.x = 8.0;
                                let start = ui.add(widgets::field(
                                    &mut self.separate.start_text,
                                    "Start",
                                    TIME_WIDTH,
                                ));
                                ui.ctx().accesskit_node_builder(start.id, |node| {
                                    node.set_label("Region start");
                                });
                                widgets::muted(ui, "to");
                                let end = ui.add(widgets::field(
                                    &mut self.separate.end_text,
                                    "End",
                                    TIME_WIDTH,
                                ));
                                ui.ctx().accesskit_node_builder(end.id, |node| {
                                    node.set_label("Region end");
                                });
                            });
                        });
                    });

                let run_help = if self.separate.running {
                    match self.separate.progress {
                        Some((done, total)) if total > 0 => {
                            format!("Separating segment {done} of {total}…")
                        }
                        _ => kind.loading().to_owned(),
                    }
                } else if let Some(status) = &self.separate.status {
                    status.clone()
                } else {
                    kind.before_run().to_owned()
                };
                Row::new("Run").help(&run_help).show(ui, |ui, _| {
                    if self.separate.running {
                        controls::in_order(ui, |ui| {
                            ui.spacing_mut().item_spacing.x = 8.0;
                            if let Some((done, total)) = self.separate.progress
                                && total > 0
                            {
                                widgets::progress(ui, done as f32 / total as f32, 120.0);
                            } else {
                                widgets::spinner(ui);
                            }
                            if ui.add(Button::secondary("Cancel").small()).clicked() {
                                cancel_sep = true;
                            }
                        });
                    } else {
                        let ready =
                            self.separate.file.is_some() && !self.music_packages.block_runs();
                        let run_btn = if self.separate.result.is_some() {
                            Button::tonal(kind.run_label())
                        } else {
                            Button::primary(kind.run_label())
                        };
                        if ui.add_enabled(ready, run_btn).clicked() {
                            start_sep = true;
                        }
                    }
                });
            });

            if let Some(result) = &mut self.separate.result {
                ui.add_space(16.0);
                widgets::group_label(ui, "Stems");
                widgets::group_help(ui, "Mix, export, or send stems to Transcribe.");
                widgets::group(ui, |ui| {
                    let duration = self.separate.duration;
                    let position = self.separate.position;
                    let playing = self.separate.playing;
                    let clock = format!("{} / {}", format_clock(position), format_clock(duration));
                    Row::new("Playback").help(&clock).show(ui, |ui, _| {
                        controls::in_order(ui, |ui| {
                            ui.spacing_mut().item_spacing.x = 8.0;
                            let play_btn = if playing {
                                Button::primary("Pause").icon(Icon::Pause).small()
                            } else {
                                Button::primary("Play").icon(Icon::Play).small()
                            };
                            if ui.add(play_btn).clicked() {
                                toggle_play = true;
                            }
                            if ui
                                .add_enabled(
                                    playing || position > 0.0,
                                    Button::secondary("Stop").icon(Icon::Stop).small(),
                                )
                                .clicked()
                            {
                                stop_play = true;
                            }
                            let prev_loop = self.separate.looping;
                            widgets::toggle_chip(ui, &mut self.separate.looping, "Loop", None);
                            if self.separate.looping != prev_loop {
                                loop_changed = true;
                            }
                            if ui
                                .add(Button::tonal("Export mix…").icon(Icon::Download).small())
                                .clicked()
                            {
                                export_mix = true;
                            }
                        });
                    });

                    Row::new("Volume").show(ui, |ui, named| {
                        // Right to left: the slider puts its number box at the row's end.
                        ui.spacing_mut().item_spacing.x = 8.0;
                        let prev = self.separate.volume_pct;
                        widgets::slider(ui, named, &mut self.separate.volume_pct, 0..=100, "%");
                        if self.separate.volume_pct != prev {
                            self.separate.muted = false;
                            volume_changed = true;
                        }
                        if widgets::toggle_button(
                            ui,
                            &mut self.separate.muted,
                            widgets::ButtonKind::Ghost,
                            Icon::VolumeOff,
                            "Mute stems",
                        )
                        .changed()
                        {
                            volume_changed = true;
                        }
                    });

                    if duration > 0.0 {
                        widgets::group_section(ui, |ui| {
                            let mut percent =
                                ((position / duration).clamp(0.0, 1.0) * 100.0) as f32;
                            let bar_w = ui.available_width().max(80.0);
                            let bar = Slider::new(&mut percent, 0.0..=100.0)
                                .name("Stem playback position")
                                .suffix("%")
                                .decimals(1)
                                .key_step(5.0)
                                .number(false)
                                .width(bar_w);
                            let resp = ui.add(bar).on_hover_text("Seek stem playback");
                            if widgets::let_go(&resp) {
                                seek_to = Some((f64::from(percent) / 100.0) * duration);
                            }
                        });
                    }

                    for stem in &mut result.stems {
                        let label = stem.label();
                        let path_note = file_label(&stem.path);
                        let prev_solo = stem.solo;
                        let prev_muted = stem.muted;
                        let mut gain_pct = (stem.gain * 100.0).round() as u8;
                        let prev_gain_pct = gain_pct;
                        Row::new(&label).help(&path_note).show(ui, |ui, _| {
                            controls::in_order(ui, |ui| {
                                ui.spacing_mut().item_spacing.x = 6.0;
                                let level = format!("{label} level");
                                ui.add(
                                    Slider::new(&mut gain_pct, 0..=100)
                                        .name(&level)
                                        .suffix("%")
                                        .number(false)
                                        .width(90.0),
                                )
                                .on_hover_text(format!("{level}: {gain_pct}%"));
                                a11y::for_what(
                                    widgets::toggle_chip(ui, &mut stem.solo, "Solo", None),
                                    &label,
                                );
                                a11y::for_what(
                                    widgets::toggle_chip(ui, &mut stem.muted, "Mute", None),
                                    &label,
                                );
                                if a11y::for_what(
                                    ui.add(Button::secondary("Export…").small()),
                                    &label,
                                )
                                .clicked()
                                {
                                    export_stem = Some((stem.name.clone(), stem.path.clone()));
                                }
                                if a11y::for_what(
                                    ui.add(Button::ghost("Transcribe").small()),
                                    &label,
                                )
                                .clicked()
                                {
                                    transcribe_stem = Some(stem.path.clone());
                                }
                            });
                        });
                        if gain_pct != prev_gain_pct {
                            stem.gain = f32::from(gain_pct) / 100.0;
                            gains_changed = true;
                        }
                        if stem.solo != prev_solo || stem.muted != prev_muted {
                            gains_changed = true;
                        }
                    }
                });
            }

            if let Some(status) = &self.separate.status
                && !self.separate.running
            {
                ui.add_space(8.0);
                a11y::live(&widgets::small(ui, status));
            }
        });

        let ctx = ui.ctx().clone();
        if ask_file {
            self.ask_for_audio_file(&ctx, kind.page());
        }
        if start_sep {
            self.start_separation(&ctx);
        }
        if cancel_sep {
            self.cancel_separation();
        }
        if gains_changed {
            self.sync_separate_gains();
        }
        if volume_changed && let Some((mixer, _)) = &mut self.separate.mixer {
            let vol = if self.separate.muted {
                0.0
            } else {
                f32::from(self.separate.volume_pct) / 100.0
            };
            mixer.set_volume(vol);
        }
        if loop_changed && let Some((mixer, _)) = &mut self.separate.mixer {
            mixer.set_loop(self.separate.looping);
        }
        if toggle_play {
            self.toggle_separate_playback();
        }
        if stop_play {
            self.stop_separate_playback();
        }
        if let Some(pos) = seek_to
            && let Some((mixer, _)) = &mut self.separate.mixer
        {
            mixer.seek(pos);
            self.separate.position = pos;
        }
        if export_mix {
            self.ask_where_to_export_mix(&ctx);
        }
        if let Some((stem_name, stem_path)) = export_stem {
            self.ask_where_to_export_stem(&ctx, stem_name, stem_path);
        }
        if let Some(path) = transcribe_stem {
            self.set_transcribe_file(path);
            self.page = Page::Transcribe;
            self.listing = false;
        }
    }

    pub(super) fn ask_for_audio_file(&self, ctx: &egui::Context, for_page: Page) {
        let (tx, ctx) = (self.tx.clone(), ctx.clone());
        let start_dir = self.last_audio_dir.clone();
        std::thread::spawn(move || {
            let _ = tx.send(Reply::OpenedAudio {
                for_page,
                chosen: open::audio_dialog(start_dir.as_deref()),
            });
            ctx.request_repaint();
        });
    }

    fn cancel_separation(&mut self) {
        if let Some(cancel) = self.separate.cancel.take() {
            cancel.store(true, Ordering::Relaxed);
        }
        self.separate.generation += 1;
        self.separate.running = false;
        self.separate.progress = None;
        self.separate.error = None;
        self.separate.status = Some("Cancelled.".to_owned());
    }

    fn start_separation(&mut self, ctx: &egui::Context) {
        let Some(input) = self.separate.file.clone() else {
            return;
        };
        let (start, end) = match parse_region(&self.separate.start_text, &self.separate.end_text) {
            Ok(region) => region,
            Err(err) => {
                self.separate.error = Some(err.to_string());
                return;
            }
        };
        if let Some(prev) = self.separate.cancel.take() {
            prev.store(true, Ordering::Relaxed);
        }
        let cancel = Arc::new(AtomicBool::new(false));
        self.separate.cancel = Some(cancel.clone());
        self.separate.mixer = None;
        self.separate.playing = false;
        self.separate.position = 0.0;
        self.separate.duration = 0.0;
        self.separate.error = None;
        self.separate.status = None;
        self.separate.running = true;
        self.separate.progress = None;
        self.separate.generation += 1;

        let generation = self.separate.generation;
        let page = self.separate.kind;
        let model = self.separate.model;
        let output_dir = stem_output_dir(&input, model);
        let vinospeak = self.vinospeak.clone();
        let device = self.device.clone();
        let (tx, ctx) = (self.tx.clone(), ctx.clone());
        let prog_tx = tx.clone();
        let prog_ctx = ctx.clone();

        std::thread::spawn(move || {
            let res = music::run_separate(
                &vinospeak,
                &input,
                &output_dir,
                model,
                &device,
                start,
                end,
                cancel,
                move |done, total| {
                    let _ = prog_tx.send(Reply::SeparateProgress(page, generation, done, total));
                    prog_ctx.request_repaint();
                },
            );
            let _ = tx.send(Reply::Separated(page, generation, res));
            ctx.request_repaint();
        });
    }

    pub(super) fn on_separate_progress(&mut self, generation: u64, done: usize, total: usize) {
        if generation == self.separate.generation {
            self.separate.progress = Some((done, total));
        }
    }

    pub(super) fn on_separated(&mut self, generation: u64, result: anyhow::Result<SeparateResult>) {
        if generation != self.separate.generation {
            return;
        }
        self.separate.running = false;
        self.separate.cancel = None;
        self.separate.progress = None;
        match result {
            Ok(separated) => {
                self.separate.error = None;
                let count = separated.stems.len();
                let inputs: Vec<(String, PathBuf)> = separated
                    .stems
                    .iter()
                    .map(|s| (s.name.clone(), s.path.clone()))
                    .collect();
                let vol = if self.separate.muted {
                    0.0
                } else {
                    f32::from(self.separate.volume_pct) / 100.0
                };
                match StemMixer::spawn(
                    &self.vinospeak,
                    &inputs,
                    self.output.as_deref(),
                    vol,
                    None,
                    None,
                ) {
                    Ok((mut mixer, rx)) => {
                        if self.separate.looping {
                            mixer.set_loop(true);
                        }
                        self.separate.mixer = Some((mixer, rx));
                        self.separate.status = Some(format!(
                            "Separated {count} stems ({}) into {}",
                            separated.model,
                            separated.output_dir.display()
                        ));
                    }
                    Err(err) => {
                        self.separate.error =
                            Some(format!("Stems saved, but playback failed: {err}"));
                    }
                }
                self.separate.result = Some(separated);
            }
            Err(err) => {
                self.separate.error = Some(err.to_string());
            }
        }
    }

    fn sync_separate_gains(&mut self) {
        let Some(result) = &self.separate.result else {
            return;
        };
        let gains = effective_gains(&result.stems);
        if let Some((mixer, _)) = &mut self.separate.mixer {
            mixer.set_gains(&gains);
        }
    }

    pub(super) fn toggle_separate_playback(&mut self) {
        if self.separate.mixer.is_none() {
            return;
        }
        if self.separate.playing {
            if let Some((mixer, _)) = &mut self.separate.mixer {
                mixer.pause();
            }
            self.separate.playing = false;
        } else {
            self.sync_separate_gains();
            if let Some((mixer, _)) = &mut self.separate.mixer {
                mixer.play();
            }
            self.separate.playing = true;
        }
    }

    pub(super) fn stop_separate_playback(&mut self) {
        if let Some((mixer, _)) = &mut self.separate.mixer {
            mixer.stop();
        }
        self.separate.playing = false;
        self.separate.position = 0.0;
    }

    pub(super) fn seek_separate(&mut self, position: f64) {
        let clamped = position.clamp(0.0, self.separate.duration.max(0.0));
        if let Some((mixer, _)) = &mut self.separate.mixer {
            mixer.seek(clamped);
            self.separate.position = clamped;
        }
    }

    fn ask_where_to_export_mix(&self, ctx: &egui::Context) {
        let base = self
            .separate
            .file
            .as_deref()
            .and_then(Path::file_stem)
            .map(|s| s.to_string_lossy().into_owned())
            .unwrap_or_else(|| "mix".to_owned());
        let name = format!("{base}_mix.wav");
        let page = self.separate.kind;
        let (tx, ctx) = (self.tx.clone(), ctx.clone());
        std::thread::spawn(move || {
            let _ = tx.send(Reply::ExportMixTo(page, open::save_dialog(&name, "WAV")));
            ctx.request_repaint();
        });
    }

    pub(super) fn on_export_mix_to(&mut self, chosen: anyhow::Result<Option<PathBuf>>) {
        match chosen {
            Ok(Some(dest)) => {
                let dest = save::with_suffix(dest, "wav");
                let Some(result) = &self.separate.result else {
                    return;
                };
                let gains = effective_gains(&result.stems);
                if let Some((mixer, _)) = &mut self.separate.mixer {
                    mixer.export(&dest, &gains);
                    self.separate.status = Some(format!("Exporting mix to {}…", dest.display()));
                }
            }
            Ok(None) => {}
            Err(err) => self.separate.error = Some(err.to_string()),
        }
    }

    fn ask_where_to_export_stem(&self, ctx: &egui::Context, stem_name: String, stem_path: PathBuf) {
        let suffix = stem_path
            .extension()
            .map(|e| e.to_string_lossy().into_owned())
            .unwrap_or_else(|| "wav".to_owned());
        let default_name = format!("{stem_name}.{suffix}");
        let format = suffix.to_uppercase();
        let page = self.separate.kind;
        let (tx, ctx) = (self.tx.clone(), ctx.clone());
        std::thread::spawn(move || {
            let chosen = open::save_dialog(&default_name, &format);
            let _ = tx.send(Reply::ExportStemTo(page, stem_name, stem_path, chosen));
            ctx.request_repaint();
        });
    }

    pub(super) fn on_export_stem_to(
        &mut self,
        stem_name: String,
        src: PathBuf,
        chosen: anyhow::Result<Option<PathBuf>>,
    ) {
        match chosen {
            Ok(Some(dest)) => {
                let suffix = src
                    .extension()
                    .map(|e| e.to_string_lossy().into_owned())
                    .unwrap_or_else(|| "wav".to_owned());
                let dest = save::with_suffix(dest, &suffix);
                match std::fs::copy(&src, &dest) {
                    Ok(_) => {
                        self.separate.status =
                            Some(format!("Exported {stem_name} stem to {}", dest.display()));
                    }
                    Err(err) => {
                        self.separate.error = Some(format!("Could not export {stem_name}: {err}"));
                    }
                }
            }
            Ok(None) => {}
            Err(err) => self.separate.error = Some(err.to_string()),
        }
    }

    pub(super) fn poll_separate_mixer(&mut self, ctx: &egui::Context) {
        let Some((_, rx)) = &self.separate.mixer else {
            return;
        };
        let mut events = Vec::new();
        while let Ok(ev) = rx.try_recv() {
            events.push(ev);
        }
        for ev in events {
            match ev {
                MixerEvent::Ready { duration } => {
                    self.separate.duration = duration;
                }
                MixerEvent::Progress {
                    position,
                    duration,
                    playing,
                } => {
                    self.separate.position = position;
                    self.separate.duration = duration;
                    self.separate.playing = playing;
                }
                MixerEvent::Done => {
                    self.separate.playing = false;
                    self.separate.position = 0.0;
                }
                MixerEvent::Exported(path) => {
                    self.separate.status = Some(format!("Exported mix to {}", path.display()));
                }
                MixerEvent::Error(msg) => {
                    self.separate.playing = false;
                    self.separate.error = Some(msg);
                }
            }
        }
        if self.separate.playing {
            ctx.request_repaint_after(std::time::Duration::from_millis(100));
        }
    }
}
