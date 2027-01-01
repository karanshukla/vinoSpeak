//! The Download… and Delete… of a model's row on its settings page, each confirmed in
//! place before anything happens.

use std::time::Duration;

use vino_ui::a11y;
use vino_ui::eframe::egui;
use vino_ui::widgets::{self, Button, ChipKind};

/// How often a download's progress is read off the disk.
pub(super) const PROGRESS_EVERY: Duration = Duration::from_millis(500);

/// What the row is asking to be confirmed, or doing.
#[derive(Debug, Clone, Copy, PartialEq)]
pub(super) enum Step {
    ConfirmDownload,
    Downloading,
    ConfirmDelete,
    Deleting,
}

pub(super) enum Pressed {
    /// Ask for this to be confirmed.
    Ask(Step),
    Cancel,
    /// Confirmed: do it.
    Start(Step),
}

pub(super) struct Controls<'a> {
    pub(super) step: Option<Step>,
    pub(super) downloaded: bool,
    /// A reading holds the model, so it can't be deleted.
    pub(super) reading: bool,
    /// What a screen reader calls Download… and Delete…, which several rows have.
    pub(super) download_label: &'a str,
    pub(super) delete_label: &'a str,
    /// The button that confirms a delete.
    pub(super) confirm_delete: &'a str,
}

impl Controls<'_> {
    pub(super) fn show(&self, ui: &mut egui::Ui) -> Option<Pressed> {
        match self.step {
            Some(Step::Downloading) => {
                a11y::live(&widgets::chip(ui, ChipKind::Neutral, "Downloading…"));
                None
            }
            Some(Step::Deleting) => {
                a11y::live(&widgets::chip(ui, ChipKind::Neutral, "Deleting…"));
                None
            }
            Some(Step::ConfirmDownload) => confirm(
                ui,
                Button::tonal("Download").small(),
                Pressed::Start(Step::Downloading),
            ),
            Some(Step::ConfirmDelete) => confirm(
                ui,
                Button::destructive(self.confirm_delete).small(),
                Pressed::Start(Step::Deleting),
            ),
            None if self.downloaded => {
                let shown = ui.add_enabled(!self.reading, Button::secondary("Delete…"));
                named(ui, &shown, self.delete_label);
                shown.clicked().then_some(Pressed::Ask(Step::ConfirmDelete))
            }
            None => {
                let shown = ui.add(Button::tonal("Download…"));
                named(ui, &shown, self.download_label);
                shown
                    .clicked()
                    .then_some(Pressed::Ask(Step::ConfirmDownload))
            }
        }
    }
}

fn confirm(ui: &mut egui::Ui, button: Button, pressed: Pressed) -> Option<Pressed> {
    let confirmed = ui.add(button).clicked();
    let cancelled = ui.add(Button::ghost("Cancel").small()).clicked();
    if confirmed {
        Some(pressed)
    } else {
        cancelled.then_some(Pressed::Cancel)
    }
}

fn named(ui: &egui::Ui, button: &egui::Response, label: &str) {
    ui.ctx()
        .accesskit_node_builder(button.id, |node| node.set_label(label));
}
