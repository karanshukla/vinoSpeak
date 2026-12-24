//! Settings' German voices, a row each: a voice is a model of its own, and the
//! Voice picker offers it once it is downloaded here.

use vino_ui::a11y;
use vino_ui::eframe::egui;
use vino_ui::theme;
use vino_ui::widgets::{self, Row, Tone};

use super::download::{Controls, PROGRESS_EVERY, Pressed, Step};
use super::{App, Reply};
use crate::voices::{self, Voice};
use crate::{german, model_cache};

pub(super) struct GermanVoice {
    pub(super) voice: Voice,
    pub(super) download_bytes: u64,
    pub(super) downloaded: bool,
    /// Bytes in its folder, the compiled copy included.
    pub(super) bytes: u64,
    pub(super) step: Option<Step>,
    pub(super) error: Option<String>,
}

pub(super) struct German {
    pub(super) voices: Vec<GermanVoice>,
    /// What vinospeak said when it last finished.
    pub(super) said: Option<String>,
}

impl Default for German {
    fn default() -> Self {
        let voices = german::VOICES
            .iter()
            .filter_map(|(id, download_bytes)| {
                Some(GermanVoice {
                    voice: voices::voice(id)?,
                    download_bytes: *download_bytes,
                    downloaded: false,
                    bytes: 0,
                    step: None,
                    error: None,
                })
            })
            .collect();
        Self { voices, said: None }
    }
}

impl German {
    pub(super) fn any_downloaded(&self) -> bool {
        self.voices.iter().any(|v| v.downloaded)
    }

    pub(super) fn all_downloaded(&self) -> bool {
        self.voices.iter().all(|v| v.downloaded)
    }
}

impl GermanVoice {
    fn gender(&self) -> &'static str {
        if self.voice.gender == "female" {
            "Female"
        } else {
            "Male"
        }
    }

    /// The line under the row's title.
    fn help(&self) -> String {
        let size = model_cache::size(self.download_bytes);
        if let Some(e) = &self.error {
            return format!("Failed: {e}");
        }
        match self.step {
            Some(Step::ConfirmDownload) => format!("Downloads {size}."),
            Some(Step::Downloading) => format!(
                "{} of {size}",
                model_cache::size(self.bytes.min(self.download_bytes))
            ),
            Some(Step::ConfirmDelete) => format!(
                "Deletes {}. You can download it again later.",
                model_cache::size(self.bytes)
            ),
            Some(Step::Deleting) => String::new(),
            None if self.downloaded => format!(
                "{} · {} on disk.",
                self.gender(),
                model_cache::size(self.bytes)
            ),
            None => format!("{} · {size} download.", self.gender()),
        }
    }

    fn row(&mut self, ui: &mut egui::Ui, reading: bool) -> Option<Step> {
        let help = self.help();
        let name = self.voice.name.clone();
        let mut row = Row::new(&name).help(&help);
        if self.step == Some(Step::ConfirmDelete) {
            let p = theme::palette(ui.ctx());
            row = row.tint(p.error_tint).tone(Tone::Error);
        } else if self.error.is_some() {
            row = row.tone(Tone::Error);
        }
        let mut pressed = None;
        row.show(ui, |ui, _| {
            pressed = Controls {
                step: self.step,
                downloaded: self.downloaded,
                reading,
                download_label: &format!("Download {name}"),
                delete_label: &format!("Delete {name}"),
                confirm_delete: "Delete voice",
            }
            .show(ui);
        });
        match pressed? {
            Pressed::Ask(step) => {
                self.step = Some(step);
                self.error = None;
                None
            }
            Pressed::Cancel => {
                self.step = None;
                None
            }
            Pressed::Start(step) => {
                self.step = Some(step);
                Some(step)
            }
        }
    }
}

impl App {
    pub(super) fn refresh_german(&mut self) {
        let cache = self.cache.as_deref();
        for v in &mut self.german.voices {
            v.downloaded = cache.is_some_and(|c| german::downloaded(c, &v.voice.id));
            v.bytes = cache.map_or(0, |c| model_cache::disk_usage(&german::dir(c, &v.voice.id)));
        }
    }

    /// Settings' German voices group.
    pub(super) fn german_rows(&mut self, ui: &mut egui::Ui) {
        let downloading = |v: &GermanVoice| v.step == Some(Step::Downloading);
        if self.german.voices.iter().any(downloading) {
            self.refresh_german();
            ui.ctx().request_repaint_after(PROGRESS_EVERY);
        }
        let reading = self.reading.is_some() || self.saving.is_some();
        let mut start = None;
        widgets::group_label(ui, "German voices");
        widgets::group(ui, |ui| {
            for v in &mut self.german.voices {
                if let Some(step) = v.row(ui, reading) {
                    start = Some((v.voice.id.clone(), step));
                }
            }
        });
        if let Some(said) = &self.german.said {
            ui.add_space(8.0);
            a11y::live(&widgets::small(ui, said));
        }
        if let Some((id, step)) = start {
            self.run_german_step(ui.ctx(), id, step);
        }
    }

    /// Download or delete through vinospeak, off the window's thread. A
    /// delete stops the worker first, which may hold the voice loaded.
    fn run_german_step(&mut self, ctx: &egui::Context, id: String, step: Step) {
        self.german.said = None;
        let deleting = step == Step::Deleting;
        let worker = if deleting { self.worker.take() } else { None };
        let (tx, ctx, vinospeak) = (self.tx.clone(), ctx.clone(), self.vinospeak.clone());
        std::thread::spawn(move || {
            drop(worker);
            let said = if deleting {
                german::delete(&vinospeak, &id)
            } else {
                german::download(&vinospeak, &id)
            };
            let _ = tx.send(Reply::German(id, said));
            ctx.request_repaint();
        });
    }

    pub(super) fn on_german(&mut self, id: &str, said: anyhow::Result<String>) {
        let Some(v) = self.german.voices.iter_mut().find(|v| v.voice.id == id) else {
            return;
        };
        v.step = None;
        match said {
            Ok(said) => self.german.said = Some(said),
            Err(e) => v.error = Some(format!("{e:#}")),
        }
        self.refresh_model();
        self.refresh_voices();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn martin() -> GermanVoice {
        let mut german = German::default();
        let at = german.voices.iter().position(|v| v.voice.name == "Martin");
        german.voices.swap_remove(at.unwrap())
    }

    #[test]
    fn a_row_says_what_a_download_costs_before_it_starts() {
        let mut v = martin();
        assert_eq!(v.help(), "Male · 166 MB download.");
        v.step = Some(Step::ConfirmDownload);
        assert_eq!(v.help(), "Downloads 166 MB.");
    }

    #[test]
    fn a_download_counts_up_to_its_size_and_no_further() {
        let mut v = martin();
        v.step = Some(Step::Downloading);
        v.bytes = 50_000_000;
        assert_eq!(v.help(), "50 MB of 166 MB");
        v.bytes = 300_000_000;
        assert_eq!(v.help(), "166 MB of 166 MB");
    }

    #[test]
    fn a_failure_is_said_before_anything_else() {
        let mut v = martin();
        v.step = Some(Step::ConfirmDownload);
        v.error = Some("no network".to_owned());
        assert_eq!(v.help(), "Failed: no network");
    }
}
