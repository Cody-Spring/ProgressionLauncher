"""Config profiles, play detection and per-value Ferny reviews. Never touches the game."""
import os
import json
import zipfile
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
import xml.etree.ElementTree as ET

from smoke_helpers import load_launcher

app = load_launcher("config_presets_smoke")


def blocked(action):
    try:
        action()
    except (RuntimeError, ValueError, OSError):
        return
    raise AssertionError("Unsafe operation succeeded")


def settings(volume, color, extra=""):
    return (f'<SettingsBlock><ModSettings Class="Example"><level>{volume}</level>'
            f'<color>{color}</color>{extra}</ModSettings></SettingsBlock>').encode()


def dictionary(entries):
    keys = "".join(f"<li>{k}</li>" for k in entries)
    values = "".join(f"<li>{v}</li>" for v in entries.values())
    return f"<root><keys>{keys}</keys><values>{values}</values></root>".encode()


def version(number):
    (pack / "Defs/Preset.xml").write_text(
        f"<Defs><ModlistConfigurator.ModlistPresetDef><defName>FernyConfigs3</defName>"
        f"<presetLabel>Ferny Configs</presetLabel><version>{number}</version>"
        "</ModlistConfigurator.ModlistPresetDef></Defs>")


filename = "Mod_123_ABC_Config.xml"
marker = "Mod_3586136174_ModlistConfigurator.xml"
d = app.FileReview(filename, dictionary({"a": 1, "b": 2}), dictionary({"b": 9, "a": 1}),
                   dictionary({"c": 3, "b": 2, "a": 8}), True)
assert len(d.changes) == 2 and not any(c.risk for c in d.changes)
root = ET.fromstring(d.output())
assert dict(zip([k.text for k in root.find("keys")], [v.text for v in root.find("values")])) == {
    "a": "8", "b": "9", "c": "3"}
d = app.FileReview(filename, b'<root a="1"><x>1</x><y>5</y></root>',
                   b'<root a="2"><x>1</x><y>8</y></root>', b'<root a="3"><z>42</z></root>', True)
assert sum(bool(c.risk) for c in d.changes) == 2
root = ET.fromstring(d.output())
assert root.get("a") == "2" and root.find("x") is None and root.findtext("y") == "8" and root.findtext("z") == "42"
assert not app.FileReview(filename, settings(1, 1), settings(2, 1), settings(2, 1), True).changes
assert not app.FileReview(filename, settings(1, 1), settings(2, 1), settings(1, 1), True).changes
d = app.FileReview("a.json", b'{"a":1,"b":{"x":3}}', b'{"a":2,"b":{"x":3}}', b'{"a":4,"b":{"x":5}}', True)
assert app.json.loads(d.output()) == {"a": 2, "b": {"x": 5}}
d = app.FileReview("a.json", b'{"Dismissed":["intro"]}', b'{"Dismissed":["intro","mine"]}',
                   b'{"Dismissed":["intro","new"]}', True)
assert set(app.json.loads(d.output())["Dismissed"]) == {"intro", "mine", "new"}
d = app.FileReview("RimHUD/Docked.xml", b'<Layout><Row a="1"/><Row b="1"/></Layout>',
                   b'<Layout><Row a="9"/><Row b="1"/></Layout>', b'<Layout><Row a="1"/><Row b="8"/></Layout>', True)
assert len(d.changes) == 1 and not d.changes[0].risk
assert [e.attrib for e in ET.fromstring(d.output())] == [{"a": "9"}, {"b": "8"}]

with tempfile.TemporaryDirectory() as temp, patch.object(app, "rimworld_is_running", return_value=False):
    app._DATA_DIR = Path(temp)
    for active in ("Default", "Other pack"):
        legacy = app.ConfigStore(Path(temp) / active)
        legacy.home.mkdir(parents=True)
        with zipfile.ZipFile(legacy.state, "w") as archive:
            archive.writestr("profile.json", json.dumps(dict(name=active, played_id=["Ferny", "7"],
                             pending_id=[], marker="", stamp=0)))
            archive.writestr("played/Mod_Test.xml", b"<old/>")
        app.Snapshot(name="Default", files={"Mod_Test.xml": b"<mine/>"}).save(legacy._preset("Default"))
        assert legacy.current().name == ("Current Configs" if active == "Default" else active)
        assert legacy.current().played["Mod_Test.xml"] == b"<old/>"
        assert "Default" not in legacy.presets() and "Current Configs" in legacy.presets()
        if active != "Default":
            assert legacy.named_snapshot("Current Configs").files["Mod_Test.xml"] == b"<mine/>"
        assert not legacy.folder.exists()
    cfg, pack = Path(temp) / "Config", Path(temp) / "3256902751"
    published = pack / "Settings"
    for folder in (cfg, pack / "Defs", published / "RimHUD", published / "ModFeatures"):
        folder.mkdir(parents=True)
    store = app.ConfigStore(cfg)
    result = SimpleNamespace(installed_package_ids={"a": app.AMC_PACKAGE, "b": app.FERNY_PACKAGE},
                             item_paths={"a": pack.parent / "3586136174", "b": pack}, mods_config_path=cfg / "ModsConfig.xml")
    sort = SimpleNamespace(package_ids=list(result.installed_package_ids.values()))
    assert not app.active_configs(result, SimpleNamespace(package_ids=[app.FERNY_PACKAGE]))
    assert app.active_configs(result, sort) == (pack, marker)

    def inspect():
        return app.check_configs(store, result, sort)

    version(1)
    live = cfg / filename
    live.write_bytes(settings(9, 1))
    for path in ["Prefs.xml", "ModsConfig.xml", "KeyPrefs.xml", "Other.txt"]:
        (cfg / path).write_bytes(b"unrelated")
    (published / filename).write_bytes(settings(1, 1))
    (published / "ModFeatures/test.json").write_bytes(b'{"a":1}')
    (published / "RimHUD/Config.xml").write_bytes(b"<Config><width>5</width></Config>")
    (published / "CameraPlusDefaultRules.xml").write_bytes(b"<ignored/>")
    history = app._record(None, ["AnotherPack", "5"], {})
    (cfg / marker).write_bytes(history)
    plan = inspect()
    assert plan.required and plan.unknown == 1 and not plan.conflicts and len(plan.reviews) == 3
    assert live.read_bytes() == settings(9, 1) and not store.state.exists()
    with patch.object(app, "rimworld_is_running", return_value=True):
        blocked(plan.apply)
    plan.apply()
    assert (cfg / "ModFeatures/test.json").exists() and (cfg / "RimHUD/Config.xml").exists()
    assert not (cfg / "CameraPlusDefaultRules.xml").exists()
    assert live.read_bytes() == settings(9, 1)
    registry = (cfg / marker).read_bytes()
    assert app._version(registry, "AnotherPack") == "5" and app._version(registry, "FernyConfigs3") == "1"
    assert b"<ModId>123_ABC</ModId>" in registry
    assert not inspect().required and not store.current().played_id, "Review or failed launch counted as played"
    stamp = store.current().stamp + 2_000_000_000
    os.utime(cfg / marker, ns=(stamp, stamp))  # AMC writes settings on startup
    assert not inspect().required and store.current().played[filename] == settings(1, 1)
    version(2)
    (published / filename).write_bytes(settings(5, 2))
    plan = inspect()
    assert plan.required and plan.conflicts == 1 and len(plan.reviews) == 1
    assert len(plan.reviews[0].changes) == 2
    version(3)
    blocked(plan.apply)
    version(2)
    live.write_bytes(settings(10, 1))
    blocked(plan.apply)
    plan = inspect()
    plan.apply()
    assert ET.parse(live).findtext(".//level") == "10" and ET.parse(live).findtext(".//color") == "2"
    assert store.current().played_id[-1] == "1" and not inspect().required
    saved = store.backup()
    store.save_as("My pack")
    live.write_bytes(settings(19, 3))
    (cfg / "Mod_extra.xml").write_bytes(b"<new/>")
    store.switch("Current Configs")
    assert not (cfg / "Mod_extra.xml").exists() and ET.parse(live).findtext(".//level") == "10"
    assert not inspect().required and store.current().played_id[-1] == "1"
    store.switch("My pack")
    assert live.read_bytes() == settings(19, 3) and (cfg / "Mod_extra.xml").exists()
    store.restore(saved)
    assert ET.parse(live).findtext(".//level") == "10" and store.current().name == "My pack"
    assert not (cfg / "Mod_extra.xml").exists()
    for path in ["Prefs.xml", "ModsConfig.xml", "KeyPrefs.xml", "Other.txt"]:
        assert (cfg / path).read_bytes() == b"unrelated"
    assert not app.managed_setting("ModFeatures/../../Prefs.xml")
    assert app.ConfigStore(cfg.parent / "Other").presets() == [app.FERNY_PRESET, "Current Configs"]
    # A write error after replacing a live file must roll back already written files.
    live.write_bytes(settings(55, 3))
    before = store.capture()
    original = os.replace
    with patch.object(app.os, "replace", wraps=original) as swap:
        def fail_state(src, dst):
            if dst == store.state:
                raise OSError("simulated disk failure")
            original(src, dst)
        swap.side_effect = fail_state
        blocked(lambda: store.restore(saved))
    assert store.capture() == before
    # Cancel in Play Now never advances the history or writes the live settings.
    version(4)
    ui = SimpleNamespace(after=lambda _, fn: fn(), render_result=lambda *args: None)
    with patch.object(app, "get_or_build_sort_result", return_value=sort), patch.object(app, "ConfigReviewDialog") as dialog:
        dialog.return_value.show.return_value = False
        try:
            app.review_before_launch(ui, result)
        except app.SetupCancelled:
            pass
        else:
            raise AssertionError("Cancelled review allowed launch")
    assert store.capture() == before
    fresh = app.ConfigStore(Path(temp) / "First run" / "Config")
    initial = app.inspect_ferny(fresh, pack, marker)
    assert not fresh.folder.exists() and initial.required
    initial.apply()
    assert (fresh.folder / filename).read_bytes() == (published / filename).read_bytes()
    assert not app.inspect_ferny(fresh, pack, marker).required
    # The built-in preset is always derived from the installed release.
    personal = store.capture()
    blocked(lambda: store.save_as("Ferny's Configs"))
    blocked(lambda: store.switch(app.FERNY_PRESET))
    assert store.capture() == personal
    store.switch(app.FERNY_PRESET, result)
    assert store.current().builtin and not store._preset(app.FERNY_PRESET).exists()
    assert live.read_bytes() == (published / filename).read_bytes()
    assert (cfg / "CameraPlusDefaultRules.xml").read_bytes() == b"<ignored/>"
    assert (cfg / "Prefs.xml").read_bytes() == b"unrelated"
    assert not inspect().required
    blocked(lambda: store.restore(saved))
    live.write_bytes(settings(999, 2))
    plan = inspect()
    assert plan.required and live.read_bytes() == settings(999, 2), "Scanning wrote game settings"
    (published / filename).write_bytes(settings(7, 2))
    blocked(plan.apply)
    with patch.object(app, "ConfigReviewDialog") as dialog:
        ui.progress = lambda *_: None
        app.review_before_launch(ui, result)
        assert live.read_bytes() == settings(7, 2)
        assert app.Snapshot.load(store.backups()[0]).files[filename] == settings(999, 2)
        count = len(store.backups())
        app.review_before_launch(ui, result)
        assert len(store.backups()) == count
        version(5)
        (published / "ModFeatures/test.json").write_bytes(b'{"a":42}')
        app.review_before_launch(ui, result)
        assert (cfg / "ModFeatures/test.json").read_bytes() == b'{"a":42}'
        assert app._version((cfg / marker).read_bytes(), "FernyConfigs3") == "5"
        dialog.assert_not_called()
    live.write_bytes(settings(77, 88))
    store.save_as("From Ferny")
    assert not store.current().builtin and not inspect().required
    store.switch(app.FERNY_PRESET, result)
    assert live.read_bytes() == settings(7, 2)
    store.switch("From Ferny")
    assert live.read_bytes() == settings(77, 88)
    store.switch(personal.name)
    assert store.capture().files == personal.files
    # Backups rotate across manual and automatic writes, separately from named presets.
    saved_names = store.presets()
    for index in range(7):
        live.write_bytes(settings(index, 4))
        store.backup()
    assert len(store.backups()) == 5
    assert [app.Snapshot.load(p).files[filename] for p in store.backups()] == [
        settings(i, 4) for i in (6, 5, 4, 3, 2)]
    store.restore(store.backups()[-1])
    assert live.read_bytes() == settings(2, 4) and len(store.backups()) == 5
    assert store.presets() == saved_names
    # Reconcile when there is no update. Ignore formatting and unrelated files,
    # compare only shared values, and reject stale plans.
    store.switch(app.FERNY_PRESET, result)
    store.save_as("Sandbox")
    live.write_bytes(settings(7, 2).replace(b"><", b">\n<"))
    (cfg / "Mod_Unrelated.xml").write_bytes(b"<irrelevant/>")
    assert not inspect().required and not app.compare_configs(store, result).count
    live.write_bytes(settings(99, 3, "<custom>keep</custom>"))
    comparison = app.compare_configs(store, result)
    assert comparison.count == 2 and comparison.selected == 0 and len(comparison.reviews) == 1
    level = next(c for c in comparison.reviews[0].changes if "level" in c.path)
    level.use_new = True
    comparison.apply()
    assert ET.parse(live).findtext(".//level") == "7"
    assert ET.parse(live).findtext(".//color") == "3" and ET.parse(live).findtext(".//custom") == "keep"
    assert not inspect().required and app.compare_configs(store, result).count == 1
    blocked(comparison.apply)
    live.write_bytes(settings(99, 3, "<custom>keep</custom>"))
    (cfg / "RimHUD/Config.xml").unlink()
    (cfg / "ModFeatures/test.json").write_bytes(b'{"mine":1}')
    comparison = app.compare_configs(store, result)
    assert comparison.count == 2 and len(comparison.reviews) == 1
    for change in comparison.reviews[0].changes:
        change.use_new = True
    comparison.apply()
    assert ET.parse(live).findtext(".//custom") == "keep" and not (cfg / "RimHUD/Config.xml").exists()
    assert not app.compare_configs(store, result).count
    assert (cfg / "ModFeatures/test.json").read_bytes() == b'{"mine":1}'
    store.switch(app.FERNY_PRESET, result)
    live.write_bytes(settings(99, 3))
    comparison = app.compare_configs(store, result)
    comparison.reviews[0].changes[0].use_new = True
    blocked(comparison.apply)
    comparison.apply("My mix")
    assert not store.current().builtin and store.current().name == "My mix"
    assert app.compare_configs(store, result).count == 1
    store.switch(personal.name)
    personal = store.capture()
    (published / "RimHUD/Config.xml").write_bytes(b"<broken>")
    blocked(lambda: store.switch(app.FERNY_PRESET, result))
    assert store.capture().files == personal.files

print("Config presets, rollback, startup history, XML/JSON value merges and launch cancellation passed")
