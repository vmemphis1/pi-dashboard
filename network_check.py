"""Optional local sampler for the standard pi-privacy Mullvad profile.

No web imports, configuration input, shell, persistent data or command arguments.
"""
import json
import os
from pathlib import Path
import pwd
import re
import subprocess
import tempfile
import time

REPORT = Path("/run/pi-board-sampler/status.json")


def read(*args):
    try:
        return subprocess.run(args, check=True, timeout=3, text=True, env={"LC_ALL": "C"},
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL).stdout
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None


def handshakes(raw, now):
    if raw is None:
        return {}
    # pi-privacy sets up a single Mullvad peer. Avoid attributing a different
    # peer's handshake to this connection. Never retain the public key.
    rows = raw.splitlines()
    if len(rows) != 1 or len(rows[0].split()) != 2:
        return {}
    stamp = rows[0].split()[1]
    if not re.fullmatch(r"[0-9]{1,12}", stamp) or int(stamp) > now:
        return {}
    return {"handshake": int(stamp)}


def rules(raw, users):
    """Compare both complete, ordered chains including the early returns.

    An unexpected rule anywhere can change the meaning of a later drop.
    Only normalize harmless spacing, set order and nft output variations.
    """
    if raw is None or len(users) != 2 or min(users) <= 0:
        return "unknown"
    lines = [" ".join(line.split()) for line in raw.splitlines() if line.strip()]
    if not lines or lines[0] != "table inet pi_privacy {" or lines[-1] != "}":
        return "unknown"
    chains = {}
    name = None
    for line in lines[1:-1]:
        if name is None:
            if line not in ("chain forward {", "chain output {") or line in chains:
                return "mismatch"
            name = line
            chains[name] = []
        elif line == "}":
            name = None
        else:
            line = re.sub(r"counter packets \d+ bytes \d+ ", "counter ", line)
            chains[name].append(line)
    if name is not None or len(chains) != 2:
        return "mismatch"
    if chains["chain forward {"] != [
        "type filter hook forward priority -10; policy accept;",
        'iifname "tailscale0" oifname "tailscale0" return',
        'iifname "tailscale0" meta nfproto ipv4 oifname "mullvad" return',
        'iifname "tailscale0" counter drop',
    ]:
        return "mismatch"
    output = chains["chain output {"]
    if len(output) != 4 or output[:3] != [
        "type filter hook output priority -10; policy accept;",
        'oifname "lo" return',
        'meta nfproto ipv4 oifname "mullvad" return',
    ]:
        return "mismatch"
    match = re.fullmatch(
        r"meta skuid \{ (\d+), (\d+) \} meta l4proto \{ (\w+), (\w+) \} "
        r"th dport \{ (\d+), (\d+) \} counter drop", output[3])
    if (match and {int(match[1]), int(match[2])} == users
            and {match[3], match[4]} in ({"tcp","udp"}, {"6","17"})
            and {match[5], match[6]} == {"53","853"}):
        return "matched"
    return "mismatch"


def main():
    now = int(time.time())
    data = {"time": now, "rules": "unknown"}
    data.update(handshakes(read("/usr/bin/wg", "show", "mullvad", "latest-handshakes"), now))
    try:
        users = {pwd.getpwnam(account).pw_uid for account in ("unbound", "pihole")}
        table = read("/usr/sbin/nft", "-s", "-y", "list", "table", "inet", "pi_privacy")
        data["rules"] = rules(table, users)
        if table is None:
            names = read("/usr/sbin/nft", "list", "tables", "inet")
            if names is not None and "table inet pi_privacy" not in names.splitlines():
                data["rules"] = "mismatch"
    except (KeyError, OSError, ValueError):
        pass
    with tempfile.NamedTemporaryFile(mode="w", dir=REPORT.parent, delete=False) as f:
        json.dump(data, f)
        os.fchmod(f.fileno(), 0o640)
    os.replace(f.name, REPORT)


if __name__ == "__main__":
    main()
