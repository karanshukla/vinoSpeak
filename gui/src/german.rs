//! vinospeak's German voices: each is a model of its own beside Kokoro in the
//! cache, downloaded and deleted through vinospeak. vino_speak/german.py holds
//! the same rules; tests/fixtures/shared_with_window.json is the table both
//! are tested against.

use std::path::{Path, PathBuf};

use anyhow::Result;

use crate::translation::run;

const DIR_PREFIX: &str = "kokoro-82m-german-";
/// Written by vinospeak once every file has matched its pin.
const VERIFIED: &str = ".vinospeak-verified";

/// Each voice and the size of its download (german.py's `download_bytes()`).
pub const VOICES: &[(&str, u64)] = &[("df_victoria", 165_659_631), ("dm_martin", 165_659_631)];

pub fn dir(cache: &Path, voice: &str) -> PathBuf {
    let name = voice.split_once('_').map_or(voice, |(_, name)| name);
    cache.join(format!("{DIR_PREFIX}{name}"))
}

/// Whether vinospeak finished downloading and checking it (pinned by
/// `german::tests::only_a_checked_download_counts`).
pub fn downloaded(cache: &Path, voice: &str) -> bool {
    dir(cache, voice).join(VERIFIED).is_file()
}

/// `vinospeak --download-voice`: what it said, or why it failed.
pub fn download(vinospeak: &Path, voice: &str) -> Result<String> {
    run(vinospeak, &["--download-voice", voice])
}

/// `vinospeak --delete-voice`.
pub fn delete(vinospeak: &Path, voice: &str) -> Result<String> {
    run(vinospeak, &["--delete-voice", voice])
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_voices_folders_and_sizes_are_the_ones_vinospeak_has() {
        let table =
            Path::new(env!("CARGO_MANIFEST_DIR")).join("../tests/fixtures/shared_with_window.json");
        let shared: serde_json::Value =
            serde_json::from_str(&std::fs::read_to_string(table).unwrap()).unwrap();
        let german = &shared["german"];
        assert_eq!(german["dir_prefix"], DIR_PREFIX);
        assert_eq!(german["stamp"], VERIFIED);
        let theirs = german["download_bytes"].as_object().unwrap();
        assert_eq!(theirs.len(), VOICES.len());
        for (voice, bytes) in VOICES {
            assert_eq!(theirs[*voice], *bytes, "{voice}");
        }
    }

    #[test]
    fn only_a_checked_download_counts() {
        let cache = std::env::temp_dir().join(format!("vinospeak-de-{}", std::process::id()));
        let martin = dir(&cache, "dm_martin");
        assert_eq!(martin, cache.join("kokoro-82m-german-martin"));
        std::fs::create_dir_all(&martin).unwrap();
        assert!(!downloaded(&cache, "dm_martin"));
        std::fs::write(martin.join(VERIFIED), "").unwrap();
        assert!(downloaded(&cache, "dm_martin"));
        std::fs::remove_dir_all(&cache).unwrap();
    }
}
