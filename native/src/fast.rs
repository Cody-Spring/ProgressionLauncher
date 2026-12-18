// Experimental import: never overwrite existing Workshop entries or restore a
// manifest over a live client. Journal the account and target IDs before commit.
use crate::{
    library::*,
    platform::*,
    transfers::{self, Job},
    ugc::{self, Report},
};
use anyhow::{ensure, Context, Result};
use serde_json::json;
use std::{
    fs,
    path::PathBuf,
    process::Command,
    thread::sleep,
    time::{Duration, Instant},
};

const INST: &str = "WorkshopItemsInstalled";
const INFO: &str = "WorkshopItemDetails";
fn journal() -> PathBuf {
    launcher_data().join("fast/pending.json")
}
fn online() -> Result<bool> {
    if cfg!(windows) {
        let out = command("tasklist.exe")
            .args(["/FI", "IMAGENAME eq steam.exe", "/FO", "CSV"])
            .output()?;
        ensure!(
            out.status.success() && !out.stdout.is_empty(),
            "Unable to check Steam state."
        );
        Ok(String::from_utf8_lossy(&out.stdout)
            .to_lowercase()
            .contains("\"steam.exe\""))
    } else {
        let out = command("pgrep")
            .args([
                "-x",
                if cfg!(target_os = "macos") {
                    "steam_osx"
                } else {
                    "steam"
                },
            ])
            .output()?;
        ensure!(
            matches!(out.status.code(), Some(0 | 1)),
            "Unable to check Steam state."
        );
        Ok(out.status.success())
    }
}
fn games_closed() -> Result<()> {
    #[cfg(windows)]
    {
        use winreg::{enums::HKEY_CURRENT_USER, RegKey};
        let running: u32 = RegKey::predef(HKEY_CURRENT_USER)
            .open_subkey(r"Software\Valve\Steam")?
            .get_value("RunningAppID")?;
        ensure!(running == 0, "Close Steam games before fast subscriptions.");
    }
    let log = fs::read_to_string(client_root()?.join("logs/gameprocess_log.txt"))?;
    let start = regex::Regex::new(r"AppID (\d+) adding PID ")?;
    let end = regex::Regex::new(r"Remove (\d+) from running list")?;
    let mut apps = std::collections::HashSet::new();
    for line in log.rsplit("Client version:").next().unwrap().lines() {
        if let Some(c) = start.captures(line) {
            apps.insert(c[1].to_string());
        } else if let Some(c) = end.captures(line) {
            apps.remove(&c[1]);
        }
    }
    ensure!(
        apps.is_empty(),
        "Close Steam games before fast subscriptions."
    );
    Ok(())
}
fn client(start: bool) -> Result<Command> {
    let root = client_root()?;
    let mut c = if cfg!(windows) {
        command(root.join("steam.exe"))
    } else if cfg!(target_os = "macos") {
        let mut c = if start {
            command("/usr/bin/open")
        } else {
            command("/usr/bin/osascript")
        };
        if start {
            c.args(["-g", "-a", "Steam"]);
        } else {
            c.args(["-e", "tell application \"Steam\" to quit"]);
        }
        return Ok(c);
    } else if root.to_string_lossy().contains("com.valvesoftware.Steam") {
        let mut c = command("flatpak");
        c.args(["run", "com.valvesoftware.Steam"]);
        c
    } else {
        command("steam")
    };
    c.arg(if start { "-silent" } else { "-shutdown" });
    Ok(c)
}
fn number(text: &str, key: &str) -> Result<u64> {
    let re = regex::Regex::new(&format!(r#""{key}"\s*"(\d+)""#))?;
    ensure!(
        re.find_iter(text).count() == 1,
        "Unexpected Steam manifest field {key}."
    );
    Ok(re.captures(text).unwrap()[1].parse()?)
}
fn build(text: &str, items: &Map<Map<String>>) -> Result<String> {
    ensure!(
        number(text, "appid")? == 294100
            && number(text, "NeedsUpdate")? == 0
            && number(text, "NeedsDownload")? == 0,
        "Steam is busy or the library is wrong."
    );
    let mut total = number(text, "SizeOnDisk")?;
    let mut out = text.to_owned();
    for section in [INST, INFO] {
        let re = regex::Regex::new(&format!(r#""{section}"\s*\{{"#))?;
        ensure!(
            re.find_iter(text).count() == 1,
            "Unknown Steam manifest layout."
        );
        let mut old = records(text, section);
        let mut block = String::new();
        for (id, fields) in items {
            ensure!(
                valid_id(id) && !old.contains_key(id),
                "Steam already has item {id}."
            );
            let mut row = Map::new();
            for key in ["manifest", "timeupdated", "size"] {
                let value = fields.get(key).context("Incomplete SteamCMD metadata.")?;
                ensure!(valid_id(value), "Invalid SteamCMD metadata.");
                if key == "size" && section == INFO {
                    continue;
                }
                row.insert(key.to_string(), value.clone());
                if section == INFO {
                    row.insert(format!("latest_{key}"), value.clone());
                }
            }
            if section == INST {
                total = total
                    .checked_add(row["size"].parse()?)
                    .context("Invalid size")?;
            } else {
                row.insert("timetouched".into(), "0".into());
            }
            block += &format!("\n\t\t\"{id}\"\n\t\t{{");
            for (k, v) in &row {
                block += &format!("\n\t\t\t\"{k}\"\t\t\"{v}\"");
            }
            block += "\n\t\t}";
            old.insert(id.clone(), row);
        }
        let pos = re.find(&out).unwrap().end();
        out.insert_str(pos, &block);
        ensure!(
            records(&out, section) == old,
            "Failed to verify imported records."
        );
    }
    let re = regex::Regex::new(r#""SizeOnDisk"\s*"(\d+)""#)?;
    let m = re.captures(&out).unwrap().get(1).unwrap();
    out.replace_range(m.range(), &total.to_string());
    ensure!(
        number(&out, "SizeOnDisk")? == total,
        "Incorrect Steam library size."
    );
    Ok(out)
}
fn snapshot(p: &Paths, ids: &[String]) -> Result<Report> {
    ugc::request(p, "snapshot", ids, None)
}
fn verify(p: &Paths, ids: &[String], before: &Report) -> Result<Vec<String>> {
    let report = snapshot(p, ids)?;
    let mut expected = before.subscriptions.clone();
    expected.extend(ids.iter().map(|s| s.parse::<u64>().unwrap()));
    ensure!(
        report.account == before.account
            && report.subscriptions == expected
            && report.states.values().all(|v| *v == 5),
        "Steam did not confirm all imported subscriptions. Use Finish import once signed in."
    );
    fs::remove_file(journal())?;
    Ok(vec![])
}
pub fn resume(p: &Paths, j: &Job) -> Result<Vec<String>> {
    let data: serde_json::Value = serde_json::from_slice(&fs::read(journal())?)?;
    let ids: Vec<String> = serde_json::from_value(data["ids"].clone())?;
    ensure!(
        data["workshop"] == json!(p.workshop) && ids.iter().all(|id| valid_id(id)),
        "Select the original Workshop folder."
    );
    ensure_idle()?;
    let now = snapshot(p, &ids)?;
    ensure!(
        data["account"] == now.account,
        "Sign in to the original Steam account."
    );
    let missing: Vec<_> = ids
        .iter()
        .filter(|id| !now.subscriptions.contains(&id.parse().unwrap()))
        .cloned()
        .collect();
    j.say("Finishing imported subscriptions…");
    if !missing.is_empty() {
        ugc::request(p, "subscribe", &missing, Some(&now))?;
    }
    verify(p, &ids, &now)
}
pub fn start(profile: &Profile, ids: &[String], j: &Job) -> Result<Vec<String>> {
    let p = &profile.paths;
    ensure!(
        profile.options.fast && !journal().exists(),
        "Enable fast mode or finish the pending import first."
    );
    ensure_idle()?;
    p.validate()?;
    let manifest = manifest(&p.workshop).context("Invalid Workshop path.")?;
    let root = manifest.parent().unwrap();
    for path in p.workshop.ancestors().take(3) {
        safe_dir(path)?;
    }
    let apps = root.parent().context("No Steam library")?;
    ensure!(
        p.workshop.ends_with("workshop/content/294100")
            && p.workshop.is_dir()
            && libraries()
                .iter()
                .any(|r| r.join("steamapps").canonicalize().ok() == apps.canonicalize().ok())
            && apps.join("appmanifest_294100.acf").is_file()
            && p.game_root()?
                .canonicalize()?
                .starts_with(apps.join("common").canonicalize()?),
        "Cannot verify the Steam library."
    );
    let idle = || -> Result<()> {
        for path in [root.join("downloads/294100"), apps.join("downloading")] {
            ensure!(
                !path.exists() || fs::read_dir(path)?.next().is_none(),
                "Wait for Steam downloads to finish."
            );
        }
        Ok(())
    };
    idle()?;
    let old = fs::read_to_string(&manifest)?;
    build(&old, &Map::new())?;
    ensure!(online()?, "Sign in to Steam first.");
    games_closed()?;
    let before = snapshot(p, ids)?;
    ensure!(
        before.states.values().all(|v| *v == 0)
            && ids
                .iter()
                .all(|id| !before.subscriptions.contains(&id.parse().unwrap())
                    && !p.workshop.join(id).exists()),
        "Only new items are eligible for fast subscriptions."
    );
    let sources = transfers::stage(profile, ids, j)?;
    ensure!(
        sources.len() == ids.len(),
        "Incomplete download. Steam is unchanged."
    );
    let stage = tempfile::Builder::new()
        .prefix(".progression-stage-")
        .tempdir_in(root)?;
    let mut items = Map::new();
    for (id, source) in sources {
        let data = fs::read_to_string(
            source
                .ancestors()
                .nth(3)
                .context("Invalid SteamCMD folder.")?
                .join("appworkshop_294100.acf"),
        )?;
        let installed = records(&data, INST)
            .remove(&id)
            .context("Missing install record")?;
        let details = records(&data, INFO)
            .remove(&id)
            .context("Missing update record")?;
        for k in ["timeupdated", "manifest"] {
            ensure!(
                installed.contains_key(k)
                    && installed.get(k) == details.get(k)
                    && details
                        .get(&format!("latest_{k}"))
                        .is_none_or(|v| v == &installed[k]),
                "SteamCMD download is not current."
            );
        }
        let n = transfers::copy_tree(&source, &stage.path().join(&id), j)?;
        ensure!(
            installed.get("size").is_some_and(|v| v == &n.to_string()),
            "Incomplete SteamCMD files."
        );
        items.insert(id, installed);
    }
    let next = build(&old, &items)?;
    j.check()?;
    let answer=rfd::MessageDialog::new().set_title("Restart Steam?").set_description(format!("All {} downloads verified. Close Steam, back up the Workshop manifest, import these new files and restart Steam?",ids.len())).set_buttons(rfd::MessageButtons::YesNo).show();
    ensure!(
        answer == rfd::MessageDialogResult::Yes,
        "Import cancelled. Steam was left running."
    );
    ensure_idle()?;
    idle()?;
    j.check()?;
    let checked = snapshot(p, ids)?;
    ensure!(
        checked.account == before.account
            && checked.subscriptions == before.subscriptions
            && checked.states == before.states,
        "Steam account or Workshop status changed. No import performed."
    );
    games_closed()?;
    j.check()?;
    let mut reopen = client(true)?;
    client(false)?.spawn()?;
    let start = Instant::now();
    while online()? {
        ensure!(
            start.elapsed().as_secs() < 60,
            "Steam did not close. No import attempted."
        );
        sleep(Duration::from_secs(1));
    }
    let write = (|| -> Result<()> {
        sleep(Duration::from_secs(1));
        idle()?;
        ensure_idle()?;
        ensure!(
            !online()? && fs::read_to_string(&manifest)? == old,
            "Steam records changed. Retry later."
        );
        let backup = launcher_data()
            .join("fast")
            .join(stamp())
            .join("appworkshop_294100.acf");
        atomic(&backup, old.as_bytes())?;
        ensure!(
            fs::read_to_string(&backup)? == old,
            "Steam manifest backup verification failed."
        );
        atomic(
            &journal(),
            &serde_json::to_vec(
                &json!({"account":before.account,"ids":ids,"workshop":p.workshop,"backup":backup}),
            )?,
        )?;
        let mut moved = Vec::new();
        let commit = (|| -> Result<()> {
            for id in ids {
                let dest = p.workshop.join(id);
                ensure!(
                    fs::symlink_metadata(&dest).is_err(),
                    "Workshop item appeared during import."
                );
                fs::rename(stage.path().join(id), dest)?;
                moved.push(id);
            }
            ensure!(
                !online()? && fs::read_to_string(&manifest)? == old,
                "Steam reopened during import."
            );
            atomic(&manifest, next.as_bytes())?;
            Ok(())
        })();
        if commit.is_err() && !online()? && fs::read_to_string(&manifest)? == old {
            for id in moved {
                fs::rename(p.workshop.join(id), stage.path().join(id))?;
            }
            fs::remove_file(journal())?;
        }
        commit
    })();
    if !online()? {
        reopen.spawn()?;
    }
    write?;
    j.say("Waiting for Steam sign-in…");
    let start = Instant::now();
    let ready = loop {
        if online()? {
            if let Ok(report) = snapshot(p, ids) {
                break report;
            }
        }
        ensure!(
            start.elapsed().as_secs() < 90,
            "Sign in to Steam and choose Finish import."
        );
        sleep(Duration::from_secs(2));
    };
    ensure!(
        ready.account == before.account
            && ready.subscriptions == before.subscriptions
            && ready.states.values().all(|s| *s == 4),
        "Steam did not recognize the staged items. Use Finish import."
    );
    ugc::request(p, "subscribe", ids, Some(&ready))?;
    verify(p, ids, &before)
}
#[test]
fn insertion_uses_only_install_fields() {
    let old = r#""AppWorkshop" { "appid" "294100" "SizeOnDisk" "50" "NeedsUpdate" "0" "NeedsDownload" "0" "WorkshopItemsInstalled" {} "WorkshopItemDetails" {} }"#;
    let items = Map::from([(
        "101".into(),
        Map::from([
            ("size".into(), "20".into()),
            ("manifest".into(), "23".into()),
            ("timeupdated".into(), "35".into()),
            ("subscribedby".into(), "2".into()),
        ]),
    )]);
    let new = build(old, &items).unwrap();
    assert_eq!(number(&new, "SizeOnDisk").unwrap(), 70);
    assert!(!new.contains("subscribedby"));
    assert!(build(&new, &items).is_err());
}
