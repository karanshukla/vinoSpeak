//! The Python packages Separate, Vocals and Transcribe need, which a plain
//! install of vinospeak leaves out: whether they are there, and the banner
//! that installs them through `vinospeak --install-music`.

use std::path::Path;

use vino_ui::eframe::egui;
use vino_ui::widgets::{self, Button, Tone};

use super::{App, Reply};
use crate::translation::run;

/// What the packages add to a plain install on x86_64, measured 2027-01-01.
const SIZE_ON_DISK: &str = "350 MB";

#[derive(Debug, Default, Clone, PartialEq)]
pub(super) enum MusicPackages {
    #[default]
    Unchecked,
    Checking,
    /// Also when vinospeak can't say: the run itself then reports what is wrong
    /// (pinned by `app::tests::a_vinospeak_that_cant_say_leaves_the_music_pages_usable`).
    Usable,
    Missing,
    Installing,
    Failed(String),
}

impl MusicPackages {
    /// Whether a run could only fail.
    pub(super) fn block_runs(&self) -> bool {
        matches!(self, Self::Missing | Self::Installing | Self::Failed(_))
    }
}

/// `vinospeak --music-status`.
fn status(vinospeak: &Path) -> MusicPackages {
    match run(vinospeak, &["--music-status"]).as_deref() {
        Ok("not installed") => MusicPackages::Missing,
        _ => MusicPackages::Usable,
    }
}

/// `vinospeak --install-music`.
fn install(vinospeak: &Path) -> MusicPackages {
    match run(vinospeak, &["--install-music"]) {
        Ok(_) => MusicPackages::Usable,
        Err(e) => MusicPackages::Failed(format!("{e:#}")),
    }
}

impl App {
    /// At the top of each music page; nothing once the packages are there.
    pub(super) fn music_packages_banner(&mut self, ui: &mut egui::Ui) {
        if self.music_packages == MusicPackages::Unchecked {
            self.music_packages = MusicPackages::Checking;
            self.update_music_packages(ui.ctx(), status);
        }
        let (tone, text, button) = match &self.music_packages {
            MusicPackages::Unchecked | MusicPackages::Checking | MusicPackages::Usable => return,
            MusicPackages::Missing => (
                Tone::Info,
                format!("Music features need extra packages ({SIZE_ON_DISK} on disk)."),
                Some("Install"),
            ),
            MusicPackages::Installing => (
                Tone::Info,
                "Installing the music packages…".to_owned(),
                None,
            ),
            MusicPackages::Failed(why) => (Tone::Error, why.clone(), Some("Try again")),
        };
        let pressed = widgets::banner(ui, tone, &text, |ui| match button {
            Some(label) => ui.add(Button::primary(label).small()).clicked(),
            None => {
                widgets::spinner(ui);
                false
            }
        });
        ui.add_space(10.0);
        if pressed {
            self.music_packages = MusicPackages::Installing;
            self.update_music_packages(ui.ctx(), install);
        }
    }

    /// Ask vinospeak off the window's thread.
    fn update_music_packages(&self, ctx: &egui::Context, ask: fn(&Path) -> MusicPackages) {
        let (tx, ctx, vinospeak) = (self.tx.clone(), ctx.clone(), self.vinospeak.clone());
        std::thread::spawn(move || {
            let _ = tx.send(Reply::MusicPackages(ask(&vinospeak)));
            ctx.request_repaint();
        });
    }
}
