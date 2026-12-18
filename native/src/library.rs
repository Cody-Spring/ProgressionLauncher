use crate::{
    metadata,
    pack::{Catalog, Item},
    platform::*,
    scan, Entry, Folders,
};
use anyhow::{bail, ensure, Context, Result};
use serde::{Deserialize, Serialize};
use std::{
    cmp::Reverse,
    collections::{BTreeMap, BTreeSet, BinaryHeap, HashMap, HashSet},
    fs,
    path::{Path, PathBuf},
};

pub const CORE: &str = "ludeon.rimworld";
pub const DLC: [&str; 5] = [
    "ludeon.rimworld.royalty",
    "ludeon.rimworld.ideology",
    "ludeon.rimworld.biotech",
    "ludeon.rimworld.anomaly",
    "ludeon.rimworld.odyssey",
];
const CORRECTIONS: [(&str, &str, usize); 11] = [
    ("xubisca.mightylivertweak", "3667792009", 2),
    ("cf.odysseyupscaled2x", "3535506453", 4),
    ("local.wtlodysseyquestfilter", "3807578618", 4),
    ("as1aw.morehunterdrones", "3532453334", 4),
    ("abrolo.grimstone.beasts", "3535302121", 4),
    ("cf.anomalyupscaled2x", "3538584455", 3),
    ("anomalypatch.1trickpwnyta", "3242000764", 3),
    ("dlg.mutation.behind", "3637525997", 3),
    ("ferny.impassablecontainmentstructures", "3222738861", 3),
    ("dynamic.organdecayvariety", "3238650014", 3),
    ("morton.retexturedarkpsychicritualstf", "3720400596", 3),
];
pub type Map<T> = BTreeMap<String, T>;
#[derive(Serialize, Deserialize, Clone)]
#[serde(default)]
pub struct Options {
    pub cosmetics: bool,
    pub excluded: Vec<String>,
    pub workers: usize,
    pub auto_update: bool,
    pub auto_activate: bool,
    pub check_pack: bool,
    pub check_launcher: bool,
    pub activity: bool,
    pub side: String,
    pub panel: String,
    pub configs_side: bool,
    pub configs_open: bool,
    pub confirm_removal: bool,
    pub fast: bool,
    pub show_game_filter: bool,
    pub spacious: bool,
}
impl Default for Options {
    fn default() -> Self {
        Self {
            cosmetics: false,
            excluded: vec![],
            workers: 4,
            auto_update: false,
            auto_activate: false,
            check_pack: true,
            check_launcher: true,
            activity: false,
            side: "right".into(),
            panel: "auto".into(),
            configs_side: false,
            configs_open: false,
            confirm_removal: true,
            fast: false,
            show_game_filter: false,
            spacious: false,
        }
    }
}
#[derive(Default, Serialize, Deserialize, Clone, PartialEq, Debug)]
#[serde(default)]
pub struct Choice {
    pub mode: String,
    pub steam: Option<bool>,
    pub name: String,
}
impl Choice {
    pub fn on(&self) -> bool {
        matches!(self.mode.as_str(), "pinned" | "active")
    }
    pub fn off(&self) -> bool {
        matches!(self.mode.as_str(), "disabled" | "inactive")
    }
}
#[derive(Default, Serialize, Deserialize, Clone)]
#[serde(default)]
pub struct Profile {
    pub choices: Map<Choice>,
    // v1 stores source preferences per package, including currently absent mods.
    pub package_sources: Map<bool>,
    // A pending profile write only needs to copy the undo stack's handles.
    pub history: Vec<std::sync::Arc<Map<Option<Choice>>>>,
    pub options: Options,
    pub paths: Paths,
    pub times: Map<u64>,
}
impl Profile {
    pub fn change(&mut self, items: Map<Choice>) -> bool {
        let mut undo = Map::new();
        for (id, c) in items {
            if self.choices.get(&id) == Some(&c) {
                continue;
            }
            undo.insert(id.clone(), self.choices.get(&id).cloned());
            if c.mode.is_empty() && c.steam.is_none() {
                self.choices.remove(&id);
            } else {
                self.choices.insert(id, c);
            }
        }
        if undo.is_empty() {
            return false;
        }
        self.history.push(std::sync::Arc::new(undo));
        if self.history.len() > 500 {
            self.history.remove(0);
        }
        true
    }
    pub fn undo(&mut self) -> Result<()> {
        let previous = self.history.pop().context("No changes to undo.")?;
        for (id, c) in std::sync::Arc::unwrap_or_clone(previous) {
            if let Some(c) = c {
                self.choices.insert(id, c);
            } else {
                self.choices.remove(&id);
            }
        }
        Ok(())
    }
}
#[derive(Serialize, Clone, Default, Debug, PartialEq)]
pub struct Row {
    #[serde(flatten)]
    pub meta: Entry,
    pub collection: String,
    pub homebrew: bool,
    pub removed_by: Option<String>,
    pub installed: bool,
    pub alternate: bool,
    pub mode: String,
    pub issue: Vec<String>,
    pub required: bool,
    pub excluded: bool,
    pub broken: bool,
    pub blocked: bool,
    pub local: bool,
}
#[derive(Default, Clone)]
pub struct Disk {
    pub entries: Vec<Entry>,
    pub raw: Vec<String>,
    pub version: String,
    pub known: Vec<String>,
    pub stamp: String,
    pub registered: Option<HashSet<String>>,
    pub broken: HashSet<String>,
    pub expansions: Vec<String>,
    pub skipped: usize,
}
#[derive(Serialize, Default, Clone)]
pub struct Board {
    // Unlike the save token this changes even for display-only metadata.
    pub revision: u64,
    pub active: Vec<Row>,
    pub inactive: Vec<Row>,
    pub missing: Vec<Row>,
    #[serde(skip)]
    pub order: Vec<String>,
    pub dirty: bool,
    #[serde(skip)]
    pub edited: bool,
    pub version: String,
    pub duplicates: Vec<PathBuf>,
    pub skipped: usize,
    pub token: String,
}
impl Board {
    pub fn iter(&self) -> impl Iterator<Item = &Row> {
        self.active
            .iter()
            .chain(&self.inactive)
            .chain(&self.missing)
    }
    pub fn find(&self, id: &str) -> Result<&Row> {
        self.iter()
            .find(|r| r.meta.id == id)
            .context("The mod list changed. Refresh and try again.")
    }
}
pub fn manifest(path: &Path) -> Option<PathBuf> {
    Some(path.parent()?.parent()?.join("appworkshop_294100.acf"))
}
pub fn records(text: &str, section: &str) -> Map<Map<String>> {
    static TOKENS: std::sync::LazyLock<regex::Regex> =
        std::sync::LazyLock::new(|| regex::Regex::new(r#""([^"]*)"|[{}]"#).unwrap());
    let mut tokens = TOKENS.find_iter(text).map(|m| m.as_str().trim_matches('"'));
    let mut out = Map::new();
    if !tokens.any(|s| s == section) || tokens.next() != Some("{") {
        return out;
    }
    while let Some(id) = tokens.next() {
        if id == "}" {
            break;
        }
        if tokens.next() != Some("{") {
            continue;
        }
        let mut fields = Map::new();
        while let Some(k) = tokens.next() {
            if k == "}" {
                break;
            }
            if let Some(v) = tokens.next() {
                fields.insert(k.to_lowercase(), v.into());
            }
        }
        if valid_id(id) {
            out.insert(id.into(), fields);
        }
    }
    out
}
pub fn version(s: &str) -> (u32, u32) {
    let mut v = s.trim().trim_start_matches('v').split('.');
    (
        v.next().and_then(|s| s.parse().ok()).unwrap_or(0),
        v.next().and_then(|s| s.parse().ok()).unwrap_or(0),
    )
}
pub fn read_config(bytes: &[u8]) -> Result<(Vec<String>, String, Vec<String>)> {
    let doc =
        roxmltree::Document::parse(std::str::from_utf8(bytes)?.trim_start_matches('\u{feff}'))?;
    let root = doc.root_element();
    ensure!(
        root.has_tag_name("ModsConfigData"),
        "Unexpected ModsConfig.xml root. Review your file location."
    );
    let values = |tag: &str| {
        root.children()
            .find(|n| n.has_tag_name(tag))
            .into_iter()
            .flat_map(|n| n.children())
            .filter(|n| n.has_tag_name("li"))
            .filter_map(|n| n.text())
            .map(|s| s.trim().to_lowercase())
            .collect::<Vec<_>>()
    };
    let v = root
        .children()
        .find(|n| n.has_tag_name("version"))
        .and_then(|n| n.text())
        .unwrap_or("1.6");
    Ok((
        values("activeMods"),
        v.trim().into(),
        values("knownExpansions"),
    ))
}

pub fn disk(p: &Paths) -> Result<Disk> {
    let mut d = Disk::default();
    if p.config.try_exists()? {
        let b = fs::read(&p.config)?;
        (d.raw, d.version, d.known) = read_config(&b)
            .context("Cannot read ModsConfig.xml. The file has been left intact.")?;
        d.stamp = hash(&b);
    }
    for dlc in DLC {
        if !d.known.iter().any(|s| s == dlc) {
            d.known.push(dlc.into());
        }
    }
    if let Ok(game) = p.game_root() {
        if let Ok(s) = fs::read_to_string(game.join("Version.txt")) {
            d.version = s.trim().into();
        }
        let data = game.join("Data");
        if data.is_dir() {
            for dir in fs::read_dir(data)?.flatten() {
                if let Some(e) = metadata(&dir.path(), "Game") {
                    d.expansions.push(e.package);
                }
            }
        }
    }
    if d.version.is_empty() {
        d.version = "1.6".into();
    }
    let result = scan(Folders {
        local: p.local.is_dir().then(|| p.local.clone()),
        workshop: p.workshop.is_dir().then(|| p.workshop.clone()),
        sample: None,
    })
    .map_err(anyhow::Error::msg)?;
    d.skipped = result.skipped;
    d.entries = result.entries;
    let mut ids = HashSet::new();
    for m in &mut d.entries {
        if let Some((_, list)) = std::mem::take(&mut m.versions)
            .into_iter()
            .filter(|(v, _)| version(v) <= version(&d.version))
            .max_by_key(|(v, _)| version(v))
        {
            m.dependencies.extend(list.ids);
            m.dependency_names.extend(list.names);
        }
        if m.id.starts_with("folder:") {
            m.id = format!("local.{}", &hash(&m.package)[..16]);
        }
        if m.source == "Workshop" {
            ids.insert(m.id.clone());
        }
    }
    separate_local_variants(&mut d.entries);
    if let Some(file) = manifest(&p.workshop).filter(|f| f.is_file()) {
        let text = fs::read_to_string(file)?;
        let installed: HashSet<_> = records(&text, "WorkshopItemsInstalled")
            .into_keys()
            .collect();
        let subscribed = records(&text, "WorkshopItemDetails");
        d.broken = installed
            .difference(&ids)
            .filter(|id| {
                subscribed
                    .get(*id)
                    .and_then(|v| v.get("subscribedby"))
                    .is_some_and(|s| !s.trim_matches('0').is_empty())
            })
            .cloned()
            .collect();
        if !installed.is_empty() {
            d.registered = Some(installed);
        }
    }
    Ok(d)
}
// A locally edited fork can retain the original PublishedFileId.txt.
// Only bind that ID to a matching Workshop package or a numeric install folder.
// If neither identifies the original, keep each package local and independent.
fn separate_local_variants(entries: &mut [Entry]) {
    let mut packages = HashMap::new();
    let mut ambiguous = HashSet::new();
    let mut installed = HashMap::new();
    for m in entries.iter().filter(|m| valid_id(&m.id)) {
        if packages
            .insert(m.id.clone(), &m.package)
            .is_some_and(|p| p != &m.package)
        {
            ambiguous.insert(m.id.clone());
        }
        if m.source == "Workshop" {
            installed.insert(m.id.clone(), m.package.clone());
        } else if m.path.file_name().is_some_and(|n| n == m.id.as_str()) {
            installed
                .entry(m.id.clone())
                .or_insert_with(|| m.package.clone());
        }
    }
    for m in entries.iter_mut().filter(|m| m.source == "Local") {
        if ambiguous.contains(&m.id) && installed.get(&m.id) != Some(&m.package) {
            m.id = format!("local.{}", &hash(&m.package)[..16]);
        }
    }
}

pub fn folder_key(p: &Paths) -> String {
    use std::hash::{DefaultHasher, Hash, Hasher};
    // Only compare within this process. Include the root and hash native names
    // without formatting and copying the absolute path for every mod.
    let mut key = DefaultHasher::new();
    for path in [&p.local, &p.workshop] {
        path.hash(&mut key);
        if let Ok(list) = fs::read_dir(path) {
            let mut names: Vec<_> = list
                .flatten()
                .map(|dir| dir.file_name())
                .filter(|name| !name.as_encoded_bytes().starts_with(b"."))
                .collect();
            names.sort_unstable();
            names.hash(&mut key);
        }
    }
    key.finish().to_string()
}
fn load_last(m: &Entry, target: &str) -> Result<Vec<String>> {
    let mut versions = vec![];
    for dir in fs::read_dir(&m.path)?.flatten() {
        let name = dir.file_name().to_string_lossy().into_owned();
        let file = dir.path().join("Settings.xml");
        if file.is_file() && version(&name) <= version(target) {
            if let Ok(v) = name
                .split('.')
                .map(str::parse::<u32>)
                .collect::<Result<Vec<_>, _>>()
            {
                if (2..=4).contains(&v.len()) {
                    versions.push((v, file));
                }
            }
        }
    }
    let Some((_, file)) = versions.into_iter().max() else {
        return Ok(vec![]);
    };
    let data = fs::read_to_string(file)?;
    let doc = roxmltree::Document::parse(&data)?;
    Ok(doc
        .descendants()
        .filter(|n| n.has_tag_name("loadLast"))
        .flat_map(|n| n.children())
        .filter(|n| n.has_tag_name("li"))
        .filter_map(|n| n.text())
        .map(|s| s.trim().to_lowercase())
        .collect())
}
fn sort(mut input: Vec<Row>, d: &Disk) -> Result<Vec<Row>> {
    let mut rank = HashMap::new();
    for raw in d
        .raw
        .iter()
        .map(|v| v.trim_end_matches("_steam"))
        .chain([CORE])
        .chain(DLC)
    {
        let n = rank.len();
        rank.entry(raw).or_insert(n);
    }
    input.sort_by_key(|r| {
        if r.meta.before.iter().any(|p| p == CORE) {
            0
        } else {
            rank.get(r.meta.package.as_str())
                .copied()
                .unwrap_or(rank.len())
                + 1
        }
    });
    let mut index = HashMap::new();
    for (i, r) in input.iter_mut().enumerate() {
        if index.insert(r.meta.package.clone(), i).is_some() {
            r.issue.push("Duplicate package ID".into());
        }
    }
    let mut outgoing = vec![BTreeSet::new(); input.len()];
    let mut incoming = vec![0usize; input.len()];
    let mut edge = |a: usize, b: usize| {
        if a != b && outgoing[a].insert(b) {
            incoming[b] += 1
        }
    };
    let mut prev = None;
    for pkg in [CORE].into_iter().chain(DLC) {
        if let Some(&i) = index.get(pkg) {
            if let Some(a) = prev {
                edge(a, i);
            }
            prev = Some(i);
        }
    }
    for (i, r) in input.iter_mut().enumerate() {
        for dep in &r.meta.dependencies {
            if let Some(&from) = index.get(dep) {
                edge(from, i)
            } else {
                r.issue.push(format!("Requires {dep}"));
            }
        }
        for pkg in &r.meta.after {
            if let Some(&from) = index.get(pkg) {
                edge(from, i)
            }
        }
        for pkg in &r.meta.before {
            if let Some(&to) = index.get(pkg) {
                edge(i, to)
            }
        }
    }
    let mut ready: BinaryHeap<_> = incoming
        .iter()
        .enumerate()
        .filter(|(_, n)| **n == 0)
        .map(|(i, _)| Reverse(i))
        .collect();
    let mut result = Vec::with_capacity(input.len());
    let mut done = vec![false; input.len()];
    while result.len() < input.len() {
        let i = if let Some(Reverse(i)) = ready.pop() {
            i
        } else {
            let i = done.iter().position(|b| !*b).unwrap();
            input[i].issue.push("Conflicting load-order rules".into());
            i
        };
        done[i] = true;
        for &j in &outgoing[i] {
            incoming[j] -= 1;
            if incoming[j] == 0 && !done[j] {
                ready.push(Reverse(j));
            }
        }
        result.push(std::mem::take(&mut input[i]));
    }
    if let Some(r) = result
        .iter()
        .find(|r| r.meta.package == "ferny.loadthemlast")
    {
        let last = load_last(&r.meta, &d.version)?;
        let mut priority = HashMap::new();
        for (i, package) in last.iter().enumerate() {
            priority.entry(package).or_insert(i + 1);
        }
        result.sort_by_key(|r| priority.get(&r.meta.package).copied().unwrap_or_default());
    }
    Ok(result)
}

pub fn board(d: &Disk, catalog: &Catalog, p: &Profile) -> Result<Board> {
    use std::sync::atomic::{AtomicU64, Ordering};
    static NEXT_REVISION: AtomicU64 = AtomicU64::new(1);
    let mut b = Board {
        revision: NEXT_REVISION.fetch_add(1, Ordering::Relaxed),
        version: d.version.clone(),
        skipped: d.skipped,
        ..Default::default()
    };
    let mut wanted = catalog.composed();
    let removed: HashMap<_, _> = catalog
        .home
        .iter()
        .filter(|p| p.enabled && p.mode == "remove")
        .flat_map(|p| {
            p.items
                .iter()
                .filter(|m| !m.deleted)
                .map(|m| (&m.id, &p.title))
        })
        .collect();
    let mut local = Map::new();
    let mut steam = Map::new();
    let mut by_package = HashMap::new();
    for m in &d.entries {
        if m.source == "Workshop" {
            steam.insert(m.id.clone(), m);
            by_package.insert(&m.package, &m.id);
        }
    }
    let in_pack: HashSet<_> = wanted.iter().map(|i| i.id.clone()).collect();
    let mut locals = HashSet::new();
    let mut copies: Vec<_> = d.entries.iter().filter(|e| e.source == "Local").collect();
    copies.sort_by_key(|e| (!in_pack.contains(&e.id), !valid_id(&e.id)));
    for m in copies {
        if !locals.insert(&m.package) {
            b.duplicates.push(m.path.clone());
            continue;
        }
        let id = if !in_pack.contains(&m.id) && !steam.contains_key(&m.id) {
            by_package.get(&m.package).copied().unwrap_or(&m.id)
        } else {
            &m.id
        };
        if local.insert(id.clone(), m).is_some() {
            bail!("Conflicting local mod ID {id}. Resolve the duplicate folders first.");
        }
    }
    for id in local
        .keys()
        .chain(steam.keys())
        .chain(p.choices.keys())
        .chain(&d.broken)
        .collect::<BTreeSet<_>>()
    {
        if !in_pack.contains(id) {
            wanted.push(Item {
                id: id.clone(),
                collection: "Extra".into(),
                ..Default::default()
            });
        }
    }
    let mut excluded: HashSet<_> = p.options.excluded.iter().cloned().collect();
    for pkg in [CORE].into_iter().chain(DLC) {
        if pkg != CORE
            && (excluded.contains(pkg)
                || !(d.raw.iter().any(|v| v == pkg)
                    || (d.stamp.is_empty() && d.expansions.iter().any(|v| v == pkg))))
        {
            continue;
        }
        let name = if pkg == CORE {
            "RimWorld".to_owned()
        } else {
            let s = pkg.rsplit('.').next().unwrap();
            format!("{}{}", s[..1].to_uppercase(), &s[1..])
        };
        b.active.push(Row {
            installed: true,
            collection: "Game".into(),
            meta: Entry {
                id: if pkg == CORE {
                    "game".into()
                } else {
                    pkg.into()
                },
                name,
                source: "Game",
                author: "Ludeon Studios".into(),
                package: pkg.into(),
                ..Default::default()
            },
            ..Default::default()
        });
    }
    let mut candidates = vec![];
    for item in wanted {
        let id = &item.id;
        let choice = p.choices.get(id).cloned().unwrap_or_default();
        let local = local.get(id).copied();
        let blocked =
            steam.contains_key(id) && d.registered.as_ref().is_some_and(|s| !s.contains(id));
        let workshop = steam.get(id).copied().filter(|_| !blocked);
        let dual = local
            .zip(workshop)
            .is_some_and(|(a, b)| a.package == b.package);
        let steam_preferred = choice
            .steam
            .or_else(|| local.and_then(|m| p.package_sources.get(&m.package).copied()))
            .unwrap_or(false);
        let selected = if dual && steam_preferred {
            workshop
        } else {
            local.or(workshop)
        };
        let installed = selected.is_some();
        if item.deleted && !installed && !choice.on() {
            continue;
        }
        let mut meta = selected
            .or(steam.get(id).copied())
            .cloned()
            .unwrap_or_default();
        meta.id = id.clone();
        if meta.source.is_empty() {
            meta.source = "Workshop";
        }
        if meta.name.is_empty() {
            meta.name = if !item.title.is_empty() {
                item.title
            } else if !choice.name.is_empty() {
                choice.name.clone()
            } else {
                format!("Mod {id}")
            };
        }
        let mut skip = p.options.cosmetics && item.collection == "Cosmetics";
        for (pkg, key, idx) in CORRECTIONS {
            if (id == key || meta.package == pkg) && excluded.contains(DLC[idx]) {
                skip = true;
                if !meta.package.is_empty() {
                    excluded.insert(meta.package.clone());
                }
            }
        }
        let required = choice.on() || in_pack.contains(id) && !choice.off();
        if matches!(choice.mode.as_str(), "active" | "inactive") && required != in_pack.contains(id)
        {
            b.edited = true;
        }
        let mut row = Row {
            meta,
            installed,
            required,
            collection: item.collection,
            homebrew: item.homebrew,
            removed_by: removed.get(id).map(|name| (*name).clone()),
            alternate: dual,
            mode: choice.mode,
            excluded: skip,
            broken: d.broken.contains(id),
            blocked: blocked && local.is_none(),
            local: local.is_some(),
            issue: vec![],
        };
        if row.broken {
            row.issue
                .push("Steam reports missing files. Re-subscribe to repair.".into());
        }
        if row.blocked {
            row.issue
                .push("Steam has not registered this Workshop copy.".into());
        }
        candidates.push(row);
    }
    if !p.options.excluded.is_empty() {
        loop {
            let before = excluded.len();
            for r in &mut candidates {
                if r.meta.dependencies.iter().any(|dep| excluded.contains(dep)) {
                    r.excluded = true;
                    if !r.meta.package.is_empty() {
                        excluded.insert(r.meta.package.clone());
                    }
                }
            }
            if before == excluded.len() {
                break;
            }
        }
    }
    for mut r in candidates {
        if r.excluded {
            r.issue.push("Excluded by DLC or cosmetics settings".into());
        }
        if !r.excluded && r.required && r.installed {
            b.active.push(r);
        } else if !r.excluded
            && ((r.required && !r.installed) || (r.broken && !r.installed && r.mode.is_empty()))
        {
            b.missing.push(r);
        } else {
            b.inactive.push(r);
        }
    }
    b.active = sort(b.active, d)?;
    for list in [&mut b.inactive, &mut b.missing] {
        list.sort_by_cached_key(|r| r.meta.name.to_lowercase());
    }
    b.order = b
        .active
        .iter()
        .map(|r| {
            if r.alternate && r.meta.source == "Workshop" {
                format!("{}_steam", r.meta.package)
            } else {
                r.meta.package.clone()
            }
        })
        .collect();
    b.dirty = b.order != d.raw;
    b.token = hash(serde_json::to_vec(&(
        &b.order,
        &b.duplicates,
        &d.stamp,
        &p.paths,
        b.missing
            .iter()
            .map(|r| (&r.meta.id, r.required, r.blocked))
            .collect::<Vec<_>>(),
        b.active
            .iter()
            .map(|r| (&r.meta.path, &r.issue))
            .collect::<Vec<_>>(),
    ))?);
    Ok(b)
}
pub fn verify(b: &Board) -> Result<()> {
    ensure!(
        !b.order.is_empty() && b.order.iter().any(|v| v == CORE),
        "Empty load order."
    );
    let unique: HashSet<_> = b.order.iter().collect();
    ensure!(
        unique.len() == b.order.len(),
        "Resolve duplicate package IDs before saving."
    );
    Ok(())
}
pub fn write_config(path: &Path, d: &Disk, b: &Board) -> Result<()> {
    let before = if path.try_exists()? {
        Some(fs::read(path)?)
    } else {
        None
    };
    ensure!(
        before.as_ref().map(hash).unwrap_or_default() == d.stamp,
        "ModsConfig.xml changed. Refresh and review your list."
    );
    if !b.dirty {
        return Ok(());
    }
    let mut doc = xmltree::Element::new("ModsConfigData");
    let text = |name: &str, s: &str| {
        let mut n = xmltree::Element::new(name);
        n.children.push(xmltree::XMLNode::Text(s.to_string()));
        n
    };
    let v = if let Some(old) = &before {
        read_config(old)?.1
    } else {
        d.version.clone()
    };
    doc.children
        .push(xmltree::XMLNode::Element(text("version", &v)));
    for (key, values) in [("activeMods", &b.order), ("knownExpansions", &d.known)] {
        let mut list = xmltree::Element::new(key);
        for s in values {
            list.children.push(xmltree::XMLNode::Element(text("li", s)));
        }
        doc.children.push(xmltree::XMLNode::Element(list));
    }
    let mut bytes = vec![];
    doc.write_with_config(
        &mut bytes,
        xmltree::EmitterConfig::new().perform_indent(true),
    )?;
    ensure!(
        read_config(&bytes)?.0 == b.order,
        "Cannot serialize this load order."
    );
    if let Some(old) = &before {
        atomic(
            &path.with_extension(format!("xml.progressor_backup_{}", stamp())),
            old,
        )?;
    }
    atomic(path, &bytes)?;
    ensure!(
        read_config(&fs::read(path)?)?.0 == b.order,
        "ModsConfig verification failed. Launch stopped."
    );
    Ok(())
}
