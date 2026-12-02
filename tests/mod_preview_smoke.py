"""Exercise the real selection debounce, image cache and thumbnail publication."""
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import progressor as app

app.AUTO_FOLDER_WATCH = app.AUTO_PACK_CHECK = False
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    with patch.object(app, "load_settings", return_value={}), \
            patch.object(app, "find_steamcmd"), patch.object(app.ProgressorApp, "load_installed_on_startup"):
        ui = app.ProgressorApp()
        ui.withdraw()

        def settle(condition):
            end = time.monotonic() + 5
            while not condition() and time.monotonic() < end:
                ui.update()
                time.sleep(.003)
            assert condition()

        def png(folder, width, color):
            about = folder / "About"
            about.mkdir(exist_ok=True, parents=True)
            (about / "Preview.png").write_bytes(app.png_rgba(width, 1, [color] * width))

        a, b = root / "first", root / "second"
        png(a, 700, (255, 0, 0, 255))
        png(b, 300, (0, 0, 255, 255))
        started, release = threading.Event(), threading.Event()
        read = app.read_mod_thumbnail
        threads = []

        def slow(path, cached):
            threads.append(threading.get_ident())
            if path == a:
                started.set()
                assert release.wait(5)
            return read(path, cached)

        with patch.object(app, "read_mod_thumbnail", side_effect=slow):
            ui.schedule_mod_preview(a)
            settle(started.is_set)
            ui.schedule_mod_preview(b)
            ui.update()
            assert not getattr(ui.detail_preview, "image", None)
            release.set()
            settle(lambda: getattr(ui.detail_preview, "image", None))
            first = ui.detail_preview.image
            assert first.get(0, 0) == (0, 0, 255)
            assert all(t != threading.get_ident() for t in threads)
            ui.schedule_mod_preview(None)
            ui.schedule_mod_preview(b)
            settle(lambda: getattr(ui.detail_preview, "image", None))
            assert ui.detail_preview.image is first
            png(b, 600, (0, 255, 0, 255))
            ui.schedule_mod_preview(None)
            ui.schedule_mod_preview(b)
            settle(lambda: getattr(ui.detail_preview, "image", None))
            assert ui.detail_preview.image.get(0, 0) == (0, 255, 0)
            ui.schedule_mod_preview(None)
            assert not ui.detail_preview.image and not ui.detail_preview.winfo_manager()
        ui.destroy()
print("Background previews, stale selection, cache reuse, file changes and panel closure passed")

