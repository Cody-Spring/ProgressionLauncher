"""RimWorld-style theme: drawn images load, widgets use them, and drawing stays fast."""
import importlib.util
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('launcher_theme_test', Path(__file__).resolve().parents[1] / 'progressor.py')
app = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = app
spec.loader.exec_module(app)
app.AUTO_PACK_CHECK = False
app.AUTO_FOLDER_WATCH = False

png = app.png_rgba(2, 1, [(255, 0, 0, 255), (0, 0, 255, 128)])
assert png.startswith(b'\x89PNG') and b'IHDR' in png and b'IEND' in png

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    for attr in ('SETTINGS_PATH', 'ALWAYS_ENABLED_PATH', 'DISABLED_MODS_PATH', 'LOCAL_METADATA_CACHE_PATH', 'SORT_CACHE_PATH',
                 'ACTION_HISTORY_PATH', 'ACTIVITY_LOG_PATH', 'CACHE_PATH', 'MOD_SOURCES_PATH'):
        setattr(app, attr, root / (attr + '.json'))
    errors = []
    with patch.object(app.ProgressorApp, 'load_installed_on_startup'):
        started = time.perf_counter()
        ui = app.ProgressorApp()
        elapsed = time.perf_counter() - started
        ui.withdraw()
        ui.report_callback_exception = lambda *error: errors.append(error)
        ui.update()
        assert elapsed < 4, f'Startup with drawn theme took {elapsed:.1f}s'
        style = app.ttk.Style(ui)
        assert 'Rim.Button.border' in str(style.layout('TButton'))
        assert 'Rim.Accent.border' in str(style.layout('Accent.TButton'))
        assert 'Rim.Field.border' in str(style.layout('TEntry')) and 'Rim.Field.border' in str(style.layout('TCombobox'))
        assert 'Vertical.Scrollbar.thumb' in str(style.layout('Vertical.TScrollbar')) and 'Rim.Vertical' not in str(style.layout('Vertical.TScrollbar'))
        assert 'Rim.Check.indicator' in str(style.layout('TCheckbutton'))
        assert ui.cget('bg') == app.Rim.BG
        image = ui._theme_images['Button.normal']
        assert image.width() >= 100 and image.height() >= 30, 'Button faces should use few tiles'
        assert 'Rim.Panel.border' not in str(style.layout('Panel.TFrame')), 'Large panels need a native fill'
        corner, middle = image.get(0, 0), image.get(8, 8)
        assert tuple(middle) == app._hex_rgb(app.Rim.BUTTON), middle
        assert image.transparency_get(0, 0) or tuple(corner) != tuple(middle), 'Corners are rounded away'
        ui.list_chip_counts['active'] = {'check': 3, 'game': 1}
        ui.layout_list_chips('active')
        chips = [chip for chip in ui.list_chips['active'].values() if chip.winfo_manager()]
        assert len(chips) == 2 and all(chip.find_all() for chip in chips), 'Chips are drawn'
        ui.toggle_symbol_filter('check', 'active')
        ui.update()
        assert ui.refresh_button.find_all() and ui.play_button.find_all()
        # Exercise a real viewport. Scrolling one row keeps the overlapping canvas
        # items and removes every part of the row that just left, including icons.
        ui.geometry('1280x720')
        ui.deiconify()
        ui.update()
        tree = ui.tree
        row = dict(values=('1', 'Test mod'), tags=('pinned',), status='check', source='steam', dual=True)
        tree.replace_rows({f'test:{i}': row for i in range(100)})
        ui.update_idletasks()
        overlap = tree.body.find_withtag('row2')
        assert overlap
        ui.geometry('1360x720')
        ui.update()
        assert tree.body.find_withtag('row2') == overlap, 'Width changes retain existing glyphs and text items'
        assert sum(tree.body.type(item) == 'image' for item in overlap) == 2
        tree.yview('scroll', 1, 'units')
        ui.update_idletasks()
        assert tree.body.find_withtag('row2') == overlap
        assert not tree.body.find_withtag('row0')
        tree.replace_rows({})
        ui.update_idletasks()
        assert tree.body.find_all() == (tree._empty_item,), 'Clearing the list leaves only the empty message'
        # The Windows title bar is painted navy through DWM. Elsewhere it is left alone.
        assert ui.bind_class('Toplevel', '<Map>') and ui.bind_class('Tk', '<Map>')
        with patch.object(app.sys, 'platform', 'linux'):
            assert not app.apply_window_title_bar(ui), 'Only Windows has a DWM title bar'
        import ctypes
        calls = []
        class FakeDwm:
            def DwmSetWindowAttribute(self, hwnd, attribute, data, size):
                calls.append((hwnd, attribute, data._obj.value))
                return 0
        class FakeUser32:
            def GetParent(self, child): return 4242
            def SetWindowPos(self, *args): calls.append(('frame', args[-1]))
        fake = type('WinDLL', (), {'user32': FakeUser32(), 'dwmapi': FakeDwm()})()
        with patch.object(app.sys, 'platform', 'win32'), patch.object(ctypes, 'windll', fake, create=True):
            assert app.apply_window_title_bar(ui)
            tip = app.tk.Toplevel(ui); tip.wm_overrideredirect(True)
            assert not app.apply_window_title_bar(tip), 'Tooltips have no title bar'
            tip.destroy()
        r, g, b = app._hex_rgb(app.Rim.BG)
        assert (4242, 20, 1) in calls and (4242, 35, r | g << 8 | b << 16) in calls, calls
        assert (4242, 36, 0xffffff) in calls and not any(call[0] == 'frame' for call in calls), 'Windows 11 needs no frame nudge'
        class Windows10Dwm(FakeDwm):
            def DwmSetWindowAttribute(self, hwnd, attribute, data, size):
                calls.append((hwnd, attribute, data._obj.value))
                return 0 if attribute == 20 else -2147024809
        fake.dwmapi = Windows10Dwm()
        calls.clear()
        with patch.object(app.sys, 'platform', 'win32'), patch.object(ctypes, 'windll', fake, create=True):
            assert app.apply_window_title_bar(ui)
        assert ('frame', 0x37) in calls, 'Windows 10 repaints the frame to show the dark title bar'
        assert not errors, errors
        ui.destroy()
print('theme smoke passed')
