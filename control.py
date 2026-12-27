"""One private socket request per process. No HTTP, dynamic targets or shell."""
import hashlib
import hmac
from pathlib import Path
import re
import socket
import subprocess
import sys

DIGEST = Path("/etc/pi-board/control.sha256")
UNITS = {b"ledger": "ledgerhome.service", b"housing": "aus-housing-terminal.service",
         b"markets": "openbb-market-terminal.service"}
ACTIONS = {b"start": ("inactive", "failed"), b"stop": ("active",), b"restart": ("active",)}
BASE = ["/usr/bin/systemctl", "--no-pager", "--no-ask-password"]


def run(args):
    return subprocess.run(BASE + args, check=True, timeout=1, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          env={"LC_ALL":"C", "PATH":"/usr/bin:/bin"}).stdout


def decide(line):
    if line == b"check\n":
        if (re.fullmatch(rb"[0-9a-f]{64}", DIGEST.read_bytes().strip())
                and run(["show", "--property=LoadState", "--value", "pi-board.service"]).strip() == b"loaded"):
            return b"ready"
        return b"denied"
    match = re.fullmatch(rb"([A-Za-z0-9_-]{32}) ([a-z]{1,10}) ([a-z]{1,8})\n", line)
    if not match:
        return b"denied"
    key, target, action = match.groups()
    if target not in UNITS or action not in ACTIONS:
        return b"denied"
    if not hmac.compare_digest(hashlib.sha256(key).hexdigest().encode(), DIGEST.read_bytes().strip()):
        return b"denied"
    unit = UNITS[target]
    raw = run(["show", "--property=Id,LoadState,ActiveState", "--", unit])
    info = dict(entry.split("=", 1) for entry in raw.decode("ascii").splitlines() if "=" in entry)
    if (info.get("Id") != unit or info.get("LoadState") != "loaded"
            or info.get("ActiveState") not in ACTIONS[action]):
        return b"changed"
    run(["--no-block", "--job-mode=fail", action.decode("ascii"), "--", unit])
    return b"queued"


def check_socket():
    # Installer health check under the dashboard identity. No key or action.
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(5)
        sock.connect("/run/pi-board-control.sock")
        sock.sendall(b"check\n")
        with sock.makefile("rb") as f:
            return f.readline(32) == b"ready\n"


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        try:
            sys.exit(0 if check_socket() else 1)
        except OSError:
            sys.exit(1)
    try:
        result = decide(sys.stdin.buffer.readline(64))
    except (ValueError, OSError, subprocess.SubprocessError):
        result = b"unconfirmed"
    sys.stdout.buffer.write(result + b"\n")
