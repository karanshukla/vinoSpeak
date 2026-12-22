//! The player's volume: a mute button and a slider, both heard by the
//! reading under way.

use vino_ui::eframe::egui;
use vino_ui::icons::Icon;
use vino_ui::{ButtonKind, Slider, widgets};

use super::App;

const SLIDER_WIDTH: f32 = 110.0;
const GAP: f32 = 4.0;
/// The mute button and slider side by side, as the transport row places them.
pub(super) const VOLUME_WIDTH: f32 = widgets::CONTROL_HEIGHT + GAP + SLIDER_WIDTH;

impl App {
    pub(super) fn volume_controls(&mut self, ui: &mut egui::Ui) {
        ui.horizontal(|ui| {
            ui.spacing_mut().item_spacing.x = GAP;
            if self.mute_button(ui).clicked() {
                self.muted = !self.muted;
                self.volume_changed();
            }
            if self.volume_slider(ui).changed() {
                self.muted = false;
                self.volume_changed();
            }
        });
    }

    fn mute_button(&self, ui: &mut egui::Ui) -> egui::Response {
        let name = if self.muted { "Unmute" } else { "Mute" };
        let icon = if self.heard_volume() == 0.0 {
            Icon::VolumeOff
        } else {
            Icon::Speaker
        };
        widgets::icon_button(ui, ButtonKind::Ghost, icon, name)
    }

    fn volume_slider(&mut self, ui: &mut egui::Ui) -> egui::Response {
        let mut percent = self.volume * 100.0;
        let slider = Slider::new(&mut percent, 0.0..=100.0)
            .name("Volume")
            .suffix("%")
            .decimals(0)
            .key_step(5.0)
            .number(false)
            .dimmed(self.muted)
            .width(SLIDER_WIDTH);
        let response = ui.add(slider);
        if response.changed() {
            self.volume = percent / 100.0;
        }
        response
    }
}
