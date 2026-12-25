# Pi Board

One private bookmark for a Raspberry Pi 400. Python 3.9+ on 64-bit Raspberry Pi OS,
systemd, vanilla HTML/CSS/JS and a small original SVG. No packages to install with
pip or npm. No databases, telemetry, CDN, provider requests, backup jobs or controls.
This project is independent of the linked applications.

**Trust boundary** — the only listener is HTTP on `127.0.0.1`. Use private Tailscale
TCP Serve for remote access. The app has no login. Any local process and **every**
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
sudo install -m 0644 web/board.css web/board.js web/index.html web/pi.svg /opt/pi-board/web/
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
sample time and an optional marker timestamp to a small atomic JSON file once a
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
| Mullvad and kill switch | The interface UP flag and systemd units are independent observations. Unit active and Interface up are neutral. They cannot establish a recent handshake, selected exit, egress IP, DNS path or effective firewall rules. **Treat protection as unverified.** The dashboard never changes routing or enforces a kill switch. Follow the privacy project's separate verification procedure. |
| ETF | Scheduled means timer active. An inactive oneshot between runs is normal. Neither proves a successful review. A failed service is flagged. |
| Backup | System timer and marker are separate. Recent or stale describes only the age of the selected marker. No timestamp is inferred from uptime or the timer. |

The config accepts 1–12 apps. Each has a `name` and `port`. Optional keys are
`path` (simple local path), `local_port`, `unit`, `probe` (default false) and
`icon` (wallet, home, chart, shield or grid). Enable probes only for known local
web listeners. A TCP connect sends no application bytes and closes immediately.
No request selects a target, file, unit or command. Service checks use fixed argument
lists with validated unit names. Missing units or permissions are normal during boot.
Do not grant extra privileges for a status label.

One sampler works serially with a 450 ms limit per TCP probe and two seconds per
command. It waits `interval` seconds (15–300, default 30) between completed
samples. At most eight HTTP workers serve fixed assets and one cached status
response. Refresh rereads the cache. A sample expires after the interval plus 15
seconds. Failed fetches clear readings, and a resumed tab requests current status.
There are no request logs, privileged endpoints or commands triggered by HTTP.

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

Inspect `sudo tailscale serve status`. Only if the mapping still belongs to this
installation and points to its exact backend, remove that one mapping with
`sudo tailscale serve --tcp=8090 off` (substitute the chosen port). Verify the
remaining list. If it was never added or has changed, skip that command.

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
sudo rm /opt/pi-board/web/{index.html,board.js,board.css,pi.svg}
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
