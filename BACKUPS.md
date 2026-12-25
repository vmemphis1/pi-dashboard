# Scheduled USB backups

This optional systemd service backs up Pi files to an **existing encrypted
Restic repository**. The web server remains read-only. The backup and integrity
timers run independently, including when the web server is offline.

| When (Pi local time) | Work |
| --- | --- |
| Daily at 03:00 | Back up files, confirm the new snapshot in Restic and rotate this schedule's successful snapshots. |
| First day of each month at 05:00 | Run `restic check --read-data` across the entire repository, including manual snapshots. |

Timers have one-minute accuracy. A missed event can run after boot. The jobs
take turns using a lock and have an 18-hour service timeout, including any wait.
Allow extra time and free space for a full check and for pruning. A failed event
does not get an immediate retry. You can start a job manually after fixing the
problem. No Tailscale or firewall changes are involved.

## Before enabling

- Check `timedatectl` and review existing timers and cron jobs. Avoid concurrent
  Restic jobs on this repository. Stop any old manual hook for this schedule.
- Use the trusted USB drive already mounted read-write at `/mnt/pi-backup`.
  Check it with `findmnt --mountpoint /mnt/pi-backup`. The existing repository
  must be a direct subdirectory. **Do not run init again.** This installer
  does not mount, format or remount drives or edit fstab. Confirm the same
  mount is available after reboot. It requires a separate block filesystem
  identifiable through `/dev/disk/by-uuid`. Unsupported layouts fail closed.
- The backup includes `/home`, `/etc`, and, if present at setup, `/usr/local`
  and `/var/lib/tailscale`. This covers all users' home directories, including
  private app data, and sensitive machine and service settings. Review that
  scope before agreeing. Nested filesystems are excluded with
  `--one-file-system`. No boot partitions, whole SD image or other unspecified
  data directories are included. This is a file backup. Live databases can
  require separate app-consistent exports. Schedule downtime or exports as
  appropriate for your apps.
- The standalone service runs as root to read protected files. Unattended
  backups require the **existing repository password** on the Pi. Setup prompts
  privately and verifies it with Restic. It stores the password in plaintext
  in `/etc/pi-board-backup/password` (root, 0600, inside a 0700 directory).
  This entire directory is excluded from scheduled snapshots. A person with
  root access or access to an unencrypted SD card could obtain it. Keep an
  independent recovery copy in a password manager and keep a second copy of
  important data off the Pi. Never put the password in Git or send it in chat.
  If you do not want this credential on the Pi, keep using manual backups.

## Install

Use the same ordinary Pi account and clone as the dashboard. Install Restic
from the OS packages if it is not already installed. Read the script and
`schedule/worker.py` before enabling a privileged job.

```bash
cd ~/pi-dashboard
bash update.sh
bash backup-schedule.sh
```

The installer runs the package tests and asks for approval. Enter the **folder
name only** under the mount, or press Enter if the displayed value is correct.
The hidden Restic prompt is separate from the Pi sudo prompt. Say yes to the
initial backup to check it now. No existing snapshots are imported as successful
scheduled runs. If the initial credential check fails, verify your drive, folder
and password, then rerun setup.

Use the following to check the timers and see any activity.

```bash
systemctl list-timers --all pi-board-restic@backup.timer pi-board-restic@check.timer
systemctl status pi-board-restic@backup.service --no-pager
```

Wait for the backup to finish. A completed oneshot normally becomes inactive.
In **USB backups** on the dashboard, check the next run, last attempt,
last successful backup and the most recent full integrity check. Until the
first check finishes, its result is unknown. Next runs depend on available
systemd timing information. The browser displays times in its own time zone.
The mount indicator reports whether something is mounted. Each job separately
checks the enrolled filesystem UUID and authenticated Restic repository ID.
The schedule panel takes priority over the older manual import display.
The optional LedgerHome timer is independent.

### Run either task now

Run only the desired command. Both wait for completion.

```bash
sudo systemctl start pi-board-restic@backup.service
sudo systemctl start pi-board-restic@check.service
```

A confirmed backup requires exit 0 and verification of the new snapshot's
metadata. An incomplete backup or failure preserves the previous success date.
A **Cleanup failed** warning means the backup succeeded and retention needs
attention. The overdue threshold is `backup.stale_hours` in the dashboard
config (default 48 hours). The monthly check warns after 35 days since the
last pass. Alerts appear on the dashboard only.

Missing, read-only or mismatched storage stops the job. Repository identity
or password mismatch also stops it. The worker pins the opened repository
directory, disables the SD cache and uses the USB for Restic scratch data.
It never initializes another repository. Only tiny local reports, settings
and normal system logs are stored on the Pi. If a check fails, inspect the
drive and repository before proceeding. Avoid deleting snapshots or locks
as a troubleshooting shortcut.

## Retention and recovery

Restic keeps **7 daily, 4 weekly and 6 monthly** recovery points for each
host and source set. These periods overlap, so the total may be smaller than
17. Only snapshots with this installation's randomly generated tag are
eligible. An incomplete job can leave a pending snapshot outside automatic
rotation. Pre-existing manual snapshots and snapshots from other schedules
are excluded. The prune phase can repack the shared repository and remove
unreferenced data without expiring unrelated snapshots. See the
[Restic retention reference](https://restic.readthedocs.io/en/stable/060_forget.html).

The full data check is not a restore drill. Periodically restore selected files
to an **empty separate location with sufficient free space** and check them.
Use the independent password copy. Replace the placeholders before running
and keep the output private.

```bash
sudo restic -r /mnt/pi-backup/REPOSITORY_FOLDER snapshots
sudo restic -r /mnt/pi-backup/REPOSITORY_FOLDER restore SNAPSHOT_ID --target /path/to/empty/recovery-directory --include /home/USER/example-file
```

Never restore directly over your live home directory, host identity or system
configuration as a test.

## Updates and disabling

Dashboard updates leave the privileged backup worker alone. After reviewing
a change to the backup worker, rerun `bash backup-schedule.sh` while both jobs
are idle to update it and enable the timers. This keeps enrollment, password,
tag and schedule history. Do not re-enroll a new drive without reviewing
the existing configuration and recovery plan.

```bash
bash backup-schedule.sh --disable
```

Disabling stops the timers. It leaves existing data, credentials and any
running job alone. For full removal, disable both timers and confirm both
services have finished **before** removing the files below. Confirm that
the password is safely stored elsewhere first. Removing the settings also
removes the locally saved rotation tag. This does not delete any USB data.

```bash
sudo rm /etc/systemd/system/pi-board-restic@backup.timer /etc/systemd/system/pi-board-restic@check.timer /etc/systemd/system/pi-board-restic@.service
sudo systemctl daemon-reload
sudo rm /opt/pi-board-backup/worker.py
sudo rmdir /opt/pi-board-backup
sudo rm -f /var/lib/pi-board-backups/backup.json /var/lib/pi-board-backups/check.json /var/lib/pi-board-backups/.lock
sudo rmdir /var/lib/pi-board-backups
sudo rm /etc/pi-board-backup/password /etc/pi-board-backup/settings.json
sudo rmdir /etc/pi-board-backup
```

## Offline tests

`bash backup-schedule.sh --check` runs nonprivileged tests without enabling
anything. Developers with Restic installed can also run
`python3 -B tests/restic_integration.py` as a normal user. The integration test
creates a temporary repository with synthetic files, rotates test snapshots,
checks data and restores files, and simulates incorrect credentials, a changed
device and an incomplete backup. It never targets the configured USB drive.
