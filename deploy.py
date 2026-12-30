"""Interactive Pi Board setup. Never imported by the HTTP service."""
import argparse
import grp
import hashlib
import secrets
import http.client
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import board
import check_serve

APP = Path("/opt/pi-board")
CONFIG = Path("/etc/pi-board/config.json")
UNIT = Path("/etc/systemd/system/pi-board.service")
OWNER_UNITS = Path.home() / ".config/systemd/user"
HELPERS = ("pi-board-signals.service", "pi-board-signals.timer")
SAMPLER = "pi-board-sampler"
MARKER = Path.home() / ".config/ledgerhome/backup.last"
FAVICON = "web/favicon.ico"
PROGRAM = ("board.py", "check_serve.py", "web/board.js", "web/board.css",
           "web/index.html", "web/pi.svg", FAVICON)


def ensure(ok, message):
    if not ok:
        raise SystemExit(message)


def ask(message):
    return input(message + " [y/N] ").strip().lower() in ("y", "yes")


def run(*args, capture=False):
    """Pass individual arguments only. Keep local Tailscale status out of logs."""
    return subprocess.run(args, check=True, text=True, timeout=120,
                          stdout=subprocess.PIPE if capture else None).stdout


def admin(*args, capture=False):
    return run("sudo", "--", *args, capture=capture)


def load_config(path):
    return board.validate(json.loads(path.read_text(encoding="utf-8")))


def serve_status(port):
    raw = admin("tailscale", "serve", "status", "--json", capture=True)
    ensure(check_serve.available(raw, port),
           "Stop. Serve status is unclear or references this port. Choose another unused port.")
    return json.loads(raw) or {}


def listeners(port, owner=False):
    if owner:
        return admin("ss", "-H", "-ltnp", f"sport = :{port}", capture=True).splitlines()
    return run("ss", "-H", "-ltn", f"sport = :{port}", capture=True).splitlines()


def free_port(port):
    ensure(not listeners(port), "Port in use. Rerun setup and choose another port.")
    return serve_status(port)


def detect_backend(app, mappings):
    # Accept only numeric IPv4 loopback forwards on the known app ports.
    entry = mappings.get("TCP") or {}
    item = entry.get(str(app["port"])) if isinstance(entry, dict) else None
    if isinstance(item, dict):
        address, _, raw = str(item.get("TCPForward", "")).rpartition(":")
        if address == board.LOOPBACK and raw.isdecimal() and 0 < int(raw) <= 65535:
            app["local_port"] = int(raw)


def discover(c, mappings):
    names = {a["unit"] for a in c["apps"]} | {c["backup"]["timer"],
            c["vpn"]["unit"], c["vpn"]["kill_switch"]}
    status = board.units(names)
    for app in c["apps"]:
        detect_backend(app, mappings)
        port = app.get("local_port", app["port"])
        ensure(port != c["port"], "Choose a different dashboard port.")
        print(f'{app["name"]} (:{app["port"]}) — {status.get(app["unit"], "unknown")}, '
              f'local TCP :{port} {board.probe(port)}')
    for unit in (c["backup"]["timer"], c["vpn"]["unit"], c["vpn"]["kill_switch"]):
        print(unit, status.get(unit, "unknown"))
    job = c["job"]
    timer = job["timer"]
    state = board.units({timer}, user=True).get(timer)
    if state is None:
        state = board.units({timer}).get(timer)
        if state is not None:
            job["scope"] = "system"
    print(f'{job["name"]} ({job["scope"]} timer) — {state or "unknown"}')


def configure():
    c = load_config(ROOT / "config.example.json")
    port = input("Dashboard TCP port [8090] ").strip() or "8090"
    ensure(port.isascii() and port.isdecimal() and 1024 <= int(port) <= 65535,
           "Choose a port from 1024 to 65535.")
    c["port"] = int(port)
    board.validate(c)
    mappings = free_port(c["port"])
    raw = board.command(["/usr/bin/tailscale", "status", "--json", "--peers=false"])
    info = json.loads(raw or "{}")
    name = (info.get("Self") or {}).get("DNSName") or ""
    c["hostname"] = name.rstrip(".").lower() or input(
        "Pi MagicDNS name (blank for local access only) ").strip().lower()
    board.validate(c)
    discover(c, mappings)
    helper = (c["job"]["scope"] == "user" and
              ask("Install the optional owner timer to read ETF unit states?"))
    if board.marker_time(MARKER) is not None and ask(
            "Use the owner timer to report LedgerHome backup.last modification time?"):
        c["backup"]["marker"] = "user"
        helper = True
    return board.validate(c), helper


def fresh_install(helper):
    for getter in (pwd.getpwnam, grp.getgrnam):
        try:
            getter("pi-board")
        except KeyError:
            continue
        raise SystemExit("The pi-board account or group exists. Check the installation first.")
    paths = [APP, CONFIG.parent, UNIT, board.SIGNALS.parent]
    if helper:
        paths += [OWNER_UNITS / name for name in HELPERS]
    ensure(not any(os.path.lexists(path) for path in paths),
           "An installation path already exists. Check it before proceeding.")
    state = board.command(["/usr/bin/systemctl", "show", "-p", "LoadState", "--value",
                           UNIT.name], allow_partial=True)
    ensure(state.strip() == "not-found", "A Pi Board system unit already exists.")


def bootstrap(c, helper):
    owner = pwd.getpwuid(os.getuid()).pw_name
    admin("useradd", "--system", "--user-group", "--no-create-home",
          "--home-dir", "/nonexistent", "--shell", "/usr/sbin/nologin", "pi-board")
    admin("install", "-d", "-m", "0755", APP / "web", CONFIG.parent)
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "config.json"
        source.write_text(json.dumps(c, indent=2) + "\n")
        admin("install", "-o", owner, "-g", "pi-board", "-m", "0640", source, CONFIG)
    if helper:
        admin("install", "-d", "-o", owner, "-g", "pi-board", "-m", "2750", board.SIGNALS.parent)


def install_files(source, paths=PROGRAM):
    for path in paths:
        admin("install", "-m", "0644", source / path, APP / path)
    admin("install", "-m", "0644", source / "systemd" / UNIT.name, UNIT)
    admin("systemd-analyze", "verify", UNIT)
    admin("systemctl", "daemon-reload")


def service_pid(name):
    pid = run("systemctl", "show", "-p", "MainPID", "--value", name, capture=True).strip()
    ensure(pid.isdecimal() and int(pid) > 0, f"Cannot confirm the running process for {name}.")
    return pid


def verify_listeners(port):
    """Keep Pi Board loopback-only, allowing an existing private Serve forward."""
    pid = service_pid(UNIT.name)
    target = f"{board.LOOPBACK}:{port}"
    local = []
    extra = []
    for line in listeners(port, owner=True):
        fields = line.split(None, 5)
        ensure(len(fields) >= 5 and fields[0] == "LISTEN",
               "Unexpected ss output while verifying dashboard listeners.")
        owners = set(re.findall(r"\bpid=(\d+)\b", line))
        if fields[3] == target:
            local.append(owners)
        else:
            extra.append((fields[3], owners))
    ensure(len(local) == 1,
           f"Expected one listener at {target}, found {len(local)}. Check sudo ss -ltnp.")
    ensure(local[0] == {pid},
           "The loopback socket owner could not be matched to pi-board.service. Check sudo ss -ltnp.")
    if not extra:
        return

    # A pre-existing Serve mapping may bind the same port on both Tailscale IPs.
    # Never accept a wildcard, a LAN address or another process sharing the port.
    ensure(all(owners and pid not in owners for _, owners in extra),
           "Extra listener has no visible owner or Pi Board is listening beyond loopback.")
    daemon = service_pid("tailscaled.service")
    ensure(all(owners == {daemon} for _, owners in extra),
           "A process other than Tailscale also listens on the dashboard port.")
    addresses = admin("tailscale", "ip", capture=True).splitlines()
    allowed = set()
    for address in addresses:
        address = address.strip()
        if address and address not in ("*", "0.0.0.0", "::"):
            host = f"[{address}]" if ":" in address else address
            allowed.update((f"{host}:{port}", f"{host}%tailscale0:{port}"))
    ensure(all(address in allowed for address, _ in extra),
           "Extra listener does not match a local Tailscale address.")
    raw = admin("tailscale", "serve", "status", "--json", capture=True)
    mapping = ((json.loads(raw) or {}).get("TCP") or {}).get(str(port)) or {}
    ensure(mapping.get("TCPForward") == target,
           "The existing Serve mapping does not point to Pi Board. No mapping was changed.")


def verify(port):
    for _ in range(30):
        conn = http.client.HTTPConnection(board.LOOPBACK, port, timeout=1)
        try:
            conn.request("GET", "/api/status", headers={"X-Board": "1"})
            response = conn.getresponse()
            if response.status == 200 and json.loads(response.read(65536)).get("state") == "ready":
                break
        except (OSError, http.client.HTTPException, ValueError):
            pass
        finally:
            conn.close()
        time.sleep(.5)
    else:
        raise SystemExit("No ready dashboard sample. Check systemctl status pi-board.")
    verify_listeners(port)


def upgrade():
    c = load_config(CONFIG)
    # Older installations have no favicon to validate or back up.
    adding_favicon = not os.path.lexists(APP / FAVICON)
    installed = tuple(f for f in PROGRAM if f != FAVICON or not adding_favicon)
    ensure(UNIT.is_file() and not UNIT.is_symlink() and not APP.is_symlink()
           and not (APP / "web").is_symlink() and
           "User=pi-board" in UNIT.read_text().splitlines() and
           all((APP / f).is_file() and not (APP / f).is_symlink() for f in installed),
           "Unrecognized installation. Check the manual upgrade instructions.")
    if (not adding_favicon and all((ROOT / f).read_bytes() == (APP / f).read_bytes() for f in PROGRAM)
            and UNIT.read_bytes() == (ROOT / "systemd" / UNIT.name).read_bytes()):
        verify(c["port"])
        print("Installed files are current. Dashboard is responding.")
        return
    with tempfile.TemporaryDirectory() as folder:
        old = Path(folder)
        (old / "web").mkdir()
        (old / "systemd").mkdir()
        for f in installed:
            shutil.copyfile(APP / f, old / f)
        shutil.copyfile(UNIT, old / "systemd" / UNIT.name)
        admin("systemctl", "stop", UNIT.name)
        try:
            install_files(ROOT)
            admin("systemctl", "start", UNIT.name)
            verify(c["port"])
        except (Exception, SystemExit, KeyboardInterrupt):
            print("Update failed. Restoring previous program files and unit.", file=sys.stderr)
            admin("systemctl", "stop", UNIT.name)
            if adding_favicon:
                admin("rm", "-f", "--", APP / FAVICON)
            install_files(old, installed)
            admin("systemctl", "start", UNIT.name)
            verify(c["port"])
            print("Previous dashboard restored and verified.", file=sys.stderr)
            raise
    print("Updated and verified. Configuration, owner units and Serve mappings left in place.")


def offer_serve(c):
    port = c["port"]
    print(f"Local dashboard ready at http://127.0.0.1:{port}/")
    if not c["hostname"]:
        return
    print("Private access is optional. This app has NO login. Review tailnet policy first.")
    print("Only authorized devices should reach this port. Exclude TVs and untrusted clients.")
    if not ask("Have you checked access rules and want to add private TCP Serve now?"):
        return
    print("Stop if anyone else is editing Serve. Decline any replacement prompt.")
    verify(port)
    serve_status(port)
    target = f"127.0.0.1:{port}"
    admin("tailscale", "serve", "--bg", f"--tcp={port}", "tcp://" + target)
    raw = admin("tailscale", "serve", "status", "--json", capture=True)
    entry = (json.loads(raw) or {}).get("TCP", {}).get(str(port), {})
    ensure(entry.get("TCPForward") == target,
           "Mapping could not be verified. Inspect tailscale serve status before retrying.")
    print(f'Private bookmark: http://{c["hostname"]}:{port}/')
    print("Check from an allowed phone and confirm a denied client cannot connect.")


def ensure_sampler_account(account=SAMPLER, description="Pi Board network sampler"):
    """Each optional helper runs under its own non-login identity."""
    group = grp.getgrnam("pi-board")
    try:
        user = pwd.getpwnam(account)
    except KeyError:
        admin("useradd", "--system", "--gid", "pi-board", "--no-create-home",
              "--home-dir", "/nonexistent", "--shell", "/usr/sbin/nologin",
              "--comment", description, account)
        user = pwd.getpwnam(account)
    ensure(user.pw_uid > 0 and user.pw_uid != pwd.getpwnam("pi-board").pw_uid
           and user.pw_gid == group.gr_gid and user.pw_gecos == description
           and user.pw_dir == "/nonexistent" and user.pw_shell == "/usr/sbin/nologin"
           and set(os.getgrouplist(account, group.gr_gid)) == {group.gr_gid},
           "Existing sampler account does not match Pi Board. Inspect it before continuing.")


def check_network_directory(*, required=False, account=SAMPLER, report=None):
    if report is None:
        report = board.NETWORK
    # Inspect only the directory entry in /run. Never follow or repair a
    # symlink or take ownership of a directory belonging to someone else.
    try:
        info = report.parent.lstat()
    except FileNotFoundError:
        ensure(not required, "Network sampler did not create its runtime directory.")
        return
    ensure(stat.S_ISDIR(info.st_mode) and info.st_uid == pwd.getpwnam(account).pw_uid
           and info.st_gid == grp.getgrnam("pi-board").gr_gid,
           "Unexpected network report directory type or ownership. Check " + str(report.parent))
    if required:
        ensure(stat.S_IMODE(info.st_mode) == 0o750,
               f"Network directory mode is {stat.S_IMODE(info.st_mode):04o}, expected 0750.")


def verify_network_report(started):
    # Read as the consuming account. A root read would hide directory permission bugs.
    try:
        raw = admin("runuser", "-u", "pi-board", "-g", "pi-board", "--",
                    "/usr/bin/head", "-c", "1025", board.NETWORK, capture=True)
    except subprocess.CalledProcessError:
        # Surface only permission metadata. Never print the report or raw VPN data.
        try:
            admin("stat", "-c", "Report: %F, mode %a, owner %U, group %G", board.NETWORK)
        except subprocess.CalledProcessError:
            pass
        raise SystemExit("The pi-board account cannot read the network report.") from None
    ensure(len(raw) <= 1024, "Unexpected network report size.")
    data = json.loads(raw)
    now = int(time.time())
    ensure(isinstance(data, dict) and board.timestamp(data.get("time"), now)
           and data["time"] >= started and now - data["time"] <= 180,
           "No fresh network report. Check systemctl status pi-board-network.service.")
    stamp = data.get("handshake")
    handshake = ("available" if board.timestamp(stamp, now) else
                 "none since startup" if type(stamp) is int and stamp == 0 else "unavailable")
    rules = {"matched":"match", "mismatch":"differ"}.get(data.get("rules"), "unverified")
    print("Dashboard account read a fresh report.")
    print(f"WireGuard handshake {handshake}. Firewall rules {rules}.")


def install_network(*, exit_only=False):
    config = load_config(CONFIG)
    ensure(config["vpn"]["interface"] == "mullvad"
           and (exit_only or config["vpn"]["kill_switch"] == "pi-privacy-killswitch.service"),
           "The selected check requires the Mullvad profile.")
    ensure(UNIT.is_file() and APP.is_dir() and not APP.is_symlink()
           and APP.stat().st_uid == 0 and not APP.stat().st_mode & 0o022,
           "Check that the dashboard has been installed in a root-owned directory first.")
    if exit_only:
        kind, account, report = "exit", "pi-board-exit", board.EXIT
        print("The separate pi-board-exit account checks the Pi's IPv4 exit every 15 minutes.")
        print("A direct HTTPS request to ipv4.am.i.mullvad.net/json reveals the source IP")
        print("to Mullvad, possibly your ISP address if the VPN is bypassed.")
        print("Only the time and result are kept in /run. This does not test other devices.")
        if not ask("Enable or refresh this external Mullvad check?"):
            return
    else:
        kind, account, report = "network", SAMPLER, board.NETWORK
        print("The optional system timer reads wg handshake time and nftables rules once a minute.")
        print("Setup creates a separate pi-board-sampler system account with no login.")
        print("Only its isolated helper gets CAP_NET_ADMIN. The dashboard keeps zero capabilities.")
        if not ask("Install or refresh the separate network sampler?"):
            return
    script = kind + "_check.py"
    names = (f"pi-board-{kind}.service", f"pi-board-{kind}.timer")
    paths = [APP / script, *(UNIT.parent / n for n in names)]
    for path in paths:
        if os.path.lexists(path):
            ensure(path.is_file() and not path.is_symlink() and path.stat().st_uid == 0,
                   "Unexpected network helper path. Inspect the installation first.")
    if any(path.exists() for path in paths):
        ensure(all(path.exists() for path in paths)
               and f"ExecStart=/usr/bin/python3 -IB /opt/pi-board/{script}"
               in paths[1].read_text().splitlines(), "Existing helper files need manual review.")
    ensure((APP / "board.py").read_bytes() == (ROOT / "board.py").read_bytes(),
           "Run bash update.sh first so the dashboard reads the new network report path.")
    ensure_sampler_account(account, f"Pi Board {kind} sampler")
    check_network_directory(account=account, report=report)
    admin("install", "-m", "0644", ROOT / script, paths[0])
    for name in names:
        admin("install", "-m", "0644", ROOT / "systemd" / name, UNIT.parent / name)
    admin("systemd-analyze", "verify", *paths[1:])
    admin("systemctl", "daemon-reload")
    if exit_only:
        # Only the timer starts the first request. Starting both would double-poll.
        admin("systemctl", "enable", names[1])
        admin("systemctl", "restart", names[1])
        admin("systemctl", "is-active", "--quiet", names[1])
        print("Mullvad timer active. Allow a minute for the first Pi IPv4 result.")
        return
    admin("systemctl", "enable", "--now", names[1])
    started = int(time.time())
    admin("systemctl", "restart", names[0])
    check_network_directory(required=True)
    verify_network_report(started)
    print("Allow one dashboard update interval for the report.")


def install_controls():
    config = load_config(CONFIG)
    ensure(UNIT.is_file() and APP.is_dir() and not APP.is_symlink()
           and APP.stat().st_uid == 0 and not APP.stat().st_mode & 0o022
           and (APP / "board.py").read_bytes() == (ROOT / "board.py").read_bytes(),
           "Install or update Pi Board first with bash update.sh.")
    folder = CONFIG.parent
    ensure(not folder.is_symlink() and folder.stat().st_uid == 0
           and not folder.stat().st_mode & 0o022, "Check /etc/pi-board ownership.")
    ensure(any(a.get("unit") in board.APPS for a in config["apps"]),
           "No supported app services configured.")
    names = ("pi-board-control.socket", "pi-board-control@.service")
    paths = [APP / "control.py", folder / "control.sha256", *(UNIT.parent / n for n in names)]
    for path in paths:
        if os.path.lexists(path):
            info = path.lstat()
            ensure(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == 0
                   and not info.st_mode & 0o022, "Unexpected control installation file.")
    if any(path.exists() for path in paths):
        ensure(all(path.exists() for path in paths)
               and "ListenStream=/run/pi-board-control.sock" in paths[2].read_text().splitlines()
               and "ExecStart=/usr/bin/python3 -IB /opt/pi-board/control.py" in paths[3].read_text().splitlines(),
               "Previous control installation needs manual review.")
    else:
        ensure(not os.path.lexists(board.CONTROL), "Control socket path is in use.")
        for name in names:
            ensure(board.command(["/usr/bin/systemctl", "show", "--property=LoadState", "--value",
                                 name.replace("@.", "@test.")], allow_partial=True).strip() == "not-found",
                   "A control unit already exists. Inspect before continuing.")
    ensure(sys.stdout.isatty(), "Use an interactive terminal. Never redirect the control key.")
    print("Restrict dashboard access to trusted devices before enabling controls.")
    print("Use only the private Tailscale TCP Serve bookmark or local loopback.")
    print("A short-lived root helper permits Start, Stop and Restart for these units only:")
    print(", ".join(board.APPS))
    print("Setup prints a new key once. Save it privately. This replaces any previous key.")
    if not ask("Enable app controls and generate a new key?"):
        return
    key = secrets.token_urlsafe(24)
    with tempfile.TemporaryDirectory() as tmp:
        digest = Path(tmp) / "digest"
        digest.write_text(hashlib.sha256(key.encode("ascii")).hexdigest() + "\n")
        admin("install", "-m", "0600", digest, paths[1])
    admin("install", "-m", "0644", ROOT / "control.py", paths[0])
    for name in names:
        admin("install", "-m", "0644", ROOT / "systemd" / name, UNIT.parent / name)
    admin("systemd-analyze", "verify", *paths[2:])
    admin("systemctl", "daemon-reload")
    admin("systemctl", "enable", names[0])
    admin("systemctl", "restart", names[0])
    admin("systemctl", "is-active", "--quiet", names[0])
    try:
        admin("runuser", "-u", "pi-board", "-g", "pi-board", "--", "/usr/bin/python3",
              "-IB", paths[0], "--check")
    except subprocess.CalledProcessError:
        admin("systemctl", "disable", "--now", names[0])
        raise SystemExit("Control socket check failed. Controls disabled. Check systemd units.") from None
    print("Control socket and read-only systemd check passed. No apps changed.")
    print("Save this key in your password manager. Do not share it or paste it in chat.")
    print(key)
    print("Open Task Manager after the next dashboard refresh.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--controls", action="store_true", help="opt in to authenticated app controls")
    mode.add_argument("--network", action="store_true", help="enable separate network checks")
    mode.add_argument("--mullvad-exit", action="store_true", help="opt in to external Pi IPv4 verification")
    mode.add_argument("--upgrade", action="store_true")
    mode.add_argument("--serve", action="store_true", help="offer private Serve for an existing install")
    mode.add_argument("--check", action="store_true", help="test package without installing")
    args = parser.parse_args()
    ensure(os.geteuid() != 0, "Run without sudo.")
    ensure(sys.version_info >= (3, 9), "Python 3.9 or newer is required.")
    os.chdir(ROOT)
    load_config(ROOT / "config.example.json")
    run("/usr/bin/python3", "-B", "-m", "unittest", "discover", "-s", "tests")
    if args.check:
        print("Package checks passed. No installation changes.")
        return
    for name in ("sudo", "systemctl", "ss", "systemd-analyze"):
        ensure(shutil.which(name), f"Missing {name}. See README.md.")
    if args.controls:
        return install_controls()
    if args.network or args.mullvad_exit:
        return install_network(exit_only=args.mullvad_exit)
    if args.upgrade:
        return upgrade()
    if args.serve:
        c = load_config(CONFIG)
        ensure(c["hostname"], "Set the exact MagicDNS hostname in the config and restart Pi Board first.")
        verify(c["port"])
        return offer_serve(c)
    ensure(not CONFIG.exists(), "Configuration already exists. Use bash update.sh to upgrade.")
    ensure(shutil.which("tailscale"), "Set up Tailscale first or use the manual instructions.")
    print("Setup checks Serve with sudo. It will ask separately before adding any mapping.")
    c, helper = configure()
    fresh_install(helper)
    if not ask("Create the pi-board account and install and start the dashboard?"):
        return
    free_port(c["port"])
    bootstrap(c, helper)
    install_files(ROOT)
    admin("systemctl", "enable", "--now", UNIT.name)
    verify(c["port"])
    if helper:
        OWNER_UNITS.mkdir(parents=True, exist_ok=True)
        for name in HELPERS:
            with (OWNER_UNITS / name).open("xb") as f:
                f.write((ROOT / "systemd" / name).read_bytes())
        run("systemctl", "--user", "daemon-reload")
        run("systemctl", "--user", "enable", "--now", HELPERS[1])
        run("systemctl", "--user", "start", HELPERS[0])
    offer_serve(c)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError,
            KeyboardInterrupt, EOFError) as error:
        sys.exit(f"Setup stopped ({type(error).__name__}). Check the last step and README.md.")
