//! The settings pages, each its own entry in the sidebar: what is set once
//! rather than per reading. The player keeps Translate, Voice, Speed and Save as….

use vino_ui::a11y;
use vino_ui::eframe::egui;
use vino_ui::icons::Icon;
use vino_ui::theme;
use vino_ui::widgets::{self, Button, ChipKind, Row, Slider, Tone};

use super::{App, Page, save};
use crate::outputs::Output;

/// The settings pages in the sidebar's order, between the audio modes and its foot.
pub(super) const PAGES: [(Page, Icon, &str); 4] = [
    (Page::Speech, Icon::Voice, "Speech"),
    (Page::Audio, Icon::Headphones, "Audio"),
    (Page::Models, Icon::Model, "Models"),
    (Page::General, Icon::Settings, "General"),
];
pub(super) const APPEARANCE_TITLE: &str = "Appearance";
/// A picker's width in a row: room for a voice's name and gender, or a sink's description.
const PICKER_WIDTH: f32 = 240.0;
const SLIDER_WIDTH: f32 = 180.0;

/// What the output picker calls a sink: its description, or its name when
/// `pactl` didn't list it.
fn described(outputs: &[Output], name: &str) -> String {
    outputs
        .iter()
        .find(|o| o.name == name)
        .map_or_else(|| name.to_owned(), |o| o.description.clone())
}

fn default_output_label(outputs: &[Output], default: Option<&str>) -> String {
    match default {
        Some(name) => format!("Default ({})", described(outputs, name)),
        None => "Default output".to_owned(),
    }
}

pub(super) fn title(page: Page) -> Option<&'static str> {
    PAGES
        .into_iter()
        .find_map(|(p, _, title)| (p == page).then_some(title))
}

/// The settings page `VINOSPEAK_GUI_SETTINGS` names, else the first.
pub(super) fn page_named(name: &str) -> Page {
    PAGES
        .into_iter()
        .find(|(_, _, title)| title.eq_ignore_ascii_case(name))
        .map_or(Page::Speech, |(page, _, _)| page)
}

impl App {
    /// `bar`: the title is up in the window's bar, not here.
    pub(super) fn settings_page(&mut self, ui: &mut egui::Ui, title: &'static str, bar: bool) {
        widgets::page_scroll(ui, title, widgets::CONTENT_MAX, |ui| {
            if !bar {
                let shown = widgets::title(ui, title);
                a11y::heading(&shown, title, 2);
            }
            match self.page {
                Page::Speech => {
                    self.voice_rows(ui);
                    self.german_rows(ui);
                    self.lexicon_rows(ui);
                }
                Page::Audio => {
                    self.playback_rows(ui);
                    self.saving_rows(ui);
                }
                Page::Models => {
                    self.device_rows(ui);
                    self.model_rows(ui);
                    self.translation_row(ui);
                }
                Page::General => {
                    self.api_rows(ui);
                    vino_ui::about::updates_group(
                        ui,
                        &self.updater,
                        &mut self.update_reminders,
                        &mut self.auto_update,
                    );
                }
                Page::Reader
                | Page::Separate
                | Page::Vocals
                | Page::Transcribe
                | Page::Appearance
                | Page::About => {}
            }
        });
    }

    /// `bar`: the title is up in the window's bar, not here.
    pub(super) fn appearance_page(&mut self, ui: &mut egui::Ui, bar: bool) {
        widgets::page_scroll(ui, APPEARANCE_TITLE, widgets::CONTENT_MAX, |ui| {
            if !bar {
                let title = widgets::title(ui, APPEARANCE_TITLE);
                a11y::heading(&title, APPEARANCE_TITLE, 2);
            }
            vino_ui::window::appearance_group(
                ui,
                &mut self.theme_mode,
                &mut self.system_title_bar,
                &mut self.app_title_bar,
                &mut self.system_colors,
            );
        });
    }

    /// Turn to `page`, reading again what it shows from disk.
    pub(super) fn open_page(&mut self, page: Page) {
        self.page = page;
        match page {
            Page::Speech => {
                self.refresh_german();
                self.load_lexicon();
            }
            Page::Models => {
                self.model.confirm = false;
                self.refresh_model();
                if self.translation.step.is_none() {
                    self.refresh_translation();
                }
            }
            _ => {}
        }
    }

    /// The sidebar's pages below the audio modes: a second click goes back to the file.
    pub(super) fn toggle_page(&mut self, page: Page) {
        if self.page == page {
            self.page = Page::Reader;
        } else {
            self.open_page(page);
        }
    }

    /// Blend with and Mix: a second voice mixed into the player's Voice.
    fn voice_rows(&mut self, ui: &mut egui::Ui) {
        widgets::group_label(ui, "Voice");
        widgets::group(ui, |ui| {
            Row::new("Blend with")
                .help("Mix a second voice into the main voice.")
                .show(ui, |ui, _| self.blend_picker(ui));
            if let Some(help) = self.mix_said() {
                Row::new("Mix")
                    .help(&help)
                    .show(ui, |ui, _| self.mix_slider(ui));
            }
        });
    }

    /// The player's voice and the blended one, in tenths: `Heart 70% · George 30%`.
    fn mix_said(&self) -> Option<String> {
        let blend = self.blend.as_ref()?;
        let first = 10 - u32::from(self.mix);
        Some(format!(
            "{} {}% · {} {}%",
            self.voice.name,
            first * 10,
            blend.name,
            u32::from(self.mix) * 10
        ))
    }

    /// A second voice, offered as the voice picker offers voices.
    fn blend_picker(&mut self, ui: &mut egui::Ui) {
        let language = self.translate_to.map(|t| t.language);
        let label = self.blend.as_ref().map_or_else(
            || "None".to_owned(),
            |v| format!("{} · {}", v.name, v.gender),
        );
        let shown = widgets::combo(ui, "blend", label, PICKER_WIDTH).show_ui(ui, |ui| {
            ui.set_min_width(220.0);
            ui.selectable_value(&mut self.blend, None, "None");
            let speaks = |v: &&crate::voices::Voice| language.is_none_or(|l| v.language == l);
            for voice in self.voices.iter().filter(speaks) {
                if voice.id != self.voice.id && voice.blends() && self.voice.blends() {
                    let label = format!("{}  ·  {}", voice.name, voice.gender);
                    ui.selectable_value(&mut self.blend, Some(voice.clone()), label);
                }
            }
        });
        ui.ctx()
            .accesskit_node_builder(shown.response.id, |node| node.set_label("Blend with"));
        if self
            .blend
            .as_ref()
            .is_some_and(|b| b.id == self.voice.id || !self.voice.blends() || !b.blends())
        {
            self.blend = None;
        }
    }

    /// How much of the blended voice is heard, in tenths; let go to apply.
    fn mix_slider(&mut self, ui: &mut egui::Ui) {
        let mix = Slider::new(&mut self.mix, 1..=crate::voices::MIX_TENTHS)
            .name("Mix")
            .number(false)
            .width(SLIDER_WIDTH);
        ui.add(mix);
    }

    /// Where speech plays.
    fn playback_rows(&mut self, ui: &mut egui::Ui) {
        widgets::group_label(ui, "Playback");
        widgets::group(ui, |ui| {
            Row::new("Output").show(ui, |ui, _| self.output_picker(ui));
            self.positions_row(ui);
        });
    }

    /// How many files have a place to go back to, and a way to forget them.
    fn positions_row(&mut self, ui: &mut egui::Ui) {
        let help = match self.positions.len() {
            0 => "Stop partway through a file to continue there later.".to_owned(),
            1 => "Your place in 1 file, kept on this computer.".to_owned(),
            n => format!("Your place in {n} files, kept on this computer."),
        };
        Row::new("Reading positions").help(&help).show(ui, |ui, _| {
            let any = self.positions.len() > 0;
            let clear = ui.add_enabled(any, Button::tonal("Clear").small());
            if clear.clicked() {
                if let Err(e) = self.positions.clear() {
                    self.status = format!("Couldn't clear reading positions: {e}");
                }
                self.find_left_off();
            }
        });
    }

    fn output_picker(&mut self, ui: &mut egui::Ui) {
        let default = default_output_label(&self.outputs, self.default_output.as_deref());
        let selected = match &self.output {
            Some(name) => described(&self.outputs, name),
            None => default.clone(),
        };
        let shown = widgets::combo(ui, "output", selected, PICKER_WIDTH).show_ui(ui, |ui| {
            ui.selectable_value(&mut self.output, None, default);
            for output in &self.outputs {
                ui.selectable_value(
                    &mut self.output,
                    Some(output.name.clone()),
                    &output.description,
                );
            }
        });
        ui.ctx()
            .accesskit_node_builder(shown.response.id, |node| node.set_label("Output"));
    }

    /// The format and subtitles the player's Save as… saves with.
    fn saving_rows(&mut self, ui: &mut egui::Ui) {
        widgets::group_label(ui, "Save as audio");
        widgets::group(ui, |ui| {
            Row::new("Format").show(ui, |ui, _| {
                let label = save::kind(self.save_format).to_owned();
                let shown = widgets::combo(ui, "save-format", label, 160.0).show_ui(ui, |ui| {
                    for (suffix, name) in save::FORMATS {
                        ui.selectable_value(&mut self.save_format, suffix, name);
                    }
                });
                ui.ctx()
                    .accesskit_node_builder(shown.response.id, |node| node.set_label("Format"));
            });
            Row::new("Subtitles")
                .help("Save a matching .srt file alongside audio.")
                .show(ui, |ui, _| {
                    widgets::switch(ui, &mut self.save_subtitles, "Subtitles");
                });
        });
    }

    /// What the models run on, and the vinospeak that runs them.
    fn device_rows(&mut self, ui: &mut egui::Ui) {
        let spoken_by = self.vinospeak.display().to_string();
        let mut device = crate::settings::normalize_device(&self.device)
            .unwrap_or(crate::settings::DEFAULT_DEVICE);
        let mut device_changed = false;
        widgets::group_label(ui, "Hardware");
        widgets::group(ui, |ui| {
            Row::new("Device")
                .help("Auto picks the best available hardware (NPU, then GPU, then CPU).")
                .show(ui, |ui, _| {
                    device_changed =
                        widgets::button_group(ui, "Device", &mut device, crate::settings::DEVICES);
                });
            Row::new("CLI binary").help(&spoken_by).show(ui, |_, _| {});
        });
        if device_changed {
            self.device = device.to_owned();
            if self.reading.is_none() && self.saving.is_none() {
                self.worker = None;
            }
            if self.api_on {
                self.api = None;
                self.api_state = super::api::ApiState::Off;
            }
        }
    }

    /// The downloaded models, their sizes, and Delete… with its confirmation in place.
    fn model_rows(&mut self, ui: &mut egui::Ui) {
        let p = theme::palette(ui.ctx());
        let bytes = self.model.bytes.unwrap_or(0);
        let reading = self.reading.is_some() || self.saving.is_some();
        if reading {
            self.model.confirm = false;
        }
        let help = self.model.help(bytes, reading);
        let mut row = Row::new("Kokoro voice model").help(&help);
        if self.model.confirm {
            row = row.tint(p.error_tint).tone(Tone::Error);
        } else if self.model.error.is_some() {
            row = row.tone(Tone::Error);
        }
        let mut delete = false;
        let mut delete_music = false;
        let music_bytes = self.model.music_bytes.unwrap_or(0);
        let music_busy =
            self.separate.running || self.other_separate.running || self.transcribe.running;
        let music_help = self.model.music_help(music_bytes, music_busy);
        let mut music_row = Row::new("Music models").help(&music_help);
        if self.model.music_confirm {
            music_row = music_row.tint(p.error_tint).tone(Tone::Error);
        } else if self.model.music_error.is_some() {
            music_row = music_row.tone(Tone::Error);
        }
        widgets::group_label(ui, "Speech and music");
        widgets::group(ui, |ui| {
            row.show(ui, |ui, _| {
                if self.model.deleting {
                    a11y::live(&widgets::chip(ui, ChipKind::Neutral, "Deleting…"));
                } else if self.model.confirm {
                    if ui
                        .add(Button::destructive("Delete model").small())
                        .clicked()
                    {
                        delete = true;
                    }
                    if ui.add(Button::ghost("Cancel").small()).clicked() {
                        self.model.confirm = false;
                    }
                } else if ui
                    .add_enabled(bytes > 0 && !reading, Button::secondary("Delete…"))
                    .clicked()
                {
                    self.model.confirm = true;
                    self.model.error = None;
                }
            });
            music_row.show(ui, |ui, _| {
                if self.model.music_confirm {
                    if ui
                        .add(Button::destructive("Delete music models").small())
                        .clicked()
                    {
                        delete_music = true;
                    }
                    if ui.add(Button::ghost("Cancel").small()).clicked() {
                        self.model.music_confirm = false;
                    }
                } else if ui
                    .add_enabled(music_bytes > 0 && !music_busy, Button::secondary("Clear…"))
                    .clicked()
                {
                    self.model.music_confirm = true;
                    self.model.music_error = None;
                }
            });
        });
        if let Some(said) = &self.model.deleted {
            ui.add_space(8.0);
            a11y::live(&widgets::small(ui, said));
        }
        if let Some(said) = &self.model.music_deleted {
            ui.add_space(8.0);
            a11y::live(&widgets::small(ui, said));
        }
        if delete {
            self.delete_model(ui.ctx());
        }
        if delete_music {
            self.delete_music_models();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn hdmi() -> Vec<Output> {
        vec![Output {
            name: "hdmi_sink".to_owned(),
            description: "HDMI 1".to_owned(),
        }]
    }

    #[test]
    fn a_settings_page_is_named_by_its_title_or_else_is_the_first() {
        assert_eq!(page_named("models"), Page::Models);
        assert_eq!(page_named("1"), Page::Speech);
    }

    #[test]
    fn an_output_is_called_by_its_description_or_else_its_name() {
        assert_eq!(described(&hdmi(), "hdmi_sink"), "HDMI 1");
        assert_eq!(described(&hdmi(), "usb_dac"), "usb_dac");
    }

    #[test]
    fn the_default_output_is_named_when_pactl_says_which_it_is() {
        assert_eq!(
            default_output_label(&hdmi(), Some("hdmi_sink")),
            "Default (HDMI 1)"
        );
        assert_eq!(default_output_label(&hdmi(), None), "Default output");
    }
}
