"""Steam subscribe helper: runs a fake Steam library in a helper process (needs a C compiler; skipped without one)."""
import importlib.util
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('launcher_steam_test', Path(__file__).resolve().parents[1] / 'progressor.py')
app = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = app
spec.loader.exec_module(app)
app.AUTO_PACK_CHECK = False
app.STEAM_REMOVAL_WAIT_SECONDS = 0.5  # The fake Steam never removes anything itself.

FAKE_STEAM = r'''
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdbool.h>
static int ugc_dummy, utils_dummy, friends_dummy, ready;
static uint64_t subscribed[64]; static int count;
static uint64_t calls[64]; static int call_kind[64]; static uint64_t call_item[64]; static int ncalls;
static FILE *log_file(void) { const char *p = getenv("FAKE_STEAM_LOG"); return p ? fopen(p, "a") : NULL; }
int SteamAPI_InitFlat(char *msg) {
    const char *app = getenv("SteamAppId");
    if (getenv("FAKE_STEAM_OFFLINE")) { strcpy(msg, "no client"); return 2; }
    if (!app || strcmp(app, "294100")) { strcpy(msg, "bad app id"); return 1; }
    const char *pre = getenv("FAKE_STEAM_SUBSCRIBED");
    if (pre) { subscribed[count++] = strtoull(pre, NULL, 10); }
    ready = 1; return 0;
}
void SteamAPI_Shutdown(void) { FILE *f = log_file(); if (f) { fprintf(f, "shutdown\n"); fclose(f); } }
void SteamAPI_RunCallbacks(void) {}
void *SteamAPI_SteamUGC_v020(void) { return ready ? &ugc_dummy : 0; }
void *SteamAPI_SteamUtils_v010(void) { return ready ? &utils_dummy : 0; }
void *SteamAPI_SteamFriends_v017(void) { return ready ? &friends_dummy : 0; }
const char *SteamAPI_ISteamFriends_GetPersonaName(void *self) { return "Tester"; }
static int find(uint64_t id) { for (int i = 0; i < count; i++) if (subscribed[i] == id) return i; return -1; }
uint32_t SteamAPI_ISteamUGC_GetItemState(void *self, uint64_t id) { return find(id) >= 0 ? 1 | 4 : 0; }
static uint64_t start(int kind, uint64_t id) {
    calls[ncalls] = 1000 + ncalls; call_kind[ncalls] = kind; call_item[ncalls] = id;
    if (kind == 1313 && find(id) < 0) subscribed[count++] = id;
    if (kind == 1315) { int i = find(id); if (i >= 0) subscribed[i] = subscribed[--count]; }
    FILE *f = log_file(); if (f) { fprintf(f, "%s %llu\n", kind == 1313 ? "subscribe" : "unsubscribe", (unsigned long long)id); fclose(f); }
    return calls[ncalls++];
}
uint64_t SteamAPI_ISteamUGC_SubscribeItem(void *self, uint64_t id) { return id == 13 ? 0 : start(1313, id); }
uint64_t SteamAPI_ISteamUGC_UnsubscribeItem(void *self, uint64_t id) { return start(1315, id); }
bool SteamAPI_ISteamUtils_IsAPICallCompleted(void *self, uint64_t call, bool *failed) { *failed = false; return true; }
#pragma pack(push, 4)
typedef struct { int result; uint64_t id; } Result;
#pragma pack(pop)
bool SteamAPI_ISteamUtils_GetAPICallResult(void *self, uint64_t call, void *out, int size, int expected, bool *failed) {
    for (int i = 0; i < ncalls; i++) if (calls[i] == call) {
        if (size != (int)sizeof(Result) || expected != call_kind[i]) { *failed = true; return false; }
        Result r = { 1, call_item[i] }; memcpy(out, &r, sizeof r); *failed = false; return true;
    }
    *failed = true; return false;
}
'''

compiler = shutil.which('cc') or shutil.which('gcc') or shutil.which('clang')
if sys.platform != 'linux' or not compiler:
    print('steam subscribe smoke skipped: needs Linux and a C compiler')
    raise SystemExit(0)

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    for attr in ('SETTINGS_PATH', 'ALWAYS_ENABLED_PATH', 'DISABLED_MODS_PATH', 'LOCAL_METADATA_CACHE_PATH', 'SORT_CACHE_PATH',
                 'ACTION_HISTORY_PATH', 'ACTIVITY_LOG_PATH', 'CACHE_PATH', 'MOD_SOURCES_PATH'):
        setattr(app, attr, root / (attr + '.json'))
    game = root / 'RimWorld'
    plugins = game / 'RimWorldLinux_Data' / 'Plugins'
    plugins.mkdir(parents=True)
    (root / 'fake_steam.c').write_text(FAKE_STEAM)
    subprocess.run([compiler, '-shared', '-fPIC', '-o', str(plugins / 'libsteam_api.so'), str(root / 'fake_steam.c')], check=True)
    assert app.steam_api_library_candidates(game) == [plugins / 'libsteam_api.so']
    assert app.steam_api_library_candidates(root / 'Nowhere') == []

    log = root / 'steam.log'
    with patch.object(app, 'app_data_dir', return_value=root), patch.dict('os.environ', {'FAKE_STEAM_LOG': str(log)}):
        report = app.steam_ugc_request(game, 'subscribe', ['111', '222', 'local.mod'])
        assert report['user'] == 'Tester', report
        assert report['results']['111']['result'] == app.STEAM_RESULT_OK, report
        assert report['results']['222']['state'] & 1, report  # Steam's k_EItemStateSubscribed flag
        assert 'local.mod' not in report['results']
        assert log.read_text().splitlines() == ['subscribe 111', 'subscribe 222', 'shutdown'], 'Steam is shut down after each request'
        log.unlink()

        with patch.dict('os.environ', {'FAKE_STEAM_SUBSCRIBED': '333'}):
            report = app.steam_ugc_request(game, 'unsubscribe', ['333'])
            assert report['results']['333']['result'] == app.STEAM_RESULT_OK and report['results']['333']['state'] == 0, report
            state = app.steam_ugc_request(game, 'state', ['333', '444'])
            assert state['results']['333']['state'] == 5 and state['results']['444']['state'] == 0, state

        redownload = app.steam_ugc_request(game, 'redownload', ['444'])
        assert redownload['results']['444']['result'] == app.STEAM_RESULT_OK, 'Re-subscribing subscribes (this Steam has no DownloadItem)'

        refused = app.steam_ugc_request(game, 'subscribe', ['13'])
        assert refused['results']['13']['result'] == 0 and refused['results']['13']['error'], refused

        with patch.dict('os.environ', {'FAKE_STEAM_OFFLINE': '1'}):
            try:
                app.steam_ugc_request(game, 'subscribe', ['111'])
            except RuntimeError as exc:
                assert "Steam isn't running" in str(exc), exc
            else:
                raise AssertionError('Offline Steam must raise')
        try:
            app.steam_ugc_request(root / 'Nowhere', 'subscribe', ['111'])
        except RuntimeError as exc:
            assert "Couldn't find RimWorld's Steam library" in str(exc)
        else:
            raise AssertionError('Missing library must raise')
        assert not list(root.glob('steam_ugc_*.json')), 'Helper result files are cleaned up'

    # UI: details button and right-click entries follow where the mod is installed.
    local, workshop, config = game / 'Mods', root / 'Workshop', root / 'Config/ModsConfig.xml'
    local.mkdir(parents=True)
    config.parent.mkdir()
    def mod(folder, name, package):
        (folder / 'About').mkdir(parents=True)
        (folder / 'About' / 'About.xml').write_text(f'<ModMetaData><name>{name}</name><packageId>{package}</packageId></ModMetaData>')
    mod(workshop / '70000001', 'Subscribed Mod', 'test.subscribed')
    mod(local / '70000002', 'SteamCMD Mod', 'test.steamcmd')
    required = {'70000001': app.WorkshopItem('Core', '70000001', 'Subscribed Mod'),
                '70000002': app.WorkshopItem('Core', '70000002', 'SteamCMD Mod'),
                '70000003': app.WorkshopItem('Core', '70000003', 'Missing Mod')}
    app.save_settings({'workshop_path': str(workshop), 'local_mods_path': str(local), 'mods_config_path': str(config)})
    result = app.scan_with_required(dict(required), workshop, local, config, lambda _: None)
    errors = []
    with patch.object(app.ProgressorApp, 'load_installed_on_startup'):
        ui = app.ProgressorApp()
        ui.withdraw()
        ui.report_callback_exception = lambda *error: errors.append(error)
        ui.run_worker = lambda target: target()
        ui.current_result = result
        ui.render_result(result)
        ui.update()
        assert str(ui.subscribe_button.cget('state')) == 'disabled'

        ui.tree.selection_set('active:70000001'); ui.mod_selection_changed(ui.tree); ui.update()
        assert ui.subscribe_button.cget('text') == 'Unsubscribe and Delete' and str(ui.subscribe_button.cget('state')) == 'normal'
        ui.tree.selection_set('active:70000002'); ui.mod_selection_changed(ui.tree); ui.update()
        assert ui.subscribe_button.cget('text') == 'Subscribe on Steam'
        missing_row = next(row for row in ui.missing_tree.get_children() if ui.row_item_ids.get(row) == '70000003')
        ui.missing_tree.selection_set(missing_row); ui.mod_selection_changed(ui.missing_tree); ui.update()
        assert ui.subscribe_button.cget('text') == 'Subscribe on Steam'

        calls = []
        def fake_request(game_root, action, ids, **_):
            calls.append((game_root, action, list(ids)))
            return {'ok': True, 'user': 'Tester', 'results': {i: {'result': 1, 'state': 1} for i in ids}}
        with patch.object(app, 'steam_ugc_request', side_effect=fake_request), patch.object(ui, 'load_installed_on_startup') as rescan:
            ui.subscribe_button.invoke()
            ui.update()
            assert calls == [(game, 'subscribe', ['70000003'])], calls
            mod(workshop / '70000003', 'Missing Mod', 'test.missing')
            ui.update()
            for _ in range(5):
                ui.update()
            ui.watch_subscription_changes('subscribe', ['70000003'], app.time.monotonic())
            rescan.assert_called_once()

            ui.tree.selection_set('active:70000001'); ui.mod_selection_changed(ui.tree); ui.update()
            with patch.object(ui, 'ask_removal', return_value=False):
                ui.subscribe_button.invoke()
            assert len(calls) == 1, 'Declining the confirmation does nothing'
            with patch.object(ui, 'ask_removal', return_value=True):
                ui.subscribe_button.invoke()
            ui.update()
            assert calls[-1] == (game, 'unsubscribe', ['70000001']), calls
            assert not (workshop / '70000001').exists(), 'Unsubscribe and Delete removes the Workshop copy'

        # Right-click menus only offer actions that fit the list and the mod.
        def labels(tree, iid):
            tree.selection_set(iid); ui.mod_selection_changed(tree)
            return [label for group in ui.mod_context_actions(tree) for label, _ in group]
        mod(workshop / '70000001', 'Subscribed Mod', 'test.subscribed')
        mod(local / '70000001', 'Subscribed Mod', 'test.subscribed')
        mod(workshop / '70000004', 'Extra Mod', 'test.extra')
        mod(local / 'CustomCopy', 'Custom Local', 'test.custom')
        required['70000005'] = app.WorkshopItem('Core', '70000005', 'Still Missing')
        result = app.scan_with_required(dict(required), workshop, local, config, lambda _: None)
        ui.current_result = result
        ui.render_result(result)
        ui.update()
        active = labels(ui.tree, 'active:70000001')
        assert 'Make inactive' in active and 'Make active' not in active, active
        assert 'Unsubscribe and Delete' in active and 'Subscribe on Steam' not in active, active
        assert 'Reset to Progression default' not in active, 'No override to reset'
        assert {'Open in Steam', 'Open in Web Browser', 'Copy Workshop URL', 'Open mod folder'} <= set(active)
        steamcmd = labels(ui.tree, 'active:70000002')
        assert 'Subscribe on Steam' in steamcmd and 'Delete' in steamcmd and 'Unsubscribe and Delete' not in steamcmd, steamcmd
        inactive_row = next(r for r in ui.inactive_tree.get_children() if ui.row_item_ids.get(r) == '70000004')
        inactive = labels(ui.inactive_tree, inactive_row)
        assert 'Make active' in inactive and 'Make inactive' not in inactive, inactive
        assert 'Pin to always include' in inactive and 'Disable' not in inactive, inactive
        custom_row = next(r for r in ui.inactive_tree.get_children() if (ui.row_item_ids.get(r) or '').startswith('local.'))
        custom = labels(ui.inactive_tree, custom_row)
        assert 'Delete' not in custom and 'Subscribe on Steam' not in custom and 'Open in Steam' not in custom, custom
        missing_row = next(row for row in ui.missing_tree.get_children() if ui.row_item_ids.get(row) == '70000005')
        missing = labels(ui.missing_tree, missing_row)
        assert 'Subscribe on Steam' in missing and 'Download missing mods' in missing, missing
        assert not {'Make active', 'Make inactive', 'Delete', 'Unsubscribe and Delete', 'Open mod folder'} & set(missing), missing
        game_row = next(r for r in ui.tree.get_children() if ui.tree.item(r, 'category') == 'game') if any(ui.tree.item(r, 'category') == 'game' for r in ui.tree.get_children()) else None
        if game_row:
            assert labels(ui.tree, game_row) == [], 'RimWorld and DLC rows have no actions'
        ui.change_mod_overrides({'70000004'}, 'pinned', 'test')
        ui.update()
        pinned_row = next(r for r in ui.tree.get_children() if ui.row_item_ids.get(r) == '70000004')
        pinned = labels(ui.tree, pinned_row)
        assert 'Unpin' in pinned and 'Make inactive' in pinned and 'Pin to always include' not in pinned, pinned
        ui.build_mod_context_menu(ui.tree)
        assert ui.mod_context_menu.entrycget(0, 'label') == 'Make inactive'

        # Delete removes the SteamCMD copy and never touches custom-named local folders.
        ui.tree.selection_set('active:70000002'); ui.mod_selection_changed(ui.tree)
        with patch.object(ui, 'ask_removal', return_value=True) as ask, patch.object(app, 'steam_ugc_request') as steam_call, \
                patch.object(ui, 'load_installed_on_startup'):
            ui.remove_selected_mods()
            ui.update()
            steam_call.assert_not_called()
            assert 'delete 1 folder' in ask.call_args.args[1], ask.call_args
        assert not (local / '70000002').exists() and (local / 'CustomCopy').is_dir()

        with patch.object(app, 'steam_ugc_request', side_effect=RuntimeError("Steam isn't running.")), \
                patch.object(app.messagebox, 'showwarning') as shown:
            ui.run_steam_subscription('subscribe', ['70000002'])
            ui.update()
            shown.assert_called_once()
            assert "Steam isn't running" in shown.call_args.args[1], shown.call_args
        assert not ui._busy
        assert not errors, errors
        ui.destroy()

print('steam subscribe smoke passed')
