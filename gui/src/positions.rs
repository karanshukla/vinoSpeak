//! Where each file was left off, in `$XDG_STATE_HOME/vinospeak/positions.json`,
//! readable by this user alone: it says what has been read.

use std::io::Write;
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};

use serde_json::json;

use crate::speech::Part;

/// The files remembered, the one read longest ago dropped first (pinned by
/// `positions::tests::a_hundred_files_are_remembered_and_the_oldest_gives_way`).
const KEPT: usize = 100;
/// As much of the sentence as finds it again in a file that has changed.
const SENTENCE_CHARS: usize = 120;

#[derive(Debug, Clone, PartialEq)]
struct Position {
    file: PathBuf,
    part: Part,
    at: f32,
    /// How the sentence begins; empty for a translated reading.
    sentence: String,
}

/// The latest first. Without a path they last for this run only.
#[derive(Default)]
pub struct Positions {
    path: Option<PathBuf>,
    kept: Vec<Position>,
}

pub fn path() -> Option<PathBuf> {
    let state = std::env::var_os("XDG_STATE_HOME")
        .filter(|dir| !dir.is_empty())
        .map(PathBuf::from)
        .or_else(|| std::env::var_os("HOME").map(|home| Path::new(&home).join(".local/state")))?;
    Some(state.join("vinospeak/positions.json"))
}

fn part_name(part: Part) -> &'static str {
    match part {
        Part::Summary => "summary",
        Part::Transcript => "transcript",
    }
}

fn position(saved: &serde_json::Value) -> Option<Position> {
    let text = |key: &str| saved.get(key).and_then(serde_json::Value::as_str);
    Some(Position {
        file: text("file")?.into(),
        part: match text("part")? {
            "transcript" => Part::Transcript,
            _ => Part::Summary,
        },
        at: saved
            .get("at")
            .and_then(serde_json::Value::as_f64)
            .map(|at| at as f32)
            .filter(|at| (0.0..1.0).contains(at))?,
        sentence: text("sentence")?.to_owned(),
    })
}

/// Where `sentence` lies in `text`, 0 to 1: its middle, in the copy of it
/// nearest to `at`.
fn found_again(text: &str, sentence: &str, at: f32) -> Option<f32> {
    if sentence.is_empty() {
        return None;
    }
    let expected = (at * text.len() as f32) as usize;
    let (start, _) = text
        .match_indices(sentence)
        .min_by_key(|(start, _)| start.abs_diff(expected))?;
    let before = text[..start].chars().count() as f32;
    let middle = before + sentence.chars().count() as f32 / 2.0;
    Some(middle / text.chars().count() as f32)
}

impl Positions {
    /// A missing or broken file holds no positions.
    pub fn load(path: PathBuf) -> Self {
        let saved: serde_json::Value = std::fs::read_to_string(&path)
            .ok()
            .and_then(|text| serde_json::from_str(&text).ok())
            .unwrap_or_default();
        let kept = saved
            .as_array()
            .map(|all| all.iter().filter_map(position).take(KEPT).collect())
            .unwrap_or_default();
        Self {
            path: Some(path),
            kept,
        }
    }

    pub fn len(&self) -> usize {
        self.kept.len()
    }

    /// Where to go on reading `text`: at the sentence it was left on, even if
    /// the file has changed around it (pinned by
    /// `positions::tests::a_sentence_that_moved_is_found_where_it_is_now`).
    pub fn of(&self, file: &Path, part: Part, text: &str) -> Option<f32> {
        let left = self
            .kept
            .iter()
            .find(|p| p.file == file && p.part == part)?;
        Some(found_again(text, &left.sentence, left.at).unwrap_or(left.at))
    }

    pub fn remember(
        &mut self,
        file: &Path,
        part: Part,
        at: f32,
        sentence: &str,
    ) -> std::io::Result<()> {
        self.take_out(file, part);
        self.kept.insert(
            0,
            Position {
                file: file.to_owned(),
                part,
                at,
                sentence: sentence.chars().take(SENTENCE_CHARS).collect(),
            },
        );
        self.kept.truncate(KEPT);
        self.save()
    }

    pub fn forget(&mut self, file: &Path, part: Part) -> std::io::Result<()> {
        if self.take_out(file, part) {
            self.save()?;
        }
        Ok(())
    }

    pub fn clear(&mut self) -> std::io::Result<()> {
        self.kept.clear();
        self.save()
    }

    fn take_out(&mut self, file: &Path, part: Part) -> bool {
        let before = self.kept.len();
        self.kept.retain(|p| p.file != file || p.part != part);
        self.kept.len() != before
    }

    /// Written whole beside the old file then renamed over it.
    fn save(&self) -> std::io::Result<()> {
        let Some(path) = &self.path else {
            return Ok(());
        };
        if let Some(dir) = path.parent() {
            std::fs::create_dir_all(dir)?;
        }
        let all: Vec<_> = self
            .kept
            .iter()
            .map(|p| {
                json!({
                    "file": p.file.to_string_lossy(),
                    "part": part_name(p.part),
                    "at": p.at,
                    "sentence": p.sentence,
                })
            })
            .collect();
        let partial = path.with_extension("json.partial");
        let _ = std::fs::remove_file(&partial);
        let mut file = std::fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(&partial)?;
        writeln!(file, "{:#}", serde_json::Value::from(all))?;
        std::fs::rename(&partial, path)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const NOTES: &str = "/notes.md";

    fn scratch(name: &str) -> PathBuf {
        let dir =
            std::env::temp_dir().join(format!("vinospeak-positions-{}-{name}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        dir.join("vinospeak/positions.json")
    }

    fn left_at(at: f32, sentence: &str) -> Positions {
        let mut positions = Positions::default();
        positions
            .remember(Path::new(NOTES), Part::Summary, at, sentence)
            .unwrap();
        positions
    }

    fn resumed(positions: &Positions, text: &str) -> Option<f32> {
        positions.of(Path::new(NOTES), Part::Summary, text)
    }

    #[test]
    fn a_position_is_kept_for_the_next_run_by_file_and_part() {
        use std::os::unix::fs::PermissionsExt;
        let path = scratch("round-trip");
        let mut positions = Positions::load(path.clone());
        let file = Path::new("/a.vwsession");
        positions
            .remember(file, Part::Transcript, 0.25, "gone")
            .unwrap();
        let again = Positions::load(path.clone());
        assert_eq!(again.of(file, Part::Transcript, "text"), Some(0.25));
        assert_eq!(again.of(file, Part::Summary, "text"), None);
        let mode = std::fs::metadata(&path).unwrap().permissions().mode();
        assert_eq!(mode & 0o777, 0o600);
        positions.forget(file, Part::Transcript).unwrap();
        assert_eq!(Positions::load(path.clone()).len(), 0);
        let _ = std::fs::remove_dir_all(path.parent().unwrap().parent().unwrap());
    }

    #[test]
    fn a_broken_file_or_a_position_out_of_range_is_dropped() {
        let path = scratch("broken");
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        std::fs::write(&path, "not json").unwrap();
        assert_eq!(Positions::load(path.clone()).len(), 0);
        let of = |at: &str| {
            format!(r#"{{"file": "/a", "part": "summary", "at": {at}, "sentence": ""}}"#)
        };
        std::fs::write(&path, format!("[{}, {}, 3]", of("0.5"), of("1.0"))).unwrap();
        assert_eq!(Positions::load(path.clone()).len(), 1);
        let _ = std::fs::remove_dir_all(path.parent().unwrap().parent().unwrap());
    }

    #[test]
    fn a_sentence_that_moved_is_found_where_it_is_now() {
        let positions = left_at(0.5, "Here.");
        assert_eq!(resumed(&positions, "Éé. Here. Éé.1"), Some(6.5 / 14.0));
        assert_eq!(
            resumed(&positions, "Here. Much more now."),
            Some(2.5 / 20.0)
        );
    }

    #[test]
    fn of_two_alike_the_nearer_is_gone_back_to_and_a_lost_one_is_guessed() {
        assert_eq!(
            resumed(&left_at(0.9, "Ha."), "Ha. Then. Ha."),
            Some(11.5 / 13.0)
        );
        assert_eq!(resumed(&left_at(0.9, "Ha."), "Nothing like it."), Some(0.9));
        assert_eq!(resumed(&left_at(0.3, ""), "Any text."), Some(0.3));
    }

    #[test]
    fn a_hundred_files_are_remembered_and_the_oldest_gives_way() {
        let mut positions = Positions::default();
        let file = |n: usize| PathBuf::from(format!("/{n}"));
        for n in 0..KEPT {
            positions
                .remember(&file(n), Part::Summary, 0.5, "")
                .unwrap();
        }
        assert!(positions.of(&file(0), Part::Summary, "").is_some());
        positions
            .remember(&file(KEPT), Part::Summary, 0.5, "")
            .unwrap();
        assert_eq!(positions.len(), KEPT);
        assert!(positions.of(&file(0), Part::Summary, "").is_none());
        assert!(positions.of(&file(1), Part::Summary, "").is_some());
    }
}
