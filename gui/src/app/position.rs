//! Where each file was left off: noted when a reading is paused, stopped,
//! replaced or closed on, and now and then as it plays.

use std::time::{Duration, Instant};

use super::App;

/// The most of a reading lost if the window is killed.
const NOTED_EVERY: Duration = Duration::from_secs(30);

impl App {
    /// Look up where the previewed text was left off.
    pub(super) fn find_left_off(&mut self) {
        self.left_off = match (&self.selected, &self.preview) {
            (Some(hit), Some(Ok(preview))) => {
                self.positions.of(&hit.path, self.part, &preview.text)
            }
            _ => None,
        };
    }

    /// Write down where the reading under way is. At the first sentence or
    /// the end there is nothing to go back to (pinned by
    /// `app::tests::a_reading_stopped_in_its_first_sentence_or_finished_starts_over`),
    /// and one stopped before it was heard, or in SSML, changes nothing
    /// (pinned by `app::tests::a_reading_stopped_before_it_is_heard_keeps_the_old_place`).
    pub(super) fn note_position(&mut self) {
        let Some(reading) = self.reading.as_mut().filter(|r| r.heard) else {
            return;
        };
        reading.noted = Instant::now();
        let (file, part, at) = (&reading.file, reading.part, reading.at());
        let noted = match reading.sentence {
            _ if reading.done >= 1.0 => self.positions.forget(file, part),
            Some(sentence) if reading.preview.starts_with(sentence) => {
                self.positions.forget(file, part)
            }
            Some(sentence) => {
                self.positions
                    .remember(file, part, at, reading.preview.said(sentence))
            }
            None if reading.translated_into.is_some() && at > 0.0 => {
                self.positions.remember(file, part, at, "")
            }
            None => Ok(()),
        };
        if let Err(e) = noted {
            self.status = format!("Couldn't save your place: {e}");
        }
        self.find_left_off();
    }

    pub(super) fn note_position_now_and_then(&mut self) {
        if self
            .reading
            .as_ref()
            .is_some_and(|r| r.noted.elapsed() >= NOTED_EVERY)
        {
            self.note_position();
        }
    }
}
