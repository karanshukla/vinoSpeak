//! The window: a sidebar with the search, vinoSearch's hits (or the files
//! changed most recently), the settings pages and About, and the chosen file as
//! vinoSpeak will say it, with Read aloud and Stop. Narrow, the sidebar
//! becomes tabs. Its
//! look is vino-ui's, shared with the other vinoPilot apps.
//!
//! This file is the window's state and one frame of it. Each part of the
//! frame, and the state changes behind it, is a module:
//!
//! - `files`: the search, the recent files, the chosen file's preview
//! - `reading`: the worker and the reading under way
//! - `position`: where each file was left off
//! - `chapters`: a book's chapter shown, and turning to another
//! - `model`: the downloaded model's size, voices and deletion
//! - `german`: the German voices' downloads; `download`: a model row's buttons
//! - `translation`: the translation model's download, and the Translate picker
//! - `music_packages`: installing what Separate, Vocals and Transcribe need
//! - `sidebar`, `header`, `results`, `reader`, `player`, `volume`: what is drawn
//! - `settings`, `about`: the settings, Appearance and About pages
//! - `save`: saving the speech to an audio file
//! - `lexicon`, `api`: Speech's Pronunciations, and General's Speech API
//! - `choices`: the voice, speed and volume kept between runs
//! - `capture`: the screenshot taken with nobody at the screen
//! - `media`: the desktop's media controls (MPRIS) and Space

mod about;
mod api;
mod capture;
mod chapters;
mod choices;
mod controls;
mod download;
mod files;
mod german;
mod header;
mod lexicon;
mod media;
mod model;
mod music_packages;
mod player;
mod position;
mod reader;
mod reading;
mod results;
mod save;
mod separate;
mod settings;
mod sidebar;
#[cfg(test)]
mod tests;
mod transcribe;
mod translation;
mod volume;

use std::path::PathBuf;
use std::sync::{Arc, mpsc};
use std::time::Instant;

use vino_ui::a11y;
use vino_ui::eframe::egui::{self, Margin};
use vino_ui::theme;
use vino_ui::widgets;

use self::capture::Capture;
use self::german::German;
use self::model::Model;
use self::translation::Translation;
use crate::model_cache;
use crate::outputs::{self, Output};
use crate::positions::Positions;
use crate::search::{Hit, Index, VinoSearch};
use crate::speech::{self, Part, Preview, Reading, Worker};
use crate::voices::{self, Voice};

const DEFAULT_VOICE: &str = "af_heart";

/// What a background thread sends back to the window.
enum Reply {
    /// The hits for the search with this `generation`.
    Results(u64, anyhow::Result<Vec<Hit>>),
    /// The recent files and sessions, and why vinoSearch didn't answer if it didn't.
    Recent(Vec<Hit>, Option<String>),
    /// The file the desktop's file dialog chose, or why there is none.
    Opened(anyhow::Result<Option<PathBuf>>),
    /// An audio file chosen for Separate or Transcribe.
    OpenedAudio {
        for_page: Page,
        chosen: anyhow::Result<Option<PathBuf>>,
    },
    /// The preview for the `previewed` it was asked for.
    Preview(u64, anyhow::Result<Preview>),
    /// What `vinospeak --delete-model` said.
    Deleted(anyhow::Result<String>),
    /// What `vinospeak --download-` or `--delete-translation-model` said.
    Translation(anyhow::Result<String>),
    /// What `vinospeak --download-voice` or `--delete-voice` said of this voice.
    German(String, anyhow::Result<String>),
    /// Whether the music packages are there, or how installing them went.
    MusicPackages(music_packages::MusicPackages),
    /// Where the desktop's save dialog said to save the speech.
    SaveTo(anyhow::Result<Option<PathBuf>>),
    /// Progress and completion of `vinospeak separate`.
    SeparateProgress(separate::Kind, u64, usize, usize),
    Separated(
        separate::Kind,
        u64,
        anyhow::Result<crate::music::SeparateResult>,
    ),
    /// Save dialog targets for Separate mix / individual stem exports.
    ExportMixTo(separate::Kind, anyhow::Result<Option<PathBuf>>),
    ExportStemTo(
        separate::Kind,
        String,
        PathBuf,
        anyhow::Result<Option<PathBuf>>,
    ),
    /// Progress and completion of `vinospeak notes` / `pitch`.
    TranscribeProgress(u64, usize, usize),
    Transcribed(
        u64,
        Option<PathBuf>,
        anyhow::Result<Vec<crate::music::DetectedNote>>,
    ),
    /// Save dialog target for MIDI export.
    ExportMidiTo(anyhow::Result<Option<PathBuf>>),
    /// Save dialog target and result for `vinospeak slow`.
    SaveSlowTo(anyhow::Result<Option<PathBuf>>),
    Slowed(anyhow::Result<PathBuf>),
    /// Rendered `vinospeak check` audio ready to play.
    CheckRendered(anyhow::Result<PathBuf>),
}

/// What the page beside the sidebar shows.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Page {
    /// The chosen file, or the other apps until one is picked.
    Reader,
    Separate,
    Vocals,
    Transcribe,
    Speech,
    Audio,
    Models,
    General,
    Appearance,
    About,
}

pub struct App {
    index: Arc<dyn Index>,
    vinospeak: PathBuf,
    query: String,
    /// When the query was last typed in; None once that has been searched.
    edited: Option<Instant>,
    searched: String,
    /// Counts the searches asked for, so a late answer to an older one is dropped.
    generation: u64,
    searching: bool,
    hits: Vec<Hit>,
    recent: Vec<Hit>,
    recent_asked: bool,
    /// Why vinoSearch didn't answer for the recent files; the window then
    /// lists the sessions on disk and can't search.
    vinosearch_missing: Option<String>,
    /// Where vinoWhisper's sessions are looked for, with or without vinoSearch.
    session_dirs: Vec<PathBuf>,
    /// A file named on the command line, opened on the first frame.
    to_open: Option<PathBuf>,
    error: Option<String>,
    selected: Option<Hit>,
    preview: Option<Result<Arc<Preview>, String>>,
    positions: Positions,
    /// Where the previewed text was left off, 0 to 1, if it was.
    left_off: Option<f32>,
    /// The chapter of a book the reader shows.
    shown: chapters::Shown,
    /// The sentence the reader last marked, while one is playing.
    marked: Option<speech::Place>,
    /// Counts the previews asked for, so a late one for another file or part is dropped.
    previewed: u64,
    /// The part of the selected session shown and read.
    part: Part,
    voices: Vec<Voice>,
    voice: Voice,
    /// A second voice mixed into `voice`, and how many tenths of it.
    blend: Option<Voice>,
    mix: u8,
    speed: f32,
    /// 0 to 1, kept while muted so unmuting brings it back.
    volume: f32,
    muted: bool,
    outputs: Vec<Output>,
    default_output: Option<String>,
    /// None plays on the desktop's default output.
    output: Option<String>,
    /// Started with the first preview, kept for the window's lifetime.
    worker: Option<Worker>,
    reading: Option<Reading>,
    /// The last translated reading's text, as far as it has been translated.
    translated: Option<crate::speech::Translated>,
    /// The original text in place of the translation, by the reader's toggle.
    show_original: bool,
    status: String,
    tx: mpsc::Sender<Reply>,
    rx: mpsc::Receiver<Reply>,
    capture: Option<Capture>,
    /// Where the voice, speed and volume are kept; None keeps them for this run only.
    settings: Option<PathBuf>,
    saved: Option<crate::settings::Settings>,
    focused: bool,
    kde_header: Option<theme::KdeHeader>,
    /// The window's buttons and edges are drawn here, not by the desktop
    /// (vino-ui's `window`).
    pub app_title_bar: bool,
    /// Appearance's Light/Dark/System theme mode.
    theme_mode: theme::ThemeMode,
    /// Appearance's System title bar switch.
    system_title_bar: bool,
    /// Appearance's System colors switch.
    system_colors: bool,
    update_reminders: bool,
    auto_update: bool,
    text_scale: Option<f32>,
    /// A settings page or About in place of the reader, until a file is picked.
    page: Page,
    /// A narrow window shows the list in place of the reader, as its Files tab.
    listing: bool,
    updater: vino_ui::update::Updater,
    /// vinospeak's cache: the model, its voices, and OpenVINO's compiled copy.
    cache: Option<PathBuf>,
    model: Model,
    german: German,
    /// Where vinospeak keeps the translation model; None when there is no home.
    translation_dir: Option<PathBuf>,
    translation: Translation,
    /// The language a reading is translated into first; None reads it as it is.
    translate_to: Option<crate::translation::Target>,
    /// The suffix speech is saved with, and whether subtitles go beside it.
    save_format: &'static str,
    save_subtitles: bool,
    saving: Option<save::Saving>,
    /// How the last save went.
    save_note: Option<String>,
    /// Speech's Pronunciations: lexicon.toml's words.
    lexicon: lexicon::Pronunciations,
    /// Whether the speech API's switch is on, the server, and how it is doing.
    api_on: bool,
    api: Option<crate::api::ApiServer>,
    api_state: api::ApiState,
    /// OpenVINO device passed to vinospeak (`auto`, `NPU`, `GPU`, or `CPU`).
    device: String,
    /// The window as a media player on the session bus, and what it is asked.
    media: Option<(crate::mpris::Media, mpsc::Receiver<crate::mpris::Command>)>,
    /// The shown separation page's state; `other_separate` is the other page's.
    separate: separate::SeparateState,
    other_separate: separate::SeparateState,
    /// Note transcription page state (`vinospeak notes` / `pitch`).
    transcribe: transcribe::TranscribeState,
    music_packages: music_packages::MusicPackages,
    /// Last directory an audio file was opened or dropped from.
    last_audio_dir: Option<PathBuf>,
}

impl App {
    /// The window as it runs: the real vinoSearch and vinospeak, and the
    /// `VINOSPEAK_GUI_*` variables gui/README.md lists.
    pub fn new() -> Self {
        let mut app = Self::with(
            Arc::new(VinoSearch),
            speech::binary(),
            voices::voices(),
            outputs::outputs(),
        );
        app.kde_header = theme::kde_header();
        app.session_dirs = crate::sessions::user_dirs();
        app.to_open = std::env::args_os().nth(1).map(PathBuf::from);
        app.capture = Capture::from_env();
        app.refresh_translation();
        app.refresh_german();
        if let Some(path) = crate::settings::path() {
            app.remember(path);
        }
        if let Some(path) = crate::positions::path() {
            app.positions = Positions::load(path);
        }
        if let Ok(query) = std::env::var("VINOSPEAK_GUI_QUERY") {
            app.type_query(&query);
        }
        if std::env::var_os("VINOSPEAK_GUI_ABOUT").is_some() {
            app.open_about();
            app.listing = false;
        }
        if let Ok(settings) = std::env::var("VINOSPEAK_GUI_SETTINGS") {
            let delete = settings == "delete";
            app.open_page(if delete {
                Page::Models
            } else {
                settings::page_named(&settings)
            });
            app.listing = false;
            app.model.confirm = delete;
        }
        app
    }

    /// The window with its outside world handed in, as the tests build it.
    pub fn with(
        index: Arc<dyn Index>,
        vinospeak: PathBuf,
        voices: Vec<Voice>,
        (outputs, default_output): (Vec<Output>, Option<String>),
    ) -> Self {
        let (tx, rx) = mpsc::channel();
        let voice = voices
            .iter()
            .find(|v| v.id == DEFAULT_VOICE)
            .unwrap_or(&voices[0])
            .clone();
        Self {
            index,
            vinospeak,
            query: String::new(),
            edited: None,
            searched: String::new(),
            generation: 0,
            searching: false,
            hits: Vec::new(),
            recent: Vec::new(),
            recent_asked: false,
            vinosearch_missing: None,
            session_dirs: Vec::new(),
            to_open: None,
            error: None,
            selected: None,
            preview: None,
            positions: Positions::default(),
            left_off: None,
            shown: chapters::Shown::default(),
            marked: None,
            previewed: 0,
            part: Part::Summary,
            voices,
            voice,
            blend: None,
            mix: 5,
            speed: 1.0,
            volume: 1.0,
            muted: false,
            outputs,
            default_output,
            output: None,
            worker: None,
            reading: None,
            translated: None,
            show_original: false,
            status: String::new(),
            tx,
            rx,
            capture: None,
            settings: None,
            saved: None,
            focused: true,
            kde_header: None,
            app_title_bar: false,
            theme_mode: theme::ThemeMode::System,
            system_title_bar: false,
            system_colors: false,
            update_reminders: false,
            auto_update: false,
            text_scale: None,
            page: Page::Reader,
            listing: false,
            updater: about::updater(),
            cache: model_cache::dir(),
            model: Model::default(),
            german: German::default(),
            translation_dir: crate::translation::dir(),
            translation: Translation::default(),
            translate_to: None,
            save_format: "mp3",
            save_subtitles: false,
            saving: None,
            save_note: None,
            lexicon: lexicon::Pronunciations::at(crate::lexicon::path()),
            api_on: false,
            api: None,
            api_state: api::ApiState::Off,
            device: crate::settings::DEFAULT_DEVICE.to_owned(),
            media: None,
            separate: separate::SeparateState::new(separate::Kind::Stems),
            other_separate: separate::SeparateState::new(separate::Kind::Vocals),
            transcribe: transcribe::TranscribeState::default(),
            music_packages: music_packages::MusicPackages::default(),
            last_audio_dir: None,
        }
    }

    /// The desktop's text size as zoom, applied only when it changes so a
    /// Ctrl + since then is kept.
    pub fn follow_text_scale(&mut self, ctx: &egui::Context, scale: Option<f32>) {
        if scale != self.text_scale {
            self.text_scale = scale;
            ctx.set_zoom_factor(scale.unwrap_or(1.0));
        }
    }

    fn receive(&mut self, ctx: &egui::Context) {
        while let Ok(reply) = self.rx.try_recv() {
            match reply {
                Reply::Results(generation, hits) => self.on_results(ctx, generation, hits),
                Reply::Recent(recent, missing) => self.on_recent(ctx, recent, missing),
                Reply::Opened(chosen) => self.on_opened(ctx, chosen),
                Reply::OpenedAudio { for_page, chosen } => match chosen {
                    Ok(Some(path)) => match (for_page, separate::Kind::for_page(for_page)) {
                        (_, Some(kind)) => {
                            self.with_separate(kind, |app| app.set_separate_file(path))
                        }
                        (Page::Transcribe, _) => self.set_transcribe_file(path),
                        _ => {}
                    },
                    Ok(None) => {}
                    Err(err) => match (for_page, separate::Kind::for_page(for_page)) {
                        (_, Some(kind)) => self.with_separate(kind, |app| {
                            app.separate.error = Some(format!("Couldn't open file dialog: {err:#}"))
                        }),
                        (Page::Transcribe, _) => {
                            self.transcribe.error =
                                Some(format!("Couldn't open file dialog: {err:#}"))
                        }
                        _ => {}
                    },
                },
                Reply::Preview(previewed, text) => self.on_preview(ctx, previewed, text),
                Reply::Deleted(said) => self.on_deleted(said),
                Reply::German(id, said) => self.on_german(&id, said),
                Reply::Translation(said) => self.on_translation(said),
                Reply::MusicPackages(now) => self.music_packages = now,
                Reply::SaveTo(chosen) => self.on_save_to(ctx, chosen),
                Reply::SeparateProgress(kind, generation, done, total) => self
                    .with_separate(kind, |app| {
                        app.on_separate_progress(generation, done, total)
                    }),
                Reply::Separated(kind, generation, res) => {
                    self.with_separate(kind, |app| app.on_separated(generation, res));
                }
                Reply::ExportMixTo(kind, chosen) => {
                    self.with_separate(kind, |app| app.on_export_mix_to(chosen));
                }
                Reply::ExportStemTo(kind, name, src, chosen) => {
                    self.with_separate(kind, |app| app.on_export_stem_to(name, src, chosen));
                }
                Reply::TranscribeProgress(generation, done, total) => {
                    self.on_transcribe_progress(generation, done, total);
                }
                Reply::Transcribed(generation, out, res) => {
                    self.on_transcribed(generation, out, res)
                }
                Reply::ExportMidiTo(chosen) => self.on_export_midi_to(ctx, chosen),
                Reply::SaveSlowTo(chosen) => self.on_save_slow_to(ctx, chosen),
                Reply::Slowed(res) => self.on_slowed(res),
                Reply::CheckRendered(res) => self.on_check_rendered(res),
            }
        }
    }

    /// One frame of the window; the tests drive this without eframe.
    pub fn show(&mut self, root: &mut egui::Ui) {
        let ctx = &root.ctx().clone();
        if !self.recent_asked {
            self.load_recent(ctx);
        }
        self.receive(ctx);
        self.search_when_typing_pauses(ctx);
        self.open_dropped(ctx);
        self.poll_reading(ctx);
        self.poll_separate_mixer(ctx);
        let hidden = self.other_separate.kind;
        self.with_separate(hidden, |app| app.poll_separate_mixer(ctx));
        self.poll_transcribe_mixer(ctx);
        self.space_pauses(ctx);
        self.follow_media_controls(ctx);
        self.follow_new_settings(ctx);
        self.follow_chapter();
        self.follow_api(ctx);
        ctx.accesskit_node_builder(egui::accesskit_root_id(), |node| {
            node.set_label("vinoSpeak")
        });

        let window = ctx.content_rect().width();
        let wide = window >= widgets::SIDEBAR_FROM;
        if wide {
            self.sidebar_panel(root);
        } else {
            self.header_panel(root);
        }
        let bar = wide && self.app_title_bar;
        let inset = widgets::content_inset(window);
        if bar {
            vino_ui::window::bar(root, inset, |ui| self.bar_title(ui), |_| {});
        }
        self.page(root, wide, bar, inset);
        self.drop_overlay(ctx);
        self.save_choices(ctx);
        self.capture(ctx);
    }

    fn drop_overlay(&self, ctx: &egui::Context) {
        if !ctx.input(|i| !i.raw.hovered_files.is_empty()) {
            return;
        }
        let p = theme::palette(ctx);
        let rect = ctx.content_rect().shrink(12.0);
        let painter = ctx.layer_painter(egui::LayerId::new(
            egui::Order::Foreground,
            egui::Id::unique("drop-overlay"),
        ));
        painter.rect_filled(rect, theme::shape::MEDIUM, p.bg.gamma_multiply(0.86));
        painter.rect_stroke(
            rect,
            theme::shape::MEDIUM,
            egui::Stroke::new(2.0_f32, p.accent),
            egui::StrokeKind::Inside,
        );
        let label = match self.page {
            Page::Separate => "Drop audio file to separate stems",
            Page::Vocals => "Drop audio file to separate vocals",
            Page::Transcribe => "Drop audio file to transcribe notes",
            _ => "Drop audio or document to open",
        };
        painter.text(
            rect.center(),
            egui::Align2::CENTER_CENTER,
            label,
            egui::FontId::new(18.0, theme::bold()),
            p.text,
        );
    }

    /// The page's title up in the window's bar: the chosen file, Separate,
    /// Transcribe, a settings page or About.
    fn bar_title(&mut self, ui: &mut egui::Ui) {
        if let Some(name) = self.page_title() {
            let title = widgets::title(ui, name);
            a11y::heading(&title, name, 2);
            if self.page == Page::Reader
                && self.listing
                && let Some(hit) = self.selected.clone()
            {
                ui.add_space(10.0);
                if results::resume_reading_button(ui, &hit) {
                    self.listing = false;
                }
            }
        } else if let Some(hit) = self.selected.clone() {
            self.reader_title_row(ui, &hit);
        }
    }

    /// Page titles; None when reading a chosen file.
    fn page_title(&self) -> Option<&'static str> {
        match self.page {
            Page::Reader if self.listing || self.selected.is_none() => Some("Read"),
            Page::Reader => None,
            Page::Separate => Some(separate::TITLE),
            Page::Vocals => Some(separate::VOCALS_TITLE),
            Page::Transcribe => Some(transcribe::TITLE),
            Page::Speech | Page::Audio | Page::Models | Page::General => settings::title(self.page),
            Page::Appearance => Some(settings::APPEARANCE_TITLE),
            Page::About => Some(vino_ui::about::TITLE),
        }
    }

    /// Beside the sidebar, or under the narrow header's tabs: the Read files
    /// browser or reader, Separate, Transcribe, a settings page, Appearance, or About.
    fn page(&mut self, root: &mut egui::Ui, wide: bool, bar: bool, inset: f32) {
        let p = theme::palette(root.ctx());
        let top = if bar {
            2
        } else if wide {
            20
        } else {
            12
        };
        egui::CentralPanel::default()
            .frame(egui::Frame::NONE.fill(p.bg))
            .show(root, |ui| {
                let margin = Margin {
                    left: inset as i8,
                    right: 0,
                    top,
                    bottom: 0,
                };
                if self.page == Page::Reader && (self.listing || self.selected.is_none()) {
                    egui::Frame::NONE
                        .inner_margin(margin)
                        .show(ui, |ui| self.files_page(ui, bar));
                } else if let Some(kind) = separate::Kind::for_page(self.page) {
                    self.show_separate(kind);
                    egui::Frame::NONE
                        .inner_margin(margin)
                        .show(ui, |ui| self.separate_page(ui, bar));
                } else if self.page == Page::Transcribe {
                    egui::Frame::NONE
                        .inner_margin(margin)
                        .show(ui, |ui| self.transcribe_page(ui, bar));
                } else if self.page == Page::About {
                    egui::Frame::NONE
                        .inner_margin(margin)
                        .show(ui, |ui| self.about(ui, bar));
                } else if self.page == Page::Appearance {
                    egui::Frame::NONE
                        .inner_margin(margin)
                        .show(ui, |ui| self.appearance_page(ui, bar));
                } else if let Some(title) = settings::title(self.page) {
                    egui::Frame::NONE
                        .inner_margin(margin)
                        .show(ui, |ui| self.settings_page(ui, title, bar));
                } else {
                    self.reader(ui, inset, top, bar);
                }
            });
    }
}

impl Drop for App {
    /// Closing the window mid-reading leaves off there.
    fn drop(&mut self) {
        self.note_position();
    }
}

impl vino_ui::eframe::App for App {
    fn raw_input_hook(&mut self, _ctx: &egui::Context, raw: &mut egui::RawInput) {
        vino_ui::input::faster_touchpad(raw);
    }

    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut vino_ui::eframe::Frame) {
        let ctx = &ui.ctx().clone();
        let focused = ctx.input(|input| input.focused);
        let regained_focus = focused && !self.focused;
        if regained_focus {
            theme::follow_desktop(ctx);
            self.kde_header = theme::kde_header();
            self.follow_text_scale(ctx, theme::desktop_text_scale());
            if self.vinosearch_missing.is_some() {
                self.recent_asked = false;
            }
        }
        self.focused = focused;
        self.remind_of_updates(ctx);
        self.show(ui);
        if self.app_title_bar {
            vino_ui::window::edges(ui);
        }
    }
}
