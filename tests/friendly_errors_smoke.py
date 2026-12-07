"""Missing saved choices have readable names and actionable recovery instructions."""
import json
import tempfile
import urllib.error
from pathlib import Path
from unittest.mock import patch

from smoke_helpers import load_launcher

app = load_launcher('friendly_errors_test')

with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    for attr in ('SETTINGS_PATH', 'ALWAYS_ENABLED_PATH', 'DISABLED_MODS_PATH', 'LOCAL_METADATA_CACHE_PATH',
                 'SORT_CACHE_PATH', 'ACTION_HISTORY_PATH', 'ACTIVITY_LOG_PATH', 'CACHE_PATH', 'MOD_SOURCES_PATH'):
        setattr(app, attr, root / (attr + '.json'))
    local, workshop = root / 'Mods', root / 'Workshop'
    local.mkdir()
    workshop.mkdir()
    config = root / 'ModsConfig.xml'
    config.write_text('<ModsConfigData><version>1.6</version><activeMods/></ModsConfigData>')
    known, unknown = 'local.0123456789abcdef', 'local.fedcba9876543210'
    app.save_list_moves({known, unknown}, set())
    app.ACTION_HISTORY_PATH.write_text(json.dumps({'entries': [{'kind': 'mods', 'id': '1', 'action': 'Move',
        'mods': [{'item_id': known, 'name': 'Better Trees', 'before': 'default', 'after': 'active'}]}]}))
    result = app.scan_with_required({}, workshop, local, config, lambda _: None)
    message = app.unloadable_kept_on_message(result, {known, unknown})
    assert 'Better Trees' in message and 'Unknown local mod' in message
    assert known not in message and unknown not in message
    assert 'Reset to Progression default' in message and 'Restore or reinstall' in message
    assert 'Subscribe' not in message

    # The absent entries must also be selectable in the library, so the suggested reset works.
    app.AUTO_PACK_CHECK = app.AUTO_FOLDER_WATCH = False
    with patch.object(app.ProgressorApp, 'load_installed_on_startup'):
        ui = app.ProgressorApp()
        ui.withdraw()
        ui.current_result = result
        ui.render_result(result)
        rows = {row[3]: row for row in ui.current_rows}
        assert rows[known][2] == 'Better Trees' and rows[unknown][0] == 'Missing choice'
        with patch.object(ui, 'selected_item_ids', return_value={known}):
            ui.reset_selected()
        assert known not in app.load_list_moves()[0]
        ui.destroy()

assert 'internet connection' in app.user_error_message(urllib.error.URLError('getaddrinfo failed'))
assert 'permission' in app.user_error_message(PermissionError(13, 'Access is denied', 'C:/Mods'))
assert 'free disk space' in app.user_error_message(OSError(28, 'No space left'))
assert '42' not in app.steam_result_explanation({'result': 42})
print('Readable missing-mod choices, recovery actions and common system errors passed')
