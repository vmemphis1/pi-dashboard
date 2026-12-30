# Pi Board

One private bookmark for a Raspberry Pi 400. Python 3.9+ on 64-bit Raspberry Pi OS,
systemd, vanilla HTML/CSS/JS and a small original SVG. No packages to install with
pip or npm. No databases, telemetry or CDN. The dashboard is view-only by
default. [Task Manager](#task-manager) has optional key-protected controls.
Checks are local by default. Only the optional [Mullvad exit check](#optional-mullvad-exit-check)
contacts an external verification provider.
Optional [scheduled USB backups](BACKUPS.md) run in a separate system service.
This project is independent of the linked applications.

**Trust boundary** — the only listener is HTTP on `127.0.0.1`. Use private Tailscale
TCP Serve for remote access. Viewing status requires no login. Any local process and **every**
device allowed through the tailnet policy can read the dashboard. The Host check
and browser restrictions are defense in depth, never authentication. Use a trusted,
single-owner Pi. Do not use Funnel, LAN forwarding, a public proxy or router port
forwarding. The browser uses HTTP inside the tailnet. This is not end-to-end HTTPS.

## Quick start

On a Pi with Git, Python 3.9+, systemd, sudo, `ss` (iproute2) and Tailscale
already working, run these as your **normal Pi user** in a terminal.

```bash
git clone https://github.com/vmemphis1/pi-dashboard.git
cd pi-dashboard
bash install.sh
```

The installer runs offline package tests, asks for a free port (Enter for 8090),
and inspects local listeners and private Serve mappings. It uses sudo for setup
and for reading Serve configuration. It reads the Pi's MagicDNS name locally,
checks the known app units and TCP ports, and recognizes numeric loopback TCP
forwards. Missing apps remain visible. The ETF monitor is a scheduled task.
See the status table below for what these checks can establish.

1. Review the detected ports. If a port is taken, rerun with a different one.
2. Choose whether to enable the owner timer. For LedgerHome, only opt in if your
   backup script updates `backup.last` after a successful read-back. See step 4
   below for the exact limits. Skipping the helper leaves user-only checks unknown.
3. Confirm installation of a dedicated non-root service. The script checks the
   HTTP response and confirms that systemd's process owns the loopback listener.
4. **Private Serve is opt-in.** Before answering yes, check access as described
   in step 5, including devices sharing your account. No one else should edit
   Serve during setup. The installer rechecks for conflicts immediately before
   adding one TCP mapping. Decline any replacement prompt. Use the printed
   bookmark from a permitted phone. If unsure, press Enter to stay local.
   Later, run `bash install.sh --serve` to revisit this prompt.

Verify with `systemctl is-active pi-board` and open the bookmark. If you chose
local-only setup, use `http://127.0.0.1:8090/` **on the Pi**. To change a name,
port or marker later, edit `/etc/pi-board/config.json` locally, validate with
`/usr/bin/python3 -IB /opt/pi-board/board.py --config /etc/pi-board/config.json --check`
and run `sudo systemctl restart pi-board`. Changing the dashboard port also
requires reviewing and separately migrating its Serve mapping. Never commit
the installed configuration. Do not paste private terminal output into issues.

### Updates

From the cloned repository, run `bash update.sh`. It requires a clean main
branch, fetches GitHub main, shows incoming commits and a change summary, and
asks before fast-forwarding. Review changes before approving. It runs package
tests, checks your config, updates the program and system unit, then verifies
the listener. It attempts to restore the previous files if startup fails.
The checkout stays on the fetched version, so retrying will check the installed
files again. Config, optional owner units and Serve mappings stay in place.
Use manual upgrade for customized system units. Inspect owner unit changes
separately before copying them.

### Task Manager

Run `bash update.sh` on an existing installation. Open **Task Manager** below
USB backups. Monitoring works without a key or additional service. CPU needs
two samples, normally about 30 seconds apart.

- **Services** shows configured apps, Tailscale and Pi Board. Memory and CPU
  come from systemd accounting. Where a counter is missing, the dashboard
  uses the main process when visible. Uptime is time since activation.

- **Top processes** lists up to ten visible processes. Select CPU or RAM to
  rank by the corresponding metric. CPU is averaged between samples, with 100%
  representing one logical core. Resident memory can count shared pages more
  than once. Amber indicates at least 80% of one core or 25% of physical RAM.
  A dash means a reading is unavailable.
- The background sampler reads bounded `/proc/PID/stat` data, matches PIDs
  and start times internally, and skips processes that disappear. The scan
  stops at 2,048 entries with resident memory or a 250 ms time budget.
  Only configured app names and known process labels are displayed. Other
  names become “Other process”. No PIDs, arguments, usernames, raw unit
  names or environment values are returned by Task Manager.

#### Optional service controls

Only enable controls on a trusted, single-owner Pi. Restrict the dashboard port
to your own trusted devices first, including checking devices that share your
Tailscale account. Use the known private TCP Serve bookmark or loopback on the Pi.
The existing dashboard uses HTTP inside Tailscale. Never submit the key on a
public or LAN connection, through an untrusted proxy, or on a shared computer.
A compromised dashboard or browser could capture the key.

```bash
cd ~/pi-dashboard
bash update.sh && bash install.sh --controls
```

Confirm the prompt in a private terminal. Setup tests the private socket and
systemd read access without starting or stopping any app. **Save the generated
32-character key in your password manager.** Keep it out of chat, screenshots,
logs and Git. Setup prints it once and stores only its SHA-256 digest, owned by
root with mode 0600. Rerun `bash install.sh --controls` to rotate a lost or
exposed key, or to install helper updates. Ordinary dashboard updates leave the
helper and its key alone.

After the next refresh, select Start for an inactive or failed app, or Restart
or Stop for a running app. Close active editing sessions first. Enter your key
and confirm each action. A queued request only means systemd accepted the job.
Verify the new state after the next sample. If an action is unconfirmed, check
the actual service before retrying. These actions leave boot enablement alone.

| Controllable app | Exact system unit |
| --- | --- |
| LedgerHome | `ledgerhome.service` |
| Australian Housing Terminal | `aus-housing-terminal.service` |
| OpenBB Market Terminal | `openbb-market-terminal.service` |

All other services and individual processes stay view-only. There is no process
kill, arbitrary unit, command input, or host shutdown action. The unprivileged
HTTP service validates same-origin JSON POSTs, a custom header and the last
sample, and limits submissions to one per five seconds. The UI clears the key
after submission and uses no cookies or browser storage. A private mode-0600
[systemd socket](https://www.freedesktop.org/software/systemd/man/latest/systemd.socket.html)
accessible to the dashboard account activates a short-lived root helper.
The helper independently validates the key, action, fixed unit name and live
unit state. It runs with no Linux capabilities, a read-only filesystem and
only Unix sockets. It uses fixed systemctl arguments without a shell. The web
service gets no sudo, polkit grant or new capabilities.

To switch back to monitoring only, run this command. Any job already queued
may still complete.

```bash
sudo systemctl disable --now pi-board-control.socket
```

### Automatic USB backups

After installing or updating the dashboard, run `bash backup-schedule.sh` to
opt into daily encrypted Restic backups at 03:00 Pi time and a monthly full
integrity check. Requires an existing mounted repository. Review the
[setup, source folders, retention and root-only password storage](BACKUPS.md)
before enabling. The dashboard reports results automatically. No manual
snapshot import or post-backup hook is needed for scheduled jobs.

### Optional network and USB checks

On an existing installation, run these from the cloned project directory as the
same Pi user who installed the dashboard. Skip the update on a fresh clone.

```bash
bash update.sh
bash install.sh --network
# Only for manual backups without the automatic schedule
bash backup-status.sh
```

The ETF user timer helper already installed by Quick start automatically uses the
new code on its next run. It now reads the calendar timer's actual next elapse
from systemd and the service's last clean exit. If you previously skipped the owner
helper, see step 4. No ETF database or Telegram logs are read.

#### WireGuard and Pi Privacy

The network option installs a separate systemd timer and a dedicated non-login
account named `pi-board-sampler`. Only the short-lived service runs with
**CAP_NET_ADMIN**. This capability is powerful. Review
`network_check.py` and `systemd/pi-board-network.service` before accepting.
The isolated helper only executes fixed local read commands. It cannot receive
HTTP requests, has no IP access and does not read the dashboard's configuration.
The web service never receives that capability or access to sudo.

After upgrading an older network sampler, run `bash update.sh` followed by
`bash install.sh --network`. This also applies if the installer reported
a permission error reading `/run/pi-board-network/status.json`. The original
[DynamicUser setup](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html#RuntimeDirectoryPreserve=)
could leave a private path behind. The sampler now uses a separate directory
in /run, so the upgrade does not rely on migrating the old one. Leave the old
path and /run/private alone. Temporary reports disappear at reboot.

The installer checks the new directory owner, group and mode (0750), restarts
the sampler and verifies a fresh report (0640) using the web service's user
and group. It prints separate handshake and rule results without printing
keys or raw rules. Do not give the dashboard additional privileges.

About once per minute the helper checks `wg show mullvad latest-handshakes` and
the loaded `inet pi_privacy` table. It saves only a sample time, handshake time
and rule comparison under `/run/pi-board-sampler/`. No peer keys, firewall
listings, credentials or addresses are sent to the browser. Reports expire after
three minutes. Check `systemctl is-active pi-board-network.timer` after setup.

- **Handshake** shows the last successful exchange for the single Mullvad peer.
  Five minutes without an exchange gives a warning. An idle tunnel can be quiet.
  A recent exchange cannot prove which route a client uses.
- **Rules match** requires both complete ordered chains, expected interfaces,
  priorities, IPv4 restriction, forwarding drop and DNS drops for the local Pi-hole
  and Unbound UIDs. This targets the standard [Pi Privacy Mullvad rules](https://github.com/vmemphis1/pi-privacy/blob/HEAD/lib/pi-privacy-vpn).
  Custom rules or different nft formatting may show Check rules. A missing tool,
  unreadable state or unsupported setup stays unverified. No packet or leak test
  is performed. Use Pi Privacy's own procedure to verify actual forwarding.

After an update that changes the optional network helper, run
`bash install.sh --network` again to review and refresh it separately.

#### Optional Mullvad exit check

To verify the Pi's own public IPv4 route on an existing Mullvad installation,
run these as the normal Pi owner. Read the prompt and confirm only if you
want the external check. Updating the dashboard or installing `--network`
alone never enables this timer.

```bash
cd ~/pi-dashboard
bash update.sh && bash install.sh --mullvad-exit
```

The timer starts a separate, unprivileged `pi-board-exit` oneshot after about
five seconds and every 15 minutes thereafter (normally 96 requests per day).
Reinstalling the timer starts a new cycle. Refreshing the page only reads
cached results. The checker uses the system trust store and a direct HTTPS
GET to `https://ipv4.am.i.mullvad.net/json` via normal IPv4 routing, with no
proxies, forced tunnel, redirects or retries. **Mullvad sees the request's
source IP, which could be your ISP address if the VPN is bypassed.** No
credentials or application data are sent. The response is limited to 4 KiB.
Only a timestamp and result go to `/run/pi-board-exit/status.json` in RAM.
The service has no capabilities, a 12-second start timeout and a 64 MiB
memory limit. The dashboard and firewall sampler keep their network restrictions.

Allow about a minute for the first dashboard update. Look at **Mullvad**
in Network. The Pi IPv4 time is the check time in your browser's timezone.

- **Verified** means Mullvad identified the sampled request as a Mullvad exit.
- **Not using Mullvad** means the provider explicitly returned false.
- **Unable to verify** covers missing or invalid replies, TLS errors, timeouts,
  failed checks and results older than 20 minutes. An unavailable interface
  or failed WireGuard service also prevents a green result.

A sample says nothing about other devices, IPv6, DNS leaks or behavior during
a VPN outage. Use [Mullvad's browser check](https://mullvad.net/check) on
each client with the Pi selected as its exit node. The handshake and firewall
checks remain independent.

Check the timer or turn off external checks at any time with the commands
below. Stopping the timer restores the local interface badge on the next
dashboard update. To refresh the checker after a code update, rerun the
opt-in command above.

```bash
systemctl is-active pi-board-exit.timer
# Only to turn it off
sudo systemctl disable --now pi-board-exit.timer
sudo systemctl stop pi-board-exit.service
```

#### Restic on removable storage

These instructions only concern **manual** backups. If you opted into the
[automatic schedule](BACKUPS.md), skip this section.

This integration expects an **existing** Restic repository directly under
`/mnt/pi-backup`. No mount, initialization, backup, restore or scheduling is
performed. Do not initialize the repository again. The first import asks for just
the repository folder name. It saves that name privately under
`~/.config/pi-board/usb-repository`. Use only a trusted drive. Restic itself
prompts for the password on the Pi. Never put it in dashboard config or Git.

`bash backup-status.sh` uses a read-only local `sudo restic --no-lock --no-cache`
snapshot listing. Run it after other Restic operations finish. Only dates from
the newest listed snapshots are retained. The marker contains no file paths,
snapshot IDs, hostnames, passwords or backup contents. The dashboard reads
`/var/lib/pi-board-usb/status.json` and checks whether the mount point exists.
Mounted means a filesystem is mounted there. It does not verify device identity.
Disconnecting the drive does not erase historical dates.

**A snapshot alone is insufficient evidence of a successful backup.** Restic can
save an incomplete snapshot and [return exit code 3](https://restic.readthedocs.io/en/stable/040_backup.html).
The first import leaves success unknown. To record future successful runs,
first perform that initial import. Then append the following suffix to your
existing manual Restic **backup** command for this exact repository, using the
absolute path to your clone if it differs.

```bash
&& bash "$HOME/pi-dashboard/backup-status.sh" --after-success
```

Use the suffix on the **same command line**, directly after the backup command,
without a pipeline or intervening commands. Do not execute the hook on its own.
It trusts the caller's successful exit, imports the latest snapshot again (Restic
may ask for the password again), and accepts only a newer snapshot less than a
day old. Use a single writer and no concurrent backups. It records the snapshot's
end time where available, otherwise its snapshot time. It never substitutes the
current time for a missing backup date. This is a reported success, not a restore
test. A failed backup skips the hook. A plain metadata refresh never advances
success. The hook is opt-in and cannot reconstruct the exit code of a past run.

The mount check and age warnings update automatically. Refresh snapshot metadata
after other manual runs with `bash backup-status.sh`. The manual importer does not store a repository password. The warning threshold is `backup.stale_hours` (48 hours
by default). Adjust it for your own cadence. LedgerHome's timer and marker remain
separate. No USB backup timer is assumed.

### Troubleshooting and manual setup

Run `bash install.sh --check` for offline package tests only. If the installer
reports existing files, stop and inspect them. It will not overwrite an
existing installation. After a partial install, check `systemctl status pi-board`
and the steps below. Finish only missing steps or use the scoped uninstall
instructions for files this installer created. If only the private access
step failed, check current mappings before using `bash install.sh --serve`.
The following sections document the manual alternative and verification.
Skip installation steps you already completed.

## 1 · Inspect and test

Use the Git clone from Quick start or unpack a source archive. From the new project directory, as
your usual user, run these commands in Bash. Stop on errors.

```bash
/usr/bin/python3 --version
/usr/bin/python3 -B -m unittest discover -s tests -v
/usr/bin/python3 -IB board.py --config config.example.json --check
```

Tests use synthetic data and ephemeral loopback ports. They require a non-root user.
Review the example settings and systemd files. Keep real configuration outside Git.

## 2 · Reserve an unused port and set the hostname

8090 is a suggestion. **Before installing**, check both the Pi and Tailscale.
Use a current CLI supporting `serve --bg --tcp`. Substitute a free port from
1024–65535 everywhere if necessary, keeping local and Serve ports identical.
Run Tailscale administration commands as an already authorized operator or via
sudo when needed. Do not change operator settings for the dashboard.

```bash
set -o pipefail
ss -H -ltn 'sport = :8090'
sudo tailscale serve status
sudo tailscale serve status --json | /usr/bin/python3 -IB check_serve.py 8090
```

The first command after pipefail must have **no listeners**. Inspect every Serve
mapping, including foreground and service entries. The final pipeline must succeed.
The checker also rejects matching forwarding targets and can flag unrelated numbers.
If in doubt, stop. Never replace a mapping, approve a replacement prompt or reset
Serve. Do not paste Serve output into issues or Git.

```bash
cp -n config.example.json config.json
chmod 600 config.json
nano config.json
/usr/bin/python3 -IB board.py --config config.json --check
```

Set `hostname` to the Pi's exact lower-case MagicDNS name used in the bookmark,
without scheme, trailing dot, port, path or wildcard. A blank name allows only
localhost and 127.0.0.1. The browser builds links from its current hostname and
the app port and path. Use the configured name remotely. The hostname isn't
returned in JSON. Confirm each app accepts this name and has its own private Serve
mapping. Adjust Pi-hole's `local_port` if 8081 forwards to another backend.
For the optional owner helper below, choose the backup marker setting now.

## 3 · Install the web service

First check that the account, group, directories and unit name below are unused.
If a previous Pi Board installation exists, follow Upgrade. Never reuse a personal
account or an unrelated unit. The system account gets no login, home, privileged
groups, capabilities, administrator commands or Tailscale operator permissions.

```bash
getent passwd pi-board
getent group pi-board
systemctl cat pi-board.service
ls -ld /opt/pi-board /etc/pi-board /var/lib/pi-board-signals
```

Missing entries are expected on first install. After review, run the following
from the extracted project. Only installation and service management need sudo.

```bash
sudo useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin pi-board
sudo install -d -m 0755 /opt/pi-board/web /etc/pi-board
sudo install -m 0644 board.py check_serve.py /opt/pi-board/
sudo install -m 0644 web/board.css web/board.js web/index.html web/pi.svg web/favicon.ico /opt/pi-board/web/
sudo install -o "$(id -un)" -g pi-board -m 0640 config.json /etc/pi-board/config.json
sudo install -m 0644 systemd/pi-board.service /etc/systemd/system/
sudo systemd-analyze verify /etc/systemd/system/pi-board.service
sudo systemctl daemon-reload
sudo systemctl enable --now pi-board.service
systemctl is-active pi-board.service
ss -H -ltn 'sport = :8090'
curl -fsS -H 'X-Board: 1' http://127.0.0.1:8090/api/status
```

Expect one listener on `127.0.0.1:8090` and JSON with state `ready` after the
first sample. A short `starting` response is normal. A plain curl to the API
without that header should return 403. A local browser can open
`http://127.0.0.1:8090/`. If the port became occupied, the service fails to bind.
Stop and resolve the conflict before continuing. Do not expose a different process.

The web service has a read-only filesystem, hidden home directories, a restricted
socket family list and a cgroup loopback-only IP filter where supported. Its network
checks only use local sockets. It does not run as root, including during boot.
The trusted owner can edit config in place. Never add passwords, keys or URLs.

## 4 · Optional owner timer for ETF and LedgerHome

The standard ETF install uses a **user** systemd timer. The web service cannot see
that bus or read home directories. Without the helper the user job stays Unknown.
If the job actually runs as a system timer, use `job.scope` = `"system"` instead.
A timer's state says nothing about successful delivery of Telegram messages.

The backup timer is checked separately. `backup.marker` defaults to `""`, which
disables timestamp collection. To show LedgerHome's reported backup time, first
check your installed script still writes `backup.last` only after its read-back
comparison. Set `backup.marker` to `"user"` and install the helper below as
the owner of that file and the ETF timer. Its service explicitly selects
`%h/.config/ledgerhome/backup.last`. The helper **only stats** the file. It
never opens it or reads a fingerprint, keys, workbook, database or backup.
Do not select `backup.good`, which can describe a check without a new snapshot.
If there is no suitable marker, leave the setting blank. The supplied marker
argument is ignored in that case. The helper can run for ETF alone.

Check the following owner units and directory are unused first. The setgid
directory gives new signal files the dashboard group. Its owner is the trusted
user running the timer. Do not grant the web service write access.

```bash
sudo install -d -o "$(id -un)" -g pi-board -m 2750 /var/lib/pi-board-signals
mkdir -p ~/.config/systemd/user
install -m 0644 systemd/pi-board-signals.service systemd/pi-board-signals.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now pi-board-signals.timer
systemctl --user start pi-board-signals.service
systemctl --user list-timers pi-board-signals.timer etf-monitor.timer
```

The owner process writes only normalized unit states, configured job unit names,
sample time, job timestamps and an optional marker timestamp to a small atomic JSON file once a
minute. It never listens on a socket. If the user manager stops at logout, data
expires. Check the existing user manager and boot behavior. This setup does not
enable lingering or alter other timers. Missing, invalid, future, pre-boot or
over-three-minute-old helper samples become Unknown on the next check.

Alternatively, select an existing, small, nonempty, regular success marker by
absolute path directly under `/var/lib/pi-board-signals/` in the config. Use a
trusted directory writable only by its producer. Use a simple filename of letters,
digits, underscores, hyphens and optional dot-separated extensions. The dashboard
uses only its modification time. Symlinks, empty or oversized files (>4096 bytes),
future times and missing markers produce Unknown. **Never touch, copy or create a
marker to get a green status.** A timestamp reports the producer's evidence.
Changing file times can invalidate it. No restore, remote availability or current
backup integrity is verified. Stale starts at `stale_hours` (default 48 hours).
Match the Pi clock to real time. The browser shows dates in its local time zone.

## 5 · Optional private access

Review [Tailscale access controls](https://tailscale.com/docs/features/access-control/acls)
before enabling [TCP Serve](https://tailscale.com/docs/reference/tailscale-cli/serve).
Default policy can allow everyone. Check all applicable grants and ACLs, including
broad existing rules. Allow only trusted **devices** to reach the Pi on this port
and each linked service. An account shared with enrolled TVs can be too broad.
Use policy tests for allowed clients and denied devices, including a TV or an
equivalent unauthorized test client. If policy is uncertain, leave it local.
No ACL or firewall changes are part of these instructions.

Immediately before adding the mapping, confirm no one else is editing Serve,
then run this fresh check. Now only the Pi Board listener should appear.
If a command fails, the listener is unexpected, or a Serve mapping already uses
8090, stop. No read-only check can reserve the port against concurrent changes.

```bash
set -o pipefail
systemctl is-active pi-board.service
ss -H -ltn 'sport = :8090'
sudo tailscale serve status
sudo tailscale serve status --json | /usr/bin/python3 -IB /opt/pi-board/check_serve.py 8090
```

Only after both checks and the access review, add **one** TCP forward. Decline
any request to change an existing mapping. Never run a reset or enable Funnel.

```bash
sudo tailscale serve --bg --tcp=8090 tcp://127.0.0.1:8090
sudo tailscale serve status
```

Compare with the original list. All previous mappings should be unchanged. On an
authorized phone connected through Tailscale, bookmark `http://<configured-name>:8090/`.
Tap each app and compare the Pi's readings against `df -h /`, `free -h`,
`uptime`, and `cat /sys/class/thermal/thermal_zone0/temp` (millidegrees).
Confirm access **fails** from a denied tailnet client and with Tailscale off via
the Pi's LAN address, even when supplying the expected Host. Recheck after the
next planned reboot. Never post real hostnames, status reports or secrets.

## Reading the dashboard

| Check | Meaning and limits |
| --- | --- |
| Apps | Online requires active unit and accepted local TCP connection. Reachable means TCP alone. Inactive, failed, starting, stopping, unknown and unreachable stay distinct. Unreachable takes precedence when TCP refuses or times out. Hover for both checks. A local listener cannot prove an app, its data or its Serve path works. |
| Host | Available root storage as a share of total, RAM used from MemAvailable, one-minute load, uptime and thermal zone 0. Missing readings show dashes. |
| Tailscale | Local `tailscale status --json --peers=false` must report Running and Self.Online for Online. No peer list, IP, node name or raw output is served. Missing permissions or unsupported output can leave this Unknown. |
| Mullvad and kill switch | The UP flag and systemd units are independent observations. Optional network checks compare the latest handshake and loaded Pi Privacy rules. Only the opt-in exit check samples the Pi’s public IPv4 route. Client routing and effective leak protection remain unverified. |
| ETF | Scheduled means the timer is active. A successful run requires a real, past service exit time, normal exit code 0 and systemd success. The owner helper remembers the last success across failures, the system-scope version only in memory. Missing history stays unknown. Next run is the calendar timer estimate. Neither proves Telegram delivery. |
| Backup | LedgerHome marker and USB snapshot dates are separate. The USB post-success hook records reported completion only. Overdue means the configured age threshold has been reached. No timestamp is inferred from uptime or a timer. |

The config accepts 1–12 apps. Each has a `name` and `port`. Optional keys are
`path` (simple local path), `local_port`, `unit`, `probe` (default false) and
`icon` (wallet, home, chart, shield or grid). Enable probes only for known local
web listeners. A TCP connect sends no application bytes and closes immediately.
Set `link_host` in an app's local config entry to use a specific IPv4 address
for its tile. For example, add this field to Pi-hole's entry when its admin
interface requires a direct Tailscale IPv4 link. Use your Pi’s address.

```json
"link_host": "100.64.0.10"
```

The tile keeps the configured port and path. Health probes still use loopback.
Without `link_host`, the tile uses the dashboard's hostname.

No probe accepts a target or file from an HTTP request. Service checks use fixed argument
lists with validated unit names. Missing units or permissions are normal during boot.
Do not grant extra privileges for a status label.

One sampler works serially with a 450 ms limit per TCP probe and two seconds per
command. It waits `interval` seconds (15–300, default 30) between completed
samples. At most eight HTTP workers serve fixed assets and one cached status
response. Refresh rereads the cache. A sample expires after the interval plus 15
seconds. Failed fetches clear readings, and a resumed tab requests current status.
The HTTP service has no request logs. Only [opt-in service controls](#optional-service-controls)
can submit a service action. Status reads never trigger commands.

## Manual upgrade

Keep the previous release and a private config copy for rollback. Test the
new code with the commands in step 1 and run the **new** `board.py --check`
against `/etc/pi-board/config.json`. Compare the example schema. If necessary,
edit the installed config with care, retaining ownership and permissions. If the
owner helper is enabled, stop its timer while replacing files. Stop Pi Board,
repeat only the program, web asset and service-file install lines in step 3,
then run `sudo systemctl daemon-reload` and `sudo systemctl restart pi-board`.
Review any customization before reinstalling the owner units in step 4. Repeat
the verification checks. Do not rerun user creation, overwrite config or recreate
Serve. Roll back with the same steps and the previous release and config.

## Uninstall

If app controls were installed, disable them before removing the dashboard.
Remove only these dedicated files. This invalidates the saved control key.

```bash
sudo systemctl disable --now pi-board-control.socket
sudo rm /etc/systemd/system/pi-board-control.socket /etc/systemd/system/pi-board-control@.service
sudo rm /opt/pi-board/control.py /etc/pi-board/control.sha256
sudo systemctl daemon-reload
```

If you enabled [scheduled backups](BACKUPS.md#updates-and-disabling), follow
the separate removal steps first. The worker uses the pi-board group to share
status, and keeps running independently of the web service.

Inspect `sudo tailscale serve status`. Only if the mapping still belongs to this
installation and points to its exact backend, remove that one mapping with
`sudo tailscale serve --tcp=8090 off` (substitute the chosen port). Verify the
remaining list. If it was never added or has changed, skip that command.

If installed, remove the optional IPv4 checker before deleting the service group.
Leave the VPN itself untouched.

```bash
sudo systemctl disable --now pi-board-exit.timer
sudo systemctl stop pi-board-exit.service
sudo rm /etc/systemd/system/pi-board-exit.service /etc/systemd/system/pi-board-exit.timer
sudo rm /opt/pi-board/exit_check.py
sudo systemctl daemon-reload
# Only for the dedicated account created by this installer
sudo userdel pi-board-exit
```

If installed, remove the optional network sampler **before** deleting the service group.

```bash
sudo systemctl disable --now pi-board-network.timer
sudo systemctl stop pi-board-network.service
sudo rm /etc/systemd/system/pi-board-network.service /etc/systemd/system/pi-board-network.timer
sudo rm /opt/pi-board/network_check.py
sudo systemctl daemon-reload
# Only if created by the updated network installer
sudo userdel pi-board-sampler
```

The temporary network report expires and vanishes at reboot. For USB monitoring,
remove the hook suffix from your backup command. To remove only the dashboard's
local metadata, run the following as the owner. Leave the USB repository alone.

```bash
rm ~/.config/pi-board/usb-repository /var/lib/pi-board-usb/status.json
sudo rmdir /var/lib/pi-board-usb
```

For the optional helper only, as the same owner, remove just its units and output.

```bash
systemctl --user disable --now pi-board-signals.timer
systemctl --user stop pi-board-signals.service
rm ~/.config/systemd/user/pi-board-signals.service ~/.config/systemd/user/pi-board-signals.timer
systemctl --user daemon-reload
rm /var/lib/pi-board-signals/status.json
sudo rmdir /var/lib/pi-board-signals
```

Leave any independent marker in place. A nonempty directory will be retained.
For the main service, preserve config privately if desired before removal.

```bash
sudo systemctl disable --now pi-board.service
sudo rm /etc/systemd/system/pi-board.service
sudo systemctl daemon-reload
sudo rm /opt/pi-board/board.py /opt/pi-board/check_serve.py
sudo rm /opt/pi-board/web/{index.html,board.js,board.css,pi.svg,favicon.ico}
sudo rmdir /opt/pi-board/web /opt/pi-board
sudo rm /etc/pi-board/config.json
sudo rmdir /etc/pi-board
sudo userdel pi-board
```

Remove the account only if created solely for this service and no retained files
depend on its group. Never delete any app files, backups or other timers.

## Integration references

Defaults were checked against the public READMEs for
[LedgerHome](https://github.com/vmemphis1/LedgerHome#readme),
[Australian Housing Terminal](https://github.com/vmemphis1/aus-housing-terminal#readme),
[OpenBB Market Terminal](https://github.com/vmemphis1/openbb-market-terminal#readme),
[Pi Privacy](https://github.com/vmemphis1/pi-privacy#readme) and
[ETF Portfolio Monitor](https://github.com/vmemphis1/etf-portfolio-monitor#readme).
Marker semantics come from the [backup script](https://github.com/vmemphis1/LedgerHome/blob/HEAD/pi/backup.sh)
and the interface from the [Mullvad script](https://github.com/vmemphis1/pi-privacy/blob/HEAD/mullvad.sh).
Check your installed versions before relying on those conventions.
