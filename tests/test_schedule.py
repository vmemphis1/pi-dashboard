"""No real mounts, credentials, backup data, or administrator commands."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import board
from schedule import worker


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.mount = self.root / "mnt"
        self.repo = self.mount / "repo"
        self.repo.mkdir(parents=True)
        for name in ("keys","index","data","snapshots","locks"):
            (self.repo / name).mkdir()
        (self.repo / "config").touch()
        settings = {"id":"f"*64,"folder":"repo","uuid":"expected","tag":"pi-board-"+"a"*32}
        (self.root / "settings.json").write_text(json.dumps(settings))
        changes = patch.multiple(worker, PRIVATE=self.root, STATE=self.root, MOUNT=self.mount)
        changes.start()
        self.addCleanup(changes.stop)

    def test_reject_ordinary_directory_before_calling_restic(self):
        with patch.object(worker,"restic") as run, self.assertRaisesRegex(worker.Failure,"drive"):
            with worker.repository("repo"):
                self.fail("unmounted directory accepted")
        run.assert_not_called()

    @patch.object(worker,"filesystem",return_value="expected")
    def test_mismatches_and_symlinks(self,_):
        with self.assertRaisesRegex(worker.Failure,"drive"), worker.repository("repo","different"):
            pass
        (self.mount / "alias").symlink_to(self.repo)
        with self.assertRaises(worker.Failure), worker.repository("alias"):
            pass
        with self.assertRaises(worker.Failure), worker.repository("../repo"):
            pass
        with patch("os.fstatvfs", return_value=type("FS",(),{"f_flag":os.ST_RDONLY})), \
                self.assertRaisesRegex(worker.Failure,"readonly"), worker.repository("repo"):
            pass

    @patch.object(worker,"filesystem",return_value="expected")
    @patch.object(worker,"publish")
    def test_wrong_repository(self,publish,_):
        with patch.object(worker,"identity",return_value="b"*64), patch.object(worker,"backup") as save, \
                self.assertRaisesRegex(worker.Failure,"repository"):
            worker.perform("backup")
        save.assert_not_called()
        self.assertEqual(publish.call_args.args[1]["result"],"repository")

    @patch.object(worker,"filesystem",return_value="expected")
    @patch.object(worker,"identity",return_value="f"*64)
    def test_failed_backup_preserves_last_success(self,*_):
        for issue in ("backup","partial","verification"):
            (self.root/"backup.json").write_text('{"success":100}')
            with patch.object(worker,"backup",side_effect=worker.Failure(issue)), \
                    patch.object(worker,"publish") as report, patch.object(worker,"maintain") as expire, \
                    self.assertRaises(worker.Failure):
                worker.perform("backup")
            expire.assert_not_called()
            self.assertEqual(report.call_args.args[1]["success"],100)
            self.assertEqual(report.call_args.args[1]["result"],issue)

    @patch.object(worker,"filesystem",return_value="expected")
    @patch.object(worker,"identity",return_value="f"*64)
    @patch.object(worker,"publish")
    def test_retention_failure_separate_from_success(self,report,*_):
        with patch.object(worker,"backup"), patch.object(worker,"maintain",side_effect=worker.Failure("retention")), \
                self.assertRaises(worker.Failure):
            worker.perform("backup")
        result = report.call_args.args[1]
        self.assertEqual(result["result"],"retention")
        self.assertGreater(result["success"],100)

    @patch.object(worker,"restic")
    def test_retention_scope(self,run):
        tag = "pi-board-" + "f"*32
        worker.maintain(1, "file", tag)
        run.assert_called_once_with(1, "file", "forget", "--tag",tag,"--group-by","host,paths",
                                    "--keep-daily","7","--keep-weekly","4","--keep-monthly","6","--prune")
        with self.assertRaises(worker.Failure):
            worker.maintain(1,"file","")
        self.assertEqual(run.call_count,1)

    @patch.object(worker,"filesystem",return_value="expected")
    @patch.object(worker,"identity",return_value="f"*64)
    @patch.object(worker,"publish")
    def test_full_check(self,report,*_):
        with patch.object(worker,"restic") as run:
            worker.perform("check")
            self.assertEqual(run.call_args.args[2:],("check","--read-data"))
        self.assertEqual(report.call_args.args[1]["result"],"ok")
        with patch.object(worker,"restic",side_effect=worker.Failure("integrity")), \
                self.assertRaises(worker.Failure):
            worker.perform("check")
        self.assertEqual(report.call_args.args[1]["result"],"integrity")

    def test_public_report(self):
        data = {"attempt":200000, "result":"partial", "success":100, "path":"private"}
        (self.root / "backup.json").write_text(json.dumps(data))
        timer = "pi-board-restic@backup.timer"
        with patch.object(board,"SCHEDULE",self.root), patch.object(board,"drive_mounted",return_value=False):
            result = board.scheduled_status({timer:"active"},{timer:500000},300000,48)
        self.assertFalse(result["mounted"])
        self.assertEqual(result["backup"],{"timer":"active","result":"partial","success":100,
                                           "attempt":200000,"overdue":True,"next":500000})
        self.assertNotIn("private",json.dumps(result))

    def test_no_success_claim_after_interruption(self):
        key = "pi-board-restic@backup.service"
        with patch.object(board,"read_report",return_value={"attempt":99,"success":999,"result":"running"}):
            result = board.scheduled_status({key:"failed"},{},100,48)["backup"]
        self.assertEqual(result["result"],"interrupted")
        self.assertNotIn("success",result)

    def test_setup_password_verification(self):
        (self.root / "settings.json").unlink()
        with patch.object(worker,"filesystem",return_value="example"), \
                patch.object(worker.sys.stdin,"isatty",return_value=True), \
                patch.object(worker.sys.stderr,"isatty",return_value=True), \
                patch.object(worker.getpass,"getpass",return_value="fixture"), \
                patch.object(worker,"identity",side_effect=worker.Failure("repository")), \
                self.assertRaises(worker.Failure):
            worker.setup("repo")
        self.assertFalse((self.root / "password").exists())
        self.assertFalse((self.root / "settings.json").exists())
