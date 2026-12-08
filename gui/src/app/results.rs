//! The list in the sidebar, or a narrow window's Files tab: vinoSearch's
//! hits, or the files changed most recently, one row each.

use eframe::egui::{self, Margin, RichText, Sense, Stroke};
use vino_ui::a11y;
use vino_ui::family;
use vino_ui::file_tile::{self, Format};
use vino_ui::icons::Icon;
use vino_ui::theme;
use vino_ui::widgets::{self, Button, Tone};

use super::App;
use super::files::long_enough;
use crate::search::{Hit, Kind};

const TILE: f32 = 30.0;

fn shorten_home(place: &str) -> String {
    if let Some(home) = std::env::var_os("HOME").filter(|h| !h.is_empty()) {
        let home = home.to_string_lossy();
        if place == home.as_ref() {
            return "~".to_owned();
        }
        if let Some(rest) = place.strip_prefix(home.as_ref())
            && (rest.starts_with('/') || rest.starts_with(':'))
        {
            return format!("~{rest}");
        }
    }
    place.to_owned()
}

/// The line under a file's name. vinoSearch describes a hit as
/// "dir:line  snippet" and a recent file as "dir  Changed ... ago"; the two
/// spaces become a dot.
fn subtitle(hit: &Hit) -> String {
    if hit.kind == Kind::Image {
        return "Image · No readable text".to_owned();
    }
    match hit.description.split_once("  ") {
        Some((place, detail)) => format!("{} · {}", shorten_home(place), detail.trim()),
        None => shorten_home(&hit.description),
    }
}

fn tile(ui: &mut egui::Ui, hit: &Hit) {
    match hit.kind {
        Kind::Text | Kind::Document => file_tile::file(ui, Format::of(&hit.path), TILE),
        Kind::Image => widgets::file_tile(ui, Icon::Image, TILE),
        // Not Icon::Sessions: vino-ui draws that as FileText.
        Kind::Session { .. } => vino_ui::logo::whisper(ui, TILE),
    };
}

/// A file's tile, name and subtitle; an image, which can't be read, is faded.
fn row(ui: &mut egui::Ui, hit: &Hit, subtitle: &str) -> egui::Rect {
    let p = theme::palette(ui.ctx());
    let faded = hit.kind == Kind::Image;
    let name = RichText::new(&hit.name).family(if faded {
        theme::medium()
    } else {
        theme::semibold()
    });
    let shown = egui::Frame::new()
        .inner_margin(Margin::symmetric(12, 10))
        .show(ui, |ui| {
            ui.set_width(ui.available_width());
            ui.horizontal_top(|ui| {
                ui.spacing_mut().item_spacing.x = 10.0;
                tile(ui, hit);
                ui.vertical(|ui| {
                    ui.spacing_mut().item_spacing.y = 2.0;
                    ui.add(
                        egui::Label::new(if faded { name.color(p.muted) } else { name })
                            .truncate()
                            .selectable(false),
                    );
                    ui.add(
                        egui::Label::new(RichText::new(subtitle).size(12.5).color(p.muted))
                            .truncate()
                            .selectable(false),
                    );
                });
            });
        });
    shown.response.rect
}

/// The row's fill, hairline divider, and selection bar, painted into
/// `background` under its content.
fn highlight(
    ui: &egui::Ui,
    background: egui::layers::ShapeIdx,
    rect: egui::Rect,
    response: &egui::Response,
    chosen: bool,
    first: bool,
) {
    let p = theme::palette(ui.ctx());
    let painter = ui.painter();
    if chosen {
        painter.set(background, egui::Shape::rect_filled(rect, 0.0, p.tint));
        let bar = egui::Rect::from_min_max(
            egui::pos2(rect.left() + 2.0, rect.top() + 6.0),
            egui::pos2(rect.left() + 5.0, rect.bottom() - 6.0),
        );
        painter.rect_filled(bar, 1.5, p.accent);
    } else if response.hovered() {
        painter.set(background, egui::Shape::rect_filled(rect, 0.0, p.field));
    }
    if !first {
        painter.hline(
            rect.left()..=rect.right(),
            rect.top(),
            Stroke::new(1.0_f32, p.rule),
        );
    }
    if response.has_focus() {
        painter.rect_stroke(
            rect,
            0.0,
            Stroke::new(2.0_f32, p.accent),
            egui::StrokeKind::Inside,
        );
    }
}

/// In-context hover preview for a file row: full name, path, and description
/// without switching away from the current document.
fn hit_hover_preview(response: &egui::Response, hit: &Hit, subtitle: &str) {
    let name = hit.name.clone();
    let path = hit.path.display().to_string();
    let detail = subtitle.to_owned();
    response.clone().on_hover_ui(move |ui| {
        let p = theme::palette(ui.ctx());
        ui.set_max_width(widgets::popup_width(ui.ctx(), 280.0));
        ui.spacing_mut().item_spacing.y = 4.0;
        ui.add(
            egui::Label::new(
                RichText::new(&name)
                    .size(13.5)
                    .family(theme::semibold())
                    .color(p.text),
            )
            .wrap(),
        );
        ui.add(egui::Label::new(RichText::new(&path).monospace().size(11.5).color(p.muted)).wrap());
        if !detail.is_empty() {
            widgets::small(ui, &detail);
        }
    });
}

/// Compact button to return to the currently open document; returns true if clicked.
pub(super) fn resume_reading_button(ui: &mut egui::Ui, hit: &Hit) -> bool {
    ui.add(
        Button::tonal("Continue reading")
            .icon(Icon::Speaker)
            .small(),
    )
    .on_hover_text(format!("Back to {}", hit.name))
    .clicked()
}

impl App {
    /// The Read page's file browser: search, Open file, and recent files/sessions.
    pub(super) fn files_page(&mut self, ui: &mut egui::Ui, bar: bool) {
        ui.set_max_width(widgets::CONTENT_MAX);
        if !bar {
            let mut resume = false;
            ui.horizontal(|ui| {
                let title = widgets::title(ui, "Read");
                a11y::heading(&title, "Read", 2);
                if let Some(hit) = &self.selected {
                    ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                        resume = resume_reading_button(ui, hit);
                    });
                }
            });
            if resume {
                self.listing = false;
            }
            ui.add_space(10.0);
        }
        self.search_row(ui);
        ui.add_space(6.0);
        self.results(ui);
    }

    /// What the search is doing, when that isn't a list of hits.
    fn search_note(&self) -> Option<String> {
        let typed = long_enough(&self.query);
        let still_typing = self.edited.is_some();
        if let Some(e) = &self.error {
            Some(format!("Couldn't reach vinoSearch: {e}"))
        } else if typed && self.searching {
            Some("Searching…".to_owned())
        } else if typed && self.hits.is_empty() && !still_typing {
            Some("No matches.".to_owned())
        } else {
            None
        }
    }

    pub(super) fn results(&mut self, ui: &mut egui::Ui) {
        if self.vinosearch_missing.is_some() {
            ui.add_space(8.0);
            widgets::banner(
                ui,
                Tone::Info,
                "Search and PDFs require vinoSearch.",
                |ui| {
                    if ui.add(Button::tonal("Get vinoSearch").small()).clicked() {
                        let _ = family::open(family::App::Search.page());
                    }
                },
            );
        } else if let Some(note) = self.search_note() {
            ui.add_space(8.0);
            a11y::live(&widgets::muted(ui, note));
        }
        let no_search = self.vinosearch_missing.is_some();
        let (heading, empty) = match (self.showing_hits(), no_search) {
            (true, _) => ("Results", ""),
            (false, false) => ("Recently changed", "No files indexed yet."),
            (false, true) => ("vinoWhisper sessions", "No sessions yet."),
        };
        widgets::group_label(ui, heading);
        if !self.showing_hits() && self.recent.is_empty() {
            widgets::muted(ui, empty);
            return;
        }
        if let Some(hit) = self.file_list(ui) {
            self.select(ui.ctx(), hit);
            self.listing = false;
        }
    }

    /// The listed files as a list box inside a rounded card; the one clicked
    /// this frame.
    fn file_list(&self, ui: &mut egui::Ui) -> Option<Hit> {
        let p = theme::palette(ui.ctx());
        let selected = self.selected.as_ref().map(|h| &h.path);
        let mut clicked = None;
        widgets::page_scroll(ui, "the files", widgets::CONTENT_MAX, |ui| {
            egui::Frame::new()
                .fill(p.bg)
                .stroke(Stroke::new(1.0_f32, p.rule))
                .corner_radius(8.0)
                .show(ui, |ui| {
                    a11y::list_box(ui, "Files");
                    ui.spacing_mut().item_spacing.y = 0.0;
                    for (i, hit) in self.listed().iter().enumerate() {
                        let chosen = selected == Some(&hit.path);
                        let subtitle = subtitle(hit);
                        let background = ui.painter().add(egui::Shape::Noop);
                        let rect = row(ui, hit, &subtitle);
                        let response = ui.interact(rect, ui.scope_id().with(i), Sense::click());
                        highlight(ui, background, rect, &response, chosen, i == 0);
                        hit_hover_preview(&response, hit, &subtitle);
                        a11y::list_box_option(
                            &response,
                            &format!("{}, {subtitle}", hit.name),
                            chosen,
                        );
                        if response.clicked() {
                            clicked = Some(hit.clone());
                        }
                    }
                });
        });
        clicked
    }
}

#[cfg(test)]
mod tests {
    use std::path::PathBuf;

    use super::*;

    fn hit(description: &str, kind: Kind) -> Hit {
        Hit {
            path: PathBuf::from("/a/b"),
            name: "b".to_owned(),
            description: description.to_owned(),
            kind,
        }
    }

    #[test]
    fn a_hits_place_and_snippet_are_split_by_a_dot() {
        let found = hit("~/notes:12  the NPU compiles once ", Kind::Text);
        assert_eq!(subtitle(&found), "~/notes:12 · the NPU compiles once");
        let recent = hit("~/notes  Changed 2 hours ago", Kind::Document);
        assert_eq!(subtitle(&recent), "~/notes · Changed 2 hours ago");
    }

    #[test]
    fn a_description_without_the_two_spaces_is_shown_as_it_is() {
        assert_eq!(
            subtitle(&hit("~/notes one space", Kind::Text)),
            "~/notes one space"
        );
    }

    #[test]
    fn an_image_says_there_is_nothing_to_read() {
        let image = hit("~/pictures  Changed just now", Kind::Image);
        assert_eq!(subtitle(&image), "Image · No readable text");
    }
}
