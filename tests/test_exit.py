"""Offline exit checks. No requests to a provider or real systemd changes."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import ssl
import tempfile
import unittest
from unittest.mock import MagicMock, patch, call

import board
import deploy
import exit_check as probe


class ExitCheck(unittest.TestCase):
    def fetch(self, body, status=200, mime="application/json", length=None):
        with patch("exit_check.http.client.HTTPSConnection") as https:
            conn = https.return_value
            reply = conn.getresponse.return_value.__enter__.return_value
            reply.status = status
            reply.headers.get_content_type.return_value = mime
            reply.length = length
            reply.read.return_value = body
            result = probe.check()
            https.assert_called_once_with("ipv4.am.i.mullvad.net", timeout=5,
                                          source_address=("0.0.0.0", 0))
            conn.request.assert_called_once_with("GET", "/json", headers={
                "Accept":"application/json","Connection":"close"})
            conn.close.assert_called_once()
            if status == 200 and mime == "application/json":
                reply.read.assert_called_once_with(4097)
            else:
                reply.read.assert_not_called()
            return result

    def test_explicit_boolean_only(self):
        self.assertEqual(self.fetch(b'{"ip":"192.0.2.1","mullvad_exit_ip":true}'), "verified")
        self.assertEqual(self.fetch(b'{"mullvad_exit_ip":false}'), "outside")
        for raw in (b'{}', b'[true]', b'broken', b'{"mullvad_exit_ip":1}',
                    b'{"mullvad_exit_ip":"false"}', b'{"mullvad_exit_ip":null}',
                    b'{"mullvad_exit_ip":false,"mullvad_exit_ip":true}'):
            self.assertEqual(self.fetch(raw), "unknown")

    def test_invalid_reply(self):
        raw = b'{"mullvad_exit_ip":true}'
        for code in (301, 403, 429, 503):
            self.assertEqual(self.fetch(raw,status=code), "unknown")
        self.assertEqual(self.fetch(raw,mime="text/html"), "unknown")
        self.assertEqual(self.fetch(raw,length=len(raw)+8), "unknown")
        self.assertEqual(self.fetch(raw+b" "*4096), "unknown")

    def test_no_retry_and_no_sticky_success(self):
        self.assertEqual(probe.REPORT, board.EXIT)
        with tempfile.TemporaryDirectory() as t, patch.object(probe,"REPORT",Path(t)/"status.json"), \
                patch("exit_check.http.client.HTTPSConnection") as https:
            with patch.object(probe,"check",return_value="verified"):
                probe.main()
            self.assertEqual(probe.REPORT.stat().st_mode & 0o777,0o640)
            for exc in (TimeoutError(), ssl.SSLError(), OSError("private details")):
                https.return_value.request.side_effect = exc
                with patch("exit_check.time.time",return_value=700):
                    probe.main()
                self.assertEqual(json.loads(probe.REPORT.read_text()), {"time":700,"result":"unknown"})
            self.assertEqual(https.call_count, 3)

    def test_freshness_and_service_state(self):
        states = {"pi-board-exit.timer":"active","pi-board-exit.service":"inactive"}
        network = {"interface":"up","wireguard":"active"}
        record = {"time":1000,"result":"verified","ip":"192.0.2.1"}
        unknown = {"exit":"unknown"}
        with patch("board.read_report",return_value=record) as read, \
                patch("board.time.clock_gettime",return_value=4000) as uptime:
            self.assertEqual(board.exit_report({},1000,network), {})
            read.assert_not_called()
            self.assertEqual(board.exit_report(states,1900,network),{"exit":"verified","exitTime":1000})
            read.assert_called_once_with(board.EXIT)
            for now in (999,2201):
                self.assertEqual(board.exit_report(states,now,network),unknown)
            for key, value in (("interface","down"),("wireguard","failed")):
                self.assertEqual(board.exit_report(states,1100,dict(network,**{key:value})),unknown)
            uptime.return_value=10
            self.assertEqual(board.exit_report(states,1100,network),unknown)
            record["result"]="outside"
            self.assertEqual(board.exit_report(states,1001,network),{"exit":"outside","exitTime":1000})
            states["pi-board-exit.service"]="failed"
            self.assertEqual(board.exit_report(states,1001,network),unknown)
            states["pi-board-exit.timer"]="inactive"
            self.assertEqual(board.exit_report(states,1001,network),{})

    def test_dashboard_uses_only_local_metadata(self):
        cfg = deploy.load_config(deploy.ROOT / "config.example.json")
        sample = {"time":999,"result":"verified","ip":"192.0.2.1","city":"private detail"}
        states = {"pi-board-exit.timer":"active","pi-board-exit.service":"inactive",
                  cfg["vpn"]["unit"]:"active"}
        with patch("board.time.time",return_value=1000), patch("board.time.clock_gettime",return_value=100), \
                patch("board.units",return_value=states) as units, patch("board.command",return_value=""), \
                patch("board.probe",return_value="unknown"), patch("board.interface",return_value="up"), \
                patch("board.read_report",side_effect=lambda path: sample if path == board.EXIT else {}), \
                patch("exit_check.http.client.HTTPSConnection") as https:
            status = board.snapshot(cfg)
            self.assertIn("pi-board-exit.timer",units.call_args_list[0].args[0])
            self.assertEqual(status["network"]["exit"],"verified")
            self.assertEqual(status["network"]["exitTime"],999)
            self.assertNotIn("192.0.2.1",json.dumps(status))
            self.assertNotIn("private detail",json.dumps(status))
            https.assert_not_called()

    def test_exit_is_opt_in_and_separate(self):
        folder = deploy.ROOT/"systemd"
        timer = (folder/"pi-board-exit.timer").read_text().splitlines()
        self.assertIn("OnUnitActiveSec=15min",timer)
        unit = (folder/"pi-board-exit.service").read_text().splitlines()
        for expected in ("User=pi-board-exit", "CapabilityBoundingSet=", "AmbientCapabilities=",
                         "NoNewPrivileges=yes","RuntimeDirectory=pi-board-exit","Group=pi-board",
                         "TimeoutStartSec=12s","MemoryMax=64M","RestrictAddressFamilies=AF_UNIX AF_INET"):
            self.assertIn(expected,unit)
        self.assertNotIn("exit_check.py",deploy.PROGRAM)
        self.assertIn("IPAddressDeny=any",(folder/"pi-board.service").read_text())

    def test_installer_consent_and_timer(self):
        config = deploy.load_config(deploy.ROOT/"config.example.json")
        app = MagicMock()
        app.is_symlink.return_value = False
        app.stat.return_value.st_uid = 0
        app.stat.return_value.st_mode = 0o755
        app.__truediv__.side_effect = lambda name: deploy.ROOT / name if name=="board.py" else Path("/opt/pi-board") / name
        unit = MagicMock()
        unit.parent = Path("/etc/systemd/system")
        with patch.multiple(deploy, APP=app, UNIT=unit), patch("deploy.load_config",return_value=config), \
                patch("deploy.ask",side_effect=[False,True]), patch("deploy.admin") as admin, \
                patch("deploy.ensure_sampler_account") as account, patch("deploy.check_network_directory"), \
                patch("deploy.os.path.lexists",return_value=False), patch("deploy.Path.exists",return_value=False), \
                redirect_stdout(StringIO()):
            deploy.install_network(exit_only=True)
            admin.assert_not_called()
            account.assert_not_called()
            deploy.install_network(exit_only=True)
            account.assert_called_once_with("pi-board-exit","Pi Board exit sampler")
            commands = [c for c in admin.call_args_list if c.args[0]=="systemctl"]
            self.assertEqual(commands,[call("systemctl","daemon-reload"),
                call("systemctl","enable","pi-board-exit.timer"),
                call("systemctl","restart","pi-board-exit.timer"),
                call("systemctl","is-active","--quiet","pi-board-exit.timer")])
