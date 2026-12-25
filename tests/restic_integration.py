"""Optional non-root integration test. Uses only disposable synthetic data."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "schedule"))
import worker as w


def exercise(root):
    w.MOUNT = root / "mount"
    w.PRIVATE = root / "etc" / "pi-board-backup"
    w.STATE = root / "state"
    home = root / "home"
    for folder in (w.MOUNT, w.PRIVATE, w.STATE, home):
        folder.mkdir(parents=True)
    repo = w.MOUNT / "repo"
    sources = [str(home), str(root / "etc")]
    w.SOURCES = tuple(sources)
    (home / "sample").write_text("synthetic")
    (root / "etc" / "sample").write_text("synthetic settings")
    password = w.PRIVATE / "password"
    password.write_text("disposable-test-secret")
    tag = "pi-board-" + "a" * 32

    def run(*args):
        return subprocess.check_output([w.RESTIC, "--no-cache", "--repo", str(repo),
                                        "--password-file", str(password), *args],
                                       env={"PATH":"/usr/bin:/bin","TMPDIR":str(root)})

    def snapshots():
        return json.loads(run("snapshots", "--json"))

    def report():
        return json.loads((w.STATE / "backup.json").read_text())

    def fails(reason):
        try:
            w.perform("backup")
        except w.Failure as err:
            assert str(err) == reason and report()["result"] == reason
            return
        raise AssertionError("backup should have failed")

    run("init")
    run("backup", "--time", "2020-01-01 00:00:00", *sources, "--exclude", str(w.PRIVATE))
    manual = snapshots()[0]["id"]
    # Seed more daily snapshots than retention permits, with the same paths.
    for day in range(1, 12):
        run("backup", "--tag", tag, "--time", f"2021-01-{day:02} 03:00:00",
            "--exclude", str(w.PRIVATE), *sources)
    with w.repository("repo") as (uuid, fd):
        identifier = w.identity(fd, password)
    settings = {"folder":"repo", "id":identifier, "tag":tag, "sources":sources, "uuid":uuid}
    (w.PRIVATE / "settings.json").write_text(json.dumps(settings))
    before = snapshots()
    w.perform("backup")
    last = report()["success"]
    assert report()["result"] == "ok" and last <= time.time()
    after = snapshots()
    assert len(after) < len(before) and manual in {s["id"] for s in after}
    saved = max(after, key=lambda s: s["time"])
    assert saved["tags"] == [tag]
    print(f"Retention passed ({len(before)} before, {len(after)} after). Manual snapshot preserved.")
    w.perform("check")
    assert json.loads((w.STATE/"check.json").read_text())["result"] == "ok"
    # Restore only the synthetic subtree, without trying to chown system ancestors.
    restored = root / "restore"
    if b"subfolder" in run("restore", "--help"):
        run("restore", saved["id"] + ":" + str(root), "--target", str(restored), "--verify")
    else:
        run("restore", saved["id"], "--target", str(restored), "--verify")
        restored = restored / root.relative_to("/")
    assert (restored / "home/sample").read_text() == "synthetic"
    assert (restored / "etc/sample").read_text() == "synthetic settings"
    assert not (restored / "etc/pi-board-backup").exists()
    password.write_text("wrong-password")
    fails("repository")
    password.write_text("disposable-test-secret")
    with patch.object(w, "filesystem", return_value="other-device"):
        fails("drive")
    blocked = home / "unreadable"
    blocked.write_text("fixture")
    blocked.chmod(0)
    fails("partial")
    assert report()["success"] == last
    assert {s["id"] for s in after} <= {s["id"] for s in snapshots()}
    print("Full read check, restore, credential exclusion, wrong password, drive mismatch and partial run passed.")


if __name__ == "__main__":
    if os.geteuid() == 0 or not __debug__:
        sys.exit("Run as a normal user with assertions enabled")
    if len(sys.argv) == 2:
        w.RESTIC = str(Path(sys.argv[1]).resolve(strict=True))
    with tempfile.TemporaryDirectory() as tmp, patch.object(w, "filesystem", return_value="fixture"), \
            patch.object(w.grp, "getgrnam", return_value=type("Group", (), {"gr_gid":os.getgid()})):
        exercise(Path(tmp))
