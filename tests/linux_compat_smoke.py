"""Exercise Linux platform behavior without Steam, network, or launching the game."""
import io
import os
from pathlib import Path
import sys
import tarfile
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

from smoke_helpers import load_launcher

app = load_launcher('launcher_linux_test')
host_platform = sys.platform

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    home = root / 'Home'
    home.mkdir()
    with patch.object(app.sys, 'platform', 'linux'), patch.object(Path, 'home', return_value=home), patch.dict(os.environ, {'XDG_DATA_HOME': str(home / 'Data'), 'XDG_CONFIG_HOME': str(home / 'Config'), 'STEAMCMD': ''}), patch.object(app.shutil, 'which', return_value=None):
        assert app.app_data_dir() == home / 'Data/ProgressionLauncher'
        for attr in ('SETTINGS_PATH', 'ALWAYS_ENABLED_PATH', 'DISABLED_MODS_PATH', 'LOCAL_METADATA_CACHE_PATH', 'SORT_CACHE_PATH'):
            setattr(app, attr, root / (attr + '.json'))
        steam = home / 'Data/Steam'
        (steam / 'steamapps').mkdir(parents=True)
        library = root / 'External Library'
        library.mkdir()
        (steam / 'steamapps/libraryfolders.vdf').write_text('"libraryfolders" { "0" { "path" "' + str(library).replace('\\', '\\\\') + '" } }')
        game = library / 'steamapps/common/RimWorld'
        mods = game / 'Mods'
        about = mods / '11111111/About'
        about.mkdir(parents=True)
        (about / 'About.xml').write_text('<ModMetaData><name>Linux Mod</name><packageId>linux.fixture</packageId></ModMetaData>')
        workshop = library / 'steamapps/workshop/content/294100'
        workshop.mkdir(parents=True)
        config = home / 'Config/unity3d/Ludeon Studios/RimWorld by Ludeon Studios/Config/ModsConfig.xml'
        config.parent.mkdir(parents=True)
        config.write_text('<ModsConfigData><version>1.7</version><activeMods><li>ludeon.rimworld</li><li>linux.fixture</li></activeMods></ModsConfigData>')
        assert app.default_workshop_path() == workshop
        assert app.default_rimworld_mods_path() == mods
        assert app.default_mods_config_path() == config
        flatpak = home / '.var/app/com.valvesoftware.Steam/.local/share/Steam'
        flatpak.mkdir(parents=True)
        assert flatpak in app.steam_root_candidates()
        assert all(not str(path).endswith('.exe') for path in app.steamcmd_candidates())

        payload = io.BytesIO()
        with tarfile.open(fileobj=payload, mode='w:gz') as archive:
            script = b'#!/bin/sh\nexit 0\n'
            member = tarfile.TarInfo('steamcmd.sh')
            member.mode = 0o755
            member.size = len(script)
            archive.addfile(member, io.BytesIO(script))
        with patch.object(app.urllib.request, 'urlopen', return_value=io.BytesIO(payload.getvalue())) as download:
            steamcmd = app.install_steamcmd(lambda _: None)
            assert download.call_args.args[0].full_url.endswith('steamcmd_linux.tar.gz')
        assert app.resolved_executable_path(steamcmd.parent) == steamcmd
        assert app.find_steamcmd() == steamcmd
        with patch.object(app, 'find_steamcmd', return_value=Path('/usr/games/steamcmd')):
            assert app.find_or_install_steamcmd(lambda _: None) == steamcmd, 'Distribution wrappers must use a predictable writable root'
        if host_platform == 'win32':
            calls = []
            def link(path, target, target_is_directory=False):
                calls.append((target, target_is_directory))
                path.mkdir()
            with patch.object(type(root), 'symlink_to', link):
                app.prepare_steamcmd_local_download_root(steamcmd.parent, mods, lambda _: None)
            assert calls == [(mods.resolve(), True)]
        else:
            redirect = app.prepare_steamcmd_local_download_root(steamcmd.parent, mods, lambda _: None)
            assert redirect.is_symlink() and redirect.resolve() == mods.resolve()
        with patch.object(app.subprocess, 'run', return_value=SimpleNamespace(stdout=f'{os.getpid()}\n12345678\n')) as pgrep:
            assert app.rimworld_is_running()
            assert pgrep.call_args.args[0][:2] == ['pgrep', '-if']
        with patch.object(app.subprocess, 'run', return_value=SimpleNamespace(stdout=f'{os.getpid()}\n')):
            assert not app.rimworld_is_running()
        required = {'11111111': app.WorkshopItem('Core', '11111111', 'Linux Mod')}
        result = app.scan_with_required(required, workshop, mods, config, lambda _: None)
        assert result.ready_ids == ['11111111'] and result.installed_package_ids['11111111'] == 'linux.fixture'
        with patch.object(app.subprocess, 'Popen') as launch:
            app.open_folder(mods)
            assert launch.call_args.args[0] == ['xdg-open', str(mods)]
    with patch.object(app.sys, 'platform', 'darwin'), patch.object(app.subprocess, 'Popen') as launch:
        app.open_folder(root)
        assert launch.call_args.args[0] == ['open', str(root)]
# The bundled OpenSSL looks only in Ubuntu's /usr/lib/ssl: elsewhere, use the distribution's own certificate list.
no_defaults = SimpleNamespace(cafile=None, capath=None)
fedora = '/etc/pki/tls/certs/ca-bundle.crt'
with patch.object(app.sys, 'platform', 'linux'), patch.dict(os.environ, clear=True), \
        patch('ssl.get_default_verify_paths', return_value=no_defaults), patch('os.path.isfile', lambda path: path == fedora):
    app.use_system_certificates()
    assert os.environ.get('SSL_CERT_FILE') == fedora
with patch.object(app.sys, 'platform', 'linux'), patch.dict(os.environ, clear=True), \
        patch('ssl.get_default_verify_paths', return_value=SimpleNamespace(cafile='/usr/lib/ssl/cert.pem', capath=None)):
    app.use_system_certificates()
    assert 'SSL_CERT_FILE' not in os.environ, 'A working default certificate list is left alone'
print('Linux Steam/XDG/Flatpak paths, SteamCMD archive and redirect, wrapper handling, process guard, scan, folder actions and system certificates passed')
