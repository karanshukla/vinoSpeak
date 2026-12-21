//! Several controls in one settings row, in reading order.

use vino_ui::eframe::egui::{self, Align, Layout};
use vino_ui::widgets;

/// Lay `add`'s controls out left to right, first one leftmost. A `Row` lays its
/// controls out right to left and `ui.horizontal` inherits that (pinned by
/// `app::tests::controls_in_a_row_read_left_to_right`). The width is last
/// frame's, so the group still ends at the row's right edge.
pub(super) fn in_order<R>(ui: &mut egui::Ui, add: impl FnOnce(&mut egui::Ui) -> R) -> R {
    let id = ui.unique_id().with("controls in order");
    let last: Option<f32> = ui.data(|data| data.get_temp(id));
    let width = last.unwrap_or_else(|| ui.available_width());
    let shown = ui.allocate_ui_with_layout(
        egui::vec2(width, widgets::CONTROL_HEIGHT),
        Layout::left_to_right(Align::Center),
        add,
    );
    let used = shown.response.rect.width();
    if last.is_none_or(|last| (last - used).abs() > 0.5) {
        ui.data_mut(|data| data.insert_temp(id, used));
        ui.ctx().request_discard("controls changed width");
        // The row around it settles a frame later.
        ui.ctx().request_repaint();
    }
    shown.inner
}
