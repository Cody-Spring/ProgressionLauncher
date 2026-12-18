use crate::{library::*, metadata, pack, platform::*, ugc};
use anyhow::{bail, ensure, Context, Result};
use serde::Serialize;
use std::{
    collections::VecDeque,
    fs,
    io::{Read, Write},
    path::{Path, PathBuf},
    process::Stdio,
    sync::{
        atomic::{AtomicBool, Ordering},
        Mutex,
    },
    thread,
    time::{Duration, Instant},
};

#[derive(Default, Clone, Serialize)]
pub struct Progress {
    pub revision: u64,
    pub message: String,
    pub done: usize,
    pub total: usize,
    pub active: Vec<String>,
    pub percent: Map<u64>,
}
#[derive(Default)]
pub struct Job {
    pub stop: AtomicBool,
    pub progress: Mutex<Progress>,
}
impl Job {
    pub fn begin(&self, msg: &str, n: usize) {
        self.stop.store(false, Ordering::SeqCst);
        *self.progress.lock().unwrap() = Progress {
            message: msg.into(),
            total: n,
            ..Default::default()
        };
    }
    pub fn say(&self, s: impl Into<String>) {
        let mut p = self.progress.lock().unwrap();
        p.message = s.into();
        p.revision += 1;
    }
    pub fn check(&self) -> Result<()> {
        ensure!(
            !self.stop.load(Ordering::SeqCst),
            "Operation stopped. Completed items were kept."
        );
        Ok(())
    }
}

pub fn install(dir: &Path, job: &Job) -> Result<PathBuf> {
    let target = dir.join(cmd_name());
    if target.is_file() {
        return Ok(target);
    }
    job.say("Installing Valve SteamCMD…");
    let filename = if cfg!(windows) {
        "steamcmd.zip"
    } else if cfg!(target_os = "macos") {
        "steamcmd_osx.tar.gz"
    } else {
        "steamcmd_linux.tar.gz"
    };
    let response = pack::http()?
        .get(format!(
            "https://steamcdn-a.akamaihd.net/client/installer/{filename}"
        ))
        .send()?
        .error_for_status()?;
    let mut bytes = vec![];
    response.take(64 << 20).read_to_end(&mut bytes)?;
    job.check()?;
    let parent = dir.parent().context("Missing install folder")?;
    fs::create_dir_all(parent)?;
    let tmp = tempfile::tempdir_in(parent)?;
    if cfg!(windows) {
        let mut archive = zip::ZipArchive::new(std::io::Cursor::new(bytes))?;
        let mut exe = fs::File::create(tmp.path().join(cmd_name()))?;
        std::io::copy(&mut archive.by_name(cmd_name())?, &mut exe)?;
    } else {
        let mut archive = tar::Archive::new(flate2::read::GzDecoder::new(&bytes[..]));
        for e in archive.entries()? {
            let mut e = e?;
            ensure!(
                e.header().entry_type().is_dir() || e.header().entry_type().is_file(),
                "Unexpected link in SteamCMD archive."
            );
            ensure!(e.unpack_in(tmp.path())?, "Unsafe SteamCMD archive path.");
        }
    }
    ensure!(
        tmp.path().join(cmd_name()).is_file(),
        "Installer did not include SteamCMD."
    );
    if dir.exists() {
        fs::rename(dir, parent.join(format!("old-{}", stamp())))?;
    }
    fs::rename(tmp.path(), dir)?;
    Ok(target)
}
pub fn copy_tree(src: &Path, dest: &Path, job: &Job) -> Result<u64> {
    safe_dir(src)?;
    fs::create_dir(dest)?;
    let mut total = 0;
    for item in fs::read_dir(src)? {
        job.check()?;
        let item = item?;
        let path = item.path();
        let out = dest.join(item.file_name());
        let kind = item.file_type()?;
        if kind.is_dir() {
            total += copy_tree(&path, &out, job)?;
        } else {
            ensure!(kind.is_file(), "Unexpected link in mod folder.");
            total += fs::copy(path, out)?;
        }
    }
    Ok(total)
}
pub fn backup_folder(base: &Path, folder: &Path) -> Result<PathBuf> {
    ensure!(
        folder.parent() == Some(base)
            && !folder
                .file_name()
                .unwrap_or_default()
                .to_string_lossy()
                .starts_with('.'),
        "Cannot move an unrelated folder."
    );
    safe_dir(base)?;
    safe_dir(folder)?;
    let root = base.join(".progression-backups");
    safe_dir(&root)?;
    let backup = root.join(stamp());
    fs::create_dir_all(&backup)?;
    let path = backup.join(folder.file_name().context("Missing mod directory")?);
    fs::rename(folder, &path)?;
    Ok(path)
}
pub fn recover(root: &Path) -> Result<()> {
    if !root.is_dir() {
        return Ok(());
    }
    for entry in fs::read_dir(root)?.flatten() {
        let name = entry.file_name().to_string_lossy().into_owned();
        if let Some(id) = name
            .strip_prefix(".progression-old-")
            .filter(|s| valid_id(s))
        {
            let target = root.join(id);
            safe_dir(&entry.path())?;
            if !target.exists() {
                fs::rename(entry.path(), target)?;
            } else if metadata(&target, "Local").is_some() {
                let backup = root.join(".progression-backups");
                safe_dir(&backup)?;
                let dest = backup.join(stamp());
                fs::create_dir_all(&dest)?;
                fs::rename(entry.path(), dest.join(id))?;
            } else {
                bail!("Interrupted install for {id}. Review its recovery folder first.");
            }
        }
    }
    Ok(())
}
pub fn replace(root: &Path, id: &str, source: &Path, job: &Job) -> Result<()> {
    ensure!(valid_id(id), "Invalid mod ID.");
    safe_dir(root)?;
    safe_dir(source)?;
    let dest = root.join(id);
    let old = root.join(format!(".progression-old-{id}"));
    ensure!(!old.exists(), "Refresh to recover a previous download.");
    let staged = tempfile::Builder::new()
        .prefix(".progression-stage-")
        .tempdir_in(root)?;
    let new = staged.path().join(id);
    copy_tree(source, &new, job)?;
    ensure!(
        metadata(&new, "Local").is_some(),
        "SteamCMD supplied incomplete files for {id}."
    );
    job.check()?;
    if dest.exists() {
        safe_dir(&dest)?;
        fs::rename(&dest, &old)?;
    }
    if let Err(e) = fs::rename(&new, &dest) {
        if old.exists() {
            fs::rename(&old, &dest)?;
        }
        return Err(e.into());
    }
    if old.exists() {
        let backup = root.join(".progression-backups");
        safe_dir(&backup)?;
        let dest = backup.join(stamp());
        fs::create_dir_all(&dest)?;
        fs::rename(old, dest.join(id))?;
    }
    Ok(())
}

fn worker_bin(p: &Paths, n: usize, job: &Job) -> Result<PathBuf> {
    let dir = if n == 0 {
        launcher_data().join("steamcmd")
    } else {
        launcher_data().join(format!("workers/{n}"))
    };
    safe_dir(&dir)?;
    if n == 0 && p.steamcmd.is_file() {
        ensure!(
            p.steamcmd.ends_with(cmd_name()) || p.steamcmd.ends_with("steamcmd"),
            "Select the SteamCMD executable."
        );
        let root = p.steamcmd.parent().context("Invalid SteamCMD path")?;
        if root == dir {
            return Ok(p.steamcmd.clone());
        }
        // External installs may redirect content into the live game. Bootstrap
        // in a private directory and leave every existing SteamCMD link alone.
        let private = launcher_data()
            .join("workers")
            .join(&hash(p.steamcmd.to_string_lossy().as_bytes())[..24]);
        safe_dir(&private)?;
        let bin = private.join(cmd_name());
        if bin.is_file() {
            return Ok(bin);
        }
        if cfg!(windows)
            || p.steamcmd.ends_with("steamcmd.sh")
                && root
                    .join(if cfg!(target_os = "macos") {
                        "osx32/steamcmd"
                    } else {
                        "linux32/steamcmd"
                    })
                    .is_file()
        {
            fs::create_dir_all(&private)?;
            if !cfg!(windows) {
                let platform = if cfg!(target_os = "macos") {
                    "osx32"
                } else {
                    "linux32"
                };
                let target = private.join(platform);
                if !target.exists() {
                    copy_tree(&root.join(platform), &target, job)?;
                }
            }
            let tmp = tempfile::NamedTempFile::new_in(&private)?;
            fs::copy(&p.steamcmd, tmp.path())?;
            tmp.persist(&bin)?;
            return Ok(bin);
        }
    }
    install(&dir, job)
}
fn run_batch(bin: &Path, ids: &[String], job: &Job, validate: bool) -> Result<Vec<String>> {
    let root = bin.parent().context("Invalid SteamCMD path")?;
    let content = root.join("steamapps/workshop/content/294100");
    for dir in content.ancestors().take(4) {
        safe_dir(dir)?;
    }
    let mut script = tempfile::Builder::new().suffix(".txt").tempfile_in(root)?;
    writeln!(
        script,
        "@ShutdownOnFailedCommand 0\n@NoPromptForPassword 1\nlogin anonymous"
    )?;
    for id in ids {
        ensure!(valid_id(id), "Invalid Workshop ID.");
        writeln!(
            script,
            "workshop_download_item 294100 {id}{}",
            if validate { " validate" } else { "" }
        )?;
    }
    writeln!(script, "quit")?;
    script.flush()?;
    let out = tempfile::NamedTempFile::new_in(root)?;
    let mut child = command(bin)
        .args(["+runscript"])
        .arg(script.path())
        .current_dir(root)
        .stdin(Stdio::null())
        .stdout(out.as_file().try_clone()?)
        .stderr(out.as_file().try_clone()?)
        .spawn()?;
    let start = Instant::now();
    loop {
        if child.try_wait()?.is_some() {
            break;
        }
        if job.check().is_err() || start.elapsed().as_secs() > 600 * ids.len() as u64 + 120 {
            let _ = child.kill();
            let _ = child.wait();
            job.check()?;
            bail!("SteamCMD timed out.");
        }
        thread::sleep(Duration::from_millis(200));
    }
    let log = String::from_utf8_lossy(&fs::read(out.path())?).to_lowercase();
    Ok(ids
        .iter()
        .filter(|id| {
            log.contains(&format!("downloaded item {id} "))
                && metadata(&content.join(id), "Local").is_some()
        })
        .cloned()
        .collect())
}
pub fn stage(p: &Profile, ids: &[String], job: &Job) -> Result<Map<PathBuf>> {
    let queue = Mutex::new(VecDeque::from(ids.to_vec()));
    let output = Mutex::new(Map::new());
    let workers = p
        .options
        .workers
        .clamp(1, 8)
        .min(ids.len().div_ceil(5).max(1));
    thread::scope(|scope| -> Result<()> {
        let mut jobs = vec![];
        for n in 0..workers {
            let (queue, output) = (&queue, &output);
            jobs.push(scope.spawn(move || -> Result<()> {
                let bin = worker_bin(&p.paths, n, job)?;
                loop {
                    job.check()?;
                    let batch: Vec<_> = {
                        let mut q = queue.lock().unwrap();
                        let size = q.len().div_ceil(2 * workers).clamp(1, 30).min(q.len());
                        q.drain(..size).collect()
                    };
                    if batch.is_empty() {
                        return Ok(());
                    }
                    {
                        let mut status = job.progress.lock().unwrap();
                        status.revision += 1;
                        status.active.extend_from_slice(&batch);
                        status.message = format!("Downloading with {workers} SteamCMD workers…");
                    }
                    let mut ok = run_batch(&bin, &batch, job, false)?;
                    let retry: Vec<_> = batch
                        .iter()
                        .filter(|id| !ok.contains(id))
                        .cloned()
                        .collect();
                    if !retry.is_empty() {
                        job.check()?;
                        ok.extend(run_batch(&bin, &retry, job, true)?);
                    }
                    for id in &ok {
                        let path = bin
                            .parent()
                            .unwrap()
                            .join("steamapps/workshop/content/294100")
                            .join(id);
                        output.lock().unwrap().insert(id.clone(), path);
                    }
                    let mut status = job.progress.lock().unwrap();
                    status.revision += 1;
                    status.active.retain(|id| !batch.contains(id));
                    status.done += ok.len();
                }
            }));
        }
        for handle in jobs {
            handle
                .join()
                .map_err(|_| anyhow::anyhow!("Download worker exited."))??;
        }
        Ok(())
    })?;
    Ok(output.into_inner().unwrap())
}
pub fn local_times(p: &Profile) -> Map<u64> {
    let mut result = p.times.clone();
    for bin in [
        &p.paths.steamcmd,
        &launcher_data().join("steamcmd").join(cmd_name()),
    ] {
        if let Some(parent) = bin.parent() {
            if let Ok(txt) =
                fs::read_to_string(parent.join("steamapps/workshop/appworkshop_294100.acf"))
            {
                for (id, record) in records(&txt, "WorkshopItemsInstalled") {
                    if let Some(time) = record.get("timeupdated").and_then(|s| s.parse().ok()) {
                        result.entry(id).or_insert(time);
                    }
                }
            }
        }
    }
    result
}
pub fn updates(p: &Profile, b: &Board, active_only: bool) -> Result<Vec<String>> {
    let ids: Vec<_> = b
        .iter()
        .filter(|r| {
            valid_id(&r.meta.id)
                && r.local
                && (!active_only || r.required && !r.excluded && r.meta.source == "Local")
        })
        .map(|r| r.meta.id.clone())
        .collect();
    let times = local_times(p);
    let details = pack::details(&ids)?;
    Ok(ids
        .into_iter()
        .filter(|id| {
            pack::number(&details[id]["time_updated"]) > times.get(id).copied().unwrap_or(0)
        })
        .collect())
}
pub fn download(p: &mut Profile, ids: &[String], job: &Job) -> Result<Vec<String>> {
    ensure_idle()?;
    p.paths.validate()?;
    let info = pack::details(ids)?;
    let acf = manifest(&p.paths.workshop)
        .and_then(|p| fs::read_to_string(p).ok())
        .unwrap_or_default();
    let workshop_versions = records(&acf, "WorkshopItemsInstalled");
    let mut need = vec![];
    let mut available = Map::new();
    for id in ids {
        if pack::number(&info[id]["result"]) != 1 {
            continue;
        }
        let src = p.paths.workshop.join(id);
        let time = pack::number(&info[id]["time_updated"]);
        if time != 0
            && workshop_versions
                .get(id)
                .and_then(|r| r.get("timeupdated"))
                .and_then(|s| s.parse::<u64>().ok())
                .is_some_and(|t| t >= time)
            && metadata(&src, "Workshop").is_some()
        {
            available.insert(id.clone(), src);
        } else {
            need.push(id.clone());
        }
    }
    if !need.is_empty() {
        available.extend(stage(p, &need, job)?);
    }
    ensure_idle()?;
    job.say("Verifying and installing local copies…");
    let mut versions = std::collections::BTreeMap::new();
    for (id, path) in &available {
        let acf = path
            .ancestors()
            .nth(3)
            .context("Invalid staged path")?
            .join("appworkshop_294100.acf");
        if !versions.contains_key(&acf) {
            let contents = fs::read_to_string(&acf)?;
            versions.insert(acf.clone(), records(&contents, "WorkshopItemsInstalled"));
        }
        let installed = versions[&acf]
            .get(id)
            .and_then(|m| m.get("timeupdated"))
            .and_then(|s| s.parse::<u64>().ok())
            .context("Steam did not verify the installed version.")?;
        ensure!(
            installed >= pack::number(&info[id]["time_updated"]) && installed > 0,
            "Steam supplied an outdated version of {id}. Existing copy preserved."
        );
        job.check()?;
        replace(&p.paths.local, id, path, job)?;
        p.times.insert(id.clone(), installed);
    }
    Ok(ids
        .iter()
        .filter(|id| !available.contains_key(*id))
        .cloned()
        .collect())
}

fn size(path: &Path, job: &Job) -> Result<u64> {
    job.check()?;
    if safe_dir(path).is_err() {
        return Ok(0);
    }
    let mut bytes = 0;
    for entry in fs::read_dir(path).into_iter().flatten().flatten() {
        job.check()?;
        bytes += if entry.file_type().is_ok_and(|t| t.is_dir()) {
            size(&entry.path(), job)?
        } else {
            entry.metadata().map_or(0, |m| m.len())
        };
    }
    Ok(bytes)
}
pub fn wait_for_steam(
    p: &Paths,
    ids: &[String],
    job: &Job,
    mut logs: Vec<Tail>,
) -> Result<Vec<String>> {
    let mut waiting = ids.to_vec();
    let mut last = Instant::now();
    let mut key = None;
    let staging = p
        .workshop
        .parent()
        .and_then(Path::parent)
        .context("Choose Workshop content/294100")?
        .join("downloads/294100");
    let pause = regex::Regex::new(r"Delaying next workshop updated (\d+) minutes")?;
    let problem = regex::Regex::new(
        r"(?:Get details for item|skipping item) (\d+)\D.*?(?:failed :|result =)\s*(.+)$",
    )?;
    let error = regex::Regex::new(r"AppID 294100 scheduler finished : .*\(result ([^,]+),")?;
    let sizes_expected = pack::details(ids).unwrap_or_default();
    let mut resume = Instant::now();
    while !waiting.is_empty() {
        job.check()?;
        for log in &mut logs {
            for line in log
                .read()
                .unwrap_or_default()
                .lines()
                .filter(|s| s.contains("AppID 294100") || s.contains("depot 294100"))
            {
                last = Instant::now();
                if let Some(m) = pause.captures(line) {
                    resume = last + Duration::from_secs(m[1].parse::<u64>()?.min(120) * 60);
                } else if let Some(m) = problem.captures(line) {
                    if waiting.iter().any(|id| id == &m[1]) {
                        bail!("Steam could not download {}. {}", &m[1], &m[2]);
                    }
                } else if let Some(m) = error.captures(line) {
                    ensure!(
                        matches!(
                            m[1].trim().to_ascii_lowercase().as_str(),
                            "no error" | "suspended"
                        ),
                        "Steam download failed. {}",
                        &m[1]
                    );
                } else if line.contains("Downloading") || line.contains("Download item") {
                    resume = last;
                }
            }
        }
        let acf = manifest(&p.workshop).and_then(|f| fs::read_to_string(f).ok());
        let registered = acf.as_ref().map(|t| records(t, "WorkshopItemsInstalled"));
        waiting.retain(|id| {
            registered.as_ref().is_some_and(|r| !r.contains_key(id))
                || !p.workshop.join(id).join("About/About.xml").is_file()
        });
        let mut percent = Map::new();
        let mut sizes = 0u64;
        // Most items in a large queue have no staging directory yet.
        let staged: std::collections::HashSet<_> = fs::read_dir(&staging)
            .into_iter()
            .flatten()
            .flatten()
            .filter_map(|e| e.file_name().into_string().ok())
            .collect();
        for id in &waiting {
            let bytes = if staged.contains(id) {
                size(&staging.join(id), job)?
            } else {
                0
            };
            sizes += bytes;
            if let Some(expected) = sizes_expected
                .get(id)
                .map(|v| pack::number(&v["file_size"]))
                .filter(|&n| n > 0)
            {
                percent.insert(id.clone(), (bytes.saturating_mul(100) / expected).min(99));
            }
        }
        let current = Some((waiting.len(), sizes));
        if current != key {
            key = current;
            last = Instant::now();
        }
        {
            let message = if resume > Instant::now() {
                format!(
                    "Steam paused downloads · retry in {} min",
                    resume
                        .saturating_duration_since(Instant::now())
                        .as_secs()
                        .div_ceil(60)
                )
            } else {
                format!("Following Steam downloads · {} MiB staged", sizes >> 20)
            };
            let mut status = job.progress.lock().unwrap();
            if status.active != waiting || status.percent != percent || status.message != message {
                status.revision += 1;
                status.done = ids.len() - waiting.len();
                status.active.clone_from(&waiting);
                status.percent = percent;
                status.message = message;
            }
        }
        if waiting.is_empty()
            || Instant::now()
                .saturating_duration_since(last.max(resume))
                .as_secs()
                > 180
        {
            break;
        }
        for _ in 0..10 {
            job.check()?;
            thread::sleep(Duration::from_millis(200));
        }
    }
    Ok(waiting)
}
pub fn subscriptions(p: &Paths, action: &str, ids: &[String], job: &Job) -> Result<Vec<String>> {
    ensure_idle()?;
    ensure!(
        p.workshop.is_absolute(),
        "Choose the Workshop folder first."
    );
    if matches!(action, "unsubscribe" | "repair") {
        ugc::request(p, "unsubscribe", ids, None)?;
        let mut verified = false;
        for _ in 0..10 {
            job.check()?;
            thread::sleep(Duration::from_secs(1));
            let state = ugc::request(p, "state", ids, None)?;
            if state.states.values().all(|v| v & 1 == 0) {
                verified = true;
                break;
            }
        }
        ensure!(
            verified,
            "Steam has not confirmed removal yet. Refresh before trying again."
        );
        if action == "unsubscribe" {
            return Ok(vec![]);
        }
    }
    let logs = steam_roots()
        .into_iter()
        .flat_map(|d| {
            [
                Tail::new(d.join("logs/workshop_log.txt")),
                Tail::new(d.join("logs/content_log.txt")),
            ]
        })
        .collect();
    ugc::request(p, action, ids, None)?;
    wait_for_steam(p, ids, job, logs)
}
// A successful unsubscribe request does not imply Steam released its install.
// Ignore incomplete manifest writes and recheck the account before moving leftovers.
pub fn released(text: &str, id: &str) -> bool {
    let mut depth = 0;
    for c in text.chars() {
        match c {
            '{' => depth += 1,
            '}' => depth -= 1,
            _ => (),
        }
        if depth < 0 {
            return false;
        }
    }
    depth == 0
        && text.contains("\"AppWorkshop\"")
        && text.contains("\"WorkshopItemsInstalled\"")
        && text.contains("\"WorkshopItemDetails\"")
        && text.contains("\"294100\"")
        && !text.contains(&format!("\"{id}\""))
}
#[test]
fn staged_size_counts_nested_files_and_observes_stop() {
    let root = tempfile::tempdir().unwrap();
    fs::create_dir(root.path().join("nested")).unwrap();
    fs::write(root.path().join("nested/data"), b"123").unwrap();
    fs::write(root.path().join("more"), b"45").unwrap();
    let job = Job::default();
    assert_eq!(size(root.path(), &job).unwrap(), 5);
    job.stop.store(true, Ordering::SeqCst);
    assert!(size(root.path(), &job).is_err());
}

#[test]
fn removal_waits_for_steam_and_complete_manifest() {
    let s = r#""AppWorkshop" { "appid" "294100" "WorkshopItemsInstalled" { "11" {} } "WorkshopItemDetails" {} }"#;
    assert!(released(s, "12"));
    assert!(!released(s, "11"));
    assert!(!released(&s[..s.len() - 1], "12"));
    assert!(!released("", "12"));
}
