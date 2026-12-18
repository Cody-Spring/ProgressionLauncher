use crate::{
    library::*,
    lists,
    pack::{self, Catalog},
    platform::*,
    presets,
    transfers::{self, Job, Progress},
};
use anyhow::{bail, ensure, Context, Result};
use serde::Serialize;
use serde_json::{json, Value};
use std::{
    fs,
    io::Write,
    path::{Path, PathBuf},
    sync::{atomic::Ordering, Arc, Mutex},
};

#[derive(Default)]
pub struct Session {
    data: Mutex<Option<Engine>>,
    // Detail reads must stay available even while Steam owns the engine lock.
    published: Mutex<Arc<Board>>,
    job: Job,
    shutdown: Mutex<Shutdown>,
}

#[derive(Default)]
struct Shutdown {
    closing: bool,
    protected: Option<&'static str>,
}

fn close_policy(op: &str, args: &Value, removing: bool) -> Option<&'static str> {
    Some(match op {
        "download" | "install" => "Stopping SteamCMD",
        "subscribe" | "unsubscribe" | "repair" => "Finishing Steam subscriptions",
        "fast" | "resume" => "Finishing Workshop import",
        "watch" if removing => "Finishing Workshop cleanup",
        "save" | "play" => "Finishing the load order",
        "remove" | "duplicates" => "Finishing mod backups",
        "upgrade" => "Finishing the launcher update",
        "presets" if !matches!(text(args, "op"), "list" | "folder") => "Finishing config changes",
        "change" | "settings" | "apply" => "Saving launcher changes",
        "home" if text(args, "action") == "commit" => "Saving collections",
        _ => return None,
    })
}

impl Session {
    // Closing the main window also dismisses Settings. At process exit avoid
    // waiting on an in-flight Steam request or other interruptible operation.
    pub fn finish_settings(&self) {
        if let Ok(mut data) = self.data.try_lock() {
            if let Some(engine) = data.as_mut() {
                if let Err(err) = engine.commit_home() {
                    engine.log(&format!("Could not save Homebrew changes on exit: {err:#}"));
                }
            }
        }
    }

    // Never acquire the engine lock on the UI thread. A worker may be waiting
    // for a native dialog or a slow Steam response.
    pub fn request_close(&self) -> Option<&'static str> {
        let mut state = self.shutdown.lock().unwrap();
        state.closing = true;
        let message = state.protected?;
        self.job.stop.store(true, Ordering::SeqCst);
        Some(message)
    }
}

// Clear protection even if the worker exits with an error or unwinds.
struct Operation<'a>(&'a Session, &'a dyn Fn());
impl Drop for Operation<'_> {
    fn drop(&mut self) {
        let closing = {
            let mut state = self.0.shutdown.lock().unwrap();
            state.protected = None;
            state.closing
        };
        if closing {
            (self.1)();
        }
    }
}
// Share the immutable board with the UI to avoid copying every row on each edit.
#[derive(Serialize)]
pub struct View {
    pub board: Arc<Board>,
    #[serde(flatten)]
    pub fields: Value,
}
impl View {
    // Only use references when the caller still has this exact snapshot.
    // A concurrent watcher or a failed operation can advance the backend first.
    fn relative_to(mut self, old: &Board, revision: Option<u64>) -> Reply {
        if revision != Some(old.revision) || old.revision == 0 || self.board.revision == 0 {
            return Library(self);
        }
        let previous: std::collections::HashMap<_, _> =
            old.iter().map(|row| (&row.meta.id, row)).collect();
        let rows = |list: &[Row]| -> Value {
            Value::Array(
                list.iter()
                    .map(|row| {
                        if previous.get(&row.meta.id).copied() == Some(row) {
                            Value::String(row.meta.id.clone())
                        } else {
                            json!(row)
                        }
                    })
                    .collect(),
            )
        };
        let b = &self.board;
        self.fields["board"] = json!({
            "base": old.revision, "revision": b.revision,
            "version": b.version, "duplicates": b.duplicates, "skipped": b.skipped,
            "token": b.token, "dirty": b.dirty,
        });
        self.fields["board"]["active"] = rows(&b.active);
        self.fields["board"]["inactive"] = rows(&b.inactive);
        self.fields["board"]["missing"] = rows(&b.missing);
        Data(self.fields)
    }
}

#[derive(Serialize)]
#[serde(untagged)]
pub enum Reply {
    Data(Value),
    Library(View),
    Transfers { failed: Vec<String>, view: View },
    Home { applied: Value, view: View },
}
use Reply::{Data, Library};

struct Engine {
    profile: Profile,
    catalog: Catalog,
    disk: Disk,
    board: Arc<Board>,
    root: PathBuf,
    pending: Option<Catalog>,
    home_draft: Option<Vec<pack::Pack>>,
    folders: String,
    seen: String,
    error: String,
    activity: Vec<String>,
    removing: Map<std::time::Instant>,
}
fn load<T: serde::de::DeserializeOwned>(path: &Path, default: impl FnOnce() -> T) -> Result<T> {
    if !path.try_exists()? {
        return Ok(default());
    }
    serde_json::from_slice(&fs::read(path)?)
        .with_context(|| format!("Cannot read {}. File preserved.", path.display()))
}
fn ids(input: &Value) -> Result<Vec<String>> {
    let mut ids: Vec<String> = serde_json::from_value(input["ids"].clone())?;
    ids.sort();
    ids.dedup();
    ensure!(
        !ids.is_empty() && ids.len() <= 10000,
        "Select one or more mods."
    );
    Ok(ids)
}
fn text<'a>(a: &'a Value, key: &str) -> &'a str {
    a[key].as_str().unwrap_or_default()
}
// Validate every downloaded group before creating the offline cache. Never
// replace a user’s applied pack during startup.
fn initialize_collections(root: &Path, fetch: impl FnOnce() -> Result<Catalog>) -> Result<()> {
    let path = root.join("collections.json");
    if path.try_exists()? {
        return Ok(());
    }
    let catalog = fetch()?;
    for name in ["Core", "Content", "Cosmetics"] {
        ensure!(
            catalog
                .items
                .iter()
                .any(|i| i.collection == name && valid_id(&i.id)),
            "Steam returned no {name} mods. Please retry."
        );
    }
    ensure!(
        catalog.items.iter().all(|i| valid_id(&i.id)),
        "Invalid Workshop ID in the downloaded pack."
    );
    atomic(&path, &serde_json::to_vec(&catalog)?)
}
fn initial_download() -> Result<Catalog> {
    #[cfg(feature = "benchmark")]
    if let Some(root) = fixture() {
        std::thread::sleep(std::time::Duration::from_millis(450));
        return Ok(serde_json::from_slice(&fs::read(
            root.join("first-collections.json"),
        )?)?);
    }
    Catalog::default().fresh()
}

// Read backward in blocks until the visible history is complete. Split on
// bytes before decoding so a UTF-8 sequence spanning two blocks stays intact.
fn recent_activity(path: &Path) -> std::io::Result<Vec<String>> {
    use std::io::{Read, Seek, SeekFrom};
    let mut file = fs::File::open(path)?;
    let mut end = file.metadata()?.len();
    let mut blocks = Vec::new();
    let mut lines = 0;
    while end > 0 && lines <= 250 {
        let n = end.min(16384);
        end -= n;
        file.seek(SeekFrom::Start(end))?;
        let mut block = vec![0; n as usize];
        file.read_exact(&mut block)?;
        lines += block.iter().filter(|&&c| c == b'\n').count();
        blocks.push(block);
    }
    blocks.reverse();
    Ok(String::from_utf8_lossy(&blocks.concat())
        .lines()
        .rev()
        .take(250)
        .map(str::to_owned)
        .collect())
}

impl Engine {
    fn new(root: PathBuf) -> Result<Self> {
        fs::create_dir_all(&root)?;
        let mut profile: Profile = load(&root.join("profile.json"), Profile::default)?;
        profile.paths.fill_missing();
        let catalog: Catalog = serde_json::from_slice(&fs::read(root.join("collections.json"))?)
            .context("Cannot read the saved collection list. The file has been preserved.")?;
        ensure!(
            !catalog.items.is_empty(),
            "The saved collection list is empty."
        );
        let activity = recent_activity(&root.join("activity.log")).unwrap_or_default();
        let mut e = Self {
            profile,
            catalog,
            disk: Disk::default(),
            board: Arc::default(),
            root,
            pending: None,
            home_draft: None,
            folders: String::new(),
            seen: String::new(),
            error: String::new(),
            activity,
            removing: Map::new(),
        };
        e.refresh();
        Ok(e)
    }
    fn log(&mut self, s: &str) {
        self.log_lines([s]);
    }
    fn log_lines(&mut self, messages: impl IntoIterator<Item = impl AsRef<str>>) {
        let mut file = fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(self.root.join("activity.log"))
            .ok()
            .map(std::io::BufWriter::new);
        for message in messages {
            let line = format!(
                "{}  {}",
                chrono::Local::now().format("%m-%d %H:%M:%S"),
                message.as_ref()
            );
            if let Some(f) = &mut file {
                let _ = writeln!(f, "{line}");
            }
            self.activity.insert(0, line);
            self.activity.truncate(250);
        }
    }
    fn refresh(&mut self) {
        self.folders = folder_key(&self.profile.paths);
        self.seen.clear();
        let result = (|| -> Result<()> {
            transfers::recover(&self.profile.paths.local)?;
            let next = disk(&self.profile.paths)?;
            self.board = Arc::new(board(&next, &self.catalog, &self.profile)?);
            self.disk = next;
            Ok(())
        })();
        if let Err(e) = result {
            self.error = format!("{e:#}");
            self.disk = Disk::default();
            self.board = Arc::default();
        } else {
            self.error.clear();
        }
    }
    fn home_rows(home: &[pack::Pack]) -> Vec<Value> {
        home.iter().map(|p| json!({"id":p.id,"title":p.title,"mode":p.mode,"enabled":p.enabled,"count":p.items.len()})).collect()
    }

    fn home_source(&self) -> PathBuf {
        fixture().map_or_else(core_data, |dir| dir.join("v1"))
    }

    fn view(&self) -> View {
        View {
            board: self.board.clone(),
            fields: json!({"options":self.profile.options,"paths":self.profile.paths,
            "removing":self.removing.keys().collect::<Vec<_>>(),"undo":!self.profile.history.is_empty(),"edited":self.board.edited,
            "home": Self::home_rows(&self.catalog.home),
            "classicHome": self.catalog.home.is_empty() && self.home_source().join("homebrew_packs.json").is_file(),
            "dlc":DLC,"error":self.error,"pending":self.pending.as_ref().map(|c|self.catalog.diff(c)),
            "version":pack::version_tag(),"fastPending":self.root.join("fast/pending.json").is_file()}),
        }
    }
    fn save(&mut self, next: Profile, refresh: bool) -> Result<()> {
        let mut new_board = None;
        if !refresh {
            new_board = Some(board(&self.disk, &self.catalog, &next)?);
        }
        atomic(&self.root.join("profile.json"), &serde_json::to_vec(&next)?)?;
        self.profile = next;
        if let Some(b) = new_board {
            self.board = Arc::new(b);
        } else {
            self.refresh();
        }
        Ok(())
    }
    fn apply(&mut self, c: Catalog) -> Result<()> {
        let next = board(&self.disk, &c, &self.profile)?;
        atomic(
            &self.root.join("collections.json"),
            &serde_json::to_vec(&c)?,
        )?;
        self.catalog = c;
        self.board = Arc::new(next);
        self.pending = None;
        self.log("Saved pack changes.");
        Ok(())
    }
    // Keep the published catalogue and the main lists unchanged while the
    // user edits packs. A failed save leaves the draft available for retry.
    fn commit_home(&mut self) -> Result<Value> {
        let Some(home) = &self.home_draft else {
            return Ok(Value::Null);
        };
        let next = Catalog {
            items: self.catalog.items.clone(),
            home: home.clone(),
        };
        let diff = self.catalog.diff(&next);
        self.apply(next)?;
        self.home_draft = None;
        Ok(diff)
    }

    fn home(&mut self, args: &Value) -> Result<Value> {
        let id = text(args, "id");
        let action = text(args, "action");
        let mode = text(args, "mode");
        if action == "discard" {
            self.home_draft = None;
            return Ok(Value::Null);
        }
        let mut home = self
            .home_draft
            .as_ref()
            .unwrap_or(&self.catalog.home)
            .clone();
        match action {
            "classic" => {
                ensure!(home.is_empty(), "You have already linked Homebrew packs.");
                home = crate::migration::classic_homebrew(&self.home_source())?;
                ensure!(!home.is_empty(), "No Homebrew packs found in v1.");
            }
            "remove" => home.retain(|p| p.id != id),
            "toggle" | "mode" => {
                let pack = home
                    .iter_mut()
                    .find(|p| p.id == id)
                    .context("Unknown collection.")?;
                if action == "toggle" {
                    pack.enabled = !pack.enabled;
                } else {
                    ensure!(
                        matches!(mode, "add" | "remove" | "replace"),
                        "Invalid pack mode."
                    );
                    pack.mode = mode.into();
                }
            }
            _ => bail!("Unknown pack action."),
        }
        self.home_draft = (home != self.catalog.home).then_some(home);
        Ok(self.home_view())
    }

    fn add_home(&mut self, item: pack::Pack) -> Result<Value> {
        let home = self.home_draft.as_ref().unwrap_or(&self.catalog.home);
        ensure!(!home.iter().any(|p| p.id == item.id), "Already linked.");
        self.home_draft
            .get_or_insert_with(|| self.catalog.home.clone())
            .push(item);
        Ok(self.home_view())
    }

    fn home_view(&self) -> Value {
        match &self.home_draft {
            Some(packs) => json!({"home":Self::home_rows(packs),
                "classicHome":packs.is_empty() && self.home_source().join("homebrew_packs.json").is_file()}),
            None => json!({}),
        }
    }

    fn change(&mut self, args: &Value) -> Result<()> {
        let mut next = self.profile.clone();
        let mut changes = Map::new();
        let rows: std::collections::HashMap<_, _> = self
            .board
            .iter()
            .map(|row| (row.meta.id.as_str(), row))
            .collect();
        let find = |id: &str| {
            rows.get(id)
                .copied()
                .context("The mod list changed. Refresh and try again.")
        };
        let mode = text(args, "mode");
        if mode == "undo" {
            next.undo()?;
        } else if mode == "reset" {
            for (id, c) in &next.choices {
                if matches!(c.mode.as_str(), "active" | "inactive") {
                    changes.insert(
                        id.clone(),
                        Choice {
                            mode: String::new(),
                            ..c.clone()
                        },
                    );
                }
            }
        } else if mode == "import" {
            for row in args["changes"].as_array().context("Select changes")? {
                let id = text(row, "id");
                ensure!(
                    valid_id(id) || find(id)?.meta.source != "Game",
                    "Invalid import choice."
                );
                let mut c = next.choices.get(id).cloned().unwrap_or_default();
                c.mode = if row["on"] == true {
                    "active"
                } else {
                    "inactive"
                }
                .into();
                c.name = text(row, "name").into();
                changes.insert(id.into(), c);
            }
        } else {
            for id in ids(args)? {
                let r = find(&id)?;
                ensure!(r.meta.source != "Game", "Change DLC in Settings.");
                let mut c = next.choices.get(&id).cloned().unwrap_or_default();
                c.name = r.meta.name.clone();
                match mode {
                    "swap" => {
                        ensure!(r.alternate, "Both copies are required.");
                        let prefer_steam = r.meta.source == "Local";
                        let inherited = next
                            .package_sources
                            .get(&r.meta.package)
                            .copied()
                            .unwrap_or(false);
                        c.steam = (prefer_steam != inherited).then_some(prefer_steam);
                    }
                    "pinned" | "disabled" | "active" | "inactive" => c.mode = mode.into(),
                    "default" => c.mode.clear(),
                    _ => bail!("Invalid mod choice"),
                }
                changes.insert(id, c);
            }
        }
        let mut affected: Vec<_> = changes.keys().cloned().collect();
        if mode == "undo" {
            if let Some(previous) = self.profile.history.last() {
                affected.extend(previous.keys().cloned());
            }
        }
        next.change(changes);
        let describe = |c: Option<&Choice>, inherited: bool| {
            let choice = c.cloned().unwrap_or_default();
            let mode = if choice.mode.is_empty() {
                "pack default"
            } else {
                choice.mode.as_str()
            };
            format!(
                "{mode} · {}",
                if choice.steam.unwrap_or(inherited) {
                    "Workshop"
                } else {
                    "prefer local"
                }
            )
        };
        let entries: Vec<_> = affected
            .iter()
            .map(|id| {
                let old = self.profile.choices.get(id);
                let new = next.choices.get(id);
                let name = new.or(old).map(|v| v.name.as_str()).unwrap_or("");
                let inherited = rows
                    .get(id.as_str())
                    .and_then(|r| next.package_sources.get(&r.meta.package))
                    .copied()
                    .unwrap_or(false);
                format!(
                    "{name} ({id}) {} → {}",
                    describe(old, inherited),
                    describe(new, inherited)
                )
            })
            .collect();
        self.save(next, false)?;
        self.log_lines(
            entries
                .chunks(10)
                .map(|chunk| format!("{mode} · {}", chunk.join(", "))),
        );
        Ok(())
    }
    fn verify_current(&mut self, token: &str) -> Result<()> {
        self.profile.paths.validate()?;
        ensure_idle()?;
        self.refresh();
        ensure!(self.error.is_empty(), "{}", self.error);
        ensure!(
            !token.is_empty() && token == self.board.token,
            "The load order or files changed. Review the refreshed list and try again."
        );
        Ok(())
    }
    fn commit(&mut self, args: &Value, play: bool) -> Result<Reply> {
        self.verify_current(text(args, "token"))?;
        let p = &self.profile.paths;
        verify(&self.board)?;
        if play {
            p.launch_ready()?;
            if let Some(review) = presets::before_launch(p, &self.board)? {
                return Ok(Data(json!({"review":review})));
            }
        }
        ensure_idle()?;
        write_config(&p.config, &self.disk, &self.board)?;
        let verified = fs::read(&p.config)?;
        ensure!(
            read_config(&verified)?.0 == self.board.order,
            "Verification failed. Game not started."
        );
        if play {
            p.launch()?;
        }
        self.log(&format!(
            "Verified {} packages. {}",
            self.board.order.len(),
            if play {
                "Requested launch."
            } else {
                "List saved."
            }
        ));
        // verify_current just scanned every mod. Only repeat the scan when
        // the verified file changed (its order and stamp affect the next board).
        if hash(&verified) != self.disk.stamp {
            self.refresh();
        }
        Ok(Library(self.view()))
    }
    fn tidy(&mut self) -> Result<bool> {
        if self.removing.is_empty() {
            return Ok(false);
        }
        let p = &self.profile.paths;
        let before = self.removing.len();
        self.removing
            .retain(|id, start| start.elapsed().as_secs() < 600 && p.workshop.join(id).is_dir());
        let text = manifest(&p.workshop)
            .and_then(|f| fs::read_to_string(f).ok())
            .unwrap_or_default();
        let ids: Vec<_> = self
            .removing
            .keys()
            .filter(|id| transfers::released(&text, id))
            .cloned()
            .collect();
        if !ids.is_empty() {
            ensure_idle()?;
            let report = crate::ugc::request(p, "state", &ids, None)?;
            let text =
                fs::read_to_string(manifest(&p.workshop).context("Choose Workshop folder")?)?;
            for id in ids {
                if report.states.get(&id) == Some(&0)
                    && transfers::released(&text, &id)
                    && p.workshop.join(&id).is_dir()
                {
                    transfers::backup_folder(&p.workshop, &p.workshop.join(&id))?;
                }
                self.removing.remove(&id);
            }
        }
        if before != self.removing.len() {
            self.log("Rechecked pending Workshop removals. Kept any files still in use by Steam.");
            return Ok(true);
        }
        Ok(false)
    }
    fn job(&mut self, action: &str, args: &Value, j: &Job) -> Result<Reply> {
        let requested = ids(args)?;
        ensure!(
            requested.iter().all(|i| valid_id(i)),
            "Choose numeric Steam Workshop IDs."
        );
        for id in &requested {
            self.removing.remove(id);
        }
        {
            let mut progress = j.progress.lock().unwrap();
            progress.total = requested.len();
            progress.revision += 1;
        }
        let mut next = self.profile.clone();
        let failed = match action {
            "download" => transfers::download(&mut next, &requested, j)?,
            "subscribe" | "repair" | "unsubscribe" => {
                transfers::subscriptions(&next.paths, action, &requested, j)?
            }
            "fast" => crate::fast::start(&next, &requested, j)?,
            _ => bail!("Unknown Steam operation."),
        };
        if action == "unsubscribe" {
            for id in &requested {
                self.removing.insert(id.clone(), std::time::Instant::now());
            }
            self.tidy()?;
        }
        self.save(next, true)?;
        self.log(&format!(
            "{action} · {} completed, {} incomplete",
            requested.len() - failed.len(),
            failed.len()
        ));
        if failed.is_empty()
            && action == "download"
            && self.profile.options.auto_activate
            && self.board.missing.iter().all(|r| !r.required)
            && self.error.is_empty()
        {
            self.commit(&json!({"token":self.board.token}), false)?;
        }
        Ok(Reply::Transfers {
            failed,
            view: self.view(),
        })
    }
    fn dispatch(&mut self, op: &str, a: &Value, j: &Job, dialog: rfd::FileDialog) -> Result<Reply> {
        let id = text(a, "id");
        let action = text(a, "action");
        match op {
            "boot" | "initialize" | "migrate" | "view" => (),
            "refresh" => {
                #[cfg(feature = "benchmark")]
                if fixture().is_some() && a["mixed"] == true {
                    for i in 0..3 {
                        self.catalog.items.push(pack::Item {
                            id: (90000000 + i).to_string(),
                            title: format!("Missing {i}"),
                            collection: "Content".into(),
                            ..Default::default()
                        });
                    }
                }
                self.refresh();
                self.log(&format!(
                    "Scan · {} active, {} inactive, {} missing",
                    self.board.active.len(),
                    self.board.inactive.len(),
                    self.board.missing.len()
                ));
            }
            "watch" => {
                if self.tidy()? {
                    self.refresh();
                    return Ok(Library(self.view()));
                }
                let key = folder_key(&self.profile.paths);
                if self.folders == key {
                    self.seen.clear();
                    return Ok(Data(Value::Null));
                }
                if self.seen != key {
                    self.seen = key;
                    return Ok(Data(Value::Null));
                }
                self.refresh();
                self.log("Mod folders changed. Refreshed the library.");
            }
            "location" => {
                let mut p = self.profile.clone();
                pick(&mut p.paths, action, dialog)?;
                if action != "detect" && p.paths == self.profile.paths {
                    return Ok(Data(Value::Null));
                }
                if self.profile.paths.workshop != p.paths.workshop {
                    self.removing.clear();
                }
                self.save(p, true)?;
                self.log(&format!("File locations · {action}"));
            }
            "settings" => {
                let mut p = self.profile.clone();
                p.options = serde_json::from_value(a["options"].clone())?;
                p.options.workers = p.options.workers.clamp(1, 8);
                p.options.excluded.retain(|d| DLC.contains(&d.as_str()));
                if p.options.cosmetics == self.profile.options.cosmetics
                    && p.options.excluded == self.profile.options.excluded
                {
                    // Layout and behavior preferences cannot affect the load order.
                    atomic(&self.root.join("profile.json"), &serde_json::to_vec(&p)?)?;
                    self.profile = p;
                    self.log("Updated settings.");
                    return Ok(Data(json!({"options":self.profile.options})));
                }
                self.save(p, false)?;
                self.log("Updated settings.");
            }
            "change" => {
                ensure!(self.error.is_empty(), "Refresh the library first.");
                self.change(a)?;
            }
            "save" | "play" => return self.commit(a, op == "play"),
            "activity" => return Ok(Data(json!(self.activity))),
            "open" => {
                match action {
                    "config" => open::that(self.profile.paths.config_dir()?)?,
                    "data" => open::that(&self.root)?,
                    "folder" => {
                        let r = self.board.find(id)?;
                        ensure!(r.meta.path.is_dir(), "Folder not installed.");
                        open::that(&r.meta.path)?;
                    }
                    "workshop" => {
                        ensure!(valid_id(id), "Invalid Workshop ID.");
                        open::that(format!(
                            "https://steamcommunity.com/sharedfiles/filedetails/?id={id}"
                        ))?;
                    }
                    "releases" => {
                        open::that("https://github.com/Cody-Spring/ProgressionLauncher/releases")?
                    }
                    _ => bail!("Unknown location."),
                }
                return Ok(Data(Value::Null));
            }
            "import" => {
                return lists::import(
                    &self.profile.paths,
                    &self.board,
                    text(a, "name"),
                    a["exportFile"] == true,
                    dialog,
                )
                .map(Data)
            }
            "export" => return lists::export(&self.board, dialog).map(Data),
            "saves" => return lists::saves(&self.profile.paths, &self.board).map(Data),
            "presets" => {
                let result = presets::action(&self.profile.paths, &self.board, a)?;
                if text(a, "op") != "list" {
                    self.log(&format!("Configs · {}", text(a, "op")));
                }
                return Ok(Data(result));
            }
            "home" if action == "commit" => {
                let applied = self.commit_home()?;
                return Ok(Reply::Home {
                    applied,
                    view: self.view(),
                });
            }
            "home" => return self.home(a).map(Data),
            "apply" => {
                let c = self.pending.clone().context("Check for updates first.")?;
                self.apply(c)?;
            }
            "check" => {
                let new = self.catalog.fresh()?;
                let diff = self.catalog.diff(&new);
                self.pending = if ["added", "removed"]
                    .iter()
                    .all(|k| diff[k].as_array().unwrap().is_empty())
                {
                    None
                } else {
                    Some(new)
                };
                self.log("Checked Steam collections.");
                return Ok(Data(
                    json!({"pending": self.pending.as_ref().map(|_| diff)}),
                ));
            }
            "install" => {
                let mut p = self.profile.clone();
                p.paths.steamcmd = transfers::install(&self.root.join("steamcmd"), j)?;
                self.save(p, false)?;
            }
            "updates" => {
                return Ok(Data(json!(transfers::updates(
                    &self.profile,
                    &self.board,
                    a["active"] == true
                )?)))
            }
            "download" | "subscribe" | "unsubscribe" | "repair" | "fast" => {
                return self.job(op, a, j)
            }
            "resume" => {
                crate::fast::resume(&self.profile.paths, j)?;
                self.refresh();
            }
            "remove" | "duplicates" => {
                self.verify_current(text(a, "token"))?;
                let paths = if op == "remove" {
                    let mut targets = vec![];
                    for key in ids(a)? {
                        let r = self.board.find(&key)?;
                        ensure!(
                            r.meta.source == "Local" && r.installed,
                            "Select an installed local copy."
                        );
                        targets.push(r.meta.path.clone());
                    }
                    targets
                } else {
                    self.board.duplicates.clone()
                };
                for path in paths {
                    let moved = transfers::backup_folder(&self.profile.paths.local, &path)?;
                    self.log(&format!("Moved local mod to {}", moved.display()));
                }
                self.refresh();
            }
            _ => bail!("Unknown launcher operation."),
        }
        Ok(Library(self.view()))
    }
}
pub enum Preview {
    Still(image::DynamicImage),
    Animation(Vec<u8>),
}
pub fn preview(folder: &Path) -> Result<Option<Preview>> {
    for name in [
        "Preview.png",
        "preview.png",
        "Preview.jpg",
        "Preview.jpeg",
        "Preview.webp",
        "Preview.gif",
        "preview.gif",
    ] {
        let path = folder.join("About").join(name);
        if !path
            .metadata()
            .is_ok_and(|m| m.is_file() && m.len() <= 24 << 20)
        {
            continue;
        }
        let mut reader = image::ImageReader::open(path)?.with_guessed_format()?;
        // Workshop authors commonly name animated GIFs Preview.png.
        // Each host streams frames from the compressed original.
        if reader.format() == Some(image::ImageFormat::Gif) {
            use std::io::Read;
            let mut bytes = vec![];
            reader
                .into_inner()
                .take((24 << 20) + 1)
                .read_to_end(&mut bytes)?;
            if bytes.len() < 13
                || bytes.len() > 24 << 20
                || !matches!(&bytes[..6], b"GIF87a" | b"GIF89a")
            {
                continue;
            }
            let width = u32::from(u16::from_le_bytes([bytes[6], bytes[7]]));
            let height = u32::from(u16::from_le_bytes([bytes[8], bytes[9]]));
            if width == 0 || height == 0 || width * height > 24 << 20 {
                continue;
            }
            return Ok(Some(Preview::Animation(bytes)));
        }
        let mut limits = image::Limits::default();
        limits.max_alloc = Some(96 << 20);
        reader.limits(limits);
        let Ok(img) = reader.decode() else {
            continue;
        };
        return Ok(Some(Preview::Still(img.thumbnail(720, 400))));
    }
    Ok(None)
}

impl Session {
    #[allow(dead_code)] // Only the IPC host needs to retrieve the published copy.
    pub fn snapshot(&self) -> Arc<Board> {
        self.published.lock().unwrap().clone()
    }
    pub fn progress(&self, cancel: bool, revision: Option<u64>) -> Option<Progress> {
        if cancel {
            self.job.stop.store(true, Ordering::SeqCst);
            return None;
        }
        let status = self.job.progress.lock().unwrap();
        (revision != Some(status.revision)).then(|| status.clone())
    }
}

// The desktop host supplies dialog parenting and its UI-thread close hook.
// Run this blocking dispatcher on a worker, including for file pickers.
pub fn execute(
    session: &Session,
    op: String,
    args: Value,
    dialog: impl FnOnce() -> rfd::FileDialog,
    on_close: impl Fn(),
) -> Result<Reply, String> {
    if crate::platform::fixture().is_some() {
        match op.as_str() {
            "update" => return Ok(Data(Value::Null)),
            "probe" | "compare" | "home" => (),
            "view" | "boot" | "initialize" | "migrate" | "watch" | "settings" | "activity"
            | "change" | "save" | "saves" | "import" | "refresh" | "play" => (),
            "presets" if args["op"] != "folder" => (),
            _ => return Err("Disabled for desktop tests".into()),
        }
    }
    if op == "update" {
        return pack::update().map(Data).map_err(|e| format!("{e:#}"));
    }
    if op == "home" && args["action"] == "link" {
        // A Steam lookup must not hold the lock needed to save earlier edits on exit.
        let item =
            pack::link(text(&args, "id"), text(&args, "mode")).map_err(|e| format!("{e:#}"))?;
        let mut data = session.data.lock().map_err(|_| "Restart the launcher.")?;
        let engine = data.as_mut().ok_or("Start the library first")?;
        return engine
            .add_home(item)
            .map(Data)
            .map_err(|e| format!("{e:#}"));
    }
    if op == "compare" {
        let (paths, board) = {
            let guard = session.data.lock().unwrap();
            let engine = guard.as_ref().ok_or("Start the library first")?;
            let active = engine
                .board
                .iter()
                .filter(|r| {
                    matches!(
                        r.meta.package.as_str(),
                        "ferny.modconfigs" | "garethp.modlistconfigurator"
                    )
                })
                .cloned()
                .collect();
            (
                engine.profile.paths.clone(),
                Board {
                    active,
                    ..Board::default()
                },
            )
        };
        return presets::compare(&paths, &board)
            .map(Data)
            .map_err(|e| format!("{e:#}"));
    }
    if op == "probe" {
        let old = session
            .data
            .lock()
            .unwrap()
            .as_ref()
            .ok_or("Start the library first")?
            .catalog
            .clone();
        let fresh = if let Some(root) = fixture() {
            load(&root.join("next-collections.json"), || old.clone())
        } else {
            old.fresh()
        }
        .map_err(|e| format!("{e:#}"))?;
        let mut guard = session.data.lock().unwrap();
        let engine = guard.as_mut().unwrap();
        if old != engine.catalog {
            return Ok(Data(Value::Null));
        }
        let diff = old.diff(&fresh);
        if ["added", "removed"]
            .iter()
            .any(|k| diff[k].as_array().is_some_and(|a| !a.is_empty()))
        {
            engine.pending = Some(fresh);
            return Ok(Data(diff));
        }
        engine.pending = None;
        return Ok(Data(Value::Null));
    }
    let mut data = session.data.lock().map_err(|_| "Restart the launcher.")?;
    if data.is_none() {
        let root = launcher_data();
        let source = fixture().map_or_else(core_data, |dir| dir.join("v1"));
        let reuse = args["selected"]
            .as_array()
            .is_some_and(|keys| keys.iter().any(|k| k == "cache"));
        if op == "initialize" || (op == "migrate" && !reuse) {
            initialize_collections(&root, initial_download).map_err(|e| format!("{e:#}"))?;
        }
        if op == "migrate" {
            fs::create_dir_all(&root).map_err(|e| e.to_string())?;
            {
                let mut state = session.shutdown.lock().unwrap();
                if state.closing {
                    return Err("The launcher is closing.".into());
                }
                state.protected = Some("Finishing v1 import");
            }
            let _operation = Operation(session, &on_close);
            crate::migration::apply(&root, &source, &args).map_err(|e| format!("{e:#}"))?;
        } else if matches!(op.as_str(), "boot" | "initialize") {
            let keys = crate::migration::offer(&root, &source).map_err(|e| format!("{e:#}"))?;
            if !keys.contains(&"cache")
                && !root
                    .join("collections.json")
                    .try_exists()
                    .map_err(|e| e.to_string())?
            {
                return Ok(Data(json!({"firstUse":true})));
            }
            if !keys.is_empty() {
                return Ok(Data(json!({"migration":keys})));
            }
        }
        *data = Some(Engine::new(root).map_err(|e| format!("{e:#}"))?);
    }
    let e = data.as_mut().unwrap();
    {
        let mut state = session.shutdown.lock().unwrap();
        if state.closing {
            return Err("The launcher is closing.".into());
        }
        session.job.begin("", 0);
        state.protected = close_policy(&op, &args, !e.removing.is_empty());
    }
    let _operation = Operation(session, &on_close);
    if op == "upgrade" {
        return crate::upgrade::install()
            .map(Data)
            .map_err(|e| format!("{e:#}"));
    }
    let dialog = dialog();
    let previous = e.board.clone();
    let reply = e.dispatch(&op, &args, &session.job, dialog).map_err(|err| {
        let msg = format!("{err:#}");
        e.log(&msg);
        if matches!(
            op.as_str(),
            "subscribe" | "download" | "unsubscribe" | "repair" | "fast" | "remove" | "duplicates"
        ) {
            e.refresh();
        }
        msg
    });
    *session.published.lock().unwrap() = e.board.clone();
    reply.map(|result| match result {
        Library(view) => view.relative_to(&previous, args["revision"].as_u64()),
        other => other,
    })
}
#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::{tempdir, TempDir};
    fn add(path: &Path, id: &str, pkg: &str, tags: &str) {
        let xml = format!(
            "<ModMetaData><name>{pkg}</name><packageId>{pkg}</packageId>{tags}</ModMetaData>"
        );
        atomic(&path.join(id).join("About/About.xml"), xml.as_bytes()).unwrap();
    }
    fn setup() -> (TempDir, Engine) {
        let tmp = tempdir().unwrap();
        let root = tmp.path();
        let paths = Paths {
            local: root.join("Game/Mods"),
            workshop: root.join("workshop/content/294100"),
            config: root.join("Config/ModsConfig.xml"),
            ..Default::default()
        };
        add(
            &paths.local,
            "11",
            "test.base",
            "<loadBefore><li>ludeon.rimworld</li></loadBefore>",
        );
        add(
            &paths.workshop,
            "11",
            "test.base",
            "<loadBefore><li>ludeon.rimworld</li></loadBefore>",
        );
        add(&paths.local,"12","test.extra","<modDependenciesByVersion><v1.6><li><packageId>ludeon.rimworld.biotech</packageId></li></v1.6></modDependenciesByVersion>");
        add(
            &paths.local,
            "13",
            "test.more",
            "<modDependencies><li><packageId>test.extra</packageId></li></modDependencies>",
        );
        atomic(&paths.config,b"<ModsConfigData><version>1.6.4321</version><activeMods><li>ludeon.rimworld</li><li>ludeon.rimworld.biotech</li></activeMods><knownExpansions><li>test.old</li></knownExpansions></ModsConfigData>").unwrap();
        atomic(
            &root.join("profile.json"),
            &serde_json::to_vec(&json!({"paths":paths})).unwrap(),
        )
        .unwrap();
        atomic(
            &root.join("collections.json"),
            br#"{"items":[{"item_id":"11"},{"item_id":"12"},{"item_id":"13"}]}"#,
        )
        .unwrap();
        let e = Engine::new(root.into()).unwrap();
        assert_eq!(e.error, "");
        (tmp, e)
    }
    #[test]
    fn incremental_replies_reproduce_the_full_library() {
        let (_tmp, mut e) = setup();
        for mode in ["inactive", "undo", "swap", "disabled", "default"] {
            let old = e.board.clone();
            e.change(&json!({"mode":mode,"ids":["11"]})).unwrap();
            assert!(matches!(
                e.view().relative_to(&old, Some(e.board.revision)),
                Library(_)
            ));
            let Data(mut update) = e.view().relative_to(&old, Some(old.revision)) else {
                panic!("expected incremental reply")
            };
            assert_eq!(update["board"]["base"], old.revision);
            update["board"].as_object_mut().unwrap().remove("base");
            let mut reused = 0;
            for group in ["active", "inactive", "missing"] {
                for item in update["board"][group].as_array_mut().unwrap() {
                    if let Some(id) = item.as_str() {
                        *item = json!(old.find(id).unwrap());
                        reused += 1;
                    }
                }
            }
            assert!(reused > 0);
            assert_eq!(update, json!(e.view()));
        }
    }

    #[test]
    fn layout_preferences_keep_the_existing_snapshot() {
        let (dir, mut e) = setup();
        let previous = e.board.clone();
        let reply = e
            .dispatch(
                "settings",
                &json!({"options":{"panel":"closed","workers":100}}),
                &Job::default(),
                rfd::FileDialog::new(),
            )
            .unwrap();
        assert!(Arc::ptr_eq(&previous, &e.board));
        assert_eq!(json!(reply)["options"]["workers"], 8);
        assert!(json!(reply).get("board").is_none());
        assert_eq!(
            Engine::new(dir.path().into())
                .unwrap()
                .profile
                .options
                .panel,
            "closed"
        );
    }

    #[test]
    fn activity_tail_preserves_order_across_blocks() {
        let dir = tempdir().unwrap();
        let f = dir.path().join("activity.log");
        let lines: Vec<_> = (0..500)
            .map(|i| format!("{} {i}", "é".repeat(95)))
            .collect();
        fs::write(&f, lines.join("\r\n")).unwrap();
        assert_eq!(
            recent_activity(&f).unwrap(),
            lines.into_iter().rev().take(250).collect::<Vec<_>>()
        );
    }

    #[test]
    fn first_use_requires_all_collections_then_reuses_cache() {
        let tmp = tempdir().unwrap();
        let path = tmp.path().join("collections.json");
        assert!(initialize_collections(tmp.path(), || bail!("Offline")).is_err());
        assert!(initialize_collections(tmp.path(), || Ok(Catalog::default())).is_err());
        assert!(!path.exists());
        let data = json!({"items":[{"item_id":"11","collection":"Core"},{"item_id":"12","collection":"Content"},{"item_id":"13","collection":"Cosmetics"}]});
        initialize_collections(tmp.path(), || Ok(serde_json::from_value(data).unwrap())).unwrap();
        initialize_collections(tmp.path(), || panic!("Do not fetch again")).unwrap();
        let saved: Catalog = serde_json::from_slice(&fs::read(path).unwrap()).unwrap();
        assert_eq!(saved.items.len(), 3);
    }
    #[test]
    fn closing_skips_reads_and_stops_protected_jobs() {
        for op in [
            "preview", "activity", "watch", "check", "location", "import", "saves", "refresh",
            "boot",
        ] {
            assert_eq!(close_policy(op, &Value::Null, false), None);
        }
        let session = Session::default();
        assert!(session.request_close().is_none());
        assert!(session.job.check().is_ok());
        let session = Session::default();
        session.shutdown.lock().unwrap().protected = close_policy("download", &Value::Null, false);
        assert_eq!(session.request_close(), Some("Stopping SteamCMD"));
        assert!(session.job.check().is_err());
        assert!(close_policy("watch", &Value::Null, true).is_some());
        assert!(close_policy("upgrade", &Value::Null, false).is_some());
    }
    #[test]
    fn local_forks_with_shared_published_ids_stay_separate() {
        let (_tmp, mut e) = setup();
        for (name, package, id) in [
            ("Fork", "test.fork", "11"),
            ("Variant", "test.a", "99"),
            ("Other", "test.b", "99"),
        ] {
            let path = &e.profile.paths.local;
            add(path, name, package, "");
            atomic(
                &path.join(name).join("About/PublishedFileId.txt"),
                id.as_bytes(),
            )
            .unwrap();
        }
        e.refresh();
        assert!(e.error.is_empty());
        assert!(e.board.find("11").unwrap().alternate);
        assert!(e.board.duplicates.is_empty());
        for pkg in ["test.fork", "test.a", "test.b"] {
            let row = e
                .board
                .inactive
                .iter()
                .find(|r| r.meta.package == pkg)
                .unwrap();
            assert!(row.meta.id.starts_with("local."));
        }
    }
    #[test]
    fn saved_overrides_reset_and_undo_survive_reopen() {
        let (tmp, mut e) = setup();
        e.change(&json!({"mode":"disabled","ids":["11"]})).unwrap();
        e.change(&json!({"mode":"inactive","ids":["12","13"]}))
            .unwrap();
        e.change(&json!({"mode":"reset"})).unwrap();
        assert_eq!(e.board.inactive.len(), 1);
        let mut e = Engine::new(tmp.path().into()).unwrap();
        e.change(&json!({"mode":"undo"})).unwrap();
        assert_eq!(e.board.inactive.len(), 3);
        e.change(&json!({"mode":"undo"})).unwrap();
        assert_eq!(e.board.inactive[0].meta.id, "11");
        assert!(e
            .change(&json!({"mode":"inactive","ids":["game"]}))
            .is_err());
    }
    #[test]
    fn verified_dual_source_write_preserves_version_and_skips_noop_backup() {
        let (_tmp, mut e) = setup();
        assert_eq!(e.board.order[0], "test.base");
        e.change(&json!({"mode":"swap","ids":["11"]})).unwrap();
        let path = e.profile.paths.config.clone();
        let original = fs::read(&path).unwrap();
        e.commit(&json!({"token":e.board.token}), false).unwrap();
        let (order, version, known) = read_config(&fs::read(&path).unwrap()).unwrap();
        assert_eq!(order[0], "test.base_steam");
        assert_eq!(version, "1.6.4321");
        assert!(known.contains(&"test.old".into()));
        assert!(!e.board.dirty);
        write_config(&path, &e.disk, &e.board).unwrap();
        let files: Vec<_> = fs::read_dir(path.parent().unwrap())
            .unwrap()
            .flatten()
            .filter(|f| f.path() != path)
            .collect();
        assert_eq!(files.len(), 1);
        assert_eq!(fs::read(files[0].path()).unwrap(), original);
    }
    #[test]
    fn changed_and_damaged_inputs_never_overwritten() {
        let (_tmp, mut e) = setup();
        let token = e.board.token.clone();
        let path = e.profile.paths.config.clone();
        let original = fs::read(&path).unwrap();
        fs::remove_dir_all(e.profile.paths.local.join("12")).unwrap();
        assert!(e.commit(&json!({"token":token}), false).is_err());
        assert_eq!(fs::read(&path).unwrap(), original);
        assert!(e
            .board
            .missing
            .iter()
            .any(|r| r.meta.id == "12" && r.required));
        assert!(verify(&e.board).is_ok());
        fs::write(&path, b"truncated").unwrap();
        assert!(write_config(&path, &e.disk, &e.board).is_err());
        e.refresh();
        assert!(!e.error.is_empty());
        assert_eq!(fs::read(&path).unwrap(), b"truncated");
    }
    #[test]
    fn exclusions_follow_versioned_dependencies_and_keep_pins() {
        let (_tmp, mut e) = setup();
        e.change(&json!({"mode":"pinned","ids":["13"]})).unwrap();
        e.dispatch(
            "settings",
            &json!({"options":{"excluded":["ludeon.rimworld.biotech"]}}),
            &Job::default(),
            rfd::FileDialog::new(),
        )
        .unwrap();
        assert!(e.board.find("13").unwrap().excluded);
        assert_eq!(e.board.order, ["test.base", CORE]);
        e.dispatch(
            "settings",
            &json!({"options":{}}),
            &Job::default(),
            rfd::FileDialog::new(),
        )
        .unwrap();
        assert_eq!(e.board.find("13").unwrap().mode, "pinned");
        assert_eq!(e.board.order.last().unwrap(), "test.more");
    }
    #[test]
    fn cancelled_installs_keep_the_original_and_interrupted_swaps_recover() {
        let (_tmp, e) = setup();
        let root = &e.profile.paths.local;
        fs::rename(root.join("12"), root.join(".progression-old-12")).unwrap();
        transfers::recover(root).unwrap();
        let j = Job::default();
        j.stop.store(true, Ordering::SeqCst);
        assert!(transfers::replace(root, "12", &e.profile.paths.workshop.join("11"), &j).is_err());
        assert_eq!(
            crate::metadata(&root.join("12"), "Local").unwrap().package,
            "test.extra"
        );
        assert!(transfers::replace(
            root,
            "../bad",
            &e.profile.paths.workshop.join("11"),
            &Job::default()
        )
        .is_err());
    }
    #[test]
    fn reset_visibility_follows_actual_moves_only() {
        let (_tmp, mut e) = setup();
        for (mode, expected) in [
            ("swap", false),
            ("pinned", false),
            ("inactive", true),
            ("active", false),
            ("inactive", true),
            ("reset", false),
            ("undo", true),
            ("disabled", false),
        ] {
            e.change(&json!({"mode":mode, "ids":["11"]})).unwrap();
            assert_eq!(e.view().fields["edited"], expected, "{mode}");
        }
    }

    #[test]
    fn staged_homebrew_is_isolated_until_commit_and_survives_invalid_edits() -> Result<()> {
        let (tmp, mut e) = setup();
        let mut cat = e.catalog.clone();
        cat.home = serde_json::from_value(json!([
            {"id":"1","title":"Custom","mode":"add","enabled":true,"items":[{"item_id":"21"}]},
            {"id":"2","title":"More","mode":"add","enabled":false,"items":[{"item_id":"22"}]}
        ]))?;
        e.apply(cat)?;
        let path = tmp.path().join("collections.json");
        let old = fs::read(&path)?;
        e.home(&json!({"action":"toggle","id":"1"}))?;
        assert!(e
            .home(&json!({"action":"mode","id":"1","mode":"bad"}))
            .is_err());
        e.home(&json!({"action":"toggle","id":"2"}))?;
        assert!(e.board.find("21").is_ok() && e.board.find("22").is_err());
        assert_eq!(fs::read(&path)?, old);
        let diff = e.commit_home()?;
        assert_eq!(diff["added"][0]["item_id"], "22");
        assert_eq!(diff["removed"][0]["item_id"], "21");
        assert!(e.board.find("22").is_ok() && e.board.find("21").is_err());
        assert!(e.commit_home()?.is_null());
        e.home(&json!({"action":"toggle","id":"2"}))?;
        e.home(&json!({"action":"toggle","id":"2"}))?;
        assert!(e.home_draft.is_none());
        e.home(&json!({"action":"remove","id":"2"}))?;
        e.home(&json!({"action":"discard"}))?;
        assert_eq!(e.catalog.home.len(), 2);
        assert!(e.home_draft.is_none());
        Ok(())
    }

    #[test]
    fn composed_homebrew_precedence_and_changes() {
        let (_tmp, e) = setup();
        let next:Catalog=serde_json::from_value(json!({"items":e.catalog.items,"home":[
        {"id":"1","title":"Exclude","enabled":true,"mode":"remove","items":[{"item_id":"13"}]},
        {"id":"2","title":"Add","enabled":true,"mode":"add","items":[{"item_id":"21"},{"item_id":"11"}]},
        {"id":"3","title":"Base","enabled":true,"mode":"replace","items":[{"item_id":"11"},{"item_id":"13"}]}
    ]})).unwrap();
        let view = board(&e.disk, &next, &e.profile).unwrap();
        assert!(view.find("11").unwrap().homebrew);
        assert_eq!(
            view.find("13").unwrap().removed_by.as_deref(),
            Some("Exclude")
        );
        assert_eq!(
            next.composed()
                .into_iter()
                .map(|m| m.id)
                .collect::<Vec<_>>(),
            ["11", "21"]
        );
        assert_eq!(
            e.catalog.diff(&next)["removed"].as_array().unwrap().len(),
            2
        );
    }
}
