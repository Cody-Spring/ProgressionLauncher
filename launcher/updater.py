"""Launcher self-update: GitHub release lookup, download and the Windows hand-off script."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .config import MAX_LAUNCHER_UPDATE_BYTES, RELEASES_URL, UPDATE_API_URL


@dataclass(frozen=True)
class LauncherUpdate:
    version: str
    tag: str
    asset: str
    checksum_available: bool

    @property
    def release_url(self) -> str:
        return f"{RELEASES_URL}/tag/{self.tag}"

    @property
    def download_url(self) -> str:
        return f"{RELEASES_URL}/download/{self.tag}/{self.asset}"


def launcher_version_key(version: str) -> tuple[tuple[int, ...], bool]:
    base, separator, _ = version.partition("-")
    parts = tuple(map(int, base.split(".")))
    return parts + (0,) * (3 - len(parts)), not separator


def select_update(releases, current_version: str, system: str, machine: str) -> LauncherUpdate | None:
    machine = machine.lower()
    # Asset names to look for, by tag suffix: "" is a regular release (vX.Y.Z), the others are test
    # pre-releases (vX.Y.Z-macos-test). "{}" is the version.
    if system == "win32" and machine in {"amd64", "x86_64"}:
        # From v0.5.1 the Windows build is plain ProgressionLauncher.exe; older releases carry the version.
        channels = {"": ("ProgressionLauncher.exe", "ProgressionLauncher-v{}.exe")}
    elif system == "darwin" and machine in {"arm64", "x86_64"}:
        # The Mac zip sits on the regular release beside the Windows exe. Before v1.0.4 Mac builds
        # had their own pre-release, still read so either works.
        mac_zip = "ProgressionLauncher-macOS-v{}-" + machine
        channels = {"": (mac_zip + ".zip", mac_zip + "-test.zip"), "-macos-test": (mac_zip + "-test.zip",)}
    elif system == "linux" and machine in {"amd64", "x86_64"}:
        channels = {"-linux-test": ("ProgressionLauncher-Linux-v{}-x86_64-test.tar.gz",)}
    else:
        return None

    newest = launcher_version_key(current_version)
    update = None
    for release in releases:
        tag = release.get("tag_name", "")
        match = re.fullmatch(r"v(\d+\.\d+(?:\.\d+)?)(-macos-test|-linux-test)?", tag)
        if not match or release.get("draft"):
            continue
        suffix = match[2] or ""
        if suffix not in channels or bool(release.get("prerelease")) != bool(suffix):
            continue
        version = match[1]
        key = launcher_version_key(version)
        if key <= newest:
            continue
        assets = {asset["name"] for asset in release.get("assets", []) if asset.get("state") == "uploaded"}
        asset = next((name for name in (pattern.format(version) for pattern in channels[suffix]) if name in assets), "")
        if asset:
            newest = key
            update = LauncherUpdate(version, tag, asset, asset + ".sha256" in assets)
    return update


def check_for_update(current_version: str, system: str, machine: str) -> LauncherUpdate | None:
    request = urllib.request.Request(UPDATE_API_URL, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": f"ProgressionLauncher/{current_version}",
    })
    with urllib.request.urlopen(request, timeout=8) as response:
        releases = json.loads(response.read(2 * 1024 * 1024 + 1))
    return select_update(releases, current_version, system, machine)


def open_release_asset(url: str):
    response = urllib.request.urlopen(url, timeout=20)
    destination = urllib.parse.urlsplit(response.geturl())
    if destination.scheme != "https" or destination.hostname not in {
        "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com",
    }:
        response.close()
        raise RuntimeError("GitHub redirected the update to an unexpected download host.")
    return response


def published_checksum(update: LauncherUpdate) -> str:
    if not update.checksum_available:
        raise RuntimeError("This release has no published checksum.")
    with open_release_asset(update.download_url + ".sha256") as response:
        checksum = response.read(1025).decode("ascii").strip()
    match = re.fullmatch(r"([0-9a-fA-F]{64})\s+\*?" + re.escape(update.asset), checksum)
    if not match:
        raise RuntimeError("The published checksum does not match the update filename.")
    return match[1].lower()


def download_verified(update: LauncherUpdate, target: Path, expected: str, progress, download_progress=None) -> None:
    """Download the release asset to target and check it against the published SHA-256."""
    digest = hashlib.sha256()
    downloaded = 0
    progress(f"Downloading Progression Launcher v{update.version}…")
    with open_release_asset(update.download_url) as response, target.open("xb") as stream:
        size = getattr(response, "headers", {}).get("Content-Length", "")
        total = int(size) if size and size.isdecimal() else None
        if total is not None and total > MAX_LAUNCHER_UPDATE_BYTES:
            raise RuntimeError("The launcher update is larger than expected.")
        next_report = 0.0
        while chunk := response.read(256 * 1024):
            downloaded += len(chunk)
            if downloaded > MAX_LAUNCHER_UPDATE_BYTES:
                raise RuntimeError("The launcher update is larger than expected.")
            digest.update(chunk)
            stream.write(chunk)
            if download_progress and time.monotonic() >= next_report:
                download_progress(downloaded, total)
                next_report = time.monotonic() + 0.2
    if download_progress:
        download_progress(downloaded, total)
    if digest.hexdigest() != expected:
        raise RuntimeError("The launcher update failed checksum verification.")


def mac_app_bundle(executable: Path) -> Path | None:
    """The .app a frozen Mac launcher runs from (…/Name.app/Contents/MacOS/Name), or None."""
    parts = executable.resolve().parents
    if len(parts) >= 3 and parts[0].name == "MacOS" and parts[1].name == "Contents" and parts[2].suffix == ".app":
        return parts[2]
    return None


def mac_update_blocker(bundle: Path | None) -> str:
    """Why this Mac launcher can't replace itself ("" when it can)."""
    if bundle is None:
        return "The launcher isn't running from its .app."
    if "/AppTranslocation/" in str(bundle):
        return "macOS is running the launcher from a temporary copy. Move it to Applications first."
    if not os.access(bundle.parent, os.W_OK) or not os.access(bundle, os.W_OK):
        return f"The launcher's folder ({bundle.parent}) can't be written to."
    return ""


def extract_app_zip(archive: Path, destination: Path) -> None:
    """ditto keeps the symlinks and signature inside the .app intact (zipfile would not)."""
    completed = subprocess.run(["/usr/bin/ditto", "-x", "-k", str(archive), str(destination)],
                               capture_output=True, text=True, errors="replace", timeout=300)
    if completed.returncode != 0:
        raise RuntimeError(f"Couldn't unpack the update: {(completed.stderr or completed.stdout).strip()}")


def stage_mac_update(update: LauncherUpdate, bundle: Path, progress, download_progress=None) -> tuple[Path, str]:
    """Download and unpack the new .app beside the running one (same disk, so the swap is a rename)."""
    expected = published_checksum(update)
    stage = Path(tempfile.mkdtemp(prefix=".progression-update-", dir=bundle.parent))
    try:
        archive = stage / "update.zip"
        download_verified(update, archive, expected, progress, download_progress)
        unpacked = stage / "unpacked"
        unpacked.mkdir()
        extract_app_zip(archive, unpacked)
        archive.unlink()
        apps = [path for path in unpacked.iterdir() if path.suffix == ".app" and path.is_dir()]
        if len(apps) != 1 or not (apps[0] / "Contents" / "MacOS" / bundle.stem).is_file():
            raise RuntimeError("The update doesn't contain the Progression Launcher app.")
        return apps[0], expected
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise


# Waits for the old launcher to quit, swaps the .app by renaming (keeping the old one until the
# new one has opened its window), and puts the old one back if the new one fails to start.
MAC_HANDOFF = r"""
target="$PROGRESSION_UPDATE_TARGET"
staged="$PROGRESSION_UPDATE_STAGED"
stage="$PROGRESSION_UPDATE_STAGE"
ready="$stage/launcher-ready"
previous="$stage/previous.app"
binary="$target/Contents/MacOS/$(basename "$target" .app)"
fail() {
  reason="$1"
  if [ -d "$previous" ]; then
    rm -rf "$target" && mv "$previous" "$target" && reason="$reason The previous version was restored."
  fi
  PYINSTALLER_RESET_ENVIRONMENT=1 nohup "$binary" >/dev/null 2>&1 &
  /usr/bin/osascript -e "display alert "Progression Launcher update failed" message "$reason"" >/dev/null 2>&1
  exit 1
}
for _ in $(seq 1 120); do kill -0 "$PROGRESSION_UPDATE_PID" 2>/dev/null || break; sleep 0.25; done
kill -0 "$PROGRESSION_UPDATE_PID" 2>/dev/null && { rm -rf "$stage"; exit 1; }
mv "$target" "$previous" || fail "The old version couldn't be moved aside."
mv "$staged" "$target" || fail "The new version couldn't be moved into place."
xattr -dr com.apple.quarantine "$target" >/dev/null 2>&1
PROGRESSION_UPDATE_READY="$ready" PYINSTALLER_RESET_ENVIRONMENT=1 nohup "$binary" >/dev/null 2>&1 &
child=$!
for _ in $(seq 1 240); do
  [ -e "$ready" ] && { rm -rf "$stage"; exit 0; }
  kill -0 "$child" 2>/dev/null || { [ -e "$ready" ] && { rm -rf "$stage"; exit 0; }; fail "The updated launcher closed before its window opened."; }
  sleep 0.25
done
fail "The updated launcher didn't confirm it started."
"""


def start_mac_handoff(bundle: Path, staged_app: Path) -> subprocess.Popen:
    stage = staged_app.parent.parent
    env = dict(os.environ, PROGRESSION_UPDATE_TARGET=str(bundle), PROGRESSION_UPDATE_STAGED=str(staged_app),
               PROGRESSION_UPDATE_STAGE=str(stage), PROGRESSION_UPDATE_PID=str(os.getpid()))
    env.pop("PROGRESSION_UPDATE_READY", None)
    return subprocess.Popen(["/bin/bash", "-c", MAC_HANDOFF], cwd=str(bundle.parent), env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=True)


def stage_windows_update(update: LauncherUpdate, executable: Path, progress, download_progress=None) -> tuple[Path, str]:
    expected = published_checksum(update)
    stage = Path(tempfile.mkdtemp(prefix=".progression-update-", dir=executable.parent))
    target = stage / "verified-update.exe"
    try:
        download_verified(update, target, expected, progress, download_progress)
        with target.open("rb") as stream:
            if stream.read(2) != b"MZ":
                raise RuntimeError("The update is not a Windows executable.")
        return target, expected
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise


# File.Replace makes the old executable the backup in the same operation.
# Retry sharing violations while the PyInstaller parent releases the old exe.
WINDOWS_HANDOFF = r"""
$ErrorActionPreference = 'Stop'
$target = $env:PROGRESSION_UPDATE_TARGET
$staged = $env:PROGRESSION_UPDATE_STAGED
$stage = [IO.Path]::GetDirectoryName($staged)
$parent = [IO.Path]::GetDirectoryName($target)
$ready = Join-Path $stage 'launcher-ready'
$backupDir = Join-Path $parent '.progression-launcher-backups'
$backup = Join-Path $backupDir ('ProgressionLauncher-' + [Guid]::NewGuid().ToString('N') + '.exe')
$oldExited = $false
$replaced = $false
$newLauncher = $null
try {
    $old = Get-Process -Id ([int]$env:PROGRESSION_UPDATE_PID) -ErrorAction SilentlyContinue
    if ($old -and -not $old.WaitForExit(30000)) { throw 'The previous launcher is still running.' }
    $oldExited = $true
    $hash = [Security.Cryptography.SHA256]::Create()
    $stream = [IO.File]::OpenRead($staged)
    try { $actual = [BitConverter]::ToString($hash.ComputeHash($stream)).Replace('-', '') }
    finally { $stream.Dispose(); $hash.Dispose() }
    if ($actual -ne $env:PROGRESSION_UPDATE_HASH) {
        throw 'The staged launcher failed checksum verification.'
    }
    [IO.Directory]::CreateDirectory($backupDir) | Out-Null
    for ($attempt = 0; ; $attempt++) {
        try {
            [IO.File]::Replace($staged, $target, $backup)
            $replaced = $true
            break
        } catch [IO.IOException] {
            if ($attempt -ge 39) { throw }
            Start-Sleep -Milliseconds 250
        }
    }
    $env:PYINSTALLER_RESET_ENVIRONMENT = '1'
    $env:PROGRESSION_UPDATE_READY = $ready
    try {
        $newLauncher = Start-Process -FilePath $target -WorkingDirectory $parent -PassThru
    } finally {
        Remove-Item Env:PROGRESSION_UPDATE_READY -ErrorAction SilentlyContinue
    }
    $timer = [Diagnostics.Stopwatch]::StartNew()
    while (-not [IO.File]::Exists($ready)) {
        if ($newLauncher.WaitForExit(250)) {
            if ([IO.File]::Exists($ready)) { break }
            throw 'The updated launcher closed before its main window opened.'
        }
        if ($timer.Elapsed.TotalSeconds -ge 60) {
            throw "The updated launcher is still running, but startup was not confirmed. Previous version: $backup"
        }
    }
} catch {
    $reason = $_.Exception.Message
    try {
        if (-not $newLauncher -or $newLauncher.HasExited) {
            if ($replaced) {
                [IO.File]::Replace($backup, $target, $staged)
                $reason += [Environment]::NewLine + 'The previous version was restored.'
            }
        }
        if ($oldExited -and (-not $newLauncher -or $newLauncher.HasExited)) {
            $env:PYINSTALLER_RESET_ENVIRONMENT = '1'
            Start-Process -FilePath $target -WorkingDirectory $parent
        }
    } catch {
        $reason += [Environment]::NewLine + $_.Exception.Message
    }
    Add-Type -AssemblyName System.Windows.Forms
    [Windows.Forms.MessageBox]::Show($reason, 'Progression Launcher update failed') | Out-Null
} finally {
    if ([IO.File]::Exists($staged)) { [IO.File]::Delete($staged) }
    if ([IO.File]::Exists($ready)) { [IO.File]::Delete($ready) }
    if ([IO.Directory]::Exists($stage)) { [IO.Directory]::Delete($stage) }
}
"""


def start_windows_handoff(executable: Path, staged: Path, checksum: str) -> subprocess.Popen:
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    encoded = base64.b64encode(WINDOWS_HANDOFF.encode("utf-16-le")).decode("ascii")
    env = dict(os.environ, PROGRESSION_UPDATE_TARGET=str(executable),
               PROGRESSION_UPDATE_STAGED=str(staged), PROGRESSION_UPDATE_HASH=checksum,
               PROGRESSION_UPDATE_PID=str(os.getpid()))
    return subprocess.Popen(
        [str(powershell), "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-EncodedCommand", encoded],
        cwd=str(executable.parent), env=env, creationflags=subprocess.CREATE_NO_WINDOW,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def confirm_launcher_startup(marker: Path) -> None:
    try:
        with marker.open("x", encoding="ascii") as stream:
            stream.write("ready\n")
    except OSError:
        pass  # The helper may have already stopped waiting.
