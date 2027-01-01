//! A wide window's sidebar, as the other vinoPilot apps have one: the logo
//! and name, the audio mode pages (Read, Separate, Vocals, Transcribe), the
//! settings pages under a rule, and Appearance and About at its foot. With
//! vino-ui's own title bar its brand is a handle the window is dragged by.

use vino_ui::a11y;
use vino_ui::eframe::egui::{self, Margin, Stroke};
use vino_ui::icons::Icon;
use vino_ui::theme;
use vino_ui::widgets::{self, Edge};

use super::{App, Page, separate, settings, transcribe};

impl App {
    pub(super) fn sidebar_panel(&mut self, root: &mut egui::Ui) {
        let p = theme::palette(root.ctx());
        let width = widgets::sidebar_width(root.ctx().content_rect().width());
        egui::Panel::left("sidebar")
            .resizable(false)
            .show_separator_line(false)
            .exact_size(width)
            .frame(widgets::sidebar_frame(p))
            .show(root, |ui| {
                egui::Panel::bottom("sidebar-foot")
                    .show_separator_line(false)
                    .frame(egui::Frame::NONE.inner_margin(Margin {
                        top: 8,
                        ..Margin::ZERO
                    }))
                    .show(ui, |ui| {
                        let rect = ui.max_rect();
                        ui.painter().hline(
                            rect.x_range(),
                            ui.cursor().top(),
                            Stroke::new(1.0_f32, p.rule),
                        );
                        ui.add_space(6.0);
                        self.foot_nav(ui);
                    });
                ui.spacing_mut().item_spacing.y = 2.0;
                self.brand(ui);
                ui.add_space(12.0);
                egui::ScrollArea::vertical()
                    .id_salt("sidebar-nav")
                    .auto_shrink([false, true])
                    .show(ui, |ui| {
                        self.mode_nav(ui);
                        ui.add_space(8.0);
                        let (_, rule) = ui.allocate_space(egui::vec2(ui.available_width(), 1.0));
                        ui.painter().hline(
                            rule.x_range(),
                            rule.center().y,
                            Stroke::new(1.0_f32, p.rule),
                        );
                        ui.add_space(8.0);
                        ui.scope(|ui| self.settings_nav(ui));
                    });
                widgets::panel_rule(ui, Edge::Left);
            });
    }

    /// Drawn before the drag area, so its name drags rather than selects.
    fn brand(&self, ui: &mut egui::Ui) {
        let brand = ui
            .scope(|ui| {
                widgets::sidebar_brand(
                    ui,
                    Some(vino_ui::logo::speak),
                    "vinoSpeak",
                    "Speech and music",
                );
            })
            .response
            .rect;
        if self.app_title_bar {
            let clip = ui.clip_rect();
            vino_ui::window::drag(
                ui,
                egui::Rect::from_x_y_ranges(clip.x_range(), clip.top()..=brand.bottom()),
                "brand",
            );
        }
    }

    /// Top-level audio modes: Read (TTS), Separate (stems), Transcribe (notes).
    fn mode_nav(&mut self, ui: &mut egui::Ui) {
        a11y::tab_list(ui, "Audio modes");
        ui.spacing_mut().item_spacing.y = 2.0;
        let modes = [
            (Page::Reader, Icon::Speaker, "Read"),
            (Page::Separate, Icon::Sliders, separate::TITLE),
            (Page::Vocals, Icon::Mic, separate::VOCALS_TITLE),
            (Page::Transcribe, Icon::Music, transcribe::TITLE),
        ];
        for (page, icon, title) in modes {
            let shown = self.page == page;
            if widgets::nav_item(ui, icon, title, title, shown, None).clicked() {
                if page == Page::Reader && self.page == Page::Reader {
                    self.listing = true;
                } else {
                    self.page = page;
                }
            }
        }
    }

    fn settings_nav(&mut self, ui: &mut egui::Ui) {
        a11y::tab_list(ui, "Settings");
        for (page, icon, title) in settings::PAGES {
            if widgets::nav_item(ui, icon, title, title, self.page == page, None).clicked() {
                self.toggle_page(page);
            }
        }
    }

    /// Appearance, then About, as the other vinoPilot apps end their sidebars.
    fn foot_nav(&mut self, ui: &mut egui::Ui) {
        a11y::tab_list(ui, "Pages");
        ui.spacing_mut().item_spacing.y = 2.0;
        let pages = [
            (Page::Appearance, Icon::Palette, settings::APPEARANCE_TITLE),
            (Page::About, Icon::Info, vino_ui::about::TITLE),
        ];
        for (page, icon, title) in pages {
            let shown = self.page == page;
            let badge = match page {
                Page::About => self.updater.available(),
                _ => None,
            };
            if widgets::nav_item(ui, icon, title, title, shown, badge).clicked() {
                self.toggle_page(page);
            }
        }
    }
}
