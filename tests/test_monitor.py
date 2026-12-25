"""Synthetic service, WireGuard, nftables and USB metadata tests."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from contextlib import redirect_stdout
from io import StringIO

import board
import deploy
import network_check as net
import usb_status as usb

RULES = """table inet pi_privacy {
  chain forward {
    type filter hook forward priority -10; policy accept;
    iifname "tailscale0" oifname "tailscale0" return
    iifname "tailscale0" meta nfproto ipv4 oifname "mullvad" return
    iifname "tailscale0" counter drop
  }
  chain output {
    type filter hook output priority -10; policy accept;
    oifname "lo" return
    meta nfproto ipv4 oifname "mullvad" return
    meta skuid { 991, 992 } meta l4proto { tcp, udp } th dport { 53, 853 } counter drop
  }
}"""

CALENDAR = """Id=etf-monitor.service
LoadState=loaded
ActiveState=inactive
ExecMainCode=1
ExecMainStatus=0
Result=success
ExecMainExitTimestamp=Tue 2026-01-06 08:30:26 UTC

Id=etf-monitor.timer
LoadState=loaded
ActiveState=active
NextElapseUSecRealtime=Wed 2026-01-07 08:30:00 UTC
"""


class Monitoring(unittest.TestCase):
    def setUp(self):
        self.c = deploy.load_config(deploy.ROOT / "config.example.json")

    def test_firewall(self):
        accounts = {991,992}
        self.assertEqual(net.rules(None,accounts), "unknown")
        self.assertEqual(net.rules(RULES,accounts), "matched")
        variant = RULES.replace("tcp, udp","17, 6").replace("counter drop","counter packets 1 bytes 80 drop")
        self.assertEqual(net.rules(variant,accounts), "matched")
        for before, after in (("mullvad","eth0"), ("991","994"), ("-10","0"), ("853","443"),
                              ("tcp, udp","tcp, icmp"), ("return","accept"),
                              ("counter drop","counter accept"), ("policy accept;","policy accept;\naccept")):
            with self.subTest(before=before):
                self.assertEqual(net.rules(RULES.replace(before,after),accounts), "mismatch")

    def test_handshake(self):
        self.assertEqual(net.handshakes("key 125",126), {"handshake":125})
        self.assertEqual(net.handshakes("key 0",126), {"handshake":0})
        for raw in ("key 128", "key1 1\nkey2 2", "invalid", None):
            self.assertEqual(net.handshakes(raw,126), {})
        with patch("board.signals",return_value={"handshake":200,"rules":"matched","peer":"secret"}):
            status = board.network_report(self.c["vpn"], 500)
            self.assertEqual(status, {"handshake":200,"handshakeState":"stale","rules":"matched"})
            self.assertEqual(board.network_report(self.c["vpn"],300)["handshakeState"], "recent")
            self.assertNotIn("handshake", board.network_report(self.c["vpn"],100))

    def test_no_raw_network_data(self):
        with TemporaryDirectory() as folder, patch.object(net, "REPORT",Path(folder)/"status"), \
                patch.object(net,"read",side_effect=["private-key-label 500", RULES]), \
                patch.object(net.pwd,"getpwnam") as lookup:
            lookup.side_effect = [type("Entry", (), {"pw_uid":i}) for i in (991,992)]
            net.main()
            data = json.loads(net.REPORT.read_text())
            self.assertEqual(set(data), {"rules","handshake","time"})
            self.assertEqual(data["rules"],"matched")
            self.assertEqual(net.REPORT.stat().st_mode & 0o777, 0o640)
            with patch.object(board, "NETWORK", net.REPORT):
                result = board.network_report(self.c["vpn"], data["time"])
                self.assertEqual(result["rules"], "matched")
                self.assertEqual(result["handshake"], 500)
                self.assertEqual(board.network_report(self.c["vpn"], data["time"] + 181), {})

    def test_job_completion(self):
        now = 1767700000
        with patch("board.command", return_value=CALENDAR) as cmd:
            times = board.job_times(self.c["job"],now,True)
            self.assertIn("--user",cmd.call_args.args[0])
            self.assertEqual(times,{"last":1767688226,"next":1767774600})
        for raw in (CALENDAR.replace("success","exit-code"), CALENDAR.replace("Status=0","Status=3"),
                    CALENDAR.replace("inactive","activating"), CALENDAR.replace("Code=1","Code=2"),""):
            with patch("board.command",return_value=raw):
                self.assertNotIn("last",board.job_times(self.c["job"],now))
        with patch("board.command",return_value=CALENDAR):
            self.assertNotIn("next",board.job_times(self.c["job"],1767774601))

    def test_user_calendar_reaches_dashboard(self):
        # Simulate a Pi with an installed user timer and a completed oneshot.
        with TemporaryDirectory() as folder, patch("board.time.time", return_value=1767700000):
            target = Path(folder) / "status.json"
            with patch("board.command", return_value=CALENDAR):
                board.export_user(self.c, None, target)
            exported = board.read_report(target)
            with patch("board.read_report", side_effect=lambda p: exported if p == board.SIGNALS else {}), \
                    patch("board.command", return_value=""), patch("board.probe", return_value="unknown"):
                sample = board.snapshot(self.c)
            self.assertEqual(sample["job"], {
                "name": "ETF monitor", "unit": "inactive", "timer": "active",
                "last": 1767688226, "next": 1767774600,
            })

    def test_last_success_survives_failure(self):
        with TemporaryDirectory() as folder:
            f = Path(folder)/"report"
            now = int(time.time())
            with patch("board.job_times",side_effect=[{"last":now-300},{}]), \
                    patch("board.units",side_effect=[{},{"etf-monitor.service":"failed"}]):
                board.export_user(self.c,None,f)
                board.export_user(self.c,None,f)
            data = board.read_report(f)
            self.assertEqual(data["last"],now-300)
            self.assertEqual(data["unit"],"failed")

    def test_snapshot_is_not_success(self):
        now = 1767700000
        raw = '[{"time":"2026-01-06T19:30:26.315000001+11:00","paths":["sensitive"]}]'
        stamp = usb.latest(raw,now)
        self.assertEqual(stamp,1767688226)
        data = usb.report({},stamp,now,False)
        self.assertEqual(data,{"source":"restic","checked":now,"snapshot":stamp})
        with self.assertRaises(SystemExit):
            usb.report(data,stamp,now,True)
        success = usb.report(data,stamp+100,now,True)
        self.assertEqual(usb.report(success,stamp+200,now,False)["success"],stamp+100)
        for value in ('[]','[{"time":"2099-01-01T00:00:00Z"}]','[{"time":"2026-01-01T00:00:00"}]'):
            with self.assertRaises(SystemExit):
                usb.latest(value,now)

    def test_usb_detached_and_overdue(self):
        data = {"source":"restic","checked":500000,"snapshot":499999,"success":10000,"other":"secret"}
        with patch("board.read_report",return_value=data), patch("board.Path.is_mount",return_value=False):
            result = board.usb_status(500100,48)
            self.assertFalse(result["mounted"])
            self.assertTrue(result["successStale"])
            self.assertFalse(result["snapshotStale"])
            self.assertNotIn("other",result)
            self.assertFalse(board.usb_status(450000,48))

    def test_usb_command(self):
        with TemporaryDirectory() as folder, redirect_stdout(StringIO()):
            path = Path(folder)
            with patch.multiple(usb,DEST=path/"report",SETTING=path/"setting",MOUNT=path), \
                    patch.object(usb,"mounted",return_value=11), patch("sys.argv",["usb_status.py"]), \
                    patch("builtins.input",return_value="example"), patch("usb_status.subprocess.run") as run:
                run.return_value.stdout = b'[{"time":"2024-01-06T10:00:00Z","hostname":"secret"}]'
                usb.main()
                args = run.call_args.args[0]
                self.assertIn("--no-lock",args)
                self.assertIn("--no-cache",args)
                self.assertIn("snapshots",args)
                self.assertNotIn("backup",args)
                raw = usb.DEST.read_bytes()
                self.assertNotIn(b"secret",raw)
                run.side_effect = subprocess.CalledProcessError(3,"restic")
                with self.assertRaises(subprocess.CalledProcessError):
                    usb.main()
                self.assertEqual(usb.DEST.read_bytes(),raw)
