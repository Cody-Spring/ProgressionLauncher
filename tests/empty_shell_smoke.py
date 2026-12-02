"""Steam can rebuild an unsubscribed mod's folder tree with no files in it. That shell is not listed
as an installed mod, is not treated as subscribed, and is deleted by the post-removal sweep."""
import importlib.util
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace

spec = importlib.util.spec_from_file_location('launcher_shell_test', Path(__file__).resolve().parents[1] / 'progressor.py')
app = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = app
spec.loader.exec_module(app)

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    app.LOCAL_METADATA_CACHE_PATH = root / 'cache.json'
    workshop = root / 'workshop'
    real = workshop / '111'
    (real / 'About').mkdir(parents=True)
    (real / 'About' / 'About.xml').write_text('<ModMetaData><packageId>a.real</packageId><name>Real</name></ModMetaData>', encoding='utf-8')
    shell = workshop / '222'
    for sub in ('About', '1.6/Defs', 'Textures/Things'):
        (shell / sub).mkdir(parents=True)

    installed, _packages, _paths = app.scan_mod_folder(workshop)
    assert installed == {'111'}, installed
    assert app.folder_has_files(real) and not app.folder_has_files(shell)

    messages = []
    fake = SimpleNamespace(
        workshop_path=SimpleNamespace(get=lambda: str(workshop)),
        progress=messages.append,
        mod_change_name=lambda item_id: item_id,
        after=lambda *_args: None,
        SHELL_SWEEP_SECONDS=180,
        SHELL_SWEEP_MS=5000,
    )
    assert not app.ProgressorApp.is_steam_subscribed(fake, '222')
    assert app.ProgressorApp.is_steam_subscribed(fake, '111')
    app.ProgressorApp.sweep_removed_shells(fake, ['111', '222'], time.monotonic())
    assert not shell.exists(), 'empty shell should be deleted'
    assert real.exists(), 'a folder with files must never be swept'
    assert any('222' in message for message in messages), messages

print('empty shell smoke passed')
