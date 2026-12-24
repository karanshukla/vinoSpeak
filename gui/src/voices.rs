//! Kokoro's voices: what an id like `af_heart` says about a voice, and which
//! ones the downloaded model holds.

use std::path::Path;

use crate::{german, model_cache};

/// A Kokoro voice. Its id says the rest: `af_heart` is an American English
/// (a) female (f) voice called Heart.
#[derive(Clone, PartialEq)]
pub struct Voice {
    pub id: String,
    pub name: String,
    pub accent: &'static str,
    pub gender: &'static str,
    /// What vinospeak's `--language` takes for it.
    pub language: &'static str,
}

/// Kokoro's language letters, in the order the picker groups them. Japanese
/// (j) and Mandarin (z) are left out: vinospeak has no language for them.
const ACCENTS: &[(char, &str, &str)] = &[
    ('a', "American English", "en-us"),
    ('b', "British English", "en-gb"),
    ('d', "German", "de"),
    ('e', "Spanish", "es"),
    ('f', "French", "fr-fr"),
    ('h', "Hindi", "hi"),
    ('i', "Italian", "it"),
    ('p', "Brazilian Portuguese", "pt-br"),
];

pub fn voice(id: &str) -> Option<Voice> {
    let mut letters = id.chars();
    let (accent, gender) = (letters.next()?, letters.next()?);
    let name = id.get(3..).filter(|_| id.get(2..3) == Some("_"))?;
    let &(_, accent, language) = ACCENTS.iter().find(|(c, _, _)| *c == accent)?;
    let gender = match gender {
        'f' => "female",
        'm' => "male",
        _ => return None,
    };
    let name = name
        .split('_')
        .map(|word| {
            let mut c = word.chars();
            c.next()
                .map_or_else(String::new, |first| first.to_uppercase().chain(c).collect())
        })
        .collect::<Vec<_>>()
        .join(" ");
    Some(Voice {
        id: id.to_owned(),
        name,
        accent,
        gender,
        language,
    })
}

impl Voice {
    /// A German voice is a model of its own, with nothing to mix (pinned by
    /// `voices::tests::a_german_voice_is_never_blended`).
    pub fn blends(&self) -> bool {
        self.language != "de"
    }
}

/// The most a blend's second voice is mixed in, in tenths; the least is 1.
pub const MIX_TENTHS: u8 = 9;

/// `voice` as vinospeak's `--voice` takes it, mixed with `blend`'s voice for
/// that many tenths of it (pinned by `voices::tests::a_blend_is_spelled_in_tenths`).
pub fn spec(voice: &Voice, blend: Option<(&Voice, u8)>) -> String {
    match blend {
        Some((other, tenths))
            if other.id != voice.id
                && voice.blends()
                && other.blends()
                && (1..=MIX_TENTHS).contains(&tenths) =>
        {
            format!("{}({})+{}({tenths})", voice.id, 10 - tenths, other.id)
        }
        _ => voice.id.clone(),
    }
}

/// Kokoro's voices that vinospeak can speak, from the model it downloaded,
/// grouped by accent, women then men, by name.
pub fn voices() -> Vec<Voice> {
    voices_in(model_cache::dir().as_deref())
}

/// The voices in the model under `cache`, or Heart when there's no model yet,
/// and the German ones downloaded beside it (pinned by
/// `voices::tests::a_german_voice_is_offered_once_it_is_downloaded`).
pub fn voices_in(cache: Option<&Path>) -> Vec<Voice> {
    let mut voices: Vec<Voice> = cache
        .and_then(|c| std::fs::read_dir(c.join(model_cache::MODEL_DIR).join("voices")).ok())
        .into_iter()
        .flatten()
        .filter_map(|e| {
            let file = e.ok()?.file_name().into_string().ok()?;
            voice(file.strip_suffix(".bin")?)
        })
        .collect();
    if voices.is_empty() {
        voices.extend(voice("af_heart"));
    }
    let downloaded = |id: &str| cache.is_some_and(|c| german::downloaded(c, id));
    let german = german::VOICES.iter().map(|(id, _)| *id);
    voices.extend(german.filter(|id| downloaded(id)).filter_map(voice));
    let rank = |v: &Voice| ACCENTS.iter().position(|a| a.1 == v.accent);
    voices.sort_by(|a, b| (rank(a), a.gender, &a.name).cmp(&(rank(b), b.gender, &b.name)));
    voices
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn voice_ids_become_names() {
        let v = voice("af_heart").unwrap();
        assert_eq!(
            (v.name.as_str(), v.accent, v.gender, v.language),
            ("Heart", "American English", "female", "en-us")
        );
        let v = voice("bm_george").unwrap();
        assert_eq!(
            (v.accent, v.gender, v.language),
            ("British English", "male", "en-gb")
        );
        assert_eq!(voice("pm_alex").unwrap().language, "pt-br");
        assert_eq!(voice("af_two_words").unwrap().name, "Two Words");
        assert!(voice("jf_alpha").is_none(), "no Japanese in vinospeak");
        assert!(voice("zm_yunxi").is_none(), "no Mandarin in vinospeak");
        assert!(voice("ax_odd").is_none());
        assert!(voice("af").is_none());
    }

    #[test]
    fn a_blend_is_spelled_in_tenths() {
        let (heart, george) = (voice("af_heart").unwrap(), voice("bm_george").unwrap());
        assert_eq!(spec(&heart, None), "af_heart");
        assert_eq!(spec(&heart, Some((&george, 3))), "af_heart(7)+bm_george(3)");
        assert_eq!(spec(&heart, Some((&heart, 3))), "af_heart", "itself");
        assert_eq!(spec(&heart, Some((&george, 0))), "af_heart");
        assert_eq!(spec(&heart, Some((&george, 10))), "af_heart");
    }

    #[test]
    fn a_german_voice_is_never_blended() {
        let (heart, martin) = (voice("af_heart").unwrap(), voice("dm_martin").unwrap());
        assert!(heart.blends() && !martin.blends());
        assert_eq!(spec(&martin, Some((&heart, 3))), "dm_martin");
        assert_eq!(spec(&heart, Some((&martin, 3))), "af_heart");
    }

    #[test]
    fn a_german_voice_is_offered_once_it_is_downloaded() {
        let cache = std::env::temp_dir().join(format!("vinospeak-german-{}", std::process::id()));
        let ids = || -> Vec<String> {
            let found = voices_in(Some(&cache)).into_iter();
            found.map(|v| v.id).collect()
        };
        assert_eq!(ids(), ["af_heart"]);
        let martin = german::dir(&cache, "dm_martin");
        std::fs::create_dir_all(&martin).unwrap();
        std::fs::write(martin.join(".vinospeak-verified"), "").unwrap();
        assert_eq!(ids(), ["af_heart", "dm_martin"]);
        let voices_dir = cache.join(model_cache::MODEL_DIR).join("voices");
        std::fs::create_dir_all(&voices_dir).unwrap();
        for id in ["af_heart", "ef_dora"] {
            std::fs::write(voices_dir.join(format!("{id}.bin")), "").unwrap();
        }
        assert_eq!(ids(), ["af_heart", "dm_martin", "ef_dora"]);
        std::fs::remove_dir_all(&cache).unwrap();
    }
}
