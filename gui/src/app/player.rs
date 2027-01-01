//! The player under a file's name, in rows that never reflow: the
//! transport (the round Read aloud / Stop button, what it is doing, the
//! volume), then what is chosen per reading (Translate, Voice, Speed, and
//! Save as… to save it to a file), each under its heading, four or two to a
//! row. What is set once (the blend, the output, the save format) is on the settings pages.

use vino_ui::a11y;
use vino_ui::eframe::egui::{self, Color32, RichText, Sense, Stroke};
use vino_ui::icons::Icon;
use vino_ui::theme::{self, shape};
use vino_ui::{Slider, widgets};

use super::{App, Page};
use crate::search::Hit;

/// The speed presets, as the player offers them.
pub(super) const SPEEDS: [(f32, &str); 4] =
    [(0.8, "0.8×"), (1.0, "1.0×"), (1.25, "1.25×"), (1.5, "1.5×")];
const BUTTON_DIAMETER: f32 = 44.0;
/// Taller than the button, so a state's two lines and spinner never stretch the row.
const TRANSPORT_HEIGHT: f32 = 52.0;
/// Below this a setting's column is too narrow for its picker, and the four
/// go two by two (pinned by `app::tests::the_settings_go_two_by_two_when_narrow`).
const MIN_SETTING_WIDTH: f32 = 160.0;
const SETTING_GAP: f32 = 12.0;
/// The state and clock beside the button, wide enough for "Translating…" so
/// the progress bar after it keeps its place as the state changes.
const STATE_WIDTH: f32 = 150.0;

/// A setting's heading and the picker drawn under it.
type Setting = (&'static str, fn(&mut App, &mut egui::Ui));
/// The play and stop shapes are drawn on the icons' 24-unit grid, 18 px across.
const GLYPH_SCALE: f32 = 18.0 / 24.0;
const GLYPH_CENTRE: f32 = 12.0;

/// Minutes and seconds into a reading: `1:05`.
fn elapsed(secs: u64) -> String {
    format!("{}:{:02}", secs / 60, secs % 60)
}

/// A setting's small heading above its picker.
fn setting(ui: &mut egui::Ui, heading: &str, add: impl FnOnce(&mut egui::Ui)) {
    let p = theme::palette(ui.ctx());
    ui.spacing_mut().item_spacing.y = 6.0;
    let shown = ui.label(
        RichText::new(heading)
            .size(11.0)
            .family(theme::semibold())
            .color(p.muted),
    );
    a11y::decorative(ui, shown.id);
    add(ui);
}

/// How many settings go side by side in a row this wide.
pub(super) fn settings_per_row(width: f32) -> usize {
    if width >= 4.0 * MIN_SETTING_WIDTH + 3.0 * SETTING_GAP {
        4
    } else {
        2
    }
}

/// A large button with a filled play triangle or stop square, named for a
/// screen reader. Play is round and Stop is squarer; pressing either squares
/// it further.
fn play_button(
    ui: &mut egui::Ui,
    icon: Icon,
    name: &str,
    fill: Color32,
    color: Color32,
    enabled: bool,
) -> egui::Response {
    let p = theme::palette(ui.ctx());
    let (rect, response) = ui
        .add_enabled_ui(enabled, |ui| {
            ui.allocate_exact_size(
                egui::Vec2::splat(BUTTON_DIAMETER),
                if enabled {
                    Sense::click()
                } else {
                    Sense::hover()
                },
            )
        })
        .inner;
    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Button, enabled, name));
    if ui.is_rect_visible(rect) {
        let fade = |c: Color32| if enabled { c } else { c.gamma_multiply(0.45) };
        let fill = if response.hovered() && enabled {
            fill.lerp_to_gamma(p.text, 0.08)
        } else {
            fill
        };
        let painter = ui.painter();
        let target = if response.is_pointer_button_down_on() && enabled {
            shape::SMALL
        } else if matches!(icon, Icon::Play) {
            shape::full(BUTTON_DIAMETER)
        } else {
            shape::MEDIUM
        };
        let id = ui.scope_id().with("play corner");
        let corner = theme::spring(ui.ctx(), id, target, theme::Spring::FAST_SPATIAL)
            .clamp(0.0, shape::full(BUTTON_DIAMETER));
        painter.rect_filled(rect, corner, fade(fill));
        let at = |x: f32, y: f32| {
            rect.center() + egui::vec2(x - GLYPH_CENTRE, y - GLYPH_CENTRE) * GLYPH_SCALE
        };
        let glyph = match icon {
            Icon::Play => egui::Shape::convex_polygon(
                vec![at(9.0, 5.0), at(20.0, 12.0), at(9.0, 19.0)],
                fade(color),
                Stroke::NONE,
            ),
            _ => egui::Shape::rect_filled(
                egui::Rect::from_min_max(at(6.5, 6.5), at(17.5, 17.5)),
                2.0,
                fade(color),
            ),
        };
        painter.add(glyph);
        if response.has_focus() {
            painter.rect_stroke(
                rect.expand(3.0),
                corner + 3.0,
                Stroke::new(2.0_f32, p.accent),
                egui::StrokeKind::Middle,
            );
        }
    }
    response.on_hover_text(name)
}

/// How far through the reading playback is, as a bar to click or drag; where
/// to read from once it is let go, or an arrow key moves it a step (pinned by
/// `app::tests::scrubbing_reads_again_from_where_the_bar_was_let_go`).
fn scrubber(ui: &mut egui::Ui, done: f32, width: f32) -> Option<f32> {
    let mut percent = done * 100.0;
    let bar = Slider::new(&mut percent, 0.0..=100.0)
        .name("Position")
        .suffix("%")
        .decimals(1)
        .key_step(5.0)
        .number(false)
        .width(width);
    let response = ui.add(bar).on_hover_text("Read from here");
    let past_the_end =
        response.has_focus() && done >= 1.0 && ui.input(|i| i.key_pressed(egui::Key::ArrowRight));
    (widgets::let_go(&response) || past_the_end).then_some(percent / 100.0)
}

const GET_GERMAN: &str = "Get German voices…";

/// What the player says beside Stop: until the first audio, that it is
/// starting or translating, since loading and translating take seconds
/// (pinned by `app::tests::the_player_says_it_is_starting_until_the_first_audio`).
pub(super) fn reading_state(reading: &crate::speech::Reading) -> &'static str {
    if reading.paused_at.is_some() {
        return "Paused";
    }
    match (reading.heard, reading.translated_into) {
        (true, _) => "Speaking",
        (false, Some(_)) => "Translating…",
        (false, None) => "Starting…",
    }
}

impl App {
    pub(super) fn player(&mut self, ui: &mut egui::Ui, hit: &Hit) {
        let speaking_this = self.reading.as_ref().is_some_and(|r| r.file == hit.path);
        self.transport(ui, speaking_this);
        ui.add_space(14.0);
        self.reading_choices(ui);
        self.save_note(ui);
    }

    /// The button and what it is doing on the left, the volume on the right,
    /// in a row whose height and places don't change with the state (pinned by
    /// `app::tests::the_choices_stay_put_when_a_reading_starts`).
    fn transport(&mut self, ui: &mut egui::Ui, speaking_this: bool) {
        let width = ui.available_width();
        let layout = egui::Layout::left_to_right(egui::Align::Center);
        ui.allocate_ui_with_layout(egui::vec2(width, TRANSPORT_HEIGHT), layout, |ui| {
            ui.set_min_size(egui::vec2(width, TRANSPORT_HEIGHT));
            ui.spacing_mut().item_spacing.x = 12.0;
            if speaking_this {
                self.stop_button(ui);
            } else {
                self.read_aloud_button(ui);
            }
            let done = self.reading.as_ref().map(|r| r.done);
            let right = egui::Layout::right_to_left(egui::Align::Center);
            ui.with_layout(right, |ui| {
                ui.spacing_mut().item_spacing.x = 20.0;
                let size = egui::vec2(super::volume::VOLUME_WIDTH, BUTTON_DIAMETER);
                ui.allocate_ui_with_layout(size, layout, |ui| self.volume_controls(ui));
                if let Some(done) = done.filter(|_| speaking_this)
                    && let Some(at) = scrubber(ui, done, ui.available_width())
                {
                    let ctx = ui.ctx().clone();
                    self.seek(&ctx, at);
                }
            });
        });
    }

    /// Translate, voice and speed, whose change takes over the reading under
    /// way from where it is, and Save as….
    fn reading_choices(&mut self, ui: &mut egui::Ui) {
        let per_row = settings_per_row(ui.available_width());
        let cells: [Setting; 4] = [
            ("TRANSLATE", Self::translate_picker),
            ("VOICE", Self::voice_picker),
            ("SPEED", Self::speed_picker),
            ("SAVE AS AUDIO", Self::save_cell),
        ];
        widgets::responsive_grid(
            ui,
            &cells,
            MIN_SETTING_WIDTH,
            SETTING_GAP,
            per_row,
            |ui, (heading, picker), _| {
                setting(ui, heading, |ui| picker(self, ui));
            },
        );
    }

    fn speed_picker(&mut self, ui: &mut egui::Ui) {
        let label = SPEEDS
            .iter()
            .find(|(speed, _)| *speed == self.speed)
            .map_or_else(
                || format!("{}×", self.speed),
                |(_, name)| (*name).to_owned(),
            );
        let shown = widgets::combo(ui, "speed", label, f32::INFINITY).show_ui(ui, |ui| {
            for (speed, name) in SPEEDS {
                ui.selectable_value(&mut self.speed, speed, name);
            }
        });
        ui.ctx()
            .accesskit_node_builder(shown.response.id, |node| node.set_label("Speed"));
    }

    fn stop_button(&mut self, ui: &mut egui::Ui) {
        let p = theme::palette(ui.ctx());
        if play_button(ui, Icon::Stop, "Stop", p.text, p.bg, true).clicked() {
            self.stop_reading();
        }
        let Some(reading) = self.reading.as_ref() else {
            return;
        };
        let secs = reading.played().as_secs();
        let state = reading_state(reading);
        let mut under = elapsed(secs);
        if let Some(target) = reading.translated_into {
            under = format!("{under} · into {}", target.name);
        }
        let spinning = !reading.heard && reading.paused_at.is_none();
        ui.vertical(|ui| {
            ui.set_min_width(STATE_WIDTH);
            ui.spacing_mut().item_spacing.y = 0.0;
            ui.horizontal(|ui| {
                ui.spacing_mut().item_spacing.x = 6.0;
                if spinning {
                    widgets::spinner(ui);
                }
                let shown = ui.label(RichText::new(state).family(theme::semibold()));
                a11y::live(&shown);
            });
            let clock = ui.label(RichText::new(under).size(12.5).color(p.muted));
            a11y::decorative(ui, clock.id);
        });
    }

    fn read_aloud_button(&mut self, ui: &mut egui::Ui) {
        let p = theme::palette(ui.ctx());
        let readable = matches!(self.preview, Some(Ok(_))) && !self.model.deleting;
        let left_off = self.left_off_here().filter(|_| readable);
        let elsewhere = self.left_off.filter(|_| readable && left_off.is_none());
        let second_line = left_off.or(elsewhere);
        let name = if left_off.is_some() {
            "Continue"
        } else {
            "Read aloud"
        };
        let button = play_button(
            ui,
            Icon::Play,
            name,
            p.primary_fill,
            p.primary_text,
            readable,
        );
        if button.clicked() {
            let ctx = ui.ctx().clone();
            self.read_aloud(&ctx);
        }
        ui.vertical(|ui| {
            ui.spacing_mut().item_spacing.y = 0.0;
            let lines = if second_line.is_some() { 2.0 } else { 1.0 };
            let line = ui.text_style_height(&egui::TextStyle::Body);
            ui.add_space((TRANSPORT_HEIGHT - lines * line).max(0.0) / 2.0);
            let shown = ui.label(RichText::new(name).family(theme::semibold()));
            a11y::decorative(ui, shown.id);
            if let Some(at) = left_off {
                let over = if self.has_chapters() {
                    "Restart chapter"
                } else {
                    "Start over"
                };
                let over = ui
                    .link(RichText::new(over).size(12.5))
                    .on_hover_text(format!("You stopped at {:.0}%", at * 100.0));
                if over.clicked() {
                    let ctx = ui.ctx().clone();
                    self.read_from(&ctx, self.chapter_start());
                }
            }
            if let Some(at) = elsewhere {
                let back = ui
                    .link(RichText::new("Continue where you left off").size(12.5))
                    .on_hover_text(format!("You stopped at {:.0}%", at * 100.0));
                if back.clicked() {
                    let ctx = ui.ctx().clone();
                    self.read_from(&ctx, at);
                }
            }
        });
    }

    /// Voices by name, under a heading per accent; with a Translate language,
    /// only the voices that speak it (pinned by
    /// `app::tests::translating_offers_only_voices_of_that_language`). German
    /// voices not downloaded yet lead to Speech (pinned by
    /// `app::tests::the_picker_leads_to_the_german_voices_until_both_are_there`).
    fn voice_picker(&mut self, ui: &mut egui::Ui) {
        let language = self.translate_to.map(|t| t.language);
        let p = theme::palette(ui.ctx());
        let chosen = self.voice.clone();
        let offer_german = language.is_none() && !self.german.all_downloaded();
        let mut get_german = false;
        {
            let label = match &self.blend {
                Some(blend) if chosen.blends() => format!("{} + {}", chosen.name, blend.name),
                _ => format!("{} · {}", chosen.name, chosen.gender),
            };
            let shown = widgets::combo(ui, "voice", label, f32::INFINITY).show_ui(ui, |ui| {
                ui.set_min_width(220.0);
                let mut accent = "";
                let speaks = |v: &&crate::voices::Voice| language.is_none_or(|l| v.language == l);
                for voice in self.voices.iter().filter(speaks) {
                    if voice.accent != accent {
                        accent = voice.accent;
                        ui.add_space(4.0);
                        ui.label(
                            RichText::new(accent.to_uppercase())
                                .size(11.0)
                                .family(theme::semibold())
                                .color(p.muted),
                        );
                    }
                    let label = format!("{}  ·  {}", voice.name, voice.gender);
                    ui.selectable_value(&mut self.voice, voice.clone(), label);
                }
                if offer_german {
                    ui.add_space(4.0);
                    get_german = ui.selectable_label(false, GET_GERMAN).clicked();
                }
            });
            ui.ctx()
                .accesskit_node_builder(shown.response.id, |node| node.set_label("Voice"));
            shown.response.on_hover_text(format!(
                "{}, {} ({})",
                chosen.accent, chosen.gender, chosen.id
            ));
        }
        if !self.voice.blends() {
            self.blend = None;
        }
        if get_german {
            self.open_page(Page::Speech);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_clock_counts_minutes_and_two_digit_seconds() {
        assert_eq!(elapsed(5), "0:05");
        assert_eq!(elapsed(59), "0:59");
        assert_eq!(elapsed(60), "1:00");
        assert_eq!(elapsed(3725), "62:05");
    }
}
