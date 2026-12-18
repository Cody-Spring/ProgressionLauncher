use crate::{
    library::{Map, Profile, DLC},
    pack::{Catalog, Pack},
    platform::*,
    presets,
};
use anyhow::{ensure, Context, Result};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    collections::HashSet,
    fs,
    path::{Path, PathBuf},
};

const DECISION: &str = "v1-import.json";
const FILES: [(&str, &str); 6] = [
    ("settings", "settings.json"),
    ("home", "homebrew_packs.json"),
    ("sources", "mod_sources.json"),
    ("pins", "always_enabled.json"),
    ("disabled", "disabled_mods.json"),
    ("moves", "list_moves.json"),
];

fn read<T: serde::de::DeserializeOwned>(path: &Path) -> Result<T> {
    let bytes = fs::read(path).with_context(|| format!("Could not read {}", path.display()))?;
    serde_json::from_slice(&bytes).with_context(|| format!("Invalid data in {}", path.display()))
}

pub fn classic_homebrew(dir: &Path) -> Result<Vec<Pack>> {
    #[derive(Deserialize)]
    struct Classic {
        packs: Vec<Pack>,
    }
    let list: Classic = read(&dir.join("homebrew_packs.json"))?;
    let mut seen = HashSet::new();
    for p in &list.packs {
        ensure!(
            valid_id(&p.id)
                && seen.insert(&p.id)
                && matches!(p.mode.as_str(), "add" | "remove" | "replace")
                && p.items.iter().all(|item| valid_id(&item.id)),
            "Invalid v1 Homebrew pack."
        );
    }
    Ok(list.packs)
}

fn classic_cache(source: &Path) -> Result<Catalog> {
    let mut catalog: Catalog = read(&source.join("collection_cache.json"))?;
    // Homebrew has its own checkbox and is stored separately in v1.
    catalog.home.clear();
    let mut ids = HashSet::new();
    let mut groups = HashSet::new();
    for item in &catalog.items {
        ensure!(
            valid_id(&item.id)
                && ids.insert(&item.id)
                && matches!(item.collection.as_str(), "Core" | "Content" | "Cosmetics"),
            "Invalid v1 collection cache."
        );
        if !item.deleted {
            groups.insert(&item.collection);
        }
    }
    ensure!(groups.len() == 3, "Incomplete v1 collection cache.");
    Ok(catalog)
}

pub fn offer(root: &Path, source: &Path) -> Result<Vec<&'static str>> {
    if root.join(DECISION).try_exists()? {
        return Ok(vec![]);
    }
    let mut keys: Vec<_> = FILES
        .iter()
        .filter_map(|(k, f)| source.join(f).is_file().then_some(*k))
        .collect();
    if !root.join("collections.json").try_exists()? && classic_cache(source).is_ok() {
        keys.push("cache");
    }
    if fs::read_dir(source.join("config-presets"))
        .into_iter()
        .flatten()
        .flatten()
        .any(|folder| {
            let dir = folder.path();
            dir.join("current.zip").is_file()
                || fs::read_dir(dir.join("presets"))
                    .into_iter()
                    .flatten()
                    .flatten()
                    .any(|entry| entry.path().extension().is_some_and(|ext| ext == "zip"))
        })
    {
        keys.push("presets");
    }
    Ok(keys)
}

fn settings(p: &mut Profile, data: &Value) -> Result<()> {
    ensure!(data.is_object(), "Invalid v1 settings.");
    let paths = &mut p.paths;
    let path = |k: &str| PathBuf::from(data[k].as_str().unwrap_or("").trim());
    for (key, target) in [
        ("workshop_path", &mut paths.workshop),
        ("local_mods_path", &mut paths.local),
    ] {
        let dir = path(key);
        if dir.is_absolute() && dir.is_dir() {
            *target = dir;
        }
    }
    let config = path("mods_config_path");
    if config.is_absolute()
        && config.ends_with("ModsConfig.xml")
        && config.parent().is_some_and(Path::is_dir)
    {
        paths.config = config;
    }
    if let Some(file) = steamcmd_in(&path("steamcmd_path")) {
        paths.steamcmd = file;
    }
    let game = path("rimworld_path");
    if game.as_os_str().is_empty() || is_game(&game) {
        paths.game = game;
    }
    paths.normalize();
    let opt = &mut p.options;
    let flag = |k: &str, default| data[k].as_bool().unwrap_or(default);
    opt.cosmetics = flag("exclude_cosmetics", false);
    opt.excluded = data["excluded_dlcs"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .map(str::to_lowercase)
        .filter(|id| DLC.contains(&id.as_str()))
        .collect();
    opt.show_game_filter = flag("show_game_filter", false);
    opt.auto_update = flag("auto_update_on_launch", false);
    opt.fast = flag("fast_subscribe", false);
    opt.workers = data["steamcmd_workers"].as_i64().unwrap_or(4).clamp(1, 8) as usize;
    opt.check_pack = flag("check_pack_on_launch", true);
    opt.confirm_removal = flag("confirm_removal", true);
    opt.configs_side = data["config_layout"] == "panel";
    opt.configs_open = opt.configs_side && flag("config_panel_open", true);
    opt.side = if data["details_side"] == "left" {
        "left"
    } else {
        "right"
    }
    .into();
    opt.panel = data["details_panel"]
        .as_str()
        .filter(|v| matches!(*v, "open" | "closed"))
        .unwrap_or("auto")
        .into();
    Ok(())
}

fn choices(p: &mut Profile, data: &Value, key: &str, mode: &str) -> Result<()> {
    for item in data[key].as_array().context("Missing v1 mod list")? {
        let id = item
            .as_str()
            .map(str::to_owned)
            .unwrap_or_else(|| item.to_string());
        ensure!(
            valid_id(&id)
                || id
                    .strip_prefix("local.")
                    .is_some_and(|s| s.len() == 16 && s.bytes().all(|b| b.is_ascii_hexdigit())),
            "Invalid v1 mod identifier."
        );
        let choice = p.choices.entry(id).or_default();
        if choice.mode.is_empty() {
            choice.mode = mode.into();
        }
    }
    Ok(())
}

// Prepare and validate every selected file before changing the v2 profile.
// On an IO error restore replaced files and remove only newly created files.
fn commit(root: &Path, files: Vec<(PathBuf, PathBuf)>, decision: &Value) -> Result<()> {
    let mut changed = Vec::new();
    let result = (|| -> Result<()> {
        for (from, to) in files {
            let previous = if to.try_exists()? {
                Some(fs::read(&to)?)
            } else {
                None
            };
            atomic(&to, &fs::read(from)?)?;
            changed.push((to, previous));
        }
        atomic(&root.join(DECISION), &serde_json::to_vec(decision)?)
    })();
    if result.is_err() {
        for (to, previous) in changed.into_iter().rev() {
            if let Some(bytes) = previous {
                atomic(&to, &bytes)?;
            } else {
                fs::remove_file(to)?;
            }
        }
    }
    result
}

pub fn apply(root: &Path, source: &Path, args: &Value) -> Result<()> {
    // A boot retry after the import committed must not copy files twice.
    if root.join(DECISION).try_exists()? {
        return Ok(());
    }
    let keys: Vec<String> = serde_json::from_value(args["selected"].clone())?;
    if keys.is_empty() {
        return atomic(&root.join(DECISION), br#"{"selected":[]}"#);
    }
    let selected = |k: &str| keys.iter().any(|s| s == k);
    let profile = root.join("profile.json");
    let mut p: Profile = if profile.try_exists()? {
        read(&profile)?
    } else {
        Profile::default()
    };
    let temp = tempfile::tempdir_in(root)?;
    let mut files = Vec::new();
    if selected("settings") {
        settings(&mut p, &read(&source.join("settings.json"))?)?;
    }
    if selected("sources") {
        #[derive(Deserialize)]
        struct Sources {
            packages: Map<String>,
        }
        let sources: Sources = read(&source.join("mod_sources.json"))?;
        for (pkg, value) in sources.packages {
            ensure!(
                matches!(value.as_str(), "steam" | "local"),
                "Unknown mod source."
            );
            p.package_sources
                .insert(pkg.to_lowercase(), value == "steam");
        }
    }
    for (key, filename, mode) in [
        ("pins", "always_enabled.json", "pinned"),
        ("disabled", "disabled_mods.json", "disabled"),
    ] {
        if selected(key) {
            choices(&mut p, &read(&source.join(filename))?, "item_ids", mode)?;
        }
    }
    if selected("moves") {
        let moves = read(&source.join("list_moves.json"))?;
        for mode in ["active", "inactive"] {
            choices(&mut p, &moves, mode, mode)?;
        }
    }
    let path = root.join("collections.json");
    let import_cache = selected("cache") && !path.try_exists()?;
    if import_cache || selected("home") {
        let mut catalog: Catalog = if import_cache {
            classic_cache(source).context("Could not reuse the cache. Deselect Progression collection cache to download from Steam.")?
        } else {
            read(&path)?
        };
        if selected("home") {
            for pack in classic_homebrew(source)? {
                if !catalog.home.iter().any(|h| h.id == pack.id) {
                    catalog.home.push(pack);
                }
            }
        }
        let staged = temp.path().join("collections.json");
        fs::write(&staged, serde_json::to_vec(&catalog)?)?;
        files.push((staged, path));
    }
    if selected("presets") {
        p.paths.fill_missing();
        files.extend(presets::stage_classic(source, root, temp.path(), &p.paths)?);
    }
    let staged = temp.path().join("profile.json");
    fs::write(&staged, serde_json::to_vec(&p)?)?;
    files.push((staged, profile));
    commit(root, files, &json!({"selected":keys}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn import_can_retry_a_subset_without_overwriting_existing_overrides() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let root = dir.path();
        let source = root.join("v1");
        fs::create_dir_all(source.join("config-presets"))?;
        assert!(offer(root, &source)?.is_empty());
        let profile = root.join("profile.json");
        let original =
            br#"{"choices":{"12":{"mode":"disabled"}},"options":{"missing":"subscribe"}}"#;
        fs::write(&profile, original)?;
        fs::write(
            source.join("always_enabled.json"),
            br#"{"item_ids":[11,"12"]}"#,
        )?;
        fs::write(
            source.join("disabled_mods.json"),
            br#"{"item_ids":["11",13]}"#,
        )?;
        fs::write(
            source.join("list_moves.json"),
            br#"{"active":[13],"inactive":[14]}"#,
        )?;
        fs::write(source.join("settings.json"), b"invalid")?;
        assert!(apply(root, &source, &json!({"selected":["pins","settings"]})).is_err());
        assert_eq!(fs::read(&profile)?, original);
        assert!(!offer(root, &source)?.is_empty());
        apply(
            root,
            &source,
            &json!({"selected":["pins","disabled","moves"]}),
        )?;
        let saved: Profile = read(&profile)?;
        assert_eq!(saved.choices["11"].mode, "pinned");
        assert_eq!(saved.choices["12"].mode, "disabled");
        assert_eq!(saved.choices["13"].mode, "disabled");
        assert_eq!(saved.choices["14"].mode, "inactive");
        assert!(serde_json::to_value(saved.options)?
            .get("missing")
            .is_none());
        assert!(offer(root, &source)?.is_empty());
        Ok(())
    }

    #[test]
    fn ignore_invalid_cache_and_preserve_existing_v2_collections() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let root = dir.path();
        let source = root.join("v1");
        fs::create_dir(&source)?;
        let path = source.join("collection_cache.json");
        for data in [
            "invalid",
            r#"{"items":[{"item_id":"1","collection":"Core"}]}"#,
            r#"{"items":[{"item_id":"1","collection":"Core"},{"item_id":"1","collection":"Content"},{"item_id":"2","collection":"Cosmetics"}]}"#,
        ] {
            fs::write(&path, data)?;
            assert!(offer(root, &source)?.is_empty());
        }
        fs::write(
            &path,
            r#"{"items":[{"item_id":"1","collection":"Core"},{"item_id":"2","collection":"Content"},{"item_id":"3","collection":"Cosmetics"}]}"#,
        )?;
        assert_eq!(offer(root, &source)?, vec!["cache"]);
        let existing = root.join("collections.json");
        fs::write(&existing, b"existing")?;
        assert!(offer(root, &source)?.is_empty());
        apply(root, &source, &json!({"selected":["cache"]}))?;
        assert_eq!(fs::read(existing)?, b"existing");
        Ok(())
    }

    #[test]
    fn skip_is_persistent_and_does_not_create_a_profile() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let root = dir.path();
        let source = root.join("v1");
        fs::create_dir(&source)?;
        fs::write(source.join("settings.json"), b"{}")?;
        assert_eq!(offer(root, &source)?, vec!["settings"]);
        apply(root, &source, &json!({"selected":[]}))?;
        assert!(offer(root, &source)?.is_empty());
        apply(root, &source, &json!({"selected":["settings"]}))?;
        assert!(!root.join("profile.json").exists());
        Ok(())
    }
}
