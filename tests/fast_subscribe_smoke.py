"Offline Steam Workshop import, restart and recovery. Never launch the user's Steam client."
import tempfile
import threading
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from smoke_helpers import load_launcher

app = load_launcher("fast_subscribe_smoke")
fast = app.fast_subscribe


def manifest(path, ids):
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = "".join(f'"{i}" {{ "size" "3" "timeupdated" "10" "manifest" "{i}1" }}\n' for i in ids)
    path.write_text(f'''"AppWorkshop"
{{
    "appid" "294100"
    "NeedsUpdate" "0"
    "NeedsDownload" "0"
    "SizeOnDisk" "{len(ids)*3}"
    "Unknown" "preserve me"
    "WorkshopItemsInstalled" {{ {rows} }}
    "WorkshopItemDetails" {{ {rows} }}
}}
''', encoding="utf-8")


class FastTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.library = self.root / "steamapps/workshop"
        self.workshop = self.library / "content/294100"
        self.workshop.mkdir(parents=True)
        self.stage = self.library / "stage"
        self.stage.mkdir()
        self.acf = app.steam_client_acf_path(self.workshop)
        manifest(self.acf, ["99"])
        self.original = self.acf.read_bytes()
        self.ids = ["11", "22"]
        self.baseline = fast.read_client(self.workshop, self.ids)
        self.sources = {}
        for i in self.ids:
            base = self.root / f"worker-{i}/steamapps/workshop"
            manifest(base / self.acf.name, [i])
            folder = base / "content/294100" / i
            folder.mkdir(parents=True)
            (folder / "file").write_bytes(b"abc")
            self.sources[i] = folder
        self.records = fast.worker_records(self.sources)
        self.guard = dict(account="123", subscriptions=["99"], log="log")
        self.patch("app_data_dir", return_value=self.root)
        self.online = self.patch("steam_client_running", return_value=False)
        self.patch("rimworld_is_running", return_value=False)
        self.launch = self.patch("launch_client")
        self.patch("check_idle")
        self.patch("client_logs", return_value=self.root / "logs")
        self.api = self.patch("steam_ugc_request")

    def patch(self, name, **kwargs):
        p = patch.object(app, name, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def prepare(self):
        fast.prepare_copies(self.stage, self.sources, self.records, threading.Event(), print)

    def commit(self):
        return fast.commit_import(self.workshop, self.stage, self.records, self.baseline, self.guard)

    def test_merge_and_resume(self):
        self.prepare()
        backup = self.commit()
        self.assertEqual(backup.read_bytes(), self.original)
        result = app.read_workshop_manifest(self.acf)
        self.assertEqual(result["Unknown"], "preserve me")
        self.assertEqual(result["SizeOnDisk"], "9")
        self.assertEqual(result[fast.INSTALLED]["99"], self.baseline[fast.INSTALLED]["99"])
        self.assertTrue(fast.pending_import().exists())
        self.online.return_value = True
        self.api.side_effect = [
            {"subscriptions": ["11", "99"]}, {},
            {"subscriptions": ["11", "22", "99"], "results": {i: {"state": 5} for i in self.ids}}]
        fast.resume_import(self.root, self.workshop, print)
        self.assertEqual(self.api.call_args_list[1].args[2], ["22"])
        self.assertTrue(self.api.call_args_list[1].kwargs["guard"]["recovery"])
        self.assertFalse(fast.pending_import().exists())

    def test_existing_folder_never_replaced(self):
        self.prepare()
        (self.workshop / "22").mkdir()
        with self.assertRaises(RuntimeError):
            self.commit()
        self.assertTrue((self.workshop / "22").is_dir())
        self.assertFalse((self.workshop / "11").exists())
        self.assertEqual(self.original, self.acf.read_bytes())

    def test_rollback(self):
        self.prepare()
        with patch.object(app.os, "replace", side_effect=PermissionError("blocked")):
            with self.assertRaises(PermissionError):
                self.commit()
        self.assertEqual(self.original, self.acf.read_bytes())
        self.assertFalse(list(self.workshop.iterdir()))
        self.assertFalse(fast.pending_import().exists())

    def test_conflicts(self):
        self.prepare()
        for status in (True, None):
            self.online.return_value = status
            with self.assertRaises(RuntimeError):
                self.commit()
        self.online.return_value = False
        manifest(self.acf, ["99", "42"])
        with self.assertRaises(RuntimeError):
            self.commit()
        self.assertFalse(list(self.workshop.iterdir()))
        self.assertFalse(fast.pending_import().exists())

    def test_bad_download(self):
        (self.sources["22"] / "file").write_bytes(b"x")
        with self.assertRaises(RuntimeError):
            self.prepare()
        self.assertEqual(self.original, self.acf.read_bytes())
        for ids in ([], [".."], ["2", "2"], ["1\n"], ["0"]):
            with self.assertRaises(RuntimeError):
                fast.check_ids(ids)

    def flow(self, confirm):
        self.patch("client_commands", return_value=(["stop"], ["start"]))
        def download(*args, staged_sources, **kwargs):
            staged_sources.update(self.sources)
        self.patch("run_steamcmd_downloads", side_effect=download)
        return fast.fast_subscribe_mods(self.root, self.workshop, None, self.ids, print, None,
                                        lambda: nullcontext(threading.Event()), confirm, 2)

    def report(self, state):
        return dict(account="123", subscriptions=sorted(["99"] + (self.ids if state == 5 else [])),
                    results={i: {"state": state} for i in self.ids})

    def test_cancel(self):
        self.patch("snapshot", return_value=self.report(0))
        with self.assertRaises(app.SetupCancelled):
            self.flow(lambda: False)
        self.launch.assert_not_called()
        self.assertEqual(self.original, self.acf.read_bytes())

    def test_full_flow(self):
        self.patch("snapshot", side_effect=[self.report(0), self.report(4), self.report(5)])
        report = self.flow(lambda: True)
        self.assertEqual(len(report["results"]), 2)
        self.assertEqual([c.args[0] for c in self.launch.call_args_list], [["stop"], ["start"]])
        self.assertEqual(self.api.call_args.kwargs["guard"]["account"], "123")
        self.assertFalse(fast.pending_import().exists())

    def test_incomplete_adoption(self):
        self.patch("snapshot", side_effect=[self.report(0), self.report(0)])
        with self.assertRaisesRegex(RuntimeError, "Finish import"):
            self.flow(lambda: True)
        self.api.assert_not_called()
        self.assertTrue(fast.pending_import().exists())

    def test_shutdown_refused(self):
        self.patch("snapshot", return_value=self.report(0))
        self.online.return_value = True
        with patch.object(app.time, "monotonic", side_effect=[1, 62]):
            with self.assertRaisesRegex(RuntimeError, "didn't close"):
                self.flow(lambda: True)
        self.assertEqual(self.acf.read_bytes(), self.original)
        self.assertFalse(fast.pending_import().exists())
        self.api.assert_not_called()

    def test_unrelated_subscription_missing(self):
        wrong = self.report(5)
        wrong["subscriptions"].remove("99")
        self.patch("snapshot", side_effect=[self.report(0), self.report(4), wrong])
        with self.assertRaisesRegex(RuntimeError, "differs"):
            self.flow(lambda: True)
        self.assertTrue(fast.pending_import().exists())

    def test_commands(self):
        (self.root / "steam.exe").touch()
        with patch.object(app.shutil, "which", return_value="/usr/bin/steam"):
            for platform, exe in (("win32", "steam.exe"), ("linux", "steam"), ("darwin", "open")):
                with patch.object(app.sys, "platform", platform):
                    stop, start = fast.client_commands(self.root)
                    self.assertTrue(start[0].endswith(exe))
                    self.assertNotIn("kill", str(stop))
            with patch.object(app.sys, "platform", "linux"):
                self.assertEqual(fast.client_commands(self.root / "com.valvesoftware.Steam")[1][0], "flatpak")

    def test_refresh_guard(self):
        tail = Mock()
        tail.read_new.side_effect = [["[AppID 294100] Requesting updated subscription list"],
                                     ["[AppID 294100] Subscribed items did not change. Number of items: 1"]] + [[]]*6
        snapshot = Mock(side_effect=[["bad"]] + [["99"]]*6)
        with patch.object(app.time, "sleep"):
            self.assertEqual(app.wait_for_subscription_refresh(tail, Mock(), snapshot), ["99"])
        self.assertEqual(snapshot.call_count, 7)


if __name__ == "__main__":
    unittest.main()
