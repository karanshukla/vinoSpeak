//! vinospeak-gui: local AI audio tooling (speech, stem separation, and
//! transcription) powered by the vinospeak CLI.

mod api;
mod app;
mod german;
mod lexicon;
mod model_cache;
mod mpris;
mod music;
mod open;
mod outputs;
mod positions;
mod search;
mod sessions;
mod settings;
mod speech;
mod translation;
mod version;
mod voices;

use std::process::ExitCode;

use vino_ui::eframe::egui;

const APP_ID: &str = "dev.vinospeak.Listen";

const DEFAULT_SIZE: [f32; 2] = [960.0, 680.0];
const MIN_SIZE: [f32; 2] = [340.0, 320.0];

/// `WxH`, as `VINOSPEAK_GUI_SIZE` gives a size.
fn parse_size(size: &str) -> Option<[f32; 2]> {
    let (width, height) = size.split_once('x')?;
    Some([width.parse().ok()?, height.parse().ok()?])
}

/// `VINOSPEAK_GUI_SIZE=WxH` is for checking a layout at another size.
fn window_size() -> [f32; 2] {
    std::env::var("VINOSPEAK_GUI_SIZE")
        .ok()
        .and_then(|size| parse_size(&size))
        .unwrap_or(DEFAULT_SIZE)
}

fn main() -> ExitCode {
    if std::env::args().nth(1).as_deref() == Some("--version") {
        println!("vinospeak-gui {}", version::VERSION);
        return ExitCode::SUCCESS;
    }
    let look = settings::saved_look();
    let app_title_bar = vino_ui::window::app_title_bar_unless(look.system_title_bar);
    let options = vino_ui::eframe::NativeOptions {
        viewport: vino_ui::window::viewport(
            egui::ViewportBuilder::default()
                .with_title("vinoSpeak")
                .with_app_id(APP_ID)
                .with_inner_size(window_size())
                .with_min_inner_size(MIN_SIZE),
            app_title_bar,
        ),
        // With vsync, KWin can stall a hidden window.
        glow_options: vino_ui::eframe::egui_glow::GlowConfiguration {
            vsync: false,
            ..Default::default()
        },
        ..Default::default()
    };
    let result = vino_ui::eframe::run_native(
        "vinoSpeak",
        options,
        Box::new(|cc| {
            vino_ui::theme::install(&cc.egui_ctx);
            vino_ui::theme::use_mode(&cc.egui_ctx, vino_ui::theme::ThemeMode::parse(&look.theme));
            vino_ui::theme::use_system_colours(&cc.egui_ctx, look.system_colors);
            let mut app = app::App::new();
            app.app_title_bar = app_title_bar;
            app.follow_text_scale(&cc.egui_ctx, vino_ui::theme::desktop_text_scale());
            app.show_on_the_bus(&cc.egui_ctx);
            Ok(Box::new(app))
        }),
    );
    match result {
        Ok(()) => ExitCode::SUCCESS,
        Err(err) => {
            eprintln!("vinospeak-gui: {err}");
            ExitCode::FAILURE
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_size_is_width_x_height() {
        assert_eq!(parse_size("800x600"), Some([800.0, 600.0]));
        assert_eq!(parse_size("800"), None);
        assert_eq!(parse_size("wide x tall"), None);
    }
}
