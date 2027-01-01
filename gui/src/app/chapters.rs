//! A book in the reader a chapter at a time: which one is shown, and the bar
//! that turns to another. The chapter being read aloud is always the one shown.

use vino_ui::eframe::egui;
use vino_ui::widgets;

use super::App;
use super::reader::MEASURE;
use crate::speech::{Chapter, Preview};

const MENU_HEIGHT: f32 = 420.0;
const INDENT: &str = "\u{2003}";

#[derive(Default)]
pub(super) struct Shown {
    pub(super) chapter: usize,
    /// Counts the turns, so each chapter opens at its top.
    pub(super) turns: u64,
}

fn listed_as(chapter: &Chapter) -> String {
    let indent = INDENT.repeat(chapter.depth.saturating_sub(1));
    format!("{indent}{}", chapter.title)
}

impl App {
    fn previewed(&self) -> Option<&Preview> {
        self.preview.as_ref()?.as_deref().ok()
    }

    pub(super) fn has_chapters(&self) -> bool {
        self.previewed().is_some_and(|p| p.chapters.len() > 1)
    }

    fn show_chapter(&mut self, chapter: usize) {
        if chapter != self.shown.chapter {
            self.shown.chapter = chapter;
            self.shown.turns += 1;
        }
    }

    /// Open a book at the chapter it was left off in, or else its first.
    pub(super) fn open_at_left_off(&mut self) {
        let at = self.left_off.unwrap_or(0.0);
        self.shown.chapter = self.previewed().map_or(0, |p| p.chapter_at(at));
        self.shown.turns += 1;
    }

    /// Where the shown text was left off; None when that is in another chapter.
    pub(super) fn left_off_here(&self) -> Option<f32> {
        let at = self.left_off?;
        (self.previewed()?.chapter_at(at) == self.shown.chapter).then_some(at)
    }

    /// Where the shown chapter starts, 0 to 1 into the whole text.
    pub(super) fn chapter_start(&self) -> f32 {
        self.previewed()
            .map_or(0.0, |p| p.chapter_start(self.shown.chapter))
    }

    fn reading_shown_file(&self) -> bool {
        match (&self.reading, &self.selected) {
            (Some(reading), Some(hit)) => reading.file == hit.path && reading.stop_sent.is_none(),
            _ => false,
        }
    }

    /// Turn to the chapter being read (pinned by
    /// `app::tests::the_chapter_shown_follows_the_reading`).
    pub(super) fn follow_chapter(&mut self) {
        if !self.reading_shown_file() {
            return;
        }
        if let (Some(reading), Some(preview)) = (&self.reading, self.previewed()) {
            self.show_chapter(preview.chapter_at(reading.at()));
        }
    }

    /// Turn to a chapter. A reading of this book goes on from its start,
    /// paused if it was (pinned by
    /// `app::tests::choosing_a_chapter_moves_the_reading_there_and_keeps_a_pause`).
    fn turn_to(&mut self, ctx: &egui::Context, chapter: usize) {
        self.show_chapter(chapter);
        if !self.reading_shown_file() {
            return;
        }
        let paused = self.reading.as_ref().is_some_and(|r| r.paused_at.is_some());
        self.read_from(ctx, self.chapter_start());
        if paused {
            self.toggle_pause();
        }
    }

    /// The contents, Previous and Next, no wider than the text under them.
    pub(super) fn chapter_bar(&mut self, ui: &mut egui::Ui) {
        let Some(Ok(preview)) = self.preview.clone() else {
            return;
        };
        let (shown, last) = (self.shown.chapter, preview.chapters.len() - 1);
        let mut chosen = None;
        let size = egui::vec2(ui.available_width().min(MEASURE), widgets::CONTROL_HEIGHT);
        let right_to_left = egui::Layout::right_to_left(egui::Align::Center);
        ui.allocate_ui_with_layout(size, right_to_left, |ui| {
            ui.spacing_mut().item_spacing.x = 8.0;
            let turn = |ui: &mut egui::Ui, text: &str, possible: bool| {
                ui.add_enabled(possible, widgets::Button::secondary(text))
                    .clicked()
            };
            if turn(ui, "Next", shown < last) {
                chosen = Some(shown + 1);
            }
            if turn(ui, "Previous", shown > 0) {
                chosen = Some(shown - 1);
            }
            let title = preview.chapters[shown].title.clone();
            let menu = widgets::combo(ui, "chapter", title, f32::INFINITY)
                .height(MENU_HEIGHT)
                .show_ui(ui, |ui| {
                    let just_opened = ui.is_sizing_pass();
                    for (n, chapter) in preview.chapters.iter().enumerate() {
                        let entry = ui.selectable_label(n == shown, listed_as(chapter));
                        if n == shown && just_opened {
                            entry.scroll_to_me(Some(egui::Align::Center));
                        }
                        if entry.clicked() {
                            chosen = Some(n);
                        }
                    }
                });
            ui.ctx()
                .accesskit_node_builder(menu.response.id, |node| node.set_label("Chapter"));
        });
        if let Some(chapter) = chosen {
            let ctx = ui.ctx().clone();
            self.turn_to(&ctx, chapter);
        }
    }
}
