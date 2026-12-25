"""Import local Restic metadata. No backup data, credentials or logs are saved."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import sys
import tempfile
import time

MOUNT = Path("/mnt/pi-backup")
DEST = Path("/var/lib/pi-board-usb/status.json")
SETTING = Path.home() / ".config/pi-board/usb-repository"


def check(ok, message):
    if not ok:
        raise SystemExit(message)


def latest(raw, now):
    snapshots = json.loads(raw)
    check(isinstance(snapshots, list) and snapshots, "No snapshots returned. No change.")
    dates = []
    for item in snapshots:
        stamp = (item.get("summary") or {}).get("backup_end") or item["time"]
        # Python 3.9/3.10 expect exactly three or six fractional digits.
        stamp = re.sub(r"\.(\d+)(?=Z|[+-])", lambda match: "." +
                       (match[1] + "000000")[:6], stamp)
        dt = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        ts = int(dt.timestamp())
        check(dt.tzinfo and 0 < ts <= now, "Invalid snapshot timestamp. Check the Pi clock.")
        dates.append(ts)
    return max(dates)


def report(old, snapshot, now, confirmed):
    data = {"source":"restic", "checked":now, "snapshot":snapshot}
    previous = old.get("success")
    if type(previous) is int and 0 < previous <= now:
        data["success"] = previous
    if confirmed:
        # Only called as an explicit hook on exit 0 from a backup of this repository.
        # Refuse an unchanged, old or ambiguous snapshot. Do not use the import time.
        baseline = old.get("snapshot")
        check(type(baseline) is int and baseline < snapshot and now - snapshot < 86400,
              "No new recent snapshot since the initial import. No success recorded.")
        data["success"] = snapshot
    return data


def mounted():
    check(MOUNT.is_mount() and not MOUNT.is_symlink(),
          "Backup mount unavailable. No metadata updated.")
    return MOUNT.stat().st_dev


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--after-success", action="store_true",
                        help="only chain with && after a successful backup to this repository")
    args = parser.parse_args()
    check(os.geteuid() != 0, "Run as the owner, without sudo.")
    device = mounted()
    if SETTING.exists():
        folder = SETTING.read_text().strip()
    else:
        check(not args.after_success and not DEST.exists(), "Check your original USB settings first.")
        folder = input("Restic repository folder name inside /mnt/pi-backup: ").strip()
    check(re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9._-]{0,100}", folder),
          "Use a folder name, without a path.")
    repo = MOUNT / folder
    # Confirm the repository directory even if only root can traverse it.
    subprocess.run(["sudo", "--", "test", "!", "-L", str(repo)], check=True)
    print("Reading snapshot dates only. Enter the Restic password in Restic's terminal prompt.")
    raw = subprocess.run(["sudo", "--", "restic", "--no-lock", "--no-cache", "-r", str(repo),
                          "snapshots", "--json", "--latest", "1"],
                         check=True, stdout=subprocess.PIPE, timeout=180).stdout
    now = int(time.time())
    stamp = latest(raw, now)
    check(mounted() == device, "Mount changed during import. No change.")
    if not os.path.lexists(DEST.parent):
        owner = pwd.getpwuid(os.getuid()).pw_name
        subprocess.run(["sudo", "--", "install", "-d", "-o", owner, "-g", "pi-board",
                        "-m", "2750", str(DEST.parent)], check=True)
    info = DEST.parent.lstat()
    check(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o022,
          "Unexpected marker directory. Check ownership and permissions.")
    old = {}
    if os.path.lexists(DEST):
        info = DEST.lstat()
        check(stat.S_ISREG(info.st_mode) and info.st_size <= 1024, "Invalid existing marker.")
        old = json.loads(DEST.read_bytes())
    data = report(old, stamp, now, args.after_success)
    if not SETTING.exists():
        SETTING.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with SETTING.open("x") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(folder + "\n")
    with tempfile.NamedTemporaryFile(mode="w", dir=DEST.parent, delete=False) as f:
        json.dump(data, f)
        os.fchmod(f.fileno(), 0o640)
    os.replace(f.name, DEST)
    print("Snapshot date imported:", datetime.fromtimestamp(stamp).astimezone().isoformat())
    if args.after_success:
        print("Recorded the successful backup reported by the calling command.")
    else:
        print("Snapshot presence alone cannot confirm a complete backup.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, TypeError, ValueError, AttributeError, KeyError, subprocess.SubprocessError,
            EOFError, KeyboardInterrupt):
        sys.exit("USB metadata import stopped. Check the mount, Restic and permissions.")
