"""Pi Board. Local HTTP dashboard with optional restricted app controls."""
import argparse
from datetime import datetime, timezone
import concurrent.futures
import http.server
from ipaddress import IPv4Address
import json
import math
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import tempfile
import threading
import time

LOOPBACK = "127.0.0.1"
SIGNALS = Path("/var/lib/pi-board-signals/status.json")
EXIT = Path("/run/pi-board-exit/status.json")
NETWORK = Path("/run/pi-board-sampler/status.json")
USB = Path("/var/lib/pi-board-usb/status.json")
USB_MOUNT = Path("/mnt/pi-backup")
SCHEDULE = Path("/var/lib/pi-board-backups")
ACTIONS = ("backup", "check")
RESULTS = ("ok", "running", "maintaining", "drive", "readonly", "repository",
           "partial", "backup", "retention", "integrity", "sources", "verification",
           "configuration", "failed")
WEB = Path(__file__).resolve().parent / "web"
ROUTES = {"/": ("index.html", "text/html"), "/board.css": ("board.css", "text/css"),
          "/board.js": ("board.js", "text/javascript"), "/pi.svg": ("pi.svg", "image/svg+xml"),
          "/favicon.ico": ("favicon.ico", "image/x-icon")}
STATES = ("active", "inactive", "failed", "starting", "stopping", "unknown")
UNIT = r"[a-zA-Z0-9][a-zA-Z0-9@_.-]{0,90}"
LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"


def require(ok):
    if not ok:
        raise ValueError("Invalid configuration")


def fields(obj, required, optional=()):
    require(type(obj) is dict and set(required) <= obj.keys() <= set(required) | set(optional))


def number(n, lo, hi):
    require(type(n) is int and lo <= n <= hi)


def title(name):
    require(isinstance(name, str) and name.strip() and name.isprintable() and len(name) <= 60)


def validate(c):
    fields(c, ("port", "hostname", "interval", "apps", "vpn", "job", "backup"))
    number(c["port"], 1024, 65535)
    number(c["interval"], 15, 300)
    host = c["hostname"]
    require(isinstance(host, str) and len(host) <= 253 and (
        not host or (all(re.fullmatch(LABEL, s) for s in host.split(".")) and
                     not host.split(".")[-1].isdigit())))
    require(type(c["apps"]) is list and 1 <= len(c["apps"]) <= 12)
    for app in c["apps"]:
        fields(app, ("name", "port"), ("unit", "icon", "path", "probe", "local_port", "link_host"))
        if "link_host" in app:
            require(isinstance(app["link_host"], str))
            IPv4Address(app["link_host"])
        title(app["name"])
        for p in (app["port"], app.get("local_port", app["port"])):
            number(p, 1, 65535)
            require(p != c["port"])
        require(app.get("icon", "grid") in ("wallet", "home", "chart", "shield", "grid"))
        require(type(app.get("probe", False)) is bool)
        require(re.fullmatch(r"/(?:[a-zA-Z0-9_-]+/)*[a-zA-Z0-9_-]*", app.get("path", "/")))
        if "unit" in app:
            require(re.fullmatch(UNIT + r"\.service", app["unit"]))
    v, j, b = c["vpn"], c["job"], c["backup"]
    fields(v, ("unit", "kill_switch", "interface"))
    require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,14}", v["interface"]))
    fields(j, ("name", "timer", "unit", "scope"))
    title(j["name"])
    require(j["scope"] in ("user", "system"))
    fields(b, ("timer", "marker", "stale_hours"))
    number(b["stale_hours"], 1, 8760)
    # In user mode only the optional sampler touches the owner's marker.
    marker = b["marker"]
    require(isinstance(marker, str) and marker != str(SIGNALS) and (marker in ("", "user") or
            re.fullmatch(r"/var/lib/pi-board-signals/[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)*", marker)))
    for name in (j["unit"], v["unit"], v["kill_switch"]):
        require(re.fullmatch(UNIT + r"\.service", name))
    for name in (j["timer"], b["timer"]):
        require(re.fullmatch(UNIT + r"\.timer", name))
    return c


def command(args, allow_partial=False):
    try:
        return subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=2, check=not allow_partial,
                              text=True, encoding="utf-8", env=dict(os.environ, LC_ALL="C", TZ="UTC")).stdout
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return ""


def units(names, user=False, upcoming=None, details=None):
    """Only request non-sensitive properties. Query separately from the web process for --user."""
    result = {}
    if not names:
        return result
    args = ["/usr/bin/systemctl"] + (["--user"] if user else [])
    properties = "Id,LoadState,ActiveState,Result,NextElapseUSecRealtime"
    if details is not None:
        properties += ",CPUUsageNSec,MemoryCurrent,ActiveEnterTimestampMonotonic,NRestarts,MainPID"
    output = command(args + ["show", "--no-pager", "--property=" + properties,
                             "--", *sorted(names)], allow_partial=True)
    for block in output.strip().split("\n\n"):
        info = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        name = info.get("Id")
        if name not in names or info.get("LoadState") != "loaded":
            continue
        if details is not None:
            details[name] = info
        state = info.get("ActiveState")
        if state in ("activating", "reloading"):
            state = "starting"
        elif state == "deactivating":
            state = "stopping"
        elif state == "inactive" and info.get("Result") not in (None, "", "success"):
            state = "failed"
        result[name] = state if state in STATES else "unknown"
        if upcoming is not None and state == "active" and name.endswith(".timer"):
            next_run = system_time(info.get("NextElapseUSecRealtime"))
            if next_run:
                upcoming[name] = next_run
    return result


def tailscale():
    try:
        data = json.loads(command(["/usr/bin/tailscale", "status", "--json", "--peers=false"]))
        backend = data.get("BackendState")
        if backend == "Running":
            online = data.get("Self", {}).get("Online")
            return "online" if online is True else "offline" if online is False else "unknown"
        if backend in ("Stopped", "NeedsLogin", "NeedsMachineAuth"):
            return "offline"
        return "starting" if backend == "Starting" else "unknown"
    except (ValueError, AttributeError):
        return "unknown"


def interface(name):
    try:
        flags = int(Path("/sys/class/net", name, "flags").read_text().strip(), 16)
        return "up" if flags & 1 else "down"
    except (OSError, ValueError):
        return "unknown"


def measure(fn):
    try:
        n = fn()
        return n if math.isfinite(n) and n >= 0 else None
    except (OSError, ValueError, KeyError, IndexError, OverflowError):
        return None


def metrics():
    result = {"uptime": measure(lambda: int(float(Path("/proc/uptime").read_text().split()[0]))),
              "load": measure(lambda: round(os.getloadavg()[0], 2)),
              "temperature": measure(lambda: round(int(Path(
                  "/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000, 1))}
    try:
        d = os.statvfs("/")
        if d.f_blocks > 0 and 0 <= d.f_bavail <= d.f_blocks:
            result["disk"] = [d.f_bavail * d.f_frsize, d.f_blocks * d.f_frsize]
    except OSError:
        pass
    try:
        raw = Path("/proc/meminfo").read_text()
        mem = dict(re.findall(r"^(MemTotal|MemAvailable):\s+(\d+) kB", raw, re.M))
        total, avail = int(mem["MemTotal"]), int(mem["MemAvailable"])
        if 0 <= avail <= total and total:
            result["ram"] = [(total - avail) * 1024, total * 1024]
    except (OSError, ValueError, KeyError):
        pass
    return result


def marker_time(path):
    """Never open the backup marker. Even its contents can be sensitive."""
    try:
        info = Path(path).lstat()
        if stat.S_ISREG(info.st_mode) and 0 < info.st_size <= 4096:
            return int(info.st_mtime)
    except OSError:
        pass
    return None


def job_states(job, statuses):
    return {k: statuses.get(job[k], "unknown") for k in ("unit", "timer")}


def system_time(value):
    try:
        return int(datetime.strptime(value, "%a %Y-%m-%d %H:%M:%S UTC")
                   .replace(tzinfo=timezone.utc).timestamp())
    except (ValueError, TypeError, OverflowError):
        return None


def job_times(job, now, user=False):
    """Read completion and calendar data only. Never inspect application logs."""
    props = ("Id,LoadState,ActiveState,Result,ExecMainCode,ExecMainStatus,"
             "ExecMainExitTimestamp,NextElapseUSecRealtime")
    args = ["/usr/bin/systemctl"] + (["--user"] if user else [])
    raw = command(args + ["show", "--no-pager", "--property=" + props,
                          "--", job["unit"], job["timer"]], allow_partial=True)
    result = {}
    for block in raw.strip().split("\n\n"):
        info = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        if info.get("LoadState") != "loaded":
            continue
        timer = info.get("Id") == job["timer"]
        key = "NextElapseUSecRealtime" if timer else "ExecMainExitTimestamp"
        ts = system_time(info.get(key))
        if not ts:
            continue
        if timer and info.get("ActiveState") == "active" and ts > now:
            result["next"] = ts
        elif (info.get("Id") == job["unit"] and info.get("ActiveState") == "inactive"
              and info.get("Result") == "success" and info.get("ExecMainCode") == "1"
              and info.get("ExecMainStatus") == "0" and 0 < ts <= now):
            result["last"] = ts
    return result


def timestamp(value, now):
    return type(value) is int and 0 < value <= now


def export_user(c, marker, target=SIGNALS):
    """Optional separate CLI mode for a user timer. No server runs in this mode."""
    j = c["job"]
    data = {"time": int(time.time())}
    if j["scope"] == "user":
        data.update(job_states(j, units({j["unit"], j["timer"]}, user=True)))
        data["units"] = [j["unit"], j["timer"]]
        data.update(job_times(j, data["time"], user=True))
        old = read_report(target)
        if (old.get("units") == data["units"] and timestamp(old.get("last"), data["time"])
                and old["last"] > data.get("last", 0)):
            data["last"] = old["last"]
    if c["backup"]["marker"] == "user" and marker:
        data["timestamp"] = marker_time(marker)
    with tempfile.NamedTemporaryFile(mode="w", dir=target.parent, delete=False) as f:
        json.dump(data, f)
        os.fchmod(f.fileno(), 0o640)
    os.replace(f.name, target)


def read_report(source):
    try:
        with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
            info = os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 1024:
                return {}
            data = json.loads(f.read(1025))
        return data if type(data) is dict else {}
    except (OSError, ValueError, TypeError, RecursionError):
        return {}


def signals(now, source=SIGNALS, max_age=180):
    data = read_report(source)
    if (timestamp(data.get("time"), now) and now - data["time"] <= max_age
            and now - data["time"] <= time.clock_gettime(time.CLOCK_BOOTTIME)):
        return data
    return {}


def exit_report(statuses, now, network):
    timer = statuses.get("pi-board-exit.timer")
    if timer in (None, "inactive"):
        return {}
    if timer != "active" or statuses.get("pi-board-exit.service") not in ("inactive", "starting"):
        return {"exit": "unknown"}
    sample = signals(now, EXIT, max_age=1200)
    result = sample.get("result")
    if result not in ("verified", "outside", "unknown"):
        return {"exit": "unknown"}
    if result == "verified" and (network["interface"] != "up" or network["wireguard"] == "failed"):
        return {"exit": "unknown"}
    return {"exit": result, "exitTime": sample["time"]}


def network_report(v, now):
    if v["interface"] != "mullvad" or v["kill_switch"] != "pi-privacy-killswitch.service":
        return {}
    report = signals(now, NETWORK)
    result = {}
    if report.get("rules") in ("matched", "mismatch", "unknown"):
        result["rules"] = report["rules"]
    stamp = report.get("handshake")
    if type(stamp) is int and 0 <= stamp <= now:
        result.update(handshake=stamp, handshakeState=(
            "never" if stamp == 0 else "recent" if now - stamp < 300 else "stale"))
    return result


def drive_mounted():
    try:
        return USB_MOUNT.is_mount() and not USB_MOUNT.is_symlink()
    except OSError:
        return None


def scheduled_status(statuses, upcoming, now, stale_hours):
    result = {}
    for action in ACTIONS:
        prefix = "pi-board-restic@" + action
        timer = prefix + ".timer"
        service = statuses.get(prefix + ".service", "unknown")
        data = read_report(SCHEDULE / (action + ".json"))
        if not data and timer not in statuses and service == "unknown":
            continue
        row = {"timer": statuses.get(timer, "unknown"), "result": "unknown"}
        if row["timer"] == "active" and upcoming.get(timer, 0) > now:
            row["next"] = upcoming[timer]
        if timestamp(data.get("attempt"), now) and data.get("result") in RESULTS:
            row.update(attempt=data["attempt"], result=data["result"])
        if timestamp(data.get("success"), now):
            row["success"] = data["success"]
            limit = stale_hours if action == "backup" else 35 * 24
            row["overdue"] = now - data["success"] >= limit * 3600
        if service in ("starting", "active"):
            row["result"] = "running"
        elif row["result"] in ("running", "maintaining"):
            row["result"] = "unknown" if service == "unknown" else "interrupted"
        elif service == "failed" and row["result"] in ("unknown", "ok"):
            row["result"] = "failed"
        if row["result"] == "ok" and not row.get("success"):
            row["result"] = "unknown"
        result[action] = row
    if result:
        result.update(mounted=drive_mounted(), hours=stale_hours)
    return result


def usb_status(now, stale_hours):
    report = read_report(USB)
    if report.get("source") != "restic" or not timestamp(report.get("checked"), now):
        return {}
    result = {"mounted": drive_mounted(), "checked": report["checked"], "hours": stale_hours}
    for key in ("snapshot", "success"):
        if timestamp(report.get(key), report["checked"]):
            result[key] = report[key]
            result[key + "Stale"] = now - report[key] >= stale_hours * 3600
    return result


def backup_status(config, statuses, data, now):
    source = config["marker"]
    ts = data.get("timestamp") if source == "user" else marker_time(source) if source else None
    result = {"timer": statuses.get(config["timer"], "unknown"),
              "state": "unknown" if source else "unconfigured"}
    if type(ts) is int and 0 < ts <= now:
        result.update(timestamp=ts, state="stale" if now - ts >= config["stale_hours"] * 3600 else "recent")
    return result


def probe(port):
    # Fixed numeric loopback only. No HTTP requests, redirects, URLs or response reads.
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.45)
            sock.connect((LOOPBACK, port))
            return "reachable"
    except (ConnectionError, TimeoutError, socket.timeout):
        return "unreachable"
    except OSError:
        return "unknown"


def application(app, statuses):
    state = statuses.get(app.get("unit"), "unknown")
    reach = probe(app.get("local_port", app["port"])) if app.get("probe") else "disabled"
    if reach == "unreachable":
        status = reach
    elif state in ("failed", "inactive", "starting", "stopping"):
        status = state
    elif reach == "reachable":
        status = "healthy" if state == "active" else "reachable"
    elif reach == "disabled":
        status = state
    else:
        status = "unknown"
    result = {"name": app["name"], "icon": app.get("icon", "grid"), "port": app["port"],
              "path": app.get("path", "/"), "status": status, "service": state, "probe": reach}
    if "link_host" in app:
        result["link_host"] = app["link_host"]
    return result


# Only stable, known labels leave this process. Never read command lines,
# environments, usernames, file descriptors, or application data.
PROCESS_LABELS = {name.encode(): name for name in (
    "python", "python3", "node", "nginx", "systemd", "tailscaled", "pihole-FTL",
    "unbound", "restic", "sshd", "chromium", "gunicorn", "uvicorn", "redis-server",
    "postgres", "dbus-daemon", "systemd-journal", "rsyslogd", "cron", "Xorg",
    "wayfire", "labwc", "firefox", "kworker", "kthreadd", "kswapd0", "bash")}
CONTROL = Path("/run/pi-board-control.sock")
APPS = {"ledgerhome.service": "ledger", "aus-housing-terminal.service": "housing",
        "openbb-market-terminal.service": "markets"}
VERBS = {"active": ("stop", "restart"), "inactive": ("start",), "failed": ("start",)}


def counter(info, name):
    raw = info.get(name, "")
    if raw.isdecimal() and len(raw) <= 20 and int(raw) < 2**64 - 1:
        return int(raw)
    return None


class TaskMonitor:
    """Only the background sample thread advances these counters."""
    def __init__(self, root=Path("/proc")):
        self.root = root
        self.hz = os.sysconf("SC_CLK_TCK")
        self.page = os.sysconf("SC_PAGE_SIZE")
        self.last = {}
        self.when = None

    def sample(self, config, states, details):
        now = time.monotonic()
        elapsed = now - self.when if self.when is not None else 0
        current, processes, services, titles = {}, {}, [], {}
        can_control = CONTROL.is_socket()

        def cpu(key, seconds):
            current[key] = seconds
            old = self.last.get(key)
            if old is not None and seconds >= old and elapsed > 0:
                return round(100 * (seconds - old) / elapsed, 1)
            return None

        apps = [(a["name"], a.get("unit")) for a in config["apps"]]
        apps.extend([("Tailscale", "tailscaled.service"), ("Pi Board", "pi-board.service")])
        for name, unit in apps:
            info = details.get(unit, {})
            pid = counter(info, "MainPID")
            if pid:
                titles[pid] = name
        partial = False
        started = time.monotonic()
        try:
            with os.scandir(self.root) as entries:
                for entry in entries:
                    if not entry.name.isdecimal():
                        continue
                    if len(processes) >= 2048 or time.monotonic() - started > 0.25:
                        partial = True
                        break
                    try:
                        with open(Path(entry.path) / "stat", "rb") as f:
                            raw = f.read(4096)
                        prefix, _, tail = raw.rpartition(b") ")
                        fields = tail.split()  # State is field 3 in proc_pid_stat(5).
                        if len(fields) < 22 or fields[0] in (b"Z", b"X"):
                            continue
                        pid = int(entry.name)
                        birth = int(fields[19])
                        ticks = int(fields[11]) + int(fields[12])
                        resident = int(fields[21])
                        if min(ticks, resident, birth) < 0 or not resident:
                            continue
                        label = PROCESS_LABELS.get(prefix.partition(b"(")[2], "Other process")
                        processes[pid] = {"name":titles.get(pid, label),
                            "cpu":cpu((pid, birth), ticks / self.hz), "ram":resident * self.page,
                            "age":max(0, int(time.clock_gettime(time.CLOCK_BOOTTIME) - birth / self.hz))}
                    except (OSError, ValueError, OverflowError):
                        continue
        except OSError:
            partial = True
        for name, unit in apps:
            info = details.get(unit, {})
            state = states.get(unit, "unknown")
            row = {"name":name, "state":state, "restarts":counter(info,"NRestarts")}
            if can_control and unit in APPS and state in VERBS:
                row["control"] = APPS[unit]
            if state == "active":
                start = counter(info, "ActiveEnterTimestampMonotonic")
                if start and start <= now * 1e6:
                    row["age"] = int(now - start / 1e6)
                ns = counter(info, "CPUUsageNSec")
                mem = counter(info, "MemoryCurrent")
                pid = counter(info, "MainPID")
                main = processes.get(pid, {})
                if ns is not None and start:
                    row["cpu"] = cpu((unit, start), ns / 1e9)
                else:
                    row["cpu"] = main.get("cpu")
                row["ram"] = mem if mem is not None else main.get("ram")
                if main and (ns is None or not start or mem is None):
                    row["mainOnly"] = True
            services.append(row)
        self.last, self.when = current, now
        rows = list(processes.values())
        heavy = sorted(rows, key=lambda r:r["ram"], reverse=True)
        busy = sorted(heavy, key=lambda r:r["cpu"] or 0, reverse=True)
        return {"services":services, "cpu":busy[:10], "ram":heavy[:10],
                "partial":partial, "warming":not elapsed}


def snapshot(c, monitor=None):
    v, j, b = c["vpn"], c["job"], c["backup"]
    names = {a["unit"] for a in c["apps"] if "unit" in a} | {v["unit"], v["kill_switch"], b["timer"]}
    if j["scope"] == "system":
        names.update((j["unit"], j["timer"]))
    names.update(f"pi-board-restic@{a}.{kind}" for a in ACTIONS for kind in ("timer", "service"))
    if v["interface"] == "mullvad":
        names.update(("pi-board-exit.timer", "pi-board-exit.service"))
    upcoming = {}
    details = {}
    names.update(("tailscaled.service", "pi-board.service"))
    statuses = units(names, upcoming=upcoming, details=details)
    apps = [application(app, statuses) for app in c["apps"]]
    network = {"mesh": tailscale(), "interface": interface(v["interface"]),
               "wireguard": statuses.get(v["unit"], "unknown"),
               "kill": statuses.get(v["kill_switch"], "unknown")}
    now = int(time.time())
    network.update(network_report(v, now))
    network.update(exit_report(statuses, now, network))
    data = signals(now) if b["marker"] == "user" or j["scope"] == "user" else {}
    job = {"name": j["name"], **job_states(j, statuses if j["scope"] == "system" else {})}
    if j["scope"] == "user" and data.get("units") == [j["unit"], j["timer"]]:
        for k in ("timer", "unit"):
            if data.get(k) in STATES:
                job[k] = data[k]
        if timestamp(data.get("last"), now):
            job["last"] = data["last"]
        if job["timer"] == "active" and type(data.get("next")) is int and now < data["next"] < 253402300800:
            job["next"] = data["next"]
    if j["scope"] == "system":
        job.update(job_times(j, now))
    manager = {}
    if monitor is not None:
        try:
            manager = monitor.sample(c, statuses, details)
        except (OSError, ValueError, OverflowError):
            pass
    return {"time": now, "apps": apps, "manager": manager, "metrics": metrics(), "network": network,
            "usb": usb_status(now, b["stale_hours"]),
            "schedule": scheduled_status(statuses, upcoming, now, b["stale_hours"]),
            "job": job, "backup": backup_status(b, statuses, data, now)}


class Cache:
    """One producer. Requests cannot trigger probes or extend a sample's life."""
    sample = None

    def __init__(self, config):
        self.config = config

    def run(self):
        monitor = TaskMonitor()
        while True:
            try:
                data = snapshot(self.config, monitor)
                previous = self.sample
                if previous and previous[1] and self.config["job"]["scope"] == "system":
                    last = previous[1]["job"].get("last")
                    if timestamp(last, data["time"]) and last > data["job"].get("last", 0):
                        data["job"]["last"] = last
                self.sample = (time.monotonic(), data)
            except Exception:
                # Discard an incomplete sample. Never log subprocess data or paths.
                self.sample = (time.monotonic(), None)
            time.sleep(self.config["interval"])

    def read(self):
        sample = self.sample
        if sample is None:
            return {"state": "starting"}
        tick, data = sample
        ttl = self.config["interval"] + 15 - int(time.monotonic() - tick)
        if data is None or ttl <= 0:
            return {"state": "unavailable"}
        return dict(data, state="ready", ttl=ttl, interval=self.config["interval"])


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, content=b"", mime="text/plain"):
        self.send_response_only(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'self'; "
                         "script-src 'self'; connect-src 'self'; img-src 'self'; "
                         "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    def send_error(self, code, *args):
        self.reply(405 if code == 501 else code)

    def do_POST(self):
        if self.path != "/api/control" or not CONTROL.is_socket():
            return self.reply(405)

        def single(key, default=""):
            values = self.headers.get_all(key)
            return default if values is None else values[0] if len(values) == 1 else ""

        host = single("Host").lower()
        auth = single("Authorization")
        if (host not in self.server.hosts or single("Origin") != "http://" + host
                or single("Sec-Fetch-Site", "same-origin") != "same-origin"
                or single("X-Board") != "1" or single("Content-Type") != "application/json"
                or not re.fullmatch(r"Bearer [A-Za-z0-9_-]{32}", auth)):
            return self.reply(403)
        length = single("Content-Length")
        if ("Transfer-Encoding" in self.headers or not re.fullmatch(r"[1-9][0-9]{0,2}",length)
                or int(length) > 128):
            return self.reply(400)
        try:
            raw = self.rfile.read(int(length))
            if len(raw) != int(length):
                return self.reply(400)
            request = json.loads(raw)
            fields(request, ("app","action"))
            target, action = request["app"], request["action"]
            if target not in APPS.values() or action not in ("start", "stop", "restart"):
                return self.reply(400)
        except (TypeError, ValueError):
            return self.reply(400)
        sample = self.server.cache.read()
        rows = sample.get("manager", {}).get("services", [])
        if not any(r.get("control") == target and action in VERBS.get(r["state"], ()) for r in rows):
            return self.reply(409)
        with self.server.control_lock:
            if time.monotonic() < self.server.next_control:
                return self.reply(429)
            self.server.next_control = time.monotonic() + 5
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(3)
                sock.connect(str(CONTROL))
                sock.sendall(f"{auth[7:]} {target} {action}\n".encode("ascii"))
                with sock.makefile("rb") as stream:
                    result = stream.readline(32)
        except OSError:
            return self.reply(503)
        return self.reply({b"queued\n":202, b"denied\n":403, b"changed\n":409}.get(result,503))

    def do_GET(self):
        hosts = self.headers.get_all("Host", [])
        if len(hosts) != 1 or hosts[0].lower() not in self.server.hosts:
            return self.reply(403)
        if self.path == "/api/status":
            if (self.headers.get("X-Board") != "1" or
                    self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin" or
                    self.headers.get("Origin", "http://" + hosts[0]) != "http://" + hosts[0]):
                return self.reply(403)
            return self.reply(200, json.dumps(self.server.cache.read()).encode(), "application/json")
        if self.path in self.server.assets:
            return self.reply(200, *self.server.assets[self.path])
        self.reply(404)

    do_HEAD = do_GET


class Server(http.server.HTTPServer):
    request_queue_size = 16

    def __init__(self, config):
        port = config["port"]
        self.hosts = {f"{h}:{port}" for h in [LOOPBACK, "localhost", config["hostname"]] if h}
        self.assets = {path: ((WEB / filename).read_bytes(), mime)
                       for path, (filename, mime) in ROUTES.items()}
        self.control_lock = threading.Lock()
        self.next_control = 0
        self.cache = Cache(config)
        self.slots = threading.BoundedSemaphore(8)
        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=8)
        super().__init__((LOOPBACK, port), Handler)

    def server_bind(self):
        # Avoid an unnecessary reverse hostname lookup in HTTPServer.server_bind.
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.socket.bind(self.server_address)

    def process_request(self, request, address):
        if not self.slots.acquire(False):
            self.shutdown_request(request)
            return
        self.pool.submit(self.serve_one, request, address)

    def serve_one(self, request, address):
        deadline = threading.Timer(5, self.shutdown_request, (request,))
        try:
            request.settimeout(3)
            deadline.start()
            self.finish_request(request, address)
        except OSError:
            pass
        finally:
            deadline.cancel()
            self.shutdown_request(request)
            self.slots.release()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--check", action="store_true")
    action.add_argument("--export-user", action="store_true")
    parser.add_argument("--marker", type=Path, help="owner-only backup marker for --export-user")
    args = parser.parse_args()
    if os.geteuid() == 0:
        parser.error("Run as an unprivileged user")
    if args.marker and (not args.export_user or not args.marker.is_absolute()):
        parser.error("--marker requires --export-user and an absolute path")
    try:
        config = validate(json.loads(args.config.read_text(encoding="utf-8")))
    except (OSError, TypeError, ValueError):
        parser.error("Cannot read or validate config")
    if args.check:
        print("Configuration valid")
        return
    if args.export_user:
        try:
            export_user(config, args.marker)
        except OSError:
            parser.error("Could not export user signals")
        return
    try:
        with Server(config) as server:
            threading.Thread(target=server.cache.run, daemon=True).start()
            server.serve_forever()
    except OSError:
        parser.error("Cannot load assets or bind loopback port")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
