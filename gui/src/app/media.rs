//! Pause and resume from outside the player: Space, and the desktop's media
//! controls and keys through MPRIS.

use std::sync::mpsc;
use std::time::Duration;

use vino_ui::eframe::egui;

use super::{App, separate};
use crate::mpris::{Command, Media, Playing, Status};

impl App {
    /// Put the window on the session bus as a media player.
    pub fn show_on_the_bus(&mut self, ctx: &egui::Context) {
        let (tx, rx) = mpsc::channel();
        let ctx = ctx.clone();
        if let Some(media) = Media::start(tx, move || ctx.request_repaint()) {
            self.media = Some((media, rx));
        }
    }

    /// Space pauses or resumes the reading or stem playback under way, unless
    /// a control has keyboard focus.
    pub(super) fn space_pauses(&mut self, ctx: &egui::Context) {
        if ctx.text_edit_focused() || ctx.memory(|m| m.focused().is_some()) {
            return;
        }
        if self.reading.is_some()
            && ctx.input_mut(|i| i.consume_key(egui::Modifiers::NONE, egui::Key::Space))
        {
            self.toggle_pause();
        } else if separate::Kind::for_page(self.page).is_some()
            && self.separate.mixer.is_some()
            && ctx.input_mut(|i| i.consume_key(egui::Modifiers::NONE, egui::Key::Space))
        {
            self.toggle_separate_playback();
        }
    }

    fn separate_media_active(&self) -> bool {
        self.separate.mixer.is_some()
            && (self.separate.playing
                || self.separate.position > 0.0
                || separate::Kind::for_page(self.page).is_some())
    }

    /// What the desktop's media controls show (pinned by
    /// `app::tests::the_media_controls_show_and_drive_the_reading`).
    pub(super) fn now_playing(&self) -> Playing {
        if let Some(reading) = &self.reading {
            return Playing {
                status: if reading.paused_at.is_some() {
                    Status::Paused
                } else {
                    Status::Playing
                },
                id: reading.id,
                title: reading
                    .file
                    .file_name()
                    .unwrap_or_default()
                    .to_string_lossy()
                    .into_owned(),
                voice: match &self.blend {
                    Some(blend) if blend.id != self.voice.id => {
                        format!("{} + {}", self.voice.name, blend.name)
                    }
                    _ => self.voice.name.clone(),
                },
                length: reading.length,
            };
        }
        if self.separate_media_active() {
            let status = if self.separate.playing {
                Status::Playing
            } else if self.separate.position > 0.0 {
                Status::Paused
            } else {
                Status::Stopped
            };
            let title = self
                .separate
                .file
                .as_deref()
                .and_then(|p| p.file_name())
                .unwrap_or_default()
                .to_string_lossy()
                .into_owned();
            let active_stems: Vec<String> = self
                .separate
                .result
                .as_ref()
                .map(|r| {
                    let soloed: Vec<String> = r
                        .stems
                        .iter()
                        .filter(|s| s.solo)
                        .map(|s| s.label())
                        .collect();
                    if !soloed.is_empty() {
                        soloed
                    } else {
                        r.stems
                            .iter()
                            .filter(|s| !s.muted)
                            .map(|s| s.label())
                            .collect()
                    }
                })
                .unwrap_or_default();
            let voice = if active_stems.is_empty() {
                "Stems".to_owned()
            } else {
                active_stems.join(" + ")
            };
            return Playing {
                status,
                id: self.separate.kind.track_ids() + self.separate.generation,
                title,
                voice,
                length: Duration::from_secs_f64(self.separate.duration.max(0.0)),
            };
        }
        if self.transcribe.playing {
            let title = self
                .transcribe
                .file
                .as_deref()
                .and_then(|p| p.file_name())
                .unwrap_or_default()
                .to_string_lossy()
                .into_owned();
            return Playing {
                status: Status::Playing,
                id: 200_000 + self.transcribe.generation,
                title,
                voice: "Transcribe".to_owned(),
                length: Duration::ZERO,
            };
        }
        Playing::default()
    }

    /// How far into `now_playing`'s length playback is.
    pub(super) fn position(&self) -> Duration {
        if let Some(reading) = &self.reading {
            reading.length.mul_f32(reading.done)
        } else if self.separate_media_active() {
            Duration::from_secs_f64(self.separate.position.max(0.0))
        } else {
            Duration::ZERO
        }
    }

    /// Do what the media controls asked; Play with nothing under way reads
    /// the file shown (or starts separated stems when on Separate).
    pub(super) fn on_media(&mut self, ctx: &egui::Context, command: Command) {
        if let Some(reading) = &self.reading {
            let paused = reading.paused_at.is_some();
            match (command, paused) {
                (Command::Stop, _) => self.stop_reading(),
                (Command::SeekTo(at), _) => self.seek(ctx, at),
                (Command::Play, true) | (Command::Pause, false) | (Command::PlayPause, _) => {
                    self.toggle_pause();
                }
                _ => {}
            }
            return;
        }
        if self.separate_media_active() {
            match command {
                Command::Stop => self.stop_separate_playback(),
                Command::SeekTo(at) => {
                    self.seek_separate(f64::from(at.clamp(0.0, 1.0)) * self.separate.duration);
                }
                Command::Play if !self.separate.playing => self.toggle_separate_playback(),
                Command::Pause if self.separate.playing => self.toggle_separate_playback(),
                Command::PlayPause => self.toggle_separate_playback(),
                _ => {}
            }
            return;
        }
        if self.transcribe.playing {
            if matches!(command, Command::Stop | Command::Pause | Command::PlayPause) {
                self.transcribe.mixer = None;
                self.transcribe.playing = false;
            }
            return;
        }
        if matches!(command, Command::Play | Command::PlayPause)
            && matches!(self.preview, Some(Ok(_)))
        {
            self.read_aloud(ctx);
        }
    }

    pub(super) fn follow_media_controls(&mut self, ctx: &egui::Context) {
        let commands: Vec<Command> = self
            .media
            .as_ref()
            .map(|(_, rx)| rx.try_iter().collect())
            .unwrap_or_default();
        for command in commands {
            self.on_media(ctx, command);
        }
        let (now, position) = (self.now_playing(), self.position());
        if let Some((media, _)) = &mut self.media {
            media.show(now, position);
        }
    }
}
