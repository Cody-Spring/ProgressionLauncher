"""Keep Workshop IDs as listed and recover from unavailable items explicitly."""
from pathlib import Path
import tempfile
from unittest.mock import patch
from types import SimpleNamespace

from smoke_helpers import load_launcher

app = load_launcher('launcher_replacement_test')

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    for attr in ('ALWAYS_ENABLED_PATH', 'DISABLED_MODS_PATH', 'LOCAL_METADATA_CACHE_PATH', 'SORT_CACHE_PATH'):
        setattr(app, attr, root / (attr + '.json'))
    local, workshop, config = root / 'Game/Mods', root / 'Workshop', root / 'Config/ModsConfig.xml'
    local.mkdir(parents=True)
    workshop.mkdir()
    config.parent.mkdir()
    config.write_text('<ModsConfigData><version>1.7</version><activeMods><li>ludeon.rimworld</li><li>ludeon.rimworld.biotech</li></activeMods></ModsConfigData>')
    def mod(item_id, package, title='Test mod'):
        about = local / item_id / 'About/About.xml'
        about.parent.mkdir(parents=True)
        about.write_text(f'<ModMetaData><name>{title}</name><packageId>{package}</packageId><supportedVersions><li>1.6</li></supportedVersions></ModMetaData>')
        return about
    original_id, reupload_id = '3628433732', '3667792009'
    required = {original_id: app.WorkshopItem('Content', original_id, 'Mighty-Liver Tweak')}
    def scan(snapshot=None, **kwargs):
        return app.scan_with_required(required if snapshot is None else snapshot, workshop, local, config, lambda _: None, **kwargs)

    # None of the formerly remapped uploads should change the collection or download order.
    ids = ['3226502149', '3798550797', '3798550391', '3798549519', '3626568306', '3626568203', original_id]
    snapshot = {i: app.WorkshopItem('Core', i) for i in ids}
    result = scan(snapshot)
    assert result.required_order == ids and app.download_target_ids(result) == ids

    result = scan()
    assert list(result.required) == [original_id] and app.download_target_ids(result) == [original_id]
    hidden = {original_id: app.WorkshopItem('Content', original_id, '', True)}
    assert not scan(hidden).required and not app.download_target_ids(scan(hidden))
    assert not scan({}).required
    mod(reupload_id, 'xubisca.mightylivertweak', 'Mighty-Liver Tweak')
    result = scan()
    assert result.extra_ids == [reupload_id] and result.missing_ids == [original_id]
    app.write_mods_config(result, lambda _: None)
    assert 'xubisca.mightylivertweak' not in app.existing_active_mods(config)
    listed = {reupload_id: app.WorkshopItem('Content', reupload_id, 'Mighty-Liver Tweak')}
    result = scan(listed)
    assert result.ready_ids == [reupload_id]
    app.write_mods_config(result, lambda _: None)
    assert 'xubisca.mightylivertweak' in app.existing_active_mods(config)
    assert reupload_id in scan(listed, excluded_dlcs={'ludeon.rimworld.biotech'}).dlc_exclusions
    app.save_always_enabled_ids({original_id})
    assert scan(hidden).missing_ids == [original_id], 'A pin keeps its original Workshop ID'
    app.save_always_enabled_ids(set())

    # Remembering matching package IDs must not collapse two different Workshop entries.
    old = mod('88888888', 'test.future', 'Remembered upload')
    mod('88888889', 'test.future', 'Other upload')
    future = {i: app.WorkshopItem('Core', i, '') for i in ('88888888', '88888889')}
    scan(future)
    old.unlink()
    result = scan(future)
    assert result.required == future and result.missing_ids == ['88888888']
    unknown = '9999999999'
    unknown_snapshot = {unknown: app.WorkshopItem('Core', unknown, '')}
    missing = scan(unknown_snapshot)
    class Harness:
        download_with_unavailable_review = app.ProgressorApp.download_with_unavailable_review
        stoppable_downloads = app.ProgressorApp.stoppable_downloads
        steamcmd_stop = None
        close_after_downloads = False
        def show_stop_downloads(self): pass
        def hide_stop_downloads(self): pass
        def __init__(self, approve):
            self.approve = approve
            self.reviews = []
            self.activity_open = False
        def after(self, delay, callback): callback()
        def show_activity(self): self.activity_open = True
        def progress(self, *args): pass
        def update_busy_download_progress(self, *args): pass
        def review_unavailable_items(self, result, ids):
            self.reviews.append(ids)
            if self.approve: app.save_disabled_ids(set(ids))
            return self.approve
        def scan_paths_with_required(self, snapshot, progress): return scan(snapshot)
    with patch.object(app, 'run_steamcmd_downloads', side_effect=app.UnavailableWorkshopItems(missing, [unknown])) as downloads:
        cancelled = Harness(False)
        try: cancelled.download_with_unavailable_review(missing, unknown_snapshot)
        except app.SetupCancelled: pass
        else: raise AssertionError('Cancel must stop setup')
        assert cancelled.activity_open, 'Download review must open Activity even if cancelled'
        assert not app.load_disabled_ids()
        approved = Harness(True)
        ready = approved.download_with_unavailable_review(missing, unknown_snapshot)
        assert not app.download_target_ids(ready) and unknown in ready.disabled_ids
        assert approved.reviews == [[unknown]] and downloads.call_count == 2, 'Never retry an explicitly skipped item'
    class PlayHarness(Harness):
        play_now = app.ProgressorApp.play_now
        def play_executable(self): return None  # Steam launch
        def __init__(self, approve):
            super().__init__(approve)
            self.auto_update_on_launch = SimpleNamespace(get=lambda: False)
            self.steamcmd_path = SimpleNamespace(get=lambda: '')
            self.missing_mods_action = SimpleNamespace(get=lambda: 'download')
            self.workshop_path = SimpleNamespace(get=lambda: str(root / 'Workshop'))
            self.local_mods_path = SimpleNamespace(get=lambda: str(root / 'Mods'))
        def auto_detect_invalid_paths(self): pass
        def after(self, delay, callback): callback()
        def render_result(self, *args): pass
        def run_busy_worker(self, message, worker): worker()
    with patch.object(app, 'rimworld_is_running', return_value=False), patch.object(app, 'fetch_required_items', return_value=unknown_snapshot), patch.object(app, 'run_steamcmd_downloads', side_effect=app.UnavailableWorkshopItems(missing, [unknown])), patch.object(app.messagebox, 'showerror') as errors:
        app.save_disabled_ids(set())
        before = config.read_bytes()
        with patch.object(app.webbrowser, 'open') as launch:
            PlayHarness(False).play_now()
            launch.assert_not_called()
            assert config.read_bytes() == before and not app.load_disabled_ids()
        with patch.object(app.webbrowser, 'open') as launch:
            PlayHarness(True).play_now()
            launch.assert_called_once_with(app.STEAM_RUN_RIMWORLD)
            assert app.load_disabled_ids() == {unknown}
        errors.assert_not_called()
print('Workshop membership, extra mods, pins and explicit skip/cancel passed')
