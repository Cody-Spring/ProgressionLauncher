"""Exercise the actual release helper subprocess against a temporary flat API stub."""

from pathlib import Path
from tempfile import TemporaryDirectory
from hashlib import sha256
import json
import platform
import shutil
import subprocess
import sys

BASE = Path(__file__).resolve().parents[1]
LIBRARY = {
    "win32": "RimWorldWin64_Data/Plugins/x86_64/steam_api64.dll",
    "darwin": "Contents/PlugIns/libsteam_api.dylib",
    "linux": "RimWorldLinux_Data/Plugins/libsteam_api.so",
}
with TemporaryDirectory() as tmp:
    root = Path(tmp).resolve()
    built = BASE / "target/release/progression-native"
    filename = {
        "win32": "ProgressionLauncher-v2.exe",
        "darwin": f"ProgressionLauncher-v2-macOS-{platform.machine()}.zip",
        "linux": "ProgressionLauncher-v2-Linux-x86_64.zip",
    }[sys.platform]
    staged = BASE.parent / "dist/native" / filename
    digest = sha256(staged.read_bytes()).hexdigest()
    checksum = staged.with_name(filename + ".sha256").read_text().strip()
    assert checksum == f"{digest}  {filename}"
    unpacked = root / "standalone"
    unpacked.mkdir()
    if sys.platform == "win32":
        assert staged.read_bytes() == built.with_suffix(".exe").read_bytes()
        EXE = unpacked / staged.name
        shutil.copyfile(staged, EXE)
    elif sys.platform == "darwin":
        subprocess.run(["ditto", "-x", "-k", staged, unpacked], check=True)
        app = unpacked / "Progression Launcher.app"
        subprocess.run(["codesign", "--verify", "--strict", app], check=True)
        EXE = app / "Contents/MacOS/ProgressionLauncher-v2"
    else:
        subprocess.run(["unzip", "-q", staged, "-d", unpacked], check=True)
        EXE = unpacked / "ProgressionLauncher-v2"
        assert EXE.read_bytes() == built.read_bytes()
    library = root / LIBRARY[sys.platform]
    library.parent.mkdir(parents=True)
    subprocess.run(
        [
            "rustc",
            "--edition=2021",
            "--crate-type=cdylib",
            BASE / "tests/steam_stub/lib.rs",
            "-o",
            library,
        ],
        cwd=BASE,
        check=True,
    )
    for action, ids in (
        ("state", [5]),
        ("subscribe", [10, 30]),
        ("repair", [11]),
        ("unsubscribe", [12]),
        ("subscribe", [77]),
    ):
        request = dict(root=str(root), action=action, ids=ids, guard=None)
        out = root / "reply.json"
        marker = root / "shutdown"
        subprocess.run(
            [EXE, "--steam-ugc"],
            input=json.dumps(request).encode(),
            check=True,
            timeout=10,
            cwd=root,
        )
        reply = json.loads(out.read_text())
        assert marker.is_file()
        if 77 in ids:
            assert "Err" in reply
        else:
            assert reply["Ok"]["states"] == {str(i): 5 for i in ids}, reply
        out.unlink()
        marker.unlink()
    print(
        "Steam helper process, state, batch subscribe, repair, unsubscribe and failure checks passed."
    )
