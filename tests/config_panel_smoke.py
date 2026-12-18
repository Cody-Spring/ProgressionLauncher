"""First launch, independent installs and the collapsible configs panel."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from smoke_helpers import load_launcher

app = load_launcher("config_panel_smoke")
app.AUTO_PACK_CHECK = app.AUTO_FOLDER_WATCH = False


def wait_for_panel():
    if ui.config_read:
        ui.config_read.result(timeout=5)
    ui.after(100, ui.quit)
    ui.mainloop()
    if panel.comparison_read:
        panel.comparison_read.result(timeout=5)
        ui.after(100, ui.quit)
        ui.mainloop()
    assert not errors, errors


with TemporaryDirectory() as temp, patch.object(app.ProgressorApp, "load_installed_on_startup"):
    root = app._DATA_DIR = Path(temp)
    for attr in ("SETTINGS_PATH", "ALWAYS_ENABLED_PATH", "DISABLED_MODS_PATH", "LOCAL_METADATA_CACHE_PATH",
                 "SORT_CACHE_PATH", "ACTION_HISTORY_PATH", "ACTIVITY_LOG_PATH", "CACHE_PATH", "MOD_SOURCES_PATH"):
        setattr(app, attr, root / (attr + ".json"))
    config = root / "Config" / "ModsConfig.xml"
    app.save_settings({"mods_config_path": str(config)})
    assert app.load_settings()["config_layout"] == "popup"
    app.save_settings({"mods_config_path": str(config), "config_layout": "panel"})
    ui = app.ProgressorApp()
    errors = []
    ui.report_callback_exception = lambda *error: errors.append(error)
    ui.geometry("1280x720")
    panel = ui.config_sidebar
    ui.update()
    wait_for_panel()
    assert ui.config_panel.winfo_ismapped() and not ui.config_button.winfo_ismapped()
    assert "Start RimWorld" in panel.difference.cget("text")
    assert not config.parent.exists() and panel.save.instate(["disabled"])
    app.review_before_launch(ui, None)
    config.parent.mkdir()
    ui.refresh_config_panel()
    wait_for_panel()
    assert panel.active == "Current Configs" and panel.save.instate(["!disabled"])
    assert panel.compare.instate(["disabled"]) and not panel.review.winfo_ismapped()
    panel.presets.selection_set(app.FERNY_PRESET)
    ui.update()
    assert panel.switch.instate(["disabled"])
    folder = root / "Ferny"
    (folder / "Defs").mkdir(parents=True)
    (folder / "Settings").mkdir()
    (folder / "Defs/Preset.xml").write_text(
        "<Defs><ModlistConfigurator.ModlistPresetDef><defName>F</defName><presetLabel>F</presetLabel>"
        "<version>9</version></ModlistConfigurator.ModlistPresetDef></Defs>")
    empty = SimpleNamespace(mods_config_path=config, item_paths={}, installed_package_ids={})
    amc = SimpleNamespace(mods_config_path=config, item_paths={"a": root / "Auto"},
                          installed_package_ids={"a": app.AMC_PACKAGE})
    ferny = SimpleNamespace(mods_config_path=config, item_paths={"f": folder},
                            installed_package_ids={"f": app.FERNY_PACKAGE})
    for result in (empty, amc, ferny):
        ui.current_result = result
        ui.current_sort_result = SimpleNamespace(package_ids=list(result.installed_package_ids.values()))
        ui.refresh_config_panel()
        wait_for_panel()
        app.review_before_launch(ui, result)
        assert not panel.has_source and not panel.compare.winfo_ismapped()
        assert panel.switch.instate(["disabled"]) and not ui.config_banner.winfo_ismapped()
    assert not list(config.parent.iterdir())
    name = "Mod_123_Test.xml"
    (folder / "Settings" / name).write_text("<Root><shared>1</shared><onlyStock>3</onlyStock></Root>")
    (config.parent / name).write_text("<Root><shared>2</shared><onlyMine>4</onlyMine></Root>")
    ui.refresh_config_panel()
    wait_for_panel()
    app.review_before_launch(ui, ferny)
    assert panel.has_source and panel.comparison.count == 1 and panel.compare.winfo_ismapped()
    assert not panel.review.winfo_ismapped()
    with patch.object(app.simpledialog, "askstring", return_value="Second preset"):
        panel.save.invoke()
    wait_for_panel()
    assert panel.active == "Second preset"
    panel.presets.selection_set("Current Configs")
    ui.update()
    with patch.object(app, "rimworld_is_running", return_value=False):
        panel.switch.invoke()
    wait_for_panel()
    assert panel.active == "Current Configs"
    ui.current_result = ui.current_sort_result = None
    ui.set_details_visible(True)
    ui.update()
    assert ui.config_panel.winfo_rootx() < ui.mod_table_frame.winfo_rootx() < ui.inspector.winfo_rootx()
    ui.geometry("960x580")
    ui.update()
    assert not ui.config_panel.winfo_ismapped() and ui.inspector.winfo_ismapped()
    ui.toggle_config_panel()
    wait_for_panel()
    assert ui.config_panel.winfo_ismapped() and not ui.inspector.winfo_ismapped()
    ui.geometry("1280x720")
    ui.update()
    assert ui.config_panel.winfo_ismapped() and ui.inspector.winfo_ismapped()
    ui.details_side.set("left")
    ui.details_side_changed()
    ui.update()
    assert ui.inspector.winfo_rootx() < ui.mod_table_frame.winfo_rootx() < ui.config_panel.winfo_rootx()
    ui.toggle_config_panel()
    ui.update()
    assert not ui.config_panel.winfo_ismapped() and ui.config_handle.winfo_ismapped()
    assert app.load_settings()["config_panel_open"] is False
    ui.config_layout.set("popup")
    ui.config_layout_changed()
    ui.update()
    assert ui.config_button.winfo_ismapped() and not ui.config_handle.winfo_ismapped()
    assert app.load_settings()["config_layout"] == "popup"
    with patch.object(app.ConfigManager, "show") as show:
        ui.config_button.invoke()
        show.assert_called_once()
    assert not errors, errors
    ui.destroy()

print("First launch without mods, partial installs, panel actions and popup preference passed")
