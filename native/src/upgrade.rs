// Only the launcher download for this OS and architecture can enter this path.
use crate::{pack, platform::*};
use anyhow::{ensure, Context, Result};
use serde_json::{json, Value};
use std::{fs, io::Read};
pub fn install() -> Result<Value> {
    let info = pack::update()?;
    let tag = info["tag"]
        .as_str()
        .context("No launcher update is available.")?;
    ensure!(
        info["checksummed"] == true,
        "No published checksum. Use the release page."
    );
    let asset = pack::asset();
    let url = format!(
        "https://github.com/Cody-Spring/ProgressionLauncher/releases/download/{tag}/{asset}"
    );
    let get = |url: &str, limit: u64| -> Result<Vec<u8>> {
        let r = pack::http()?.get(url).send()?.error_for_status()?;
        ensure!(
            matches!(
                r.url().host_str(),
                Some(
                    "github.com"
                        | "objects.githubusercontent.com"
                        | "release-assets.githubusercontent.com"
                )
            ),
            "Unexpected release host."
        );
        let mut data = vec![];
        r.take(limit + 1).read_to_end(&mut data)?;
        ensure!(data.len() as u64 <= limit, "Release asset is too large.");
        Ok(data)
    };
    let checksum = String::from_utf8(get(&format!("{url}.sha256"), 1024)?)?;
    let data = get(&url, 150 << 20)?;
    ensure!(
        checksum.trim() == format!("{}  {asset}", hash(&data)),
        "Release checksum mismatch. Nothing was installed."
    );
    let root = launcher_data().join("updates").join(stamp());
    fs::create_dir_all(&root)?;
    if cfg!(target_os = "macos") {
        atomic(&root.join(asset), &data)?;
        open::that(&root)?;
        return Ok(json!("Verified the macOS archive. Quit the launcher and replace the app with the downloaded copy."));
    }
    let (name, bytes) = executable(&asset, data)?;
    let current = std::env::current_exe()?;
    ensure!(
        current.file_name().is_some_and(|s| s == name),
        "Keep the original launcher filename for self-updates. Install the download manually."
    );
    let backup = root.join(format!("previous-{name}"));
    fs::copy(&current, &backup)?;
    ensure!(
        hash(fs::read(&current)?) == hash(fs::read(&backup)?),
        "Could not verify backup."
    );
    let next = root.join(name);
    atomic(&next, &bytes)?;
    fs::set_permissions(&next, fs::metadata(&current)?.permissions())?;
    self_replace::self_replace(&next)?;
    if fs::read(&current)? != bytes {
        self_replace::self_replace(&backup)?;
        anyhow::bail!("Update verification failed. Restored the old executable.");
    }
    Ok(json!(
        "Update verified. Close and reopen the launcher to use the new version."
    ))
}

fn executable(asset: &str, data: Vec<u8>) -> Result<(&str, Vec<u8>)> {
    ensure!(asset == pack::asset(), "Unexpected launcher download.");
    let (name, bytes) = if cfg!(windows) {
        (asset, data)
    } else {
        let name = "ProgressionLauncher-v2";
        let mut archive = zip::ZipArchive::new(std::io::Cursor::new(data))?;
        let mut file = archive.by_name(name)?;
        ensure!(file.size() < 150 << 20, "Unexpected update size.");
        let mut bytes = vec![];
        file.read_to_end(&mut bytes)?;
        (name, bytes)
    };
    ensure!(
        bytes.len() > 1024 && bytes.len() < 150 << 20,
        "Unexpected update size."
    );
    let magic = if cfg!(windows) {
        b"MZ".as_slice()
    } else {
        b"\x7fELF".as_slice()
    };
    ensure!(bytes.starts_with(magic), "Wrong application format.");
    Ok((name, bytes))
}

#[cfg(all(test, windows))]
#[test]
fn windows_updates_use_the_standalone_v2_only() {
    let asset = pack::asset();
    assert_eq!(asset, "ProgressionLauncher-v2.exe");
    let mut data = vec![0; 2048];
    data[..2].copy_from_slice(b"MZ");
    assert!(executable("ProgressionLauncher.exe", data.clone()).is_err());
    assert!(executable(&asset, b"MZ".to_vec()).is_err());
    assert!(executable(&asset, vec![0; 2048]).is_err());
    assert_eq!(
        executable(&asset, data.clone()).unwrap(),
        (asset.as_str(), data)
    );
}
