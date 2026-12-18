use crate::{library::*, platform::*};
use anyhow::{bail, ensure, Context, Result};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{
    collections::BTreeSet,
    fs,
    io::{Cursor, Read, Write},
    path::{Path, PathBuf},
};
use xmltree::{Element, XMLNode};
type Files = Map<Vec<u8>>;
const STOCK: &str = "Ferny’s Configs";
const CURRENT: &str = "Current Configs";
fn managed(key: &str) -> bool {
    if key.contains(['\\', ':']) || key.split('/').any(|s| s.starts_with('.') || s.is_empty()) {
        return false;
    }
    if let Some((sub, file)) = key.split_once('/') {
        return !file.contains('/')
            && ((matches!(sub, "RimHUD" | "ModFeatures") && file.ends_with(".xml"))
                || (sub == "ModFeatures" && file.ends_with(".json")));
    }
    matches!(
        key,
        "CameraPlusDefaultRules.xml" | "ModSettingsFrameworkMod_Settings.xml"
    ) || (key.starts_with("Mod_") && key.ends_with(".xml"))
}
fn read(root: &Path) -> Result<Files> {
    let mut out = Files::new();
    for path in [
        root.to_owned(),
        root.join("RimHUD"),
        root.join("ModFeatures"),
    ] {
        safe_dir(&path)?;
        if !path.try_exists()? {
            continue;
        }
        for item in fs::read_dir(&path)? {
            let item = item?;
            let name = item
                .path()
                .strip_prefix(root)?
                .to_string_lossy()
                .replace('\\', "/");
            if managed(&name) {
                ensure!(
                    item.file_type()?.is_file(),
                    "Linked setting {name} cannot be changed safely."
                );
                out.insert(name, fs::read(item.path())?);
            }
        }
    }
    Ok(out)
}
#[derive(Clone, Default, Serialize, Deserialize)]
#[serde(default)]
struct Snapshot {
    name: String,
    identity: [String; 2],
    marker: String,
    stamp: u128,
    confirmed: bool,
    #[serde(skip)]
    files: Files,
    #[serde(skip)]
    baseline: Files,
}
impl Snapshot {
    fn save(&self, path: &Path, full: bool) -> Result<()> {
        let mut zip = zip::ZipWriter::new(Cursor::new(Vec::new()));
        let opt = zip::write::SimpleFileOptions::default();
        zip.start_file("profile.json", opt)?;
        zip.write_all(&serde_json::to_vec(self)?)?;
        for (prefix, files) in [("files", &self.files), ("baseline", &self.baseline)] {
            if !full && prefix == "files" {
                continue;
            }
            for (name, data) in files {
                ensure!(managed(name), "Invalid setting name");
                zip.start_file(format!("{prefix}/{name}"), opt)?;
                zip.write_all(data)?;
            }
        }
        atomic(path, &zip.finish()?.into_inner())
    }
    // We always write profile.json first. Listing presets should never unpack
    // hundreds of mod XML files or even index the rest of each archive.
    fn metadata(path: &Path) -> Result<Self> {
        let mut file = std::io::BufReader::new(fs::File::open(path)?);
        let entry =
            zip::read::read_zipfile_from_stream(&mut file)?.context("Empty preset archive")?;
        ensure!(entry.name() == "profile.json", "Missing preset profile.");
        Ok(serde_json::from_reader(entry.take(1 << 20))?)
    }
    fn load(path: &Path) -> Result<Self> {
        let mut z = zip::ZipArchive::new(fs::File::open(path)?)?;
        let mut s: Self = serde_json::from_reader(z.by_name("profile.json")?)?;
        for i in 0..z.len() {
            let mut f = z.by_index(i)?;
            if f.name() == "profile.json" {
                continue;
            }
            let entry = f.name().to_owned();
            let (kind, name) = entry.split_once('/').context("Bad preset entry")?;
            ensure!(
                managed(name) && matches!(kind, "files" | "baseline"),
                "Unsafe preset entry."
            );
            let name = name.to_owned();
            let mut bytes = vec![];
            f.read_to_end(&mut bytes)?;
            let table = if kind == "files" {
                &mut s.files
            } else {
                &mut s.baseline
            };
            table.insert(name, bytes);
        }
        Ok(s)
    }
}
// v1 keys preset folders by the resolved, OS-normalized Config path.
// v2 uses the selected path verbatim. Never install a preset into the live
// game directory during migration: the active one already lives there.
fn classic_key(dir: &Path) -> Result<String> {
    let absolute = dir.canonicalize()?;
    let path = absolute.to_string_lossy();
    #[cfg(windows)]
    let path = if let Some(share) = path.strip_prefix(r"\\?\UNC\") {
        format!(r"\\{share}").to_lowercase()
    } else {
        path.strip_prefix(r"\\?\").unwrap_or(&path).to_lowercase()
    };
    Ok(hash(path.as_bytes())[..24].to_string())
}

#[derive(Deserialize)]
struct ClassicMeta {
    name: String,
    #[serde(default)]
    played_id: Vec<String>,
    #[serde(default)]
    pending_id: Vec<String>,
    #[serde(default)]
    marker: String,
    #[serde(default)]
    stamp: u128,
}

fn convert_classic(path: &Path) -> Result<Snapshot> {
    let mut zip = zip::ZipArchive::new(fs::File::open(path)?)?;
    let meta: ClassicMeta = serde_json::from_reader(zip.by_name("profile.json")?.take(1 << 20))?;
    ensure!(
        !meta.name.trim().is_empty() && !meta.name.chars().any(char::is_control),
        "Invalid v1 preset name."
    );
    ensure!(
        meta.marker.is_empty() || managed(&meta.marker),
        "Invalid v1 preset marker."
    );
    let pending = !meta.pending_id.is_empty();
    let baseline = if pending { "pending" } else { "played" };
    let identity = if pending {
        meta.pending_id
    } else {
        meta.played_id
    };
    let mut result = Snapshot {
        name: meta.name,
        marker: meta.marker,
        stamp: meta.stamp,
        confirmed: !pending && !identity.is_empty(),
        identity: if identity.is_empty() {
            Default::default()
        } else {
            identity
                .try_into()
                .map_err(|_| anyhow::anyhow!("Invalid v1 preset version."))?
        },
        ..Default::default()
    };
    let mut seen = BTreeSet::new();
    for i in 0..zip.len() {
        let mut entry = zip.by_index(i)?;
        let key = entry.name().to_string();
        ensure!(
            seen.insert(key.to_lowercase()),
            "Duplicate entry in v1 preset."
        );
        if key == "profile.json" {
            continue;
        }
        let (group, name) = key.split_once('/').context("Invalid v1 preset entry.")?;
        ensure!(
            matches!(group, "files" | "played" | "pending") && managed(name),
            "Unsafe v1 preset entry."
        );
        let table = if group == "files" {
            &mut result.files
        } else if group == baseline {
            &mut result.baseline
        } else {
            continue;
        };
        entry.read_to_end(table.entry(name.to_string()).or_default())?;
    }
    Ok(result)
}

pub fn stage_classic(
    source: &Path,
    root: &Path,
    temp: &Path,
    paths: &Paths,
) -> Result<Vec<(PathBuf, PathBuf)>> {
    let dir = paths.config_dir()?;
    let old = source.join("config-presets").join(classic_key(dir)?);
    ensure!(old.try_exists()?,"No v1 presets for this Config folder. Check your file locations or deselect config presets.");
    let base = Store::base(root, dir);
    let current = base.join("current.zip");
    let mut staged = vec![];
    let from = old.join("current.zip");
    let active = if current.try_exists()? {
        Snapshot::metadata(&current)?.name
    } else if from.try_exists()? {
        let s = convert_classic(&from)?;
        let tmp = temp.join("current.zip");
        s.save(&tmp, false)?;
        staged.push((tmp, current));
        s.name
    } else {
        CURRENT.into()
    };
    let incoming = old.join("presets");
    if incoming.is_dir() {
        for item in fs::read_dir(incoming)? {
            let item = item?;
            if !item.file_type()?.is_file() || item.path().extension().is_none_or(|x| x != "zip") {
                continue;
            }
            let s = convert_classic(&item.path()).context("Cannot convert a saved v1 preset.")?;
            if s.name == STOCK || s.name.to_lowercase() == active.to_lowercase() {
                continue;
            }
            let file = format!("{}.zip", &hash(s.name.to_lowercase())[..24]);
            let target = base.join("presets").join(&file);
            if target.try_exists()? {
                continue;
            }
            let tmp = temp.join(&file);
            ensure!(!tmp.try_exists()?, "Duplicate preset name in v1.");
            s.save(&tmp, true)?;
            staged.push((tmp, target));
        }
    }
    Ok(staged)
}

fn write_files(dir: &Path, from: &Files, to: &Files) -> Result<()> {
    safe_dir(dir)?;
    for (key, data) in to {
        if from.get(key) == Some(data) {
            continue;
        }
        ensure!(managed(key), "Unexpected settings path.");
        let target = dir.join(key);
        safe_dir(target.parent().unwrap())?;
        atomic(&target, data)?;
    }
    for name in from.keys().filter(|k| !to.contains_key(*k)) {
        ensure!(managed(name), "Invalid managed file");
        let target = dir.join(name);
        safe_dir(target.parent().unwrap())?;
        if target.try_exists()? {
            fs::remove_file(target)?;
        }
    }
    Ok(())
}
fn modified(dir: &Path, name: &str) -> u128 {
    if !managed(name) {
        return 0;
    }
    dir.join(name)
        .metadata()
        .and_then(|m| m.modified())
        .ok()
        .and_then(|d| d.duration_since(std::time::UNIX_EPOCH).ok())
        .map_or(0, |d| d.as_nanos())
}
struct Store {
    dir: PathBuf,
    base: PathBuf,
    live: Snapshot,
}
impl Store {
    fn paths(p: &Paths) -> Result<(PathBuf, PathBuf)> {
        let dir = p.config_dir()?.to_owned();
        let base = Self::base(&launcher_data(), &dir);
        Ok((dir, base))
    }
    fn base(root: &Path, dir: &Path) -> PathBuf {
        root.join("config-presets")
            .join(&hash(dir.to_string_lossy().as_bytes())[..24])
    }
    fn new(p: &Paths) -> Result<Self> {
        let (dir, base) = Self::paths(p)?;
        Self::open(dir, base)
    }
    fn browse(p: &Paths) -> Result<Value> {
        let (dir, base) = Self::paths(p)?;
        let index = base.join("current.zip");
        let live = if index.try_exists()? {
            Snapshot::metadata(&index)?
        } else {
            Snapshot {
                name: CURRENT.into(),
                ..Default::default()
            }
        };
        Self { dir, base, live }.list()
    }
    fn read_live(dir: PathBuf, base: PathBuf) -> Result<Self> {
        let index = base.join("current.zip");
        let mut live = if index.try_exists()? {
            Snapshot::load(&index)?
        } else {
            Snapshot {
                name: CURRENT.into(),
                ..Default::default()
            }
        };
        live.files = read(&dir)?;
        Ok(Self { dir, base, live })
    }
    fn open(dir: PathBuf, base: PathBuf) -> Result<Self> {
        let Self {
            dir,
            base,
            mut live,
        } = Self::read_live(dir, base)?;
        if !live.confirmed
            && managed(&live.marker)
            && modified(&dir, &live.marker) != live.stamp
            && matching(&live)
        {
            live.confirmed = true;
            live.save(&base.join("current.zip"), false)?;
        }
        Ok(Self { dir, base, live })
    }
    fn index(&self, name: &str) -> PathBuf {
        self.base
            .join("presets")
            .join(format!("{}.zip", &hash(name.to_lowercase())[..24]))
    }
    fn archives(&self, folder: &str) -> Result<Vec<PathBuf>> {
        let mut paths = vec![];
        let dir = self.base.join(folder);
        if dir.is_dir() {
            for f in fs::read_dir(dir)? {
                let f = f?;
                if f.file_type()?.is_file() && f.path().extension().is_some_and(|v| v == "zip") {
                    paths.push(f.path());
                }
            }
        }
        paths.sort();
        paths.reverse();
        Ok(paths)
    }
    fn list(&self) -> Result<Value> {
        let mut names = BTreeSet::from([self.live.name.clone(), STOCK.into()]);
        let mut metadata = Map::new();
        metadata.insert(
            self.live.name.clone(),
            json!({"version":self.live.identity[1]}),
        );
        for path in self.archives("presets")? {
            let preset = Snapshot::metadata(&path)?;
            if names.insert(preset.name.clone()) {
                let saved = path.metadata()?.modified().ok().map(|time| {
                    chrono::DateTime::<chrono::Local>::from(time)
                        .format("%Y-%m-%d  %H:%M")
                        .to_string()
                });
                metadata.insert(
                    preset.name,
                    json!({"version":preset.identity[1],"saved":saved}),
                );
            }
        }
        let backups: Vec<_> = self
            .archives("backups")?
            .iter()
            .map(|p| p.file_name().unwrap().to_string_lossy().into_owned())
            .collect();
        Ok(
            json!({"active":self.live.name,"names":names,"metadata":metadata,"backups":backups,"version":self.live.identity[1],"confirmed":self.live.confirmed}),
        )
    }
    fn named(&self, name: &str) -> Result<Snapshot> {
        if name == self.live.name {
            return Ok(self.live.clone());
        }
        Snapshot::load(&self.index(name)).context("Unknown preset. Refresh Manage Configs.")
    }
    fn backup(&self, s: &Snapshot, reason: &str) -> Result<()> {
        s.save(
            &self
                .base
                .join("backups")
                .join(format!("{} - {reason}.zip", stamp())),
            true,
        )?;
        for old in self.archives("backups")?.into_iter().skip(5) {
            fs::remove_file(old)?;
        }
        Ok(())
    }
    fn validate(&self, name: &str) -> Result<()> {
        ensure!(
            !name.is_empty() && name.chars().count() <= 50 && !name.chars().any(char::is_control),
            "Use a preset name of 1–50 characters."
        );
        ensure!(
            name.replace('\'', "’").to_lowercase() != STOCK.to_lowercase()
                && self.live.name.to_lowercase() != name.to_lowercase()
                && !self.index(name).exists(),
            "That preset name is already taken."
        );
        Ok(())
    }
    fn commit(&self, mut next: Snapshot, reason: &str) -> Result<()> {
        ensure_idle()?;
        ensure!(
            read(&self.dir)? == self.live.files,
            "Settings changed while you reviewed them. Review again."
        );
        self.backup(&self.live, reason)?;
        if self.live.name != STOCK {
            self.live.save(&self.index(&self.live.name), true)?;
        }
        let write = (|| -> Result<()> {
            write_files(&self.dir, &self.live.files, &next.files)?;
            ensure!(
                read(&self.dir)? == next.files,
                "Settings verification failed."
            );
            next.stamp = modified(&self.dir, &next.marker);
            next.save(&self.base.join("current.zip"), false)
        })();
        if let Err(e) = write {
            write_files(&self.dir, &read(&self.dir)?, &self.live.files)
                .context("Rollback failed. Restore the latest backup.")?;
            return Err(e);
        }
        Ok(())
    }
}
fn xml(e: &Element) -> Result<Vec<u8>> {
    let mut out = vec![];
    e.write_with_config(&mut out, xmltree::EmitterConfig::new().perform_indent(true))?;
    Ok(out)
}
fn field(e: &Element, name: &str) -> String {
    e.get_child(name)
        .and_then(|n| n.get_text())
        .unwrap_or_default()
        .trim()
        .into()
}
fn text(tag: &str, value: &str) -> XMLNode {
    let mut e = Element::new(tag);
    e.children.push(XMLNode::Text(value.into()));
    XMLNode::Element(e)
}
fn registry(data: Option<&Vec<u8>>) -> Result<(Element, Vec<String>)> {
    let template=br#"<SettingsBlock><ModSettings Class="ModlistConfigurator.Settings"><StoredPresets><keys/><values/></StoredPresets></ModSettings></SettingsBlock>"#;
    let root = Element::parse(data.map_or(template.as_slice(), Vec::as_slice))?;
    let settings = root
        .get_child("ModSettings")
        .context("Unreadable Auto Mod Config registry")?;
    ensure!(
        settings
            .attributes
            .get("Class")
            .is_some_and(|v| v == "ModlistConfigurator.Settings"),
        "Unrecognized Auto Mod Config settings."
    );
    let store = settings
        .get_child("StoredPresets")
        .context("Missing preset history")?;
    let keys: Vec<_> = store
        .get_child("keys")
        .context("Missing preset keys")?
        .children
        .iter()
        .filter_map(XMLNode::as_element)
        .map(|e| e.get_text().unwrap_or_default().into_owned())
        .collect();
    ensure!(
        keys.len()
            == store
                .get_child("values")
                .context("Missing preset values")?
                .children
                .iter()
                .filter_map(XMLNode::as_element)
                .count()
            && keys.iter().collect::<BTreeSet<_>>().len() == keys.len(),
        "Damaged Auto Mod Config history."
    );
    Ok((root, keys))
}
fn matching(s: &Snapshot) -> bool {
    let Ok((root, keys)) = registry(s.files.get(&s.marker)) else {
        return false;
    };
    let Some(i) = keys.iter().position(|k| k == &s.identity[0]) else {
        return false;
    };
    root.get_child("ModSettings")
        .unwrap()
        .get_child("StoredPresets")
        .unwrap()
        .get_child("values")
        .unwrap()
        .children
        .iter()
        .filter_map(XMLNode::as_element)
        .nth(i)
        .is_some_and(|n| field(n, "Version") == s.identity[1])
}
fn record(s: &mut Snapshot) -> Result<()> {
    if s.marker.is_empty() {
        return Ok(());
    }
    let (mut root, keys) = registry(s.files.get(&s.marker))?;
    let stored = root
        .get_mut_child("ModSettings")
        .unwrap()
        .get_mut_child("StoredPresets")
        .unwrap();
    let mut entry = Element::new("li");
    entry.children.extend([
        text("Name", &s.identity[0]),
        text("Version", &s.identity[1]),
    ]);
    let mut configs = Element::new("Configs");
    for (name, raw) in &s.baseline {
        if let Some((id, _)) = name.strip_prefix("Mod_").and_then(|v| v.rsplit_once('_')) {
            let mut item = Element::new("li");
            let body = std::str::from_utf8(raw)?
                .trim_start_matches('\u{feff}')
                .trim_start();
            item.children.extend([
                text("ModId", id),
                text(
                    "Settings",
                    if body.starts_with("<?xml") {
                        body.split_once("?>")
                            .context("Invalid XML header")?
                            .1
                            .trim()
                    } else {
                        body
                    },
                ),
            ]);
            configs.children.push(XMLNode::Element(item));
        }
    }
    entry.children.push(XMLNode::Element(configs));
    if let Some(i) = keys.iter().position(|k| k == &s.identity[0]) {
        *stored
            .get_mut_child("values")
            .unwrap()
            .children
            .iter_mut()
            .filter_map(XMLNode::as_mut_element)
            .nth(i)
            .unwrap() = entry;
    } else {
        stored
            .get_mut_child("keys")
            .unwrap()
            .children
            .push(text("li", &s.identity[0]));
        stored
            .get_mut_child("values")
            .unwrap()
            .children
            .push(XMLNode::Element(entry));
    }
    s.files.insert(s.marker.clone(), xml(&root)?);
    Ok(())
}

fn published(b: &Board, stock: bool) -> Result<Snapshot> {
    let locate = |id: &str| b.iter().find(|r| r.installed && r.meta.package == id);
    let folder = &locate("ferny.modconfigs")
        .context("Install Ferny’s Mod Configs first.")?
        .meta
        .path;
    let doc = Element::parse(fs::File::open(folder.join("Defs/Preset.xml"))?)?;
    let def = doc
        .get_child("ModlistConfigurator.ModlistPresetDef")
        .context("Invalid preset definition.")?;
    let identity = [field(def, "defName"), field(def, "version")];
    ensure!(
        identity.iter().all(|s| !s.is_empty()) && !field(def, "presetLabel").is_empty(),
        "Incomplete Ferny preset."
    );
    let marker = locate("garethp.modlistconfigurator")
        .and_then(|m| m.meta.path.file_name())
        .map_or_else(String::new, |n| {
            format!("Mod_{}_ModlistConfigurator.xml", n.to_string_lossy())
        });
    ensure!(
        marker.is_empty() || managed(&marker),
        "Invalid Auto Mod Config filename."
    );
    let mut baseline = read(&folder.join("Settings"))?;
    if !stock {
        baseline.retain(|key, _| {
            key.contains('/') || key.starts_with("Mod_") && key.matches('_').count() >= 2
        });
    }
    ensure!(
        !baseline.is_empty()
            && !baseline
                .keys()
                .any(|k| k.ends_with("_ModlistConfigurator.xml")),
        "Incomplete Ferny settings."
    );
    for (key, raw) in &baseline {
        if key.ends_with(".json") {
            serde_json::from_slice::<Value>(raw)?;
        } else {
            Element::parse(raw.as_slice()).with_context(|| format!("Invalid {key}"))?;
        }
    }
    Ok(Snapshot {
        identity,
        marker,
        baseline,
        name: STOCK.into(),
        ..Default::default()
    })
}
fn stock(store: &Store, b: &Board) -> Result<Snapshot> {
    let mut s = published(b, true)?;
    s.files = store.live.files.clone();
    if store.live.name == STOCK {
        for (k, v) in &store.live.baseline {
            if !s.baseline.contains_key(k) && s.files.get(k) == Some(v) {
                s.files.remove(k);
            }
        }
    }
    s.files.extend(s.baseline.clone());
    if s.identity != store.live.identity || s.baseline != store.live.baseline || !matching(&s) {
        record(&mut s)?;
    }
    Ok(s)
}
pub fn before_launch(p: &Paths, b: &Board) -> Result<Option<Value>> {
    let store = Store::new(p)?;
    if store.live.name == STOCK {
        let next = stock(&store, b)?;
        if next.files != store.live.files
            || next.identity != store.live.identity
            || next.baseline != store.live.baseline
        {
            store.commit(next, "Ferny defaults")?;
        }
    } else if ["ferny.modconfigs", "garethp.modlistconfigurator"]
        .iter()
        .all(|id| b.active.iter().any(|m| m.meta.package == *id))
    {
        let next = published(b, false)?;
        if store.live.identity != next.identity
            || store.live.baseline != next.baseline
            || !matching(&store.live)
        {
            return Ok(Some(review(
                &store,
                b,
                &store.live.name,
                false,
                None,
                "",
                None,
            )?));
        }
    }
    Ok(None)
}

pub fn config_mod(file: &str) -> (&str, &str) {
    if let Some(stem) = file
        .strip_prefix("Mod_")
        .and_then(|s| s.strip_suffix(".xml"))
    {
        if let Some((id, handle)) = stem.split_once('_') {
            if !id.is_empty() && !handle.is_empty() {
                if id.bytes().all(|b| b.is_ascii_digit()) {
                    return (id, handle);
                }
                return stem.rsplit_once('_').unwrap_or((id, handle));
            }
        }
    }
    (
        file.split_once('/').map_or(file, |(folder, _)| folder),
        file,
    )
}

// Read only. The picker opens from ZIP metadata first, and this work runs
// outside the launcher lock. Applying a review still rechecks the full signature.
pub fn compare(p: &Paths, b: &Board) -> Result<Value> {
    let (dir, base) = Store::paths(p)?;
    let store = Store::read_live(dir, base)?;
    let plan = review(&store, b, &store.live.name, true, None, "", None)?;
    let changes = plan["changes"].as_array().context("Missing comparison")?;
    let files: BTreeSet<_> = changes.iter().filter_map(|v| v["file"].as_str()).collect();
    let mods: BTreeSet<_> = files.iter().map(|file| config_mod(file).0).collect();
    Ok(
        json!({"version":plan["version"], "count":changes.len(), "files":files.len(), "mods":mods.len()}),
    )
}

pub fn action(p: &Paths, b: &Board, args: &Value) -> Result<Value> {
    let op = args["op"].as_str().unwrap_or("list");
    if op == "list" || op == "folder" {
        if op == "folder" {
            let dir = Store::paths(p)?.1.join("backups");
            fs::create_dir_all(&dir)?;
            open::that(dir)?;
        }
        return Store::browse(p);
    }
    let store = Store::new(p)?;
    let name = args["name"]
        .as_str()
        .filter(|s| !s.is_empty())
        .unwrap_or(&store.live.name);
    let label = args["label"].as_str().unwrap_or("").trim();
    match op {
        "backup" => store.backup(&store.named(name)?, "Manual")?,
        "new" | "duplicate" | "rename" => {
            store.validate(label)?;
            ensure!(
                op != "rename" || name != STOCK,
                "Cannot rename the built-in preset."
            );
            let mut next = store.named(if op == "new" { &store.live.name } else { name })?;
            next.name = label.into();
            if op == "new" || op == "rename" && name == store.live.name {
                store.commit(next, "Switch")?;
            } else {
                next.save(&store.index(label), true)?;
            }
            if op == "rename" && store.index(name).exists() {
                fs::remove_file(store.index(name))?;
            }
        }
        "switch" => {
            let next = if name == STOCK {
                stock(&store, b)?
            } else {
                store.named(name)?
            };
            store.commit(next, "Switch")?;
        }
        "delete" => {
            ensure!(
                name != store.live.name && name != STOCK,
                "Only inactive personal presets can be deleted."
            );
            let target = store.named(name)?;
            ensure!(target.name == name, "Preset changed.");
            store.backup(&target, "Delete")?;
            fs::remove_file(store.index(name))?;
        }
        "restore" => {
            ensure!(
                store.live.name != STOCK,
                "Switch to a personal preset first."
            );
            let path = store
                .archives("backups")?
                .into_iter()
                .find(|f| f.file_name().is_some_and(|s| s == name))
                .context("Unknown backup")?;
            let mut next = Snapshot::load(&path)?;
            next.name = store.live.name.clone();
            store.commit(next, "Restore")?;
        }
        "review" | "reconcile" => {
            return review(
                &store,
                b,
                name,
                op == "reconcile",
                args.get("selected"),
                label,
                args.get("token"),
            )
        }
        _ => bail!("Unknown preset action"),
    }
    Store::browse(p)
}
fn tree(e: &Element) -> Value {
    let mut v = json!({});
    // Choice indices must be identical when the review is rebuilt on Apply.
    for (k, val) in e
        .attributes
        .iter()
        .collect::<std::collections::BTreeMap<_, _>>()
    {
        v[format!("@{k}")] = json!(val);
    }
    let nodes: Vec<_> = e.children.iter().filter_map(XMLNode::as_element).collect();
    if nodes.is_empty() {
        v["#"] = json!(e.get_text().unwrap_or_default());
        return v;
    }
    if nodes.len() == 2
        && nodes[0].name == "keys"
        && nodes[1].name == "values"
        && nodes.iter().all(|n| n.attributes.is_empty())
    {
        let keys: Vec<_> = nodes[0]
            .children
            .iter()
            .filter_map(XMLNode::as_element)
            .collect();
        let values: Vec<_> = nodes[1]
            .children
            .iter()
            .filter_map(XMLNode::as_element)
            .collect();
        if keys.len() == values.len()
            && keys.iter().all(|e| {
                e.name == "li"
                    && e.get_text().is_some()
                    && e.attributes.is_empty()
                    && e.children.len() == 1
            })
            && values.iter().all(|e| e.name == "li")
            && keys
                .iter()
                .map(|k| k.get_text().unwrap())
                .collect::<BTreeSet<_>>()
                .len()
                == keys.len()
        {
            v["$pairs"] = json!({});
            for (key, value) in keys.iter().zip(values) {
                v["$pairs"][key.get_text().unwrap().as_ref()] = tree(value);
            }
            return v;
        }
    }
    if nodes.iter().all(|n| n.name == "li") {
        for field_name in ["key", "id", "def"] {
            let ids: Vec<_> = nodes.iter().map(|e| field(e, field_name)).collect();
            if !ids.iter().any(String::is_empty)
                && ids.iter().collect::<BTreeSet<_>>().len() == ids.len()
            {
                for (key, node) in ids.iter().zip(&nodes) {
                    v["$items"][key] = tree(node);
                }
                return v;
            }
        }
    }
    if nodes.iter().any(|e| e.name == "li")
        || nodes.iter().map(|e| &e.name).collect::<BTreeSet<_>>().len() != nodes.len()
    {
        v["$list"] = json!(nodes
            .iter()
            .map(|n| json!([n.name, tree(n)]))
            .collect::<Vec<_>>());
    } else {
        for node in nodes {
            v[&node.name] = tree(node);
        }
    }
    v
}
fn element(name: &str, v: &Value) -> Result<Element> {
    let mut e = Element::new(name);
    for (k, child) in v.as_object().context("Invalid XML setting")? {
        match k.as_str() {
            "#" => e
                .children
                .push(XMLNode::Text(child.as_str().unwrap_or("").to_owned())),
            "$pairs" => {
                let (mut keys, mut vals) = (Element::new("keys"), Element::new("values"));
                for (name, value) in child.as_object().context("Invalid dictionary")? {
                    keys.children.push(text("li", name));
                    vals.children.push(XMLNode::Element(element("li", value)?));
                }
                e.children
                    .extend([XMLNode::Element(keys), XMLNode::Element(vals)]);
            }
            "$items" => {
                for val in child.as_object().context("Invalid list")?.values() {
                    e.children.push(XMLNode::Element(element("li", val)?));
                }
            }
            "$list" => {
                for val in child.as_array().context("Invalid list")? {
                    e.children.push(XMLNode::Element(element(
                        val[0].as_str().context("Bad name")?,
                        &val[1],
                    )?));
                }
            }
            _ if k.starts_with('@') => {
                e.attributes
                    .insert(k[1..].into(), child.as_str().unwrap_or("").to_owned());
            }
            _ => e.children.push(XMLNode::Element(element(k, child)?)),
        }
    }
    Ok(e)
}
fn decode(file: &str, bytes: &[u8]) -> Result<Value> {
    if file.ends_with(".json") {
        return Ok(serde_json::from_slice(bytes)?);
    }
    ensure!(
        !String::from_utf8_lossy(bytes).contains("<!DOCTYPE"),
        "Unexpected XML document type."
    );
    let root = Element::parse(bytes)?;
    Ok(json!({(root.name.clone()):tree(&root)}))
}
#[derive(Default)]
struct Review {
    file: String,
    changes: Vec<Value>,
    selected: BTreeSet<usize>,
    shared: bool,
    known: bool,
}
impl Review {
    fn merge(
        &mut self,
        path: String,
        old: Option<&Value>,
        mine: Option<&Value>,
        new: Option<&Value>,
    ) -> Option<Value> {
        if mine == new
            || self.shared && (mine.is_none() || new.is_none())
            || self.known && !self.shared && old == new
        {
            return mine.cloned();
        }
        if let (Some(Value::Object(a)), Some(Value::Object(b))) = (mine, new) {
            if (!self.file.ends_with(".xml") || !path.is_empty() || a.keys().eq(b.keys()))
                && (!a.contains_key("#") && !b.contains_key("#")
                    || a.contains_key("#") && b.contains_key("#"))
            {
                let mut out = a.clone();
                for k in a.keys().chain(b.keys().filter(|k| !a.contains_key(*k))) {
                    let key = if path.is_empty() {
                        k.clone()
                    } else if k == "#" {
                        path.clone()
                    } else {
                        format!("{path} / {k}")
                    };
                    if let Some(v) = self.merge(key, old.and_then(|v| v.get(k)), a.get(k), b.get(k))
                    {
                        out.insert(k.clone(), v);
                    } else {
                        out.shift_remove(k);
                    }
                }
                return Some(Value::Object(out));
            }
        }
        if self.shared && path.is_empty() {
            return mine.cloned();
        }
        let conflict = !self.shared && mine.is_some() && (!self.known || mine != old);
        // Keep XML branches structured so the UI can compare their leaves
        // without interpreting literal setting text as serialized XML.
        let show = |v: Option<&Value>| match v {
            None => Value::Null,
            Some(value) if self.file.ends_with(".xml") || value.is_string() => value.clone(),
            Some(value) => Value::String(value.to_string()),
        };
        let i = self.changes.len();
        self.changes.push(json!({
            "id": i, "file": self.file, "key": path,
            "mine": show(mine), "new": show(new), "old": show(old),
            "risk": if !conflict { "" } else if self.known { "Conflict" } else { "Unknown" },
            "useNew": !self.shared && !conflict
        }));
        if self.selected.contains(&i) {
            new.cloned()
        } else {
            mine.cloned()
        }
    }
}
fn review(
    store: &Store,
    b: &Board,
    name: &str,
    shared: bool,
    selected: Option<&Value>,
    label: &str,
    token: Option<&Value>,
) -> Result<Value> {
    let mut s = store.named(name)?;
    let stock = published(b, shared)?;
    ensure!(
        shared || !stock.marker.is_empty() && name == store.live.name,
        "Activate Ferny’s Configs and Auto Mod Config before updating."
    );
    let signature = hash(serde_json::to_vec(&(
        &s.name,
        &s.files,
        &s.baseline,
        &s.identity,
        &stock.identity,
        &stock.baseline,
        shared,
        s.confirmed,
    ))?);
    let mut review = Review {
        shared,
        known: s.confirmed,
        ..Default::default()
    };
    if let Some(v) = selected {
        ensure!(
            token.and_then(Value::as_str) == Some(signature.as_str()),
            "These settings changed. Review them again."
        );
        review.selected = serde_json::from_value(v.clone())?;
    }
    for (file, raw) in &stock.baseline {
        if shared && !s.files.contains_key(file) {
            continue;
        }
        review.file = file.clone();
        let old = s.baseline.get(file).map(|v| decode(file, v)).transpose()?;
        let mine = s.files.get(file).map(|v| decode(file, v)).transpose()?;
        let new = decode(file, raw)?;
        let before = review.changes.len();
        let out = review.merge(String::new(), old.as_ref(), mine.as_ref(), Some(&new));
        if selected.is_some()
            && (before..review.changes.len()).any(|i| review.selected.contains(&i))
        {
            let out = out.context("Cannot remove a complete settings file")?;
            let bytes = if out == new {
                raw.clone()
            } else if file.ends_with(".json") {
                serde_json::to_vec_pretty(&out)?
            } else {
                let obj = out.as_object().context("Invalid XML")?;
                ensure!(obj.len() == 1, "Invalid XML root.");
                let (k, v) = obj.iter().next().unwrap();
                xml(&element(k, v)?)?
            };
            ensure!(
                decode(file, &bytes)? == out,
                "Could not round-trip {file}. No changes were written."
            );
            s.files.insert(file.clone(), bytes);
        }
    }
    if selected.is_some() {
        ensure!(
            review.selected.iter().all(|i| *i < review.changes.len()),
            "Invalid review selection."
        );
        if !shared {
            s.marker = stock.marker;
            s.identity = stock.identity;
            s.baseline = stock.baseline;
            s.confirmed = false;
            record(&mut s)?;
        } else if s.name == STOCK && review.selected.len() < review.changes.len() {
            store.validate(label)?;
            s.name = label.into();
        }
        if name == store.live.name {
            store.commit(s, if shared { "Reconcile" } else { "Ferny update" })?;
        } else {
            store.backup(&store.named(name)?, "Reconcile")?;
            s.save(&store.index(name), true)?;
        }
        return Ok(json!({"applied":true}));
    }
    Ok(
        json!({"name":name,"op":if shared{"reconcile"}else{"review"},"version":stock.identity[1],"previous":s.identity[1],"known":s.confirmed,"token":signature,"changes":review.changes}),
    )
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn merge_dictionary_and_preserve_conflict() {
        let before=decode("test.xml",b"<Root><keys><li>mine</li><li>both</li></keys><values><li>1</li><li>2</li></values></Root>").unwrap();
        let mut mine = before.clone();
        mine["Root"]["$pairs"]["both"]["#"] = json!("3");
        let mut new = before.clone();
        new["Root"]["$pairs"]["mine"]["#"] = json!("4");
        new["Root"]["$pairs"]["both"]["#"] = json!("5");
        let mut review = Review {
            known: true,
            file: "test.xml".into(),
            selected: BTreeSet::from([0]),
            ..Default::default()
        };
        let result = review
            .merge(String::new(), Some(&before), Some(&mine), Some(&new))
            .unwrap();
        assert_eq!(result["Root"]["$pairs"]["both"]["#"], "3");
        assert_eq!(result["Root"]["$pairs"]["mine"]["#"], "4");
        assert_eq!(review.changes[1]["risk"], "Conflict");
        assert_eq!(
            decode(
                "test.xml",
                &xml(&element("Root", &result["Root"]).unwrap()).unwrap()
            )
            .unwrap(),
            result
        );
    }
    #[test]
    fn archive_rotation_and_guards() {
        let tmp = tempfile::tempdir().unwrap();
        let root = tmp.path().join("Config");
        fs::create_dir_all(&root).unwrap();
        fs::write(root.join("Mod_A.xml"), "<A/>").unwrap();
        fs::write(root.join("Prefs.xml"), "ignore").unwrap();
        let store = Store::open(root, tmp.path().join("presets")).unwrap();
        assert_eq!(store.live.files.len(), 1);
        for _ in 0..7 {
            store.backup(&store.live, "Manual").unwrap();
        }
        let files = store.archives("backups").unwrap();
        assert_eq!(files.len(), 5);
        let header = Snapshot::metadata(&files[0]).unwrap();
        assert_eq!(header.name, store.live.name);
        assert!(header.files.is_empty() && header.baseline.is_empty());
        assert_eq!(Snapshot::load(&files[0]).unwrap().files, store.live.files);
        assert!(!managed("ModFeatures/../Prefs.xml"));
        assert!(!managed("ModsConfig.xml"));
    }
}
