// Steam must see RimWorld exit after each request. Keep Valve's native library in
// an isolated child with a private app ID environment and a bounded lifetime.
use crate::platform::*;
use anyhow::{bail, ensure, Context, Result};
use serde::{Deserialize, Serialize};
use std::{
    collections::{BTreeMap, BTreeSet},
    ffi::c_void,
    io::Write,
    path::{Path, PathBuf},
    process::Stdio,
    thread::sleep,
    time::{Duration, Instant},
};
#[derive(Default, Serialize, Deserialize, Clone, Debug)]
pub struct Report {
    pub states: BTreeMap<String, u32>,
    pub account: u64,
    pub subscriptions: BTreeSet<u64>,
}
#[derive(Serialize, Deserialize)]
struct Request {
    root: PathBuf,
    action: String,
    ids: Vec<u64>,
    guard: Option<Report>,
}

pub fn request(p: &Paths, action: &str, ids: &[String], guard: Option<&Report>) -> Result<Report> {
    ensure!(
        ids.iter().all(|s| valid_id(s)) && !ids.is_empty(),
        "Select Workshop mods first."
    );
    let job = Request {
        root: p.game_root()?.to_owned(),
        action: action.into(),
        ids: ids.iter().map(|s| s.parse().unwrap()).collect(),
        guard: guard.cloned(),
    };
    let dir = tempfile::tempdir()?;
    let answer = dir.path().join("reply.json");
    let mut child = command(std::env::current_exe()?)
        .current_dir(dir.path())
        .env("SteamAppId", "294100")
        .env("SteamGameId", "294100")
        .arg("--steam-ugc")
        .stdin(Stdio::piped())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()?;
    child
        .stdin
        .take()
        .context("Cannot send Steam request")?
        .write_all(&serde_json::to_vec(&job)?)?;
    let start = Instant::now();
    while child.try_wait()?.is_none() {
        if start.elapsed().as_secs() > 100 {
            let _ = child.kill();
            let _ = child.wait();
            bail!("Steam timed out. Verify your connection and try again.");
        }
        sleep(Duration::from_millis(100))
    }
    let result: Result<Report, String> = serde_json::from_slice(
        &std::fs::read(answer)
            .context("Steam helper stopped. Check that Steam is running and signed in.")?,
    )?;
    result.map_err(anyhow::Error::msg)
}
pub fn helper() {
    let result: Result<Report, String> = (|| -> Result<Report> {
        let r: Request = serde_json::from_reader(std::io::stdin())?;
        ensure!(
            r.root.is_absolute()
                && matches!(
                    r.action.as_str(),
                    "subscribe" | "unsubscribe" | "repair" | "state" | "snapshot"
                ),
            "Invalid Steam request."
        );
        let lib = find_library(&r.root)?;
        // SAFETY: only the game installation's Steam API is loaded. Typed C functions
        // below follow the flat Steamworks ABI and are used before the library drops.
        unsafe { call(&lib, &r) }
    })()
    .map_err(|e| format!("{e:#}"));
    if let Ok(f) = std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open("reply.json")
    {
        let _ = serde_json::to_writer(f, &result);
    }
}
fn find_library(root: &Path) -> Result<PathBuf> {
    let names = if cfg!(windows) {
        vec![
            "RimWorldWin64_Data/Plugins/x86_64/steam_api64.dll",
            "RimWorldWin64_Data/Plugins/steam_api64.dll",
            "steam_api64.dll",
        ]
    } else if cfg!(target_os = "macos") {
        vec![
            "Contents/PlugIns/steam_api.bundle/Contents/MacOS/libsteam_api.dylib",
            "Contents/Frameworks/libsteam_api.dylib",
            "Contents/PlugIns/libsteam_api.dylib",
        ]
    } else {
        vec![
            "RimWorldLinux_Data/Plugins/libsteam_api.so",
            "RimWorldLinux_Data/Plugins/x86_64/libsteam_api.so",
            "RimWorldLinux.x86_64_Data/Plugins/x86_64/libsteam_api.so",
        ]
    };
    names
        .iter()
        .map(|name| root.join(name))
        .find(|p| p.is_file())
        .context("Cannot locate RimWorld’s Steam API. Check the Mods folder.")
}
type Ptr = *mut c_void;
unsafe fn call(path: &Path, r: &Request) -> Result<Report> {
    let mut log = if r.action == "snapshot" || r.guard.is_some() {
        Some(Tail::new(client_root()?.join("logs/workshop_log.txt")))
    } else {
        None
    };
    let lib = libloading::Library::new(path)?;
    macro_rules! api {
        ($name:expr,$sig:ty) => {
            *lib.get::<$sig>($name.as_bytes())?
        };
    }
    let interface = |kind: &str, high: usize, low: usize| -> Result<Ptr> {
        for v in (low..=high).rev() {
            let name = format!("SteamAPI_Steam{kind}_v{v:03}");
            if let Ok(f) = lib.get::<unsafe extern "C" fn() -> Ptr>(name.as_bytes()) {
                let p = f();
                if !p.is_null() {
                    return Ok(p);
                }
            }
        }
        bail!("No Steam {kind} interface found.")
    };
    let shutdown = api!("SteamAPI_Shutdown", unsafe extern "C" fn());
    if let Ok(init) = lib.get::<unsafe extern "C" fn(*mut u8) -> i32>(b"SteamAPI_InitFlat") {
        ensure!(
            init([0u8; 1024].as_mut_ptr()) == 0,
            "Open Steam and sign in to the account that owns RimWorld."
        );
    } else {
        ensure!(
            api!("SteamAPI_Init", unsafe extern "C" fn() -> bool)(),
            "Open Steam and sign in."
        );
    }
    let answer = (|| -> Result<Report> {
        let ugc = interface("UGC", 40, 10)?;
        let utils = interface("Utils", 20, 5)?;
        let callbacks = api!("SteamAPI_RunCallbacks", unsafe extern "C" fn());
        let state = api!(
            "SteamAPI_ISteamUGC_GetItemState",
            unsafe extern "C" fn(Ptr, u64) -> u32
        );
        let mut report = Report::default();
        if r.action == "snapshot" || r.guard.is_some() {
            let user = interface("User", 35, 10)?;
            let account = api!(
                "SteamAPI_ISteamUser_GetSteamID",
                unsafe extern "C" fn(Ptr) -> u64
            );
            let online = api!(
                "SteamAPI_ISteamUser_BLoggedOn",
                unsafe extern "C" fn(Ptr) -> bool
            );
            let listed = api!(
                "SteamAPI_ISteamUGC_GetSubscribedItems",
                unsafe extern "C" fn(Ptr, *mut u64, u32, bool) -> u32
            );
            let mut buffer = vec![0u64; 50000];
            let mut expected_count = None;
            let count_pattern = regex::Regex::new(r"Subscribed items.*Number of items: (\d+)")?;
            let mut stable = 0;
            let mut old = BTreeSet::new();
            report.account = account(user);
            ensure!(report.account != 0, "No signed-in Steam account.");
            let start = Instant::now();
            while stable < 8 {
                ensure!(
                    start.elapsed().as_secs() < 30
                        && online(user)
                        && account(user) == report.account,
                    "Steam did not confirm a complete subscription list for this account."
                );
                callbacks();
                for line in log
                    .as_mut()
                    .unwrap()
                    .read()?
                    .lines()
                    .filter(|line| line.contains("[AppID 294100]"))
                {
                    if line.contains("Requesting updated subscription list") {
                        expected_count = None;
                        stable = 0;
                    } else if let Some(c) = count_pattern.captures(line) {
                        expected_count = Some(c[1].parse::<usize>()?);
                        stable = 0;
                    }
                }
                let count = listed(ugc, buffer.as_mut_ptr(), buffer.len() as u32, true) as usize;
                ensure!(count < buffer.len(), "Incomplete Steam subscription list.");
                let now: BTreeSet<_> = buffer[..count].iter().copied().collect();
                if Some(count) == expected_count && count == now.len() && now == old {
                    stable += 1;
                } else {
                    stable = 0;
                }
                old = now;
                sleep(Duration::from_millis(300));
            }
            report.subscriptions = old;
            if let Some(expected) = &r.guard {
                ensure!(
                    report.account == expected.account
                        && report.subscriptions == expected.subscriptions,
                    "Steam account or subscriptions changed. No requests sent."
                );
            }
        }
        if !matches!(r.action.as_str(), "state" | "snapshot") {
            let remove = r.action == "unsubscribe";
            let name = if remove {
                "SteamAPI_ISteamUGC_UnsubscribeItem"
            } else {
                "SteamAPI_ISteamUGC_SubscribeItem"
            };
            let start = api!(name, unsafe extern "C" fn(Ptr, u64) -> u64);
            let completed = api!(
                "SteamAPI_ISteamUtils_IsAPICallCompleted",
                unsafe extern "C" fn(Ptr, u64, *mut bool) -> bool
            );
            let fetch = api!(
                "SteamAPI_ISteamUtils_GetAPICallResult",
                unsafe extern "C" fn(Ptr, u64, Ptr, i32, i32, *mut bool) -> bool
            );
            let mut pending: Vec<_> = r.ids.iter().map(|id| (*id, start(ugc, *id))).collect();
            let deadline = Instant::now() + Duration::from_secs(50);
            let mut failures = vec![];
            while !pending.is_empty() && Instant::now() < deadline {
                callbacks();
                pending.retain(|&(id, handle)| {
                    let mut failed = false;
                    if handle != 0 && !completed(utils, handle, &mut failed) {
                        return true;
                    }
                    // EResult followed by a uint64 file ID. Steam uses 4-byte packing on Unix.
                    let mut buffer = [0u64; 2];
                    let size = if cfg!(windows) { 16 } else { 12 };
                    if handle == 0 || failed {
                        failures.push(id);
                        return false;
                    }
                    if !fetch(
                        utils,
                        handle,
                        buffer.as_mut_ptr().cast(),
                        size,
                        if remove { 1315 } else { 1313 },
                        &mut failed,
                    ) || failed
                        || buffer[0] as u32 != 1
                        || if cfg!(windows) {
                            buffer[1]
                        } else {
                            (buffer[0] >> 32) | (buffer[1] << 32)
                        } != id
                    {
                        failures.push(id);
                    }
                    false
                });
                sleep(Duration::from_millis(50));
            }
            ensure!(
                pending.is_empty() && failures.is_empty(),
                "Steam did not confirm {} requests. Refresh before retrying.",
                pending.len() + failures.len()
            );
            if r.action == "repair" {
                let download = api!(
                    "SteamAPI_ISteamUGC_DownloadItem",
                    unsafe extern "C" fn(Ptr, u64, bool) -> bool
                );
                for &id in &r.ids {
                    ensure!(download(ugc, id, true), "Steam declined download {id}.");
                }
                let start = Instant::now();
                while start.elapsed().as_secs() < 15
                    && r.ids.iter().any(|id| state(ugc, *id) & 48 != 0)
                {
                    callbacks();
                    sleep(Duration::from_millis(300));
                }
            }
        }
        callbacks();
        for &id in &r.ids {
            report.states.insert(id.to_string(), state(ugc, id));
        }
        Ok(report)
    })();
    shutdown();
    answer
}
