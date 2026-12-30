"""Simulated administration only. No sudo, systemd, Tailscale or real config."""
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch, call

import deploy as d
import network_check


class Setup(TestCase):
    def setUp(self):
        self.c = d.load_config(d.ROOT / "config.example.json")
        self.c["hostname"] = "demo.example"
        self.enter(redirect_stdout(StringIO()))
        self.enter(redirect_stderr(StringIO()))

    def enter(self, ctx):
        result = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        return result

    def test_discovery(self):
        d.detect_backend(self.c["apps"][3], {"TCP":{"8081":{"TCPForward":"127.0.0.1:80"}}})
        self.assertEqual(self.c["apps"][3]["local_port"], 80)
        for target in ("example.org:80", "127.0.0.1:99999", "0.0.0.0:80"):
            d.detect_backend(self.c["apps"][1], {"TCP":{"8050":{"TCPForward":target}}})
            self.assertNotIn("local_port", self.c["apps"][1])

    def test_refuse_existing_port(self):
        with patch("deploy.listeners", return_value=["busy"]), patch("deploy.admin") as admin:
            with self.assertRaises(SystemExit):
                d.free_port(8090)
            admin.assert_not_called()
        with patch("deploy.listeners", return_value=[]), patch("deploy.admin",return_value='{"TCP":{"8090":{}}}'):
            with self.assertRaises(SystemExit):
                d.free_port(8090)

    def test_decline_serve(self):
        with patch("deploy.ask",return_value=False), patch("deploy.admin") as admin:
            d.offer_serve(self.c)
            admin.assert_not_called()

    @patch("deploy.ask", return_value=True)
    @patch("deploy.verify")
    def test_scoped_serve_and_recheck(self, verify, ask):
        current = '{"TCP":{"5173":{"TCPForward":"127.0.0.1:5173"}}}'
        final = '{"TCP":{"8090":{"TCPForward":"127.0.0.1:8090"}}}'
        with patch("deploy.admin", side_effect=[current,None,final]) as admin:
            d.offer_serve(self.c)
            check = call("tailscale","serve","status","--json",capture=True)
            self.assertEqual(admin.call_args_list, [check,call("tailscale","serve","--bg",
                             "--tcp=8090","tcp://127.0.0.1:8090"),check])
        with patch("deploy.admin", return_value=final) as admin:
            with self.assertRaises(SystemExit):
                d.offer_serve(self.c)
            self.assertEqual(admin.call_count,1)

    def check_listeners(self, records, target="127.0.0.1:8090"):
        rows = [
            f'LISTEN 0 16 {addr}:8090 *:* users:(("process",pid={pid},fd=3))'
            for addr, pid in records
        ]
        status = {"TCP":{"8090":{"TCPForward":target}}}
        with patch("deploy.listeners", return_value=rows), \
                patch("deploy.run", side_effect=["42", "86"]), \
                patch("deploy.admin", side_effect=["192.0.2.7\n2001:db8::7\n", json.dumps(status)]) as admin:
            d.verify_listeners(8090)
            if len(rows) > 1:
                self.assertEqual(admin.call_args_list, [
                    call("tailscale","ip",capture=True),
                    call("tailscale","serve","status","--json",capture=True)])
            else:
                admin.assert_not_called()

    def test_verify_existing_serve(self):
        local = ("127.0.0.1",42)
        ipv4 = ("192.0.2.7",86)
        ipv6 = ("[2001:db8::7]",86)
        for rows in ([local], [ipv4,local], [local,ipv6], [ipv6,local,ipv4]):
            with self.subTest(rows=rows):
                self.check_listeners(rows)

    def test_verify_rejects_other_owners_or_addresses(self):
        local = ("127.0.0.1",42)
        for rows in ([], [local,local], [("127.0.0.1",142)], [("127.0.0.1",None)],
                     [local,("192.0.2.7",42)], [local,("192.0.2.7",99)],
                     [local,("192.0.2.8",86)], [local,("0.0.0.0",86)],
                     [local,("[::]",86)], [local,("*",42)]):
            with self.subTest(rows=rows), self.assertRaises(SystemExit):
                self.check_listeners(rows)
        with self.assertRaisesRegex(SystemExit,"mapping"):
            self.check_listeners([local,("192.0.2.7",86)], "127.0.0.1:8081")

    def test_network_sampler_account(self):
        reader = SimpleNamespace(pw_uid=120)
        writer = SimpleNamespace(pw_uid=121, pw_gid=119, pw_gecos="Pi Board network sampler",
                                 pw_dir="/nonexistent", pw_shell="/usr/sbin/nologin")
        with patch("deploy.grp.getgrnam",return_value=SimpleNamespace(gr_gid=119)), \
                patch("deploy.os.getgrouplist",return_value=[119]), \
                patch("deploy.pwd.getpwnam",side_effect=[KeyError(),writer,reader,writer,reader]), \
                patch("deploy.admin") as admin:
            d.ensure_sampler_account()
            d.ensure_sampler_account()
            admin.assert_called_once()
            self.assertEqual(admin.call_args.args[0], "useradd")
            self.assertEqual(admin.call_args.args[-1], d.SAMPLER)
            self.assertIn("--system", admin.call_args.args)
        writer.pw_shell = "/bin/bash"
        with patch("deploy.grp.getgrnam",return_value=SimpleNamespace(gr_gid=119)), \
                patch("deploy.pwd.getpwnam",side_effect=[writer,reader]), \
                patch("deploy.admin") as admin, self.assertRaises(SystemExit):
            d.ensure_sampler_account()
        admin.assert_not_called()

    def test_network_report_access(self):
        with patch("deploy.time.time", return_value=1000), patch("deploy.admin") as admin:
            admin.return_value = '{"time":995,"rules":"matched","handshake":970}'
            d.verify_network_report(990)
            admin.assert_called_once_with("runuser","-u","pi-board","-g","pi-board","--",
                                          "/usr/bin/head","-c","1025",d.board.NETWORK,capture=True)
            for stamp in (800,989,1001):
                admin.return_value = json.dumps({"time":stamp})
                with self.assertRaises(SystemExit):
                    d.verify_network_report(990)
            admin.side_effect = subprocess.CalledProcessError(1,"runuser")
            with self.assertRaisesRegex(SystemExit,"cannot read"):
                d.verify_network_report(990)

    def test_sampler_avoids_legacy_private_path(self):
        self.assertEqual(d.board.NETWORK, network_check.REPORT)
        self.assertEqual(d.board.NETWORK, Path("/run/pi-board-sampler/status.json"))
        temp = Path(self.enter(tempfile.TemporaryDirectory()))
        old = temp / "private"
        old.mkdir(mode=0o700)
        (temp / "pi-board-network").symlink_to(old)
        directory = temp / d.board.NETWORK.parent.name
        self.enter(patch.object(d.board, "NETWORK", directory / "status.json"))
        self.enter(patch("deploy.pwd.getpwnam",return_value=SimpleNamespace(pw_uid=os.getuid())))
        self.enter(patch("deploy.grp.getgrnam",return_value=SimpleNamespace(gr_gid=os.getgid())))
        d.check_network_directory()
        with self.assertRaisesRegex(SystemExit,"did not create"):
            d.check_network_directory(required=True)
        directory.symlink_to(old)
        with self.assertRaisesRegex(SystemExit,"ownership"):
            d.check_network_directory()
        directory.unlink()
        directory.mkdir(mode=0o700)
        with self.assertRaisesRegex(SystemExit,"0750"):
            d.check_network_directory(required=True)
        directory.chmod(0o750)
        d.check_network_directory(required=True)
        self.assertEqual(old.stat().st_mode & 0o777, 0o700)
        self.assertTrue((temp / "pi-board-network").is_symlink())

    def test_sampler_report_directory_is_shared_without_web_capabilities(self):
        unit = (d.ROOT / "systemd/pi-board-network.service").read_text().splitlines()
        for line in ("DynamicUser=no", "User=" + d.SAMPLER, "Group=pi-board",
                     "RuntimeDirectory=pi-board-sampler", "RuntimeDirectoryMode=0750",
                     "RuntimeDirectoryPreserve=yes", "AmbientCapabilities=CAP_NET_ADMIN"):
            self.assertIn(line,unit)
        web = (d.ROOT / "systemd/pi-board.service").read_text()
        self.assertNotIn("CAP_NET_ADMIN", web)
        self.assertIn("User=pi-board\n", web)

    def test_simulated_install_and_rollback(self):
        temp = Path(self.enter(tempfile.TemporaryDirectory()))
        app = temp / "opt/pi-board"
        config = temp / "etc/pi-board/config.json"
        unit = temp / "systemd/pi-board.service"
        unit.parent.mkdir()
        self.enter(patch.multiple(d, APP=app, CONFIG=config, UNIT=unit, OWNER_UNITS=temp / "user"))
        self.enter(patch.object(d.board, "SIGNALS", temp / "signals/status.json"))
        self.enter(patch.object(d, "MARKER", temp / "no-marker"))
        self.enter(patch("deploy.shutil.which",return_value="stub"))
        self.enter(patch("deploy.pwd.getpwnam", side_effect=KeyError))
        self.enter(patch("deploy.grp.getgrnam", side_effect=KeyError))
        self.enter(patch("deploy.board.command",side_effect=[
            '{"Self":{"DNSName":"Demo.Example."}}', "not-found"]))
        self.enter(patch("deploy.board.units",return_value={"etf-monitor.timer":"active"}))
        self.enter(patch("deploy.board.probe",return_value="unknown"))
        self.enter(patch("builtins.input",side_effect=["","y","y","n"]))
        self.enter(patch("sys.argv",["deploy.py"]))
        self.enter(patch("deploy.run",return_value=""))
        self.addCleanup(os.chdir,os.getcwd())
        calls = []

        def simulate(*args, **kwargs):
            calls.append(args)
            if args[0] == "tailscale":
                return "{}"
            if args[0] == "install":
                if "-d" in args:
                    for path in args:
                        if isinstance(path, Path):
                            self.assertIn(temp,path.parents)
                            path.mkdir(parents=True,exist_ok=True)
                else:
                    self.assertIn(temp,args[-1].parents)
                    shutil.copyfile(args[-2],args[-1])

        self.enter(patch("deploy.admin",side_effect=simulate))
        with patch("deploy.verify") as verify:
            d.main()
            verify.assert_called_once_with(8090)
        self.assertEqual(d.load_config(config), self.c)
        self.assertTrue((temp / "user" / d.HELPERS[0]).is_file())
        self.assertIn(("systemctl","enable","--now","pi-board.service"),calls)
        self.assertTrue(all(args[2] == "status" for args in calls if args[0] == "tailscale"))

        # Start the actual staged app with only ephemeral local probes.
        with socket.socket() as listener:
            listener.bind(("127.0.0.1",0))
            self.c["port"] = listener.getsockname()[1]
        self.c["apps"] = [{"name":"Test","port":80}]
        self.c["job"]["scope"] = "system"
        config.write_text(json.dumps(self.c))
        proc = subprocess.Popen(["/usr/bin/python3","-IB",str(app / "board.py"),
                                 "--config",str(config)])
        try:
            with patch("deploy.run",return_value=str(proc.pid)), patch("deploy.listeners",return_value=[
                    f'LISTEN 0 16 127.0.0.1:{self.c["port"]} 0.0.0.0:* users:(("python3",pid={proc.pid},fd=3))']):
                d.verify(self.c["port"])
        finally:
            proc.terminate()
            proc.wait(timeout=5)
        (app / "web/pi.svg").write_text("previous")
        with patch("deploy.verify",side_effect=[SystemExit("unhealthy"),None]):
            with self.assertRaises(SystemExit):
                d.upgrade()
        self.assertEqual((app / "web/pi.svg").read_text(),"previous")
        (app / d.FAVICON).unlink()
        with patch("deploy.verify"):
            d.upgrade()
        self.assertEqual((app / d.FAVICON).read_bytes(), (d.ROOT / d.FAVICON).read_bytes())
        self.assertEqual((app / "web/pi.svg").read_bytes(),(d.ROOT / "web/pi.svg").read_bytes())
        self.assertEqual(d.load_config(config), self.c)
