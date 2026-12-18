"""Opt-in mapped Tk benchmark. Run python tests/benchmark_ui.py [mods] [pairs]."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from time import perf_counter as clock


def fixture(root, count):
    (root / "Workshop").mkdir()
    (root / "Config").mkdir()
    (root / "Config/ModsConfig.xml").write_text(
        "<ModsConfigData><version>1.7</version><activeMods><li>ludeon.rimworld</li></activeMods></ModsConfigData>")
    for i in range(count):
        dep = f"<li><packageId>test.mod{i-1}</packageId></li>" if i % 4 else ""
        for folder in (["Game/Mods", "Workshop"] if i % 10 == 0 else ["Game/Mods"]):
            about = root / folder / str(10000000 + i) / "About"
            about.mkdir(parents=True)
            (about / "About.xml").write_text(
                f"<ModMetaData><name>Framework {i}</name><packageId>test.mod{i}</packageId>"
                f"<author>Author</author><modDependencies>{dep}</modDependencies></ModMetaData>")


def sample(root, count, start):
    for key in ("LOCALAPPDATA", "HOME", "XDG_DATA_HOME"):
        os.environ[key] = str(root)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import progressor as app

    app.AUTO_PACK_CHECK = app.AUTO_FOLDER_WATCH = False
    app.rimworld_is_running = lambda: False
    app.find_steamcmd = lambda: None
    app.steam_rimworld_executable = lambda: Path("mock")
    app.startup_local_mods_path = lambda local, workshop: Path(local)
    app.registered_workshop_ids = lambda path: set()
    app.broken_steam_subscriptions = lambda *args: set()
    config = root / "Config/ModsConfig.xml"
    app.save_settings(dict(workshop_path=str(root / "Workshop"), local_mods_path=str(root / "Game/Mods"),
                           mods_config_path=str(config)))
    required = {str(10000000 + i): app.WorkshopItem("Core", str(10000000 + i), f"Framework {i}")
                for i in range(count - count // 20)}
    def fetch(*args, **kwargs):
        if not app.CACHE_PATH.exists():
            app.save_collection_cache(required)
        return required
    app.fetch_required_items = fetch
    data = dict(mods=count, warm=app.CACHE_PATH.exists(), python=sys.version.split()[0], os=sys.platform)
    def ms(then):
        return round(1000 * (clock() - then), 2)
    def timed(owner, name):
        original = getattr(owner, name)
        def wrapped(*args, **kwargs):
            then = clock()
            value = original(*args, **kwargs)
            data.setdefault(name, []).append(ms(then))
            return value
        setattr(owner, name, wrapped)
    for name in ("scan_with_required", "sort_cache_key", "get_or_build_sort_result", "write_mods_config"):
        timed(app, name)
    timed(app.ProgressorApp, "render_result")
    failures = []
    app.messagebox.showerror = lambda *args, **kw: failures.append(str(args))
    ui = app.ProgressorApp()
    ui.geometry("1200x720")
    data["tk"] = ui.tk.call("info", "patchlevel")
    ui.bind("<Map>", lambda e: data.setdefault("mapped", ms(start)) if e.widget is ui else None, add="+")
    def fail(*args):
        failures.append(str(args))
        ui.quit()
    ui.report_callback_exception = fail
    def wait_until(condition, callback):
        if failures:
            ui.quit()
        elif condition():
            ui.update_idletasks()
            callback()
        else:
            ui.after(5, wait_until, condition, callback)
    def ready():
        data["ready"] = ms(start)
        then = clock()
        ui.refresh_mod_lists()
        wait_until(lambda: not ui._busy, lambda: refreshed(then))
    def refreshed(then):
        data["refresh"] = ms(then)
        play("play_write", lambda: play("play_same", browse))
    def play(key, callback):
        then = clock()
        def handoff(url):
            assert url == app.STEAM_RUN_RIMWORLD
            data[key] = ms(then)
            data.setdefault("hash", []).append(hashlib.sha256(config.read_bytes()).hexdigest())
        app.webbrowser.open = handoff
        ui.play_now()
        ui.update_idletasks()
        data.setdefault("feedback", []).append(ms(then))
        wait_until(lambda: not ui._busy, callback)
    def browse():
        # Keep both PLAY runs fully installed. Add missing rows for browsing.
        required.update({str(90000000 + i): app.WorkshopItem("Content", str(90000000 + i), f"Missing {i}")
                         for i in range(3)})
        app.save_collection_cache(required)
        then = clock()
        ui.refresh_mod_lists()
        wait_until(lambda: not ui._busy, lambda: interactions(then))

    def interactions(then):
        data["mixed_refresh"] = ms(then)
        assert len(ui.missing_tree.get_children()) == 3
        assert len(data["hash"]) == 2 and data["hash"][0] == data["hash"][1]
        ui.set_details_visible(True)
        ui.update_idletasks()
        ids = list(required)[:10]
        last = clock()
        def pulse():
            nonlocal last
            data["max_gap"] = max(data.get("max_gap", 0), ms(last))
            last = clock()
            ui.after(5, pulse)
        pulse()
        actions = [
            ("scroll", lambda: ui.tree.yview("scroll", 3, "units")) for _ in range(12)
        ] + [
            ("select", lambda: ui.tree._step(1, None)) for _ in range(12)
        ] + [
            ("exact", lambda: ui.mod_search.set("test.mod1")),
            ("typo", lambda: ui.mod_search.set("framewrok")),
            ("multi_typo", lambda: ui.mod_search.set("framewrok 123")),
            ("clear", ui.clear_mod_search),
            ("queue", lambda: ui.show_download_status(dict.fromkeys(ids, "Queued"), "queued", True)),
            ("unqueue", lambda: ui.show_download_status({}, "", True)),
            ("move", lambda: ui.change_mod_overrides(set(ids), "inactive", "Move")),
            ("undo", ui.undo_last_mod_change),
            ("source", lambda: ui.toggle_mod_source("active:" + ids[0])),
            ("restore", lambda: ui.toggle_mod_source("active:" + ids[0])),
        ]
        def step():
            if not actions:
                assert len(ui.missing_tree.get_children()) == 3
                ui.quit()
                return
            name, action = actions.pop(0)
            then = clock()
            action()
            def painted():
                data.setdefault(name, []).append(ms(then))
                ui.after(10, step)
            wait_until(lambda: ui.mod_search_after_id is None, painted)
        step()
    ui.after(10, wait_until, lambda: ui.current_result is not None and not ui._busy, ready)
    ui.after(60000, fail, "timeout")
    ui.mainloop()
    ui.destroy()
    for key in list(required)[-3:]:
        del required[key]
    app.save_collection_cache(required)
    if failures:
        raise RuntimeError(failures)
    tracker = app.SteamDownloadTracker(root / "steamapps/workshop/content/294100", log_dirs=[])
    tracker.workshop.mkdir(parents=True, exist_ok=True)
    staged = tracker.staging / "10000000"
    staged.mkdir(parents=True, exist_ok=True)
    for i in range(300):
        (staged / str(i)).write_bytes(b"bytes")
    tracker.add(required)
    for _ in range(5):
        then = clock()
        tracker.poll()
        data.setdefault("poll", []).append(ms(then))
    print(json.dumps(data), flush=True)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--sample"]:
        sample(Path(sys.argv[2]), int(sys.argv[3]), float(sys.argv[4]))
    else:
        count = int(sys.argv[1]) if len(sys.argv) > 1 else 1200
        for _ in range(int(sys.argv[2]) if len(sys.argv) > 2 else 3):
            with tempfile.TemporaryDirectory() as temp:
                fixture(Path(temp), count)
                for _ in range(2):
                    subprocess.run([sys.executable, __file__, "--sample", temp, str(count), str(clock())], check=True)
