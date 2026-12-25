"""Offline checks. Requires no services, devices, credentials, or network beyond loopback."""
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import board

ROOT = Path(__file__).resolve().parents[1]


def example():
    return board.validate(json.loads((ROOT / "config.example.json").read_text()))


class Checks(unittest.TestCase):
    def test_reject_unsafe_configuration(self):
        for path, value in [(("port",), 80), (("interval",), 1), (("listen",), "0.0.0.0"),
                            (("hostname",), "user@site"), (("hostname",), "*.example"),
                            (("apps", 0, "unit"), "--help.service"), (("apps", 1, "path"), "//bad"),
                            (("apps", 0, "probe"), "http://example.com"),
                            (("apps", 0, "local_port"), 8090), (("apps", 0, "port"), True),
                            (("vpn","interface"), "../x"), (("backup","marker"),"/etc/passwd"),
                            (("backup","marker"),str(board.SIGNALS))]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                c = example()
                part = c
                for key in path[:-1]:
                    part = part[key]
                part[path[-1]] = value
                board.validate(c)

    def test_mixed_units(self):
        output = """Id=ledgerhome.service
LoadState=loaded
ActiveState=active
Result=success

Id=gone.service
LoadState=not-found
ActiveState=inactive

Id=job.service
LoadState=loaded
ActiveState=inactive
Result=exit-code

Id=job.timer
LoadState=loaded
ActiveState=activating

Id=not-requested.service
LoadState=loaded
ActiveState=active
"""
        with patch("board.command", return_value=output):
            self.assertEqual(board.units({"ledgerhome.service","job.service","job.timer","gone.service"}),
                             {"ledgerhome.service":"active", "job.service":"failed", "job.timer":"starting"})

    def test_tailscale(self):
        for sample, expected in [("", "unknown"), ("{}", "unknown"),
                                 ('{"BackendState":"NeedsLogin"}', "offline"),
                                 ('{"BackendState":"Starting"}', "starting"),
                                 ('{"BackendState":"Running"}', "unknown"),
                                 ('{"BackendState":"Running","Self":{"Online":false}}', "offline"),
                                 ('{"BackendState":"Running","Self":{"Online":true}}', "online")]:
            with patch("board.command", return_value=sample):
                self.assertEqual(board.tailscale(), expected)
        with patch("board.subprocess.run", side_effect=subprocess.TimeoutExpired("test", 2)):
            self.assertEqual(board.tailscale(), "unknown")

    @patch("board.signals", return_value={})
    @patch("board.command", return_value="")
    @patch("board.probe", return_value="unreachable")
    @patch("board.Path.read_text", side_effect=FileNotFoundError)
    @patch("board.os.statvfs", side_effect=PermissionError)
    @patch("board.os.getloadavg", side_effect=OSError)
    def test_boot_without_services_or_metrics(self, *_):
        c = board.validate(json.loads((ROOT / "config.example.json").read_bytes()))
        self.assertEqual(board.Cache(c).read(), {"state":"starting"})
        data = board.snapshot(c)
        self.assertFalse(any(data["metrics"].values()))
        self.assertEqual(set(data["network"].values()), {"unknown"})
        self.assertEqual(data["apps"][0]["status"], "unreachable")
        self.assertEqual(data["backup"]["state"], "unconfigured")
        self.assertNotIn("timestamp", data["backup"])

    def test_optional_probe(self):
        app = example()["apps"][0]
        unit = app["unit"]
        with patch("board.probe", return_value="reachable") as probe:
            self.assertEqual(board.application(app,{unit:"active"})["status"], "healthy")
            self.assertEqual(board.application(app,{})["status"], "reachable")
            self.assertEqual(board.application(app,{unit:"failed"})["status"], "failed")
            app["probe"] = False
            self.assertEqual(board.application(app,{})["status"], "unknown")
            self.assertEqual(probe.call_count, 3)

    def test_user_oneshot_marker_and_expiry(self):
        c = example()
        c["backup"]["marker"] = "user"
        now = int(time.time())
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / "status.json"
            source = Path(d) / "test.last"
            source.write_text("redacted")
            stamp = now - 49 * 3600
            os.utime(source, (stamp, stamp))
            # Export queries the user manager separately for state and timing.
            with patch("board.units", return_value={"etf-monitor.timer":"active",
                                                   "etf-monitor.service":"inactive"}), \
                 patch("board.job_times", return_value={}):
                board.export_user(c, source, target)
            data = board.signals(int(time.time()), target)
            self.assertNotIn("redacted", target.read_text())
            with patch("board.read_report", side_effect=lambda p: data if p == board.SIGNALS else {}), \
                 patch("board.command",return_value=""), \
                 patch("board.probe",return_value="unknown"):
                sample = board.snapshot(c)
            self.assertEqual(sample["job"], {"name":"ETF monitor","timer":"active","unit":"inactive"})
            self.assertEqual(sample["backup"], {"state":"stale","timestamp":stamp,"timer":"unknown"})
            self.assertFalse(board.signals(data["time"]+181, target))
            with patch("board.time.clock_gettime", return_value=2):
                self.assertFalse(board.signals(data["time"]+10, target))

    def test_bad_markers(self):
        b = example()["backup"]
        b["marker"] = "user"
        for ts in (None, 0, "7", True, 101):
            self.assertEqual(board.backup_status(b, {}, {"timestamp":ts}, 100), {"state":"unknown","timer":"unknown"})
        self.assertEqual(board.backup_status(b, {}, {"timestamp":90}, 100)["state"], "recent")
        with tempfile.TemporaryDirectory() as d:
            source = Path(d)/"source"
            source.touch()
            self.assertIsNone(board.marker_time(source))
            source.write_bytes(b"a"*4097)
            self.assertIsNone(board.marker_time(source))
            source.write_bytes(b"x")
            target = Path(d)/"link"
            target.symlink_to(source)
            self.assertIsNone(board.marker_time(target))
            self.assertFalse(board.signals(1234, target))
            self.assertFalse(board.signals(1234, source))

    def test_cache_expiry(self):
        cache = board.Cache(example())
        cache.sample = (time.monotonic()-50, {"time":1})
        self.assertEqual(cache.read(), {"state":"unavailable"})


class Entry(unittest.TestCase):
    def setUp(self):
        with socket.socket() as sock:
            sock.bind((board.LOOPBACK,0))
            self.port = sock.getsockname()[1]
        listener = socket.socket()
        listener.bind((board.LOOPBACK,0))
        listener.listen()
        self.listener = listener
        self.addCleanup(listener.close)
        config = example()
        config.update(hostname="board.example",port=self.port)
        config["apps"] = [dict(config["apps"][0], local_port=listener.getsockname()[1])]
        config["job"]["scope"] = "system"
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"config.json"
            path.write_text(json.dumps(config))
            self.process = subprocess.Popen([sys.executable,"-IB",str(ROOT / "board.py"),
                                             "--config",str(path)],cwd=d,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            self.addCleanup(self.stop)
            for _ in range(150):
                if self.process.poll() is not None:
                    self.fail("entry point exited")
                try:
                    status, _, body = self.request("/api/status", **{"X-Board":"1"})
                    if status == 200 and json.loads(body)["state"] == "ready":
                        self.initial = body
                        break
                except OSError:
                    pass
                time.sleep(.05)
            else:
                self.fail("no sample")

    def stop(self):
        self.process.terminate()
        output = self.process.communicate(timeout=5)
        self.assertEqual(output, (b"", b""))

    def request(self, path, method="GET", **headers):
        conn = http.client.HTTPConnection(board.LOOPBACK, self.port, timeout=3)
        try:
            conn.request(method,path,headers=headers)
            r = conn.getresponse()
            return r.status,r.headers,r.read()
        finally:
            conn.close()

    def test_http_boundary_and_cache(self):
        header = {"X-Board":"1"}
        self.assertEqual(self.request("/",Host=f"board.example:{self.port}")[0],200)
        for route in board.ROUTES:
            code, headers, _ = self.request(route)
            self.assertEqual(code,200)
            self.assertIn("frame-ancestors 'none'",headers["Content-Security-Policy"])
            self.assertNotIn("Access-Control-Allow-Origin",headers)
            self.assertNotIn("Server",headers)
        for path in ("/debug","/../config.json","/api/status?url=test","/board.py","/config.example.json"):
            self.assertEqual(self.request(path, **header)[0],404)
        for method in ("POST","PATCH","DELETE","OPTIONS"):
            self.assertEqual(self.request("/api/status",method,**header)[0],405)
        for hdr in ({},dict(header,Host="bad.example"),dict(header,Origin="http://bad.example"),
                    dict(header,**{"Sec-Fetch-Site":"cross-site"})):
            self.assertEqual(self.request("/api/status",**hdr)[0],403)
        body = json.loads(self.initial)
        self.assertEqual(body["apps"][0]["probe"], "reachable")
        for _ in range(5):
            _, _, raw = self.request("/api/status", **header)
            self.assertNotIn(b"board.example",raw)
            self.assertNotIn(b".service",raw)
            self.assertEqual(json.loads(raw)["time"], body["time"])
        self.listener.settimeout(.2)
        with self.listener.accept()[0] as client:
            self.assertEqual(client.recv(1),b"")
        with self.assertRaises(socket.timeout):
            self.listener.accept()
        # Linux reports wildcard and IPv4 listeners in /proc/net/tcp.
        entries = Path("/proc/net/tcp").read_text().splitlines()[1:]
        ips = {l.split()[1].split(":")[0] for l in entries
               if l.split()[3] == "0A" and l.split()[1].endswith(f":{self.port:04X}")}
        self.assertEqual(ips, {"0100007F"})


if __name__ == "__main__":
    unittest.main()
