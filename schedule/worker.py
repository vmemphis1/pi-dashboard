"""Pi Board's standalone local Restic worker. No web imports or request input."""
import contextlib
import fcntl
import getpass
import grp
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import tempfile
import time
import warnings

MOUNT = Path("/mnt/pi-backup")
PRIVATE = Path("/etc/pi-board-backup")
STATE = Path("/var/lib/pi-board-backups")
RESTIC = "/usr/bin/restic"
SOURCES = ("/home", "/etc", "/usr/local", "/var/lib/tailscale")
POLICY = ("--keep-daily", "7", "--keep-weekly", "4", "--keep-monthly", "6")
DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


class Failure(Exception):
    """Only fixed, non-sensitive codes are written to the report or journal."""


def require(ok, reason):
    if not ok:
        raise Failure(reason)


def write_file(path, data, public=False):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        try:
            if public:
                os.fchown(out.fileno(), -1, grp.getgrnam("pi-board").gr_gid)
                os.fchmod(out.fileno(), 0o640)
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
            os.replace(out.name, path)
        finally:
            if os.path.exists(out.name):
                os.unlink(out.name)


def filesystem(device):
    # An ordinary directory on the root filesystem must never qualify.
    require(device != os.stat("/").st_dev and os.path.ismount(MOUNT), "drive")
    for link in Path("/dev/disk/by-uuid").iterdir():
        try:
            info = link.stat()
        except OSError:
            continue
        if stat.S_ISBLK(info.st_mode) and info.st_rdev == device:
            return link.name
    raise Failure("drive")


def folder_valid(folder):
    return isinstance(folder, str) and re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,100}", folder)


@contextlib.contextmanager
def repository(folder, expected=None):
    """Pin open directories so unmounting cannot redirect writes to the SD card."""
    require(folder_valid(folder), "repository")
    with contextlib.ExitStack() as stack:
        try:
            base = os.open(MOUNT, DIRECTORY)
            stack.callback(os.close, base)
            device = os.fstat(base).st_dev
            uuid = filesystem(device)
            require(expected is None or uuid == expected, "drive")
            require(not os.fstatvfs(base).f_flag & os.ST_RDONLY, "readonly")
            repo = os.open(folder, DIRECTORY, dir_fd=base)
            stack.callback(os.close, repo)
            require(os.fstat(repo).st_dev == device, "drive")
            for name in ("config", "keys", "data", "index", "locks", "snapshots"):
                entry = os.stat(name, dir_fd=repo, follow_symlinks=False)
                valid = stat.S_ISREG if name == "config" else stat.S_ISDIR
                require(entry.st_dev == device and valid(entry.st_mode), "repository")
        except OSError as exc:
            raise Failure("drive") from exc
        yield uuid, repo


def restic(repo, password, *args, output=False):
    path = f"/proc/self/fd/{repo}"
    # Keep Restic scratch files on the pinned USB. No persistent SD cache.
    scratch = (contextlib.nullcontext(path) if args[0] == "cat" else
               tempfile.TemporaryDirectory(prefix=".board-", dir=path))
    with scratch as temp:
        result = subprocess.run(
            [RESTIC, "--no-cache", "--repo", path, "--password-file", str(password), *args],
            stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            stdout=subprocess.PIPE if output else subprocess.DEVNULL, pass_fds=(repo,),
            env={"PATH":"/usr/bin:/bin", "TMPDIR":temp, "GOMAXPROCS":"2", "LC_ALL":"C"})
    if result.returncode:
        if args[0] == "backup" and result.returncode == 3:
            raise Failure("partial")
        raise Failure({"cat":"repository", "forget":"retention", "check":"integrity",
                       "backup":"backup"}.get(args[0], "verification"))
    if output:
        return json.loads(result.stdout)


def identity(repo, password):
    data = restic(repo, password, "cat", "config", "--no-lock", output=True)
    identifier = data.get("id")
    require(isinstance(identifier, str) and re.fullmatch("[0-9a-f]{64}", identifier), "repository")
    return identifier


def setup(folder):
    settings = PRIVATE / "settings.json"
    password = PRIVATE / "password"
    require(not settings.exists() and not password.exists(), "already configured")
    require(sys.stdin.isatty() and sys.stderr.isatty(), "interactive terminal required")
    with repository(folder) as (uuid, repo):
        warnings.simplefilter("error", getpass.GetPassWarning)
        phrase = getpass.getpass("Existing Restic password (hidden): ")
        require(phrase and "\n" not in phrase and "\r" not in phrase, "password")
        # Restic reads a private file descriptor. No secret in argv or environment.
        with tempfile.NamedTemporaryFile(dir=PRIVATE) as candidate:
            candidate.write(phrase.encode() + b"\n")
            candidate.flush()
            identifier = identity(repo, candidate.name)
        sources = [path for path in SOURCES if Path(path).is_dir()]
        require(all(p in sources for p in SOURCES[:2]), "sources")
        data = {"folder": folder, "uuid": uuid, "id": identifier, "sources": sources,
                "tag": "pi-board-" + secrets.token_hex(16)}
        write_file(password, phrase.encode() + b"\n")
        try:
            write_file(settings, json.dumps(data).encode())
        except BaseException:
            password.unlink()
            raise
    print("Verified the existing Restic repository. Sources:", ", ".join(sources))


def backup(repo, password, config):
    tag, sources = config["tag"], config["sources"]
    require(isinstance(tag, str) and re.fullmatch("pi-board-[a-f0-9]{32}", tag), "configuration")
    require(isinstance(sources, list) and SOURCES[0] in sources and SOURCES[1] in sources
            and all(p in SOURCES and Path(p).is_dir() and not Path(p).is_symlink()
                    for p in sources), "sources")
    # Never let a partial snapshot displace a good daily/weekly/monthly one.
    pending = "pi-board-pending-" + secrets.token_hex(16)
    restic(repo, password, "backup", "--quiet", "--one-file-system",
           "--exclude", str(PRIVATE), "--tag", pending, "--", *sources)
    items = restic(repo, password, "snapshots", "--tag", pending, "--json", output=True)
    require(len(items) == 1 and items[0].get("tags") == [pending]
            and set(items[0]["paths"]) == set(sources)
            and re.fullmatch("[a-f0-9]{64}", items[0]["id"]), "verification")
    item = items[0]
    restic(repo, password, "tag", "--set", tag, item["id"])
    saved = restic(repo, password, "snapshots", "--tag", tag, "--json", output=True)
    require(any(s.get("tags") == [tag] and s.get("tree") == item["tree"]
                and s.get("time") == item["time"] and set(s["paths"]) == set(sources)
                for s in saved), "verification")


def maintain(repo, password, tag):
    require(re.fullmatch("pi-board-[a-f0-9]{32}", tag), "configuration")
    restic(repo, password, "forget", "--tag", tag, "--group-by", "host,paths",
           *POLICY, "--prune")


def publish(path, record):
    write_file(path, json.dumps(record).encode(), public=True)


def perform(action):
    path = STATE / (action + ".json")
    old = json.loads(path.read_bytes()) if path.exists() else {}
    start = int(time.time())
    record = {"attempt": start, "result": "running"}
    if type(old.get("success")) is int and 0 < old["success"] <= start:
        record["success"] = old["success"]
    publish(path, record)
    try:
        config = json.loads((PRIVATE / "settings.json").read_bytes())
        password = PRIVATE / "password"
        with repository(config["folder"], config["uuid"]) as (_, repo):
            require(identity(repo, password) == config["id"], "repository")
            if action == "backup":
                backup(repo, password, config)
                record.update(success=int(time.time()), result="maintaining")
                publish(path, record)
                maintain(repo, password, config["tag"])
            else:
                restic(repo, password, "check", "--read-data")
                record["success"] = int(time.time())
        record["result"] = "ok"
    except Failure as exc:
        record["result"] = str(exc)
        raise
    except Exception:
        record["result"] = "failed"
        raise
    finally:
        publish(path, record)


def main(args):
    require(os.geteuid() == 0, "requires the standalone system service")
    os.umask(0o077)
    if len(args) == 2 and args[0] == "setup":
        return setup(args[1])
    require(args in (["backup"], ["check"]), "invalid action")
    with (STATE / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        perform(args[0])


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Failure as error:
        sys.exit(f"Pi Board backup stopped ({error}).")
    except (Exception, KeyboardInterrupt):
        sys.exit("Pi Board backup stopped. Check setup and USB access.")
