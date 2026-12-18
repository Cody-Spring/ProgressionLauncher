"""Review controls and preset manager on real Tk widgets with an isolated Config folder."""
from pathlib import Path
from types import SimpleNamespace
import tempfile
from unittest.mock import patch

from smoke_helpers import load_launcher

app = load_launcher("config_review_ui_smoke")
app.AUTO_PACK_CHECK = app.AUTO_FOLDER_WATCH = False

with tempfile.TemporaryDirectory() as temp, patch.object(app.ProgressorApp, "load_installed_on_startup"):
    root = app._DATA_DIR = Path(temp)
    for attr in ("SETTINGS_PATH", "ALWAYS_ENABLED_PATH", "DISABLED_MODS_PATH", "LOCAL_METADATA_CACHE_PATH",
                 "SORT_CACHE_PATH", "ACTION_HISTORY_PATH", "ACTIVITY_LOG_PATH", "CACHE_PATH", "MOD_SOURCES_PATH"):
        setattr(app, attr, root / (attr + ".json"))
    cfg, pack = root / "Config", root / "3256902751"
    for folder in (cfg, pack / "Defs", pack / "Settings"):
        folder.mkdir(parents=True)
    (pack / "Defs/Preset.xml").write_text(
        "<Defs><ModlistConfigurator.ModlistPresetDef><defName>Ferny</defName><presetLabel>Ferny Configs</presetLabel>"
        "<version>8</version></ModlistConfigurator.ModlistPresetDef></Defs>")
    marker = "Mod_3586136174_ModlistConfigurator.xml"
    name = "Mod_123_CameraPlus.xml"
    (cfg / marker).write_bytes(app._record(None, ["Ferny", "7"], {}))
    (cfg / name).write_bytes(b"<Camera><speed>8</speed><zoom>5</zoom></Camera>")
    (pack / "Settings" / name).write_bytes(b"<Camera><speed>3</speed><zoom>6</zoom></Camera>")
    (pack / "Settings/Mod_222_Other.xml").write_bytes(b"<Other><height>5</height></Other>")
    store = app.ConfigStore(cfg)
    app.Snapshot(played={name: b"<Camera><speed>1</speed><zoom>5</zoom></Camera>"},
                 played_id=["Ferny", "7"]).save(store.state)
    result = SimpleNamespace(required={}, item_paths={"a": pack, "b": root / "3586136174"},
                             installed_package_ids={"a": app.FERNY_PACKAGE, "b": app.AMC_PACKAGE},
                             mods_config_path=cfg / "ModsConfig.xml")
    sort = SimpleNamespace(package_ids=list(result.installed_package_ids.values()))
    ui = app.ProgressorApp()
    ui.mods_config_path.set(str(result.mods_config_path))
    errors = []
    ui.report_callback_exception = lambda *error: errors.append(error)
    ui.update()
    assert ui.config_button.winfo_ismapped() and not ui.config_panel.winfo_ismapped()
    check = lambda: app.check_configs(store, result, sort)
    ui.refresh_configs(result, sort)
    ui.config_read.result(timeout=5)
    ui.after(120, ui.quit)
    ui.mainloop()
    assert ui.config_banner.winfo_ismapped() and "1 conflicting" in ui.config_notice.cget("text")
    assert ui.config_button.cget("text") == "Manage Configs"
    manager = app.ConfigManager(ui, store, check, result)
    manager.win.deiconify()
    ui.update()
    assert manager.review.winfo_ismapped()
    assert manager.hint.cget("text") == ""
    with patch.object(app.simpledialog, "askstring", return_value="Adventure"):
        manager.save_as()
    assert not hasattr(manager, "history")
    backups = app.BackupDialog(manager)
    backups.win.deiconify()
    ui.update()
    backups.create()
    assert manager.presets.selection() == ("Adventure",) and len(backups.history.get_children()) == 1
    backups.win.destroy()
    manager.presets.selection_set("Current Configs")
    manager.selected()
    with patch.object(app, "rimworld_is_running", return_value=False):
        manager.switch_selected()
    assert manager.active == "Current Configs" and len(store.backups()) == 2
    assert manager.presets.set("Current Configs", "Status") == "Active"
    assert app.FERNY_PRESET in manager.presets.get_children()
    manager.presets.selection_set(app.FERNY_PRESET)
    manager.selected()
    assert "Play Now" in manager.hint.cget("text")
    with patch.object(app, "rimworld_is_running", return_value=False):
        manager.switch_selected()
        assert manager.builtin and "Matches installed" in manager.status.cget("text")
        manager.presets.selection_set("Current Configs")
        manager.selected()
        manager.switch_selected()
    manager.win.destroy()
    dialog = app.ConfigReviewDialog(ui, check(), result)
    dialog.win.deiconify()
    ui.update()
    assert len(dialog.mods.get_children()) == len(dialog.values.get_children()) == 2
    assert "speed" in dialog.detail.get("1.0", "end")
    dialog.only_risk.set(True)
    dialog.filter()
    ui.update()
    assert len(dialog.mods.get_children()) == len(dialog.values.get_children()) == 1
    dialog.toggle()
    assert dialog.current.changes[0].use_new
    dialog.choose(False)
    assert not any(c.use_new for c in dialog.current.changes)
    dialog.choose(None)
    assert [c.use_new for c in dialog.current.changes] == [False, True]
    dialog.search.set("no such file")
    assert not dialog.mods.get_children()
    with patch.object(app, "rimworld_is_running", return_value=False):
        dialog.apply()
    assert dialog.applied and not check().required
    assert app.ET.parse(cfg / name).findtext("speed") == "8" and app.ET.parse(cfg / name).findtext("zoom") == "6"
    manager = app.ConfigManager(ui, store, check, result)
    manager.win.deiconify()
    manager.comparison_read.result(timeout=5)
    ui.after(120, ui.quit)
    ui.mainloop()
    assert "1 setting differs" in manager.difference.cget("text") and manager.compare.instate(["!disabled"])
    assert not manager.review.winfo_ismapped()
    dialog = app.ConfigReviewDialog(manager.win, manager.comparison, result)
    dialog.win.deiconify()
    ui.update()
    assert dialog.apply_button.instate(["disabled"])
    dialog.toggle()
    assert dialog.apply_button.instate(["!disabled"])
    with patch.object(app, "rimworld_is_running", return_value=False):
        dialog.apply()
    assert app.ET.parse(cfg / name).findtext("speed") == "3" and not check().required
    def context(row, gesture="<Button-3>"):
        ui.update()
        x, y, w, h = manager.presets.bbox(row)
        with patch.object(manager.preset_menu, "tk_popup") as menu:
            manager.presets.event_generate(gesture, x=x+10, y=y+h//2)
            menu.assert_called_once()
        assert manager.presets.selection() == (row,)
        return {manager.preset_menu.entrycget(i, "label"): i
                for i in range(manager.preset_menu.index("end")+1) if manager.preset_menu.type(i) == "command"}

    assert "Rename…" not in context(app.FERNY_PRESET)
    assert "Delete preset…" not in context("Current Configs")
    if app.sys.platform == "darwin":
        for gesture in ("<Control-Button-1>", "<Button-2>"):
            assert "Rename…" in context("Adventure", gesture)
    options = context("Adventure")
    assert "Reconcile with Ferny’s Configs…" in options
    with patch.object(app.simpledialog, "askstring", return_value="Night run"):
        manager.preset_menu.invoke(options["Rename…"])
    assert "Night run" in store.presets() and "Adventure" not in store.presets()
    before = store.capture()
    inactive = app.compare_configs(store, result, "Night run")
    assert inactive.inactive and inactive.count == 2
    inactive.reviews[0].changes[0].use_new = True
    inactive.apply()
    assert app.compare_configs(store, result, "Night run").count == 1
    assert store.capture() == before
    store.duplicate("Night run", "Another")
    store.delete_preset("Another")
    assert "Another" not in store.presets() and app.Snapshot.label(store.backups()[0]) == "Another"
    store.rename("Current Configs", "Day run")
    assert store.current().name == "Day run" and "Current Configs" not in store.presets()
    assert store.capture().files == before.files
    for action in (lambda: store.rename("Day run", "night RUN"),
                   lambda: store.rename(app.FERNY_PRESET, "Other"), lambda: store.delete_preset("Day run")):
        try:
            action()
        except ValueError:
            continue
        raise AssertionError("Invalid preset action accepted")
    manager.win.destroy()
    assert not errors, errors
    ui.destroy()
print("Config notification, presets, review filter, merge and individual choices passed")
