use anyhow::{bail, ensure, Context, Result};
use serde::{Deserialize, Serialize};
use std::{
    env, fs,
    io::Write,
    path::{Path, PathBuf},
    process::Command,
};

#[derive(Default, Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(default)]
pub struct Paths {
    pub local: PathBuf,
    pub workshop: PathBuf,
    pub config: PathBuf,
    pub steamcmd: PathBuf,
    pub game: PathBuf,
}

pub fn core_data() -> PathBuf {
    dirs::data_local_dir()
        .expect("User home directory")
        .join("ProgressionLauncher")
}
pub fn fixture() -> Option<PathBuf> {
    #[cfg(feature = "benchmark")]
    if let Some(path) = env::var_os("PROGRESSION_TEST_PROFILE") {
        return Some(path.into());
    }
    None
}
pub fn launcher_data() -> PathBuf {
    if let Some(path) = fixture() {
        return path;
    }
    core_data().with_file_name("ProgressionLauncherRust")
}
pub fn stamp() -> String {
    chrono::Local::now().format("%Y%m%d-%H%M%S-%6f").to_string()
}
pub fn hash(data: impl AsRef<[u8]>) -> String {
    use sha2::Digest;
    format!("{:x}", sha2::Sha256::digest(data))
}
pub fn valid_id(s: &str) -> bool {
    s.parse::<u64>().is_ok_and(|v| v > 0 && v.to_string() == s)
}
pub fn safe_dir(path: &Path) -> Result<()> {
    ensure!(path.is_absolute(), "Choose an absolute folder path.");
    if let Ok(m) = fs::symlink_metadata(path) {
        ensure!(
            m.is_dir() && !m.is_symlink(),
            "Refusing to change a linked folder at {}",
            path.display()
        );
        #[cfg(windows)]
        {
            use std::os::windows::fs::MetadataExt;
            ensure!(
                m.file_attributes() & 0x400 == 0,
                "Refusing to change a junction at {}",
                path.display()
            );
        }
    }
    Ok(())
}
pub fn atomic(path: &Path, bytes: &[u8]) -> Result<()> {
    let dir = path.parent().context("No parent folder")?;
    fs::create_dir_all(dir)?;
    let mut file = tempfile::NamedTempFile::new_in(dir)?;
    file.write_all(bytes)?;
    file.as_file().sync_all()?;
    file.persist(path)
        .with_context(|| format!("Cannot replace {}", path.display()))?;
    Ok(())
}
pub fn command(path: impl AsRef<std::ffi::OsStr>) -> Command {
    #[allow(unused_mut)]
    let mut c = Command::new(path);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        c.creation_flags(0x08000000);
    }
    c
}
pub fn ensure_idle() -> Result<()> {
    #[cfg(windows)]
    let out = command("tasklist.exe")
        .args(["/FI", "IMAGENAME eq RimWorld*", "/FO", "CSV"])
        .output()?;
    #[cfg(windows)]
    {
        ensure!(
            out.status.success(),
            "Could not verify whether RimWorld is running."
        );
        ensure!(
            !String::from_utf8_lossy(&out.stdout)
                .to_lowercase()
                .contains("\"rimworld"),
            "Close RimWorld first."
        );
    }
    #[cfg(not(windows))]
    {
        let status = command("pgrep")
            .args(["-if", r"(^|/)RimWorld[^/[:space:]]*([[:space:]]|$)"])
            .status()?;
        ensure!(
            status.code() == Some(1),
            "Close RimWorld first. The launcher could not verify a stopped game."
        );
    }
    Ok(())
}

#[cfg(windows)]
pub fn single_instance() -> Result<()> {
    use windows_sys::Win32::{
        Foundation::{GetLastError, ERROR_ALREADY_EXISTS},
        System::Threading::CreateMutexW,
    };
    let name: Vec<u16> = r"Local\ProgressionLauncher.V2.SingleInstance"
        .encode_utf16()
        .chain([0])
        .collect();
    // One instance per edition lets people compare both launchers side by side.
    unsafe {
        let h = CreateMutexW(std::ptr::null(), 0, name.as_ptr());
        ensure!(
            !h.is_null() && GetLastError() != ERROR_ALREADY_EXISTS,
            "Progression Launcher v2 is already open."
        );
    }
    Ok(())
}
#[cfg(not(windows))]
pub fn single_instance() -> Result<()> {
    fs::create_dir_all(launcher_data())?;
    let f = fs::OpenOptions::new()
        .create(true)
        .write(true)
        .truncate(false)
        .open(launcher_data().join("progression-launcher.lock"))?;
    f.try_lock()
        .context("Progression Launcher v2 is already open.")?;
    std::mem::forget(f);
    Ok(())
}

pub fn steam_roots() -> Vec<PathBuf> {
    let home = dirs::home_dir().unwrap_or_default();
    let mut roots = vec![];
    #[cfg(windows)]
    {
        use winreg::{enums::HKEY_CURRENT_USER, RegKey};
        if let Ok(key) = RegKey::predef(HKEY_CURRENT_USER).open_subkey(r"Software\Valve\Steam") {
            if let Ok(s) = key.get_value::<String, _>("SteamPath") {
                roots.push(PathBuf::from(s));
            }
        }
        for var in ["ProgramFiles(x86)", "ProgramFiles"] {
            if let Some(path) = env::var_os(var) {
                roots.push(PathBuf::from(path).join("Steam"));
            }
        }
    }
    roots.extend([
        home.join("Library/Application Support/Steam"),
        home.join(".steam/steam"),
        home.join(".local/share/Steam"),
        home.join(".var/app/com.valvesoftware.Steam/.local/share/Steam"),
        dirs::data_dir().unwrap_or_default().join("Steam"),
    ]);
    roots.retain(|r| r.is_dir());
    roots
}
fn choose(paths: Vec<PathBuf>) -> PathBuf {
    paths
        .iter()
        .find(|p| p.exists())
        .or_else(|| paths.first())
        .cloned()
        .unwrap_or_default()
}
fn config_path() -> PathBuf {
    let home = dirs::home_dir().unwrap_or_default();
    let roots = if cfg!(windows) {
        vec![home.join("AppData/LocalLow")]
    } else if cfg!(target_os = "macos") {
        let path = home.join("Library/Application Support/RimWorld/Config");
        if path.is_dir() {
            return path.join("ModsConfig.xml");
        }
        vec![home.join("Library/Application Support")]
    } else {
        vec![
            dirs::config_dir().unwrap_or_default().join("unity3d"),
            home.join(".config/unity3d"),
            home.join(".var/app/com.valvesoftware.Steam/config/unity3d"),
        ]
    };
    choose(
        roots
            .into_iter()
            .map(|r| r.join("Ludeon Studios/RimWorld by Ludeon Studios/Config"))
            .collect(),
    )
    .join("ModsConfig.xml")
}
pub fn cmd_name() -> &'static str {
    if cfg!(windows) {
        "steamcmd.exe"
    } else {
        "steamcmd.sh"
    }
}
pub fn libraries() -> Vec<PathBuf> {
    let mut roots = steam_roots();
    let re = regex::Regex::new(r#"(?i)"path"\s*"([^"]+)""#).unwrap();
    for root in roots.clone() {
        for sub in ["steamapps", "config"] {
            if let Ok(s) = fs::read_to_string(root.join(sub).join("libraryfolders.vdf")) {
                for capture in re.captures_iter(&s) {
                    let p = PathBuf::from(capture[1].replace("\\\\", "\\"));
                    if p.is_absolute() && p.is_dir() && !roots.contains(&p) {
                        roots.push(p);
                    }
                }
                break;
            }
        }
    }
    roots.sort_by_key(|r| !r.join("steamapps/appmanifest_294100.acf").is_file());
    roots
}
pub fn detect() -> Paths {
    let roots = libraries();
    let mut paths = Paths {
        config: config_path(),
        ..Default::default()
    };
    for r in &roots {
        let game = r.join("steamapps/common/RimWorld");
        for sub in [
            "Mods",
            "RimWorld.app/Mods",
            "RimWorld.app/Contents/Resources/Mods",
            "RimWorldMac.app/Mods",
            "RimWorldMac.app/Contents/Resources/Mods",
        ] {
            let dir = game.join(sub);
            if dir.is_dir() && paths.local.as_os_str().is_empty() {
                paths.local = dir;
                paths.workshop = r.join("steamapps/workshop/content/294100");
            }
        }
    }
    if paths.workshop.as_os_str().is_empty() {
        paths.workshop = choose(
            roots
                .iter()
                .map(|r| r.join("steamapps/workshop/content/294100"))
                .collect(),
        );
    }
    paths.steamcmd = find_steamcmd();
    paths.normalize();
    paths
}

pub fn steamcmd_in(path: &Path) -> Option<PathBuf> {
    if !path.is_absolute() {
        return None;
    }
    let names: &[&str] = if cfg!(windows) {
        &["steamcmd.exe"]
    } else {
        &["steamcmd.sh", "steamcmd"]
    };
    if path.is_file() && names.iter().any(|name| path.ends_with(name)) {
        return Some(path.into());
    }
    names
        .iter()
        .map(|name| path.join(name))
        .find(|p| p.is_file())
}

fn find_steamcmd() -> PathBuf {
    let mut candidates = vec![launcher_data().join("steamcmd")];
    if fixture().is_some() {
        return steamcmd_in(&candidates[0]).unwrap_or_default();
    }
    if let Some(path) = env::var_os("STEAMCMD") {
        candidates.push(path.into());
    }
    if let Ok(data) = fs::read(core_data().join("settings.json")) {
        if let Ok(settings) = serde_json::from_slice::<serde_json::Value>(&data) {
            if let Some(path) = settings["steamcmd_path"].as_str() {
                candidates.push(path.into());
            }
        }
    }
    candidates.push(core_data().join("SteamCMD"));
    if let Some(dir) = env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(Path::to_owned))
    {
        candidates.push(dir.join("steamcmd"));
        candidates.push(dir);
    }
    if let Some(path) = env::var_os("PATH") {
        candidates.extend(env::split_paths(&path));
    }
    if let Some(home) = dirs::home_dir() {
        for sub in [
            "steamcmd",
            "SteamCMD",
            "scoop/apps/steamcmd/current",
            ".steam/steamcmd",
        ] {
            candidates.push(home.join(sub));
        }
    }
    if cfg!(windows) {
        if let Some(dir) = dirs::data_local_dir() {
            candidates.extend([dir.join("SteamCMD"), dir.join("Programs/SteamCMD")]);
        }
        if let Some(dir) = env::var_os("ProgramData") {
            candidates.push(PathBuf::from(dir).join("chocolatey/lib/steamcmd/tools"));
        }
        for var in ["ProgramFiles(x86)", "ProgramFiles"] {
            if let Some(dir) = env::var_os(var) {
                candidates.push(PathBuf::from(dir).join("SteamCMD"));
            }
        }
        for dir in steam_roots() {
            candidates.push(dir.join("steam"));
            candidates.push(dir);
        }
        candidates.push(r"C:\SteamCMD".into());
    } else {
        candidates.extend(
            [
                "/usr/games",
                "/usr/bin",
                "/usr/local/bin",
                "/opt/homebrew/bin",
            ]
            .map(PathBuf::from),
        );
    }
    candidates
        .iter()
        .find_map(|p| steamcmd_in(p))
        .unwrap_or_default()
}

impl Paths {
    pub fn normalize(&mut self) {
        #[cfg(windows)]
        for path in [
            &mut self.local,
            &mut self.workshop,
            &mut self.config,
            &mut self.steamcmd,
            &mut self.game,
        ] {
            if let Some(s) = path.to_str() {
                *path = s.replace('/', "\\").into();
            }
        }
    }

    pub fn fill_missing(&mut self) {
        if self.local.as_os_str().is_empty()
            || self.config.as_os_str().is_empty()
            || self.workshop.as_os_str().is_empty() && self.game.as_os_str().is_empty()
        {
            let detected = detect();
            for (saved, found) in [
                (&mut self.local, detected.local),
                (&mut self.workshop, detected.workshop),
                (&mut self.config, detected.config),
            ] {
                if saved.as_os_str().is_empty() {
                    *saved = found;
                }
            }
            if !self.steamcmd.is_file() {
                self.steamcmd = detected.steamcmd;
            }
        } else if !self.steamcmd.is_file() {
            self.steamcmd = find_steamcmd();
        }
        self.normalize();
    }

    pub fn game_root(&self) -> Result<&Path> {
        let p = self
            .local
            .parent()
            .context("Choose RimWorld’s Mods folder in Settings.")?;
        if p.ends_with("Contents/Resources") {
            Ok(p.parent().unwrap().parent().unwrap())
        } else {
            Ok(p)
        }
    }
    pub fn config_dir(&self) -> Result<&Path> {
        ensure!(
            self.config.is_absolute() && self.config.ends_with("ModsConfig.xml"),
            "Choose a Config folder in Settings."
        );
        self.config.parent().context("Invalid Config folder")
    }
    pub fn validate(&self) -> Result<()> {
        self.config_dir()?;
        ensure!(
            self.local.is_dir() && self.local.is_absolute() && self.workshop != self.local,
            "Choose separate Mods and Workshop folders in Settings."
        );
        if !self.game.as_os_str().is_empty() {
            ensure!(
                is_game(&self.game),
                "Choose the RimWorld executable in Settings."
            );
        }
        Ok(())
    }
    pub fn launch_ready(&self) -> Result<()> {
        self.validate()?;
        if self.game.as_os_str().is_empty() {
            ensure!(
                self.game_root()?
                    .ancestors()
                    .any(|p| p.join("appmanifest_294100.acf").is_file()),
                "Steam installation not found. Select the RimWorld executable in Settings."
            );
        }
        Ok(())
    }
    pub fn launch(&self) -> Result<()> {
        self.launch_ready()?;
        #[cfg(feature = "benchmark")]
        if let Some(dir) = fixture() {
            return atomic(&dir.join("test-handoff"), b"294100");
        }
        if !self.game.as_os_str().is_empty() {
            command(&self.game)
                .current_dir(self.game.parent().unwrap())
                .spawn()?;
        } else {
            open::that("steam://rungameid/294100")?;
        }
        Ok(())
    }
}
pub fn is_game(p: &Path) -> bool {
    p.is_file()
        && p.is_absolute()
        && [
            "rimworldwin64.exe",
            "rimworldwin32.exe",
            "rimworldwin.exe",
            "rimworld.exe",
            "rimworldlinux",
            "rimworldlinux.x86_64",
            "rimworld.x86_64",
            "rimworld",
            "rimworldmac",
        ]
        .contains(
            &p.file_name()
                .unwrap_or_default()
                .to_string_lossy()
                .to_lowercase()
                .as_str(),
        )
}

pub fn pick(paths: &mut Paths, key: &str, dialog: rfd::FileDialog) -> Result<()> {
    let d = dialog.set_title(format!("Choose {key}"));
    match key {
        "game" => {
            if let Some(p) = d.pick_file() {
                ensure!(is_game(&p), "Select the RimWorld executable.");
                if let Some(dir) = p.parent() {
                    for sub in [
                        dir.join("Mods"),
                        dir.join("../Resources/Mods"),
                        dir.join("../../Mods"),
                    ] {
                        if sub.is_dir() {
                            paths.local = fs::canonicalize(sub)?;
                            break;
                        }
                    }
                }
                paths.game = p;
            }
        }
        "steam" => paths.game = PathBuf::new(),
        "steamcmd" => {
            if let Some(p) = d.pick_file() {
                ensure!(
                    p.ends_with(cmd_name()) || p.ends_with("steamcmd"),
                    "Select SteamCMD."
                );
                paths.steamcmd = p;
            }
        }
        "config" => {
            if let Some(p) = d.pick_folder() {
                paths.config = p.join("ModsConfig.xml");
            }
        }
        "local" | "workshop" => {
            if let Some(p) = d.pick_folder() {
                if key == "local" {
                    ensure!(paths.workshop != p, "The folders must be different.");
                    paths.local = p;
                } else {
                    ensure!(paths.local != p, "The folders must be different.");
                    paths.workshop = p;
                }
            }
        }
        "detect" => *paths = detect(),
        _ => bail!("Unknown location"),
    }
    paths.normalize();
    Ok(())
}
// Follow only events generated by this operation. Keep an incomplete final line
// until the Steam client has finished writing it.
pub struct Tail {
    path: PathBuf,
    offset: u64,
    partial: Vec<u8>,
}
impl Tail {
    pub fn new(path: PathBuf) -> Self {
        let offset = path.metadata().map_or(0, |m| m.len());
        Self {
            path,
            offset,
            partial: Vec::new(),
        }
    }
    pub fn read(&mut self) -> Result<String> {
        use std::io::{Read, Seek, SeekFrom};
        let mut file = fs::File::open(&self.path)?;
        if file.metadata()?.len() < self.offset {
            self.offset = 0;
            self.partial.clear();
        }
        file.seek(SeekFrom::Start(self.offset))?;
        let n = file.take(1024 * 1024).read_to_end(&mut self.partial)?;
        self.offset += n as u64;
        ensure!(self.partial.len() <= 2 << 20, "Unreadable Steam log");
        let end = self
            .partial
            .iter()
            .rposition(|&b| b == b'\n')
            .map_or(0, |i| i + 1);
        let out = String::from_utf8_lossy(&self.partial[..end]).into_owned();
        self.partial.drain(..end);
        Ok(out)
    }
}
pub fn client_root() -> Result<PathBuf> {
    let roots: std::collections::BTreeSet<_> = steam_roots()
        .into_iter()
        .filter(|p| p.join("logs/workshop_log.txt").is_file())
        .filter_map(|p| p.canonicalize().ok())
        .collect();
    ensure!(
        roots.len() == 1,
        "Cannot identify a single Steam client. Use normal subscriptions."
    );
    Ok(roots.into_iter().next().unwrap())
}
#[test]
fn tail_ignores_old_data_handles_split_lines_and_rotation() {
    let dir = tempfile::tempdir().unwrap();
    let p = dir.path().join("log");
    fs::write(&p, b"old\n").unwrap();
    let mut t = Tail::new(p.clone());
    fs::write(&p, b"old\nnew\ninc").unwrap();
    assert_eq!(t.read().unwrap(), "new\n");
    fs::write(&p, b"old\nnew\nincoming\n").unwrap();
    assert_eq!(t.read().unwrap(), "incoming\n");
    fs::write(&p, b"rotated\n").unwrap();
    assert_eq!(t.read().unwrap(), "rotated\n");
}

#[test]
fn steamcmd_accepts_installed_folder_or_executable() {
    let root = tempfile::tempdir().unwrap();
    let bin = root.path().join(cmd_name());
    assert!(steamcmd_in(root.path()).is_none());
    fs::write(&bin, []).unwrap();
    assert_eq!(steamcmd_in(root.path()).unwrap(), bin);
    assert_eq!(steamcmd_in(&bin).unwrap(), bin);
    assert!(steamcmd_in(Path::new("")).is_none());
}

#[cfg(windows)]
#[test]
fn saved_paths_use_native_separators() {
    let mut p = Paths {
        local: r"C:/steam\steamapps/common/RimWorld\Mods".into(),
        ..Default::default()
    };
    p.normalize();
    assert_eq!(
        p.local.to_str().unwrap(),
        r"C:\steam\steamapps\common\RimWorld\Mods"
    );
}
