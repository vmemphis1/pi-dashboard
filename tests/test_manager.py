"""Local fixtures only. No units or real control keys are used."""
from contextlib import redirect_stdout
import hashlib
import http.client
from io import StringIO
import json
from pathlib import Path
import secrets
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

import board
import control
import deploy


class Fixture(unittest.TestCase):
    def enter(self, ctx):
        obj = ctx.__enter__()
        self.addCleanup(ctx.__exit__,None,None,None)
        return obj

    def setUp(self):
        self.folder = Path(self.enter(tempfile.TemporaryDirectory()))
        self.path = self.folder / "control.sock"
        self.enter(patch.object(board,"CONTROL",self.path))
        self.key = secrets.token_urlsafe(24)
        digest = self.folder / "digest"
        digest.write_text(hashlib.sha256(self.key.encode()).hexdigest())
        self.enter(patch.object(control,"DIGEST",digest))
        self.config = deploy.load_config(deploy.ROOT / "config.example.json")

    def write_proc(self, pid, ticks, start, pages):
        folder = self.folder / str(pid)
        folder.mkdir(exist_ok=True)
        fields = ["0"] * 22
        fields[0] = "S"
        fields[11], fields[19], fields[21] = map(str,(ticks,start,pages))
        (folder/"stat").write_text(f"{pid} (secret ) data) "+" ".join(fields))
        (folder/"cmdline").write_text("hidden-argument")

    def test_sample_deltas_pid_reuse_and_redaction(self):
        monitor = board.TaskMonitor(self.folder)
        self.write_proc(9,0,10,150)
        self.write_proc(23,12,99,170)
        unit = "ledgerhome.service"
        info = {"MainPID":"9","NRestarts":"3","CPUUsageNSec":"1000000000",
                "MemoryCurrent":"2000000","ActiveEnterTimestampMonotonic":"5000000"}
        states = {unit:"active"}
        def sample(now):
            with patch("board.time.monotonic",return_value=now):
                return monitor.sample(self.config, states, {unit:info})
        initial = sample(10)
        self.assertTrue(initial["warming"])
        self.assertIsNone(initial["cpu"][0]["cpu"])
        self.assertNotIn("control",initial["services"][0])
        self.write_proc(9,monitor.hz*15,10,150)
        self.write_proc(23,50000,100,170)
        info["CPUUsageNSec"] = "31000000000"
        result = sample(40)
        self.assertEqual(result["services"][0],{"name":"LedgerHome","state":"active",
                          "restarts":3,"cpu":100.0,"age":35,"ram":2000000})
        self.assertEqual(result["cpu"][0]["name"], "LedgerHome")
        self.assertEqual(result["cpu"][0]["cpu"],50)
        self.assertEqual(result["ram"][0]["name"],"Other process")
        self.assertIsNone(result["ram"][0]["cpu"])
        for private in ("secret","hidden-argument","ledgerhome.service","MainPID"):
            self.assertNotIn(private,json.dumps(result))
        info.update(MemoryCurrent=str(2**64-1), CPUUsageNSec="[not set]")
        row = sample(70)["services"][0]
        self.assertTrue(row["mainOnly"])
        self.assertEqual(row["ram"],150*monitor.page)

    def test_missing_and_limited(self):
        mon = board.TaskMonitor(self.folder)
        for n in range(1,25):
            self.write_proc(n,1,1,n)
        (self.folder/"1/stat").write_bytes(b"bad")
        data = mon.sample(self.config,{}, {})
        self.assertEqual([r["ram"] for r in data["ram"]],[mon.page*i for i in range(24,14,-1)])
        self.assertEqual(len(data["cpu"]),10)
        with patch("board.os.scandir",side_effect=PermissionError):
            data = mon.sample(self.config,{}, {})
            self.assertTrue(data["partial"])
            self.assertFalse(data["ram"])

    def test_installer_preflight_is_read_only(self):
        with patch("control.run",return_value=b"loaded\n") as run:
            self.assertEqual(control.decide(b"check\n"),b"ready")
            run.assert_called_once_with(["show","--property=LoadState","--value","pi-board.service"])
            self.assertEqual(control.decide(b"check restart\n"),b"denied")

    def test_fixed_broker_targets_and_live_state(self):
        self.assertEqual({name:key.encode() for name,key in board.APPS.items()},
                         {v:k for k,v in control.UNITS.items()})
        def request(target,verb):
            return control.decide(self.key.encode()+b" "+target+b" "+verb+b"\n")
        with patch("control.run") as run:
            for bad in (b"tailscaled",b"pihole",b"backup",b"pi-board",b"ledger;id"):
                self.assertEqual(request(bad,b"stop"),b"denied")
            self.assertEqual(request(b"ledger",b"disable"),b"denied")
            self.assertEqual(control.decide(b"x"*32+b" ledger restart\n"),b"denied")
            run.assert_not_called()
            for token, unit in control.UNITS.items():
                run.return_value = b"Id=other.service\nLoadState=loaded\nActiveState=active\n"
                self.assertEqual(request(token,b"stop"),b"changed")
                for action in (b"start",b"stop",b"restart"):
                    state = "inactive" if action==b"start" else "active"
                    run.return_value = f"Id={unit}\nLoadState=loaded\nActiveState={state}\n".encode()
                    self.assertEqual(request(token,action),b"queued")
                    run.assert_called_with(["--no-block","--job-mode=fail",action.decode(),"--",unit])
                self.assertEqual(request(token,b"start"),b"changed")

    def test_http_to_socket(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1",0))
            port = s.getsockname()[1]
        self.config["port"] = port
        server = self.enter(board.Server(self.config))
        self.addCleanup(server.pool.shutdown)
        thread = threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        headers = {"Content-Type":"application/json","X-Board":"1","Authorization":"Bearer "+self.key,
                   "Origin":f"http://127.0.0.1:{port}"}
        def send(body=None, updates=None):
            conn = http.client.HTTPConnection("127.0.0.1",port,timeout=5)
            try:
                conn.request("POST","/api/control",body or b'{"app":"ledger","action":"restart"}',
                             dict(headers,**(updates or {})))
                response = conn.getresponse()
                self.assertEqual(response.read(),b"")
                return response.status
            finally:
                conn.close()
        self.assertEqual(send(),405)
        sock = self.enter(socket.socket(socket.AF_UNIX,socket.SOCK_STREAM))
        sock.bind(str(self.path))
        sock.listen(1)
        sock.settimeout(4)
        for bad in ({"Origin":""},{"Origin":"http://wrong.example"},{"Host":"other.example"},
                    {"Authorization":""},{"X-Board":"0"},{"Content-Type":"text/plain"},
                    {"Sec-Fetch-Site":"cross-site"}):
            self.assertEqual(send(updates=bad),403)
        for raw in (b"x"*129,b"[]",b'{"app":"dns","action":"stop"}',
                    b'{"app":"ledger","action":"kill"}', b'{"app":"ledger","action":"stop","extra":0}'):
            self.assertEqual(send(raw),400)
        self.assertEqual(send(),409)
        states = {k:"active" for k in list(board.APPS)+["pihole-FTL.service","tailscaled.service"]}
        manager = board.TaskMonitor(self.folder).sample(self.config,states,{})
        self.assertEqual([r.get("control") for r in manager["services"]],
                         ["ledger","housing","markets",None,None,None])
        server.cache.sample = (time.monotonic(),{"manager":manager})
        self.assertEqual(send(b'{"app":"ledger","action":"start"}'),409)
        def broker():
            with sock.accept()[0] as client:
                line = client.recv(64)
                client.sendall(control.decide(line)+b"\n")
        with patch("control.run",return_value=b"Id=ledgerhome.service\nLoadState=loaded\nActiveState=active") as run:
            for expected, key in [(403,"x"*32),(202,self.key)]:
                server.next_control = 0
                worker = threading.Thread(target=broker,daemon=True)
                worker.start()
                self.assertEqual(send(updates={"Authorization":"Bearer "+key}),expected)
                worker.join(4)
                self.assertEqual(send(),429)
            self.assertEqual(run.call_count,2)

    def test_socket_and_service_boundaries(self):
        folder = deploy.ROOT/"systemd"
        sock = (folder/"pi-board-control.socket").read_text().splitlines()
        for line in ("Accept=yes","SocketMode=0600","SocketUser=pi-board","MaxConnections=1",
                     "ListenStream="+str(Path("/run/pi-board-control.sock"))):
            self.assertIn(line,sock)
        unit = (folder/"pi-board-control@.service").read_text().splitlines()
        for line in ("CapabilityBoundingSet=","NoNewPrivileges=yes","ProtectSystem=strict",
                     "RestrictAddressFamilies=AF_UNIX","PrivateNetwork=yes","StandardInput=socket"):
            self.assertIn(line,unit)
        self.assertNotIn("control.py",deploy.PROGRAM)
        self.assertIn("User=pi-board",(folder/"pi-board.service").read_text())

    def test_setup_consent_and_rotation(self):
        app, folder, unit = MagicMock(), MagicMock(), MagicMock()
        app.is_symlink.return_value = folder.is_symlink.return_value = False
        for node in (app,folder):
            node.stat.return_value.st_uid = 0
            node.stat.return_value.st_mode = 0o755
        app.__truediv__.side_effect = lambda f: deploy.ROOT/f if f=="board.py" else Path("/opt/pi-board")/f
        folder.__truediv__.side_effect = lambda f: Path("/etc/pi-board")/f
        config = MagicMock()
        config.parent = folder
        unit.parent = Path("/etc/systemd/system")
        log = StringIO()
        fingerprints = []
        def simulate(*args):
            if args[:3]==("install","-m","0600"):
                fingerprints.append(args[3].read_text().strip())
        with patch.multiple(deploy,APP=app,UNIT=unit,CONFIG=config), patch("deploy.load_config",return_value=self.config), \
                patch("deploy.ask",side_effect=[False,True]), patch("deploy.admin",side_effect=simulate) as admin, \
                patch("deploy.os.path.lexists",return_value=False), patch("deploy.Path.exists",return_value=False), \
                patch("deploy.board.command",return_value="not-found"), redirect_stdout(log), \
                patch.object(log,"isatty",return_value=True):
            deploy.install_controls()
            admin.assert_not_called()
            deploy.install_controls()
            token = log.getvalue().splitlines()[-2]
            self.assertEqual(len(token),32)
            self.assertEqual(fingerprints,[hashlib.sha256(token.encode()).hexdigest()])
            self.assertNotIn(token,str(admin.call_args_list))
            admin.assert_any_call("systemctl","restart","pi-board-control.socket")
