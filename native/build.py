"""Build and package the native launcher for the host OS and architecture."""

import hashlib
import os
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from pathlib import Path

root = Path(__file__).resolve().parent
dist = root.parent / "dist/native"
name = "ProgressionLauncher-v2"
windows = sys.platform == "win32"
suffix = ".exe" if windows else ""
exe = root / "target/release" / ("progression-native" + suffix)
env = dict(os.environ)
if windows:
    # The prebuilt Skia archive links to the dynamic MSVC runtime.
    env["RUSTFLAGS"] = (
        env.get("RUSTFLAGS", "") + " -C target-feature=-crt-static"
    ).strip()


def cargo(command, *args):
    subprocess.run(
        ["cargo", command, "--locked", "--release", *args],
        cwd=root,
        env=env,
        check=True,
    )


def mac_bundle(output, arch):
    version = tomllib.loads((root / "Cargo.toml").read_text())["package"]["version"]
    with tempfile.TemporaryDirectory() as tmp:
        app = Path(tmp) / "Progression Launcher.app"
        contents = app / "Contents"
        binary = contents / "MacOS" / name
        binary.parent.mkdir(parents=True)
        (contents / "Resources").mkdir()
        shutil.copy2(exe, binary)
        shutil.copy2(root.parent / "assets/launcher.icns", contents / "Resources")
        info = {
            "CFBundlePackageType": "APPL",
            "CFBundleIdentifier": "app.progression.launcher.v2",
            "CFBundleName": "Progression Launcher",
            "CFBundleExecutable": name,
            "CFBundleIconFile": "launcher.icns",
            "CFBundleShortVersionString": version.split("-")[0],
            "CFBundleVersion": version.replace("-rc.", "b"),
            "NSHighResolutionCapable": True,
        }
        (contents / "Info.plist").write_bytes(plistlib.dumps(info))
        subprocess.run(["lipo", binary, "-verify_arch", arch], check=True)
        subprocess.run(["codesign", "--force", "--sign", "-", app], check=True)
        subprocess.run(["codesign", "--verify", "--strict", app], check=True)
        subprocess.run(["ditto", "-c", "-k", "--keepParent", app, output], check=True)


def package():
    if b"PROGRESSION_TEST_PROFILE" in exe.read_bytes():
        raise RuntimeError("Refusing to stage an offline test build")
    dist.mkdir(exist_ok=True, parents=True)
    arch = platform.machine().lower()
    if windows and arch in ("amd64", "x86_64"):
        output = dist / f"{name}.exe"
        shutil.copy2(exe, output)
    elif sys.platform == "darwin" and arch in ("arm64", "x86_64"):
        output = dist / f"{name}-macOS-{arch}.zip"
        mac_bundle(output, arch)
    elif sys.platform == "linux" and arch == "x86_64":
        output = dist / f"{name}-Linux-x86_64.zip"
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.write(exe, name)
            archive.write(root / "GUIDE.md", "GUIDE.md")
    else:
        raise RuntimeError(f"Unsupported target {sys.platform} {arch}")
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    Path(str(output) + ".sha256").write_text(
        f"{digest}  {output.name}\n", encoding="ascii", newline="\n"
    )
    print(output, digest)


if __name__ == "__main__":
    if sys.argv[1:] == ["--desktop-test"]:
        if not windows:
            raise SystemExit("The desktop driver requires Windows.")
        cargo("build", "--features", "benchmark")
        subprocess.run(
            [sys.executable, "-X", "utf8", "tests/desktop_test.py"],
            cwd=root,
            check=True,
        )
    elif sys.argv[1:] == ["--test"]:
        cargo("test")
    elif sys.argv[1:]:
        raise SystemExit("Usage: python build.py [--test | --desktop-test]")
    else:
        cargo("build")
        package()
