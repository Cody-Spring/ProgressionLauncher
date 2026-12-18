"""Offline Windows end-to-end checks. Never use a production executable."""

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET

import fixtures
from window import Window, sleep, out

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root.parent / "tests"))
from benchmark_ui import fixture

out.mkdir(exist_ok=True)
binary = root / "target/release/progression-native.exe"
if b"PROGRESSION_TEST_PROFILE" not in binary.read_bytes():
    raise RuntimeError("Build the native target with --features benchmark first")
shutil.copy2(binary, out / "native.exe")


def setup(data):
    fixture(data, 1200)
    profile = data / "beta"
    profile.mkdir()
    paths = {
        "local": str(data / "Game/Mods"),
        "workshop": str(data / "Workshop"),
        "config": str(data / "Config/ModsConfig.xml"),
    }
    (data / "appmanifest_294100.acf").touch()
    (profile / "profile.json").write_text(
        json.dumps(
            {"paths": paths, "options": {"check_pack": False, "check_launcher": False}}
        )
    )
    items = [
        {"item_id": str(10000000 + i), "title": f"Framework {i}", "collection": "Core"}
        for i in range(1140)
    ]
    (profile / "collections.json").write_text(json.dumps({"items": items}))
    about = data / "Game/Mods/10000001/About"
    shutil.copyfile(root / "art/Logo.png", about / "Preview.png")
    xml = about / "About.xml"
    xml.write_text(
        xml.read_text().replace(
            "</ModMetaData>",
            "<description>"
            + "Example description. " * 60
            + "</description></ModMetaData>",
        )
    )
    os.environ["PROGRESSION_TEST_PROFILE"] = str(profile)
    return profile


def check_live_resize(w):
    # Ask Windows to enter its sizing loop. Sample the Play button at the
    # moving right edge *before* ending the loop, without moving the mouse.
    w.send(0x112, 0xF002)  # WM_SYSCOMMAND, SC_SIZE + WMSZ_RIGHT
    sleep(0.25)
    try:
        for width, height in [(1260, 754), (1090, 685)]:
            w.resize(width, height)
            assert (w.w, w.hgt) == (width, height)
            red, green, blue = w.shot().getpixel((width - 49, 38))
            assert green > red + 30 and green > blue + 50
    finally:
        w.send(0x215)  # WM_CAPTURECHANGED
        w.send(0x1F)  # WM_CANCELMODE
        sleep(0.25)
        w.bounds()
        w.resize(1360, 820)


def capture(w, name):
    w.mouse(2, 2)
    sleep(0.45)
    assert w.p.poll() is None
    print(name, round(w.p.memory_info().private / 1048576, 1), "MiB private bytes")
    return w.shot(name)


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    data = Path(tmp)
    profile = setup(data)
    with Window("native") as w:
        sleep(0.75)
        im = capture(w, "main")
        assert im.getpixel((670, 278)) == (43, 63, 87)
        check_live_resize(w)
        w.click(800, 313)
        capture(w, "details")
        w.resize(960, 580)
        capture(w, "small")
        w.resize(1360, 820)
        w.click(1044, 465)
        w.click(1066, 42)
        capture(w, "settings")

        w.click(575, 180)
        capture(w, "locations")
        w.click(776, 180)
        capture(w, "home-empty")
        w.click(821, 263)
        capture(w, "modes")
        w.key(27)
        sleep(0.2)
        w.click(966, 180)
        capture(w, "advanced")
        w.resize(960, 580)
        capture(w, "advanced-small")
        w.resize(1360, 820)
        w.key(27)
        sleep(0.25)
        w.mouse(840, 313)
        w.mouse(840, 313, 516, 2)
        w.mouse(840, 313, 517)
        menu = capture(w, "menu")
        assert menu.getpixel((847, 325)) == (28, 40, 55)
        w.key(27)
        sleep(0.25)
        w.click(89, 797)
        capture(w, "configs")
        w.key(27)
        sleep(0.25)
        w.click(1244, 39)
        for _ in range(100):
            if (profile / "test-handoff").exists():
                break
            sleep(0.06)
        capture(w, "played")
        print((profile / "activity.log").read_text(encoding="utf8")[-350:])
        assert (profile / "test-handoff").read_text() == "294100"
        assert (
            len(ET.parse(data / "Config/ModsConfig.xml").findall("./activeMods/li"))
            == 1141
        )
        w.click(155, 143)
        for ch in "1174":
            w.key(ord(ch))
            sleep(0.10)
        assert capture(w, "search").getpixel((28, 248)) == (43, 63, 87)
        w.key(27)
        sleep(0.25)
        w.mouse(820, 313)
        w.mouse(820, 313, 513, 1)
        for x in range(810, 275, -45):
            w.mouse(x, 313, held=1)
            sleep(0.04)
        w.mouse(275, 313, held=1)
        w.mouse(275, 313, 514)
        sleep(0.4)
        assert capture(w, "drag").getpixel((28, 248)) == (43, 63, 87)
        w.key(13)
        sleep(0.35)
        assert capture(w, "restored").getpixel((670, 306)) == (43, 63, 87)
        assert (
            json.loads((profile / "profile.json").read_text())["options"]["panel"]
            == "closed"
        )
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    data = Path(tmp)
    config = fixtures.fixture(data)
    # One side stores a nested setting and the other an empty XML element.
    name = "Mod_3520130671_NiceBillTabMod.xml"
    block = '<SettingsBlock><ModSettings Class="NiceBillTab.Settings">{}</ModSettings></SettingsBlock>'
    (config.parent / name).write_text(
        block.format("<RecipeListMode>2</RecipeListMode>")
    )
    (data / "Game/Mods/103/Settings" / name).write_text(block.format(""))
    os.environ["PROGRESSION_TEST_PROFILE"] = str(data)
    with Window("native") as w:
        sleep(0.5)
        capture(w, "mixed")
        w.click(722, 254)
        sleep(0.4)
        assert (
            json.loads((data / "profile.json").read_text())["choices"]["100"]["steam"]
            is True
        )
        w.click(722, 254)
        sleep(0.4)
        w.click(74, 795)
        capture(w, "presets")

        w.mouse(388, 326)
        w.mouse(388, 326, 516, 2)
        w.mouse(388, 326, 517)
        preset_menu = capture(w, "preset-menu")
        assert preset_menu.getpixel((395, 338)) == (28, 40, 55)
        w.key(27)
        sleep(0.18)
        w.click(777, 237)
        capture(w, "backups")
        w.click(777, 237)
        w.click(1002, 632)
        capture(w, "review")
        w.resize(960, 580)
        capture(w, "review-small")
        w.resize(1360, 820)
        w.click(900, 170)
        w.click(1010, 728)
        assert "<scale>1</scale>" in (data / "Config/Mod_11_Test.xml").read_text()
        w.click(1002, 632)
        sleep(0.35)
        w.click(222, 301)  # Test, after NiceBillTabMod and Second
        w.click(622, 314)
        w.key(32)
        capture(w, "review-selected")
        w.click(1142, 728)
        for _ in range(60):
            if "<scale>2</scale>" in (data / "Config/Mod_11_Test.xml").read_text():
                break
            sleep(0.05)
        capture(w, "applied")
        updated = (data / "Config/Mod_11_Test.xml").read_text()
        assert "<scale>2</scale>" in updated and "<limit>20</limit>" in updated
        assert "<scale>1</scale>" in (data / "Config/Mod_12_Second.xml").read_text()
        print((data / "activity.log").read_text(encoding="utf8")[-370:])
        w.key(27)
        sleep(0.2)
        w.click(1125, 794)
        capture(w, "importmenu")
        w.key(40)  # Down to select the first menu item
        w.key(13)
        capture(w, "saves")

        w.click(625, 424)
        capture(w, "import")
        before = config.read_bytes()
        w.click(954, 765)
        for _ in range(80):
            if "import" in (data / "activity.log").read_text(encoding="utf8"):
                break
            sleep(0.06)
        capture(w, "imported")
        assert config.read_bytes() == before
        assert "import" in (data / "activity.log").read_text(encoding="utf8")
        w.click(1308, 796)
        for _ in range(80):
            if config.read_bytes() != before:
                break
            sleep(0.06)
        capture(w, "saved")
        assert {n.text for n in ET.parse(config).findall("./activeMods/li")} == {
            "example.mod1",
            "ludeon.rimworld",
        }
        cache = data / "collections.json"
        original = cache.read_bytes()
        (data / "collection-4001.json").write_text(
            json.dumps([{"item_id": "130", "title": "Extra"}])
        )
        w.click(1064, 40)
        w.click(774, 179)
        w.click(500, 263)
        for ch in "4001":
            w.key(ord(ch))
        w.key(13)
        capture(w, "home")
        assert cache.read_bytes() == original
        w.click(1045, 134)
        capture(w, "diff")
        assert json.loads(cache.read_bytes())["home"][0]["id"] == "4001"
        w.key(27)
        sleep(0.25)
        w.click(1064, 40)
        w.click(770, 177)
        w.click(800, 382)
        w.key(35)  # End selects Remove from Progression
        w.key(13)
        sleep(0.35)
        w.click(331, 382)
        capture(w, "home-edited")
    saved_pack = json.loads(cache.read_bytes())["home"][0]
    assert saved_pack["enabled"] is False and saved_pack["mode"] == "remove"
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    data = Path(tmp)
    config = fixtures.fixture(data)
    fixtures.classic_fixture(data, config)
    before = {p: p.read_bytes() for p in (data / "v1").rglob("*") if p.is_file()}
    os.environ["PROGRESSION_TEST_PROFILE"] = str(data)
    with Window("native") as w:
        sleep(0.4)
        capture(w, "migration")
        w.click(982, 587)
        sleep(0.6)
        capture(w, "migrated")
        assert all(p.read_bytes() == content for p, content in before.items())
        saved = json.loads((data / "profile.json").read_text())
        assert saved["options"]["workers"] == 7 and saved["options"]["side"] == "left"
        assert (
            saved["choices"]["126"]["mode"] == "pinned"
            and "101" not in saved["choices"]
        )
        assert (data / "v1-import.json").is_file()
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    data = Path(tmp)
    fixtures.fixture(data)
    os.environ["PROGRESSION_TEST_PROFILE"] = str(data)
    cache = data / "collections.json"
    cache.unlink()
    with Window("native") as w:
        sleep(0.85)
        capture(w, "first-error")
        assert not cache.exists()
        payload = {
            "items": [
                {"item_id": str(100 + i), "collection": name}
                for i, name in enumerate(("Core", "Content", "Cosmetics"))
            ]
        }
        (data / "first-collections.json").write_text(json.dumps(payload))
        w.key(9)
        w.key(13)
        sleep(1.4)
        capture(w, "first-ready")
        assert [i["collection"] for i in json.loads(cache.read_text())["items"]] == [
            "Core",
            "Content",
            "Cosmetics",
        ]
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    data = Path(tmp)
    fixtures.fixture(data)
    os.environ["PROGRESSION_TEST_PROFILE"] = tmp
    cache = data / "collections.json"
    catalog = json.loads(cache.read_bytes())
    catalog["home"] = [
        {
            "id": str(i + 4000),
            "title": title,
            "enabled": True,
            "mode": mode,
            "items": [{"item_id": str(k)} for k in ids],
        }
        for i, (title, mode, ids) in enumerate(
            [
                ("Colony essentials", "replace", range(100, 125)),
                ("Expanded storage", "add", range(125, 130)),
                ("Optional textures", "remove", [107, 111]),
            ]
        )
    ]
    cache.write_text(json.dumps(catalog))
    with Window("native") as w:
        sleep(0.5)
        w.click(1064, 40)
        w.click(770, 177)
        packs = capture(w, "home-modes")
        for i, rgb in enumerate([(150, 206, 255), (147, 221, 177), (255, 171, 158)]):
            assert packs.getpixel((307, 382 + 56 * i)) == rgb
print("Offline desktop checks passed")
