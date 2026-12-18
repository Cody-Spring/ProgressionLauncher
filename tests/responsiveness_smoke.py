"""Deterministic work counts and stale-data checks for the interactive library."""
import concurrent.futures
from pathlib import Path
import tempfile
import threading
from unittest.mock import patch

from smoke_helpers import load_launcher

app = load_launcher("launcher_responsiveness")
app.AUTO_FOLDER_WATCH = app.AUTO_PACK_CHECK = False


def quiet(_message):
    pass


with tempfile.TemporaryDirectory() as folder:
    root = Path(folder)
    for name in ("SETTINGS_PATH", "ALWAYS_ENABLED_PATH", "DISABLED_MODS_PATH", "MOD_SOURCES_PATH",
                 "LOCAL_METADATA_CACHE_PATH", "SORT_CACHE_PATH", "ACTION_HISTORY_PATH", "ACTIVITY_LOG_PATH",
                 "CACHE_PATH"):
        setattr(app, name, root / name)
    local, workshop = root / "Game/Mods", root / "steamapps/workshop/content/294100"
    config = root / "Config/ModsConfig.xml"
    config.parent.mkdir()
    config.write_text("<ModsConfigData><version>1.7</version><activeMods/></ModsConfigData>")
    app.save_settings(dict(local_mods_path=str(local), workshop_path=str(workshop), mods_config_path=str(config)))
    required = {i: app.WorkshopItem("Core", i, "Mod " + i) for i in ("101", "102")}

    def mod(base, item, after=""):
        about = base / item / "About"
        about.mkdir(parents=True, exist_ok=True)
        rule = f"<loadAfter><li>test.{after}</li></loadAfter>" if after else ""
        (about / "About.xml").write_text(
            f"<ModMetaData><name>Mod {item}</name><packageId>test.{item}</packageId>"
            f"<author>Tester</author>{rule}</ModMetaData>")

    mod(local, "101")
    mod(local, "102")
    mod(workshop, "101", "102")
    app.LOCAL_METADATA_CACHE_PATH.write_text("[]")
    app.SORT_CACHE_PATH.write_text("[]")
    result = app.scan_with_required(required, workshop, local, config, quiet)
    with patch.object(app, "cached_mod_metadata", side_effect=AssertionError("already verified")):
        order = app.get_or_build_sort_result(result)
    assert order.package_ids[-2:] == ["test.101", "test.102"]
    with patch.object(app.ProgressorApp, "load_installed_on_startup"):
        ui = app.ProgressorApp()
        ui.geometry("960x580")
        errors = []
        ui.report_callback_exception = lambda *args: errors.append(args)
        ui.render_result(result, order)
        ui.update()
        height = ui.workspace.winfo_height()
        ui.set_busy("Scanning mods...")
        ui.update()
        assert ui.workspace.winfo_height() == height
        ui.clear_busy()
        ui.update()
        assert ui.workspace.winfo_height() == height
        with patch.object(app, "cached_mod_metadata", side_effect=AssertionError("unexpected reread")), \
                patch.object(app, "read_about_details", side_effect=AssertionError("reparsed XML")), \
                patch.object(app, "sort_cache_key", side_effect=AssertionError("disk sort during preview")):
            ui.tree.selection_set("active:101")
            ui.mod_selection_changed(ui.tree)
            ui.set_details_visible(True)
            assert "Tester" in ui.detail_subtitle.get()
            ui.toggle_mod_source("active:101")
            assert ui.current_sort_result.package_ids[-2:] == ["test.102", "test.101"]
            ui.toggle_mod_source("active:101")
            ui.change_mod_overrides({"102"}, "inactive", "Move")
            ui.undo_last_mod_change()
            assert ui.current_sort_result.package_ids == order.package_ids

        ui.mod_search.set("test.101")
        ui.apply_mod_filters()
        searches = ui.search_matches
        with patch.object(ui, "index_mod_library", side_effect=AssertionError("queue reindex")):
            ui.show_download_status({"101": "Queued"}, "Waiting", True)
            assert ui.list_chip_counts["active"]["waiting"] == 1
            ui.show_download_status({"101": "Downloading · 40%"}, "Downloading", True)
            assert ui.tree.item("active:101", "status_text") == "Downloading · 40%"
            ui.show_download_status({}, "", True)
            assert ui.tree.item("active:101", "status") == "check"
            assert ui.search_matches is searches and ui.selected_item_ids() == {"101"}
        ui.mod_search.set("obsolete query")
        ui.clear_mod_search()
        assert ui.mod_search_after_id is None and ui.tree.exists("active:102")

        # An external edit inside an existing folder bypasses the folder watcher.
        # Save must show the new order before replacing the player's config.
        mod(local, "101", "102")
        original = config.read_bytes()
        with patch.object(ui, "run_worker", side_effect=lambda target: target()), \
                patch.object(app.messagebox, "showerror") as error:
            ui.save_mod_list()
            ui.update()
            assert error.call_count == 1 and config.read_bytes() == original
            assert ui.current_sort_result.package_ids[-2:] == ["test.102", "test.101"]
            ui.save_mod_list()
            ui.update()
            assert error.call_count == 1
            assert app.raw_active_mods(config) == ui.current_sort_result.package_ids

        # A delayed title must not repopulate a library replaced by a newer scan.
        stale = result
        stale.broken_subscription_ids.add("999")
        future = concurrent.futures.Future()
        with patch.object(app, "background_read", return_value=future), patch.object(ui, "after") as later:
            ui.load_broken_titles(stale)
        future.set_result({"999": "Old library"})
        later.call_args.args[1]()
        assert "999" not in stale.broken_titles and ui.current_result is not stale
        assert not errors, errors
        ui.destroy()

    tracker = app.SteamDownloadTracker(workshop, log_dirs=[])
    tracker.add([str(i) for i in range(200, 1000)])
    (tracker.staging / "250").mkdir(parents=True)
    (tracker.staging / "250/chunk").write_bytes(b"123")
    with patch.object(app, "folder_size", wraps=app.folder_size) as walk:
        tracker.poll()
        walk.assert_called_once_with(tracker.staging / "250")
        assert tracker.items["250"].staged == 3

# An overlapping update check and launch can share the in-flight membership
# response. A subsequent confirmation must perform a new request.
entered = threading.Event()
release = threading.Event()
def request(*_args):
    entered.set()
    assert release.wait(5)
    return {"response": {}}


with patch.object(app, "post_steam_api", side_effect=request) as post:
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        owner = pool.submit(app.collection_membership, "123")
        assert entered.wait(5)
        shared = app.workshop_api._membership_reads["123"]
        original_result = shared.result
        def join():
            release.set()
            return original_result(timeout=5)
        with patch.object(shared, "result", side_effect=join):
            assert app.collection_membership("123") == owner.result(timeout=5)
    assert post.call_count == 1
    app.collection_membership("123")
    assert post.call_count == 2

print("Verified scan reuse, preview edits, queue updates, fresh Save, stale callbacks and overlapping reads")
