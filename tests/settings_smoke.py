"""Settings dialog: startup update check toggle and mod details panel side."""
import importlib.util
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('launcher_settings_test', Path(__file__).resolve().parents[1] / 'progressor.py')
app = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = app
spec.loader.exec_module(app)


def wait(ui, ms):
    done = app.tk.BooleanVar(ui)
    ui.after(ms, done.set, True)
    ui.wait_variable(done)


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    for attr in ('SETTINGS_PATH', 'ALWAYS_ENABLED_PATH', 'DISABLED_MODS_PATH', 'LOCAL_METADATA_CACHE_PATH', 'SORT_CACHE_PATH',
                 'ACTION_HISTORY_PATH', 'ACTIVITY_LOG_PATH', 'CACHE_PATH', 'MOD_SOURCES_PATH'):
        setattr(app, attr, root / (attr + '.json'))
    local, workshop, config = root / 'Game/Mods', root / 'Workshop', root / 'Config/ModsConfig.xml'
    for folder in (local, workshop, config.parent):
        folder.mkdir(parents=True)
    app.save_settings({'workshop_path': str(workshop), 'local_mods_path': str(local), 'mods_config_path': str(config)})
    settings = app.load_settings()
    assert settings['check_pack_on_launch'] is True and settings['details_side'] == 'right', 'Defaults: check on launch, details on the right'

    errors = []
    with patch.object(app.ProgressorApp, 'load_installed_on_startup'), patch.object(app.ProgressorApp, 'start_pack_update_check') as check:
        ui = app.ProgressorApp()
        ui.report_callback_exception = lambda *error: errors.append(error)
        ui.geometry('1280x720')
        wait(ui, 600)
        check.assert_called_once()
        assert ui.main_layout() == [ui.mod_table_frame], 'Mod details start collapsed'
        ui.mod_row_clicked(); wait(ui, 100)
        assert ui.main_layout() == [ui.mod_table_frame, ui.inspector], 'and open when you click a mod'
        assert app.load_settings()['details_panel'] == 'auto', 'Opening by a click is not a saved choice'
        assert ui.inspector.winfo_rootx() > ui.mod_table_frame.winfo_rootx()

        dialog = ui.show_settings()
        ui.update()
        assert ui.show_settings() is dialog, 'Settings opens once'
        def texts_in(widget):
            found = []
            for child in widget.winfo_children():
                try:
                    found.append(child.cget('text'))
                except Exception:
                    pass
                found += texts_in(child)
            return found
        assert ui.settings_tabs.tab_names() == ['General', 'File Locations', 'Homebrew Packs', 'Advanced'], 'Settings has four tabs'
        assert ui.settings_tabs.select() == str(ui.general_tab), 'and opens on General'
        assert {'Show activity', 'Open logs'} <= set(texts_in(ui.general_tab)) and 'Done' in texts_in(dialog)
        assert 'Advanced options…' not in texts_in(dialog) and 'Show advanced options' not in texts_in(dialog)
        assert dialog.missing_combo.get() == 'Ask me' and app.load_settings()['missing_mods_action'] == 'ask'
        dialog.missing_combo.set('Launch anyway')
        dialog.missing_combo.event_generate('<<ComboboxSelected>>')
        assert ui.missing_mods_action.get() == 'ignore' and app.load_settings()['missing_mods_action'] == 'ignore'
        dialog.missing_combo.set('Ask me')
        dialog.missing_combo.event_generate('<<ComboboxSelected>>')
        assert app.load_settings()['missing_mods_action'] == 'ask'
        ui.log_button.invoke()
        assert ui.log_visible and ui.log_button.cget('text') == 'Hide activity'
        ui.log_button.invoke()
        assert not ui.log_visible
        size = (dialog.winfo_width(), dialog.winfo_height())
        ui.settings_tabs.buttons[str(ui.advanced_frame)].invoke()
        ui.update()
        assert ui.settings_tabs.select() == str(ui.advanced_frame)
        assert ui.settings_tabs.buttons[str(ui.advanced_frame)].cget('style') == 'Accent.TButton', 'The open tab is highlighted'
        assert (dialog.winfo_width(), dialog.winfo_height()) == size, 'Switching tabs keeps the window size'
        texts = texts_in(ui.advanced_frame)
        assert not {'Download Missing', 'Check Mod Updates', 'Optimize Textures', 'Frozen Profiles', 'Restore pack defaults', 'Selected mods:', 'Locations'} & set(texts), texts
        assert 'Steam Workshop Mods' in texts_in(ui.locations_tab) and 'Frozen Profiles' not in texts_in(ui.locations_tab), 'Paths live on File Locations'
        assert 'Auto Detect Paths' in texts_in(ui.locations_tab) and 'Link collection' in texts_in(ui.homebrew_tab)
        ui.show_settings(ui.locations_tab)
        assert ui.settings_tabs.select() == str(ui.locations_tab)
        # On Windows the inside corner sits below the title bar and inside the border. Switching tabs
        # must not move the window by that much each time.
        dialog.geometry('+140+90'); ui.update()
        start = app.window_frame_position(dialog)
        frame_x, frame_y = start
        dialog.winfo_rootx = lambda: frame_x + 8
        dialog.winfo_rooty = lambda: frame_y + 31
        for page in (ui.general_tab, ui.homebrew_tab, ui.advanced_frame, ui.locations_tab, ui.general_tab):
            ui.settings_tabs.select(page)
            ui.update()
        assert app.window_frame_position(dialog) == start, (app.window_frame_position(dialog), start)
        del dialog.winfo_rootx, dialog.winfo_rooty
        ui.hide_settings()
        assert dialog.state() == 'withdrawn'
        assert ui.show_settings() is dialog, 'Settings reopens the same window'
        ui.update()
        ui.check_pack_on_launch.set(False)
        ui.save_configured_paths()
        assert app.load_settings()['check_pack_on_launch'] is False
        ui.details_side.set('left')
        ui.details_side_changed()
        wait(ui, 150)
        assert app.load_settings()['details_side'] == 'left'
        assert ui.main_layout() == [ui.inspector, ui.mod_table_frame]
        assert ui.inspector.winfo_rootx() < ui.mod_table_frame.winfo_rootx(), 'Details panel moved to the left'
        assert ui.mod_table_frame.winfo_width() > ui.inspector.winfo_width() * 2, 'Lists keep most of the width'
        ui.toggle_details(); ui.update()
        assert ui.main_layout() == [ui.mod_table_frame]
        ui.toggle_details(); wait(ui, 100)
        assert ui.main_layout() == [ui.inspector, ui.mod_table_frame], 'Show details keeps the left side'
        ui.hide_settings()
        assert not errors, errors
        ui.destroy()

    with patch.object(app.ProgressorApp, 'load_installed_on_startup'), patch.object(app.ProgressorApp, 'start_pack_update_check') as check:
        ui = app.ProgressorApp()
        ui.geometry('1280x720')
        wait(ui, 600)
        check.assert_not_called()
        assert ui.main_layout() == [ui.inspector, ui.mod_table_frame], 'Side is remembered, and so is opening details with the handle'
        ui.details_side.set('right'); ui.details_side_changed(); ui.update()
        assert ui.main_layout() == [ui.mod_table_frame, ui.inspector]
        ui.destroy()

print('settings smoke passed')
