#!/bin/bash
# Install only the opt-in system backup tools. No web-server privileges change.
set -euo pipefail
cd -- "$(dirname -- "$0")"
stop() { echo "$1" >&2; exit 1; }
ask() {
    local answer
    read -r -p "$1 [y/N] " answer || return 1
    [[ "$answer" == [yY] || "$answer" == yes ]]
}
(( EUID != 0 )) || stop 'Run this as your normal Pi user, without sudo.'
if [[ ${1:-} == --check ]]; then
    bash install.sh --check
    exit
fi
[[ -t 0 && -t 2 ]] || stop 'Use an interactive terminal on the Pi.'
units=/etc/systemd/system
app=/opt/pi-board-backup
private=/etc/pi-board-backup
reports=/var/lib/pi-board-backups
timers=(pi-board-restic@backup.timer pi-board-restic@check.timer)
service=pi-board-restic@.service
case "${1:-}" in
    --disable)
        sudo systemctl disable --now "${timers[@]}"
        echo 'Both schedules disabled. Any running job can finish. No files were deleted.'
        exit ;;
    '') ;;
    *) stop 'Usage: bash backup-schedule.sh [--check|--disable]' ;;
esac
bash install.sh --check
[[ -x /usr/bin/restic ]] || stop 'Install the Debian restic package first.'
[[ -f /etc/systemd/system/pi-board.service ]] && getent group pi-board >/dev/null ||
    stop 'Install Pi Board first.'
for dir in "$app" "$private" "$reports"; do
    [[ ! -L $dir ]] || stop 'Unexpected symlink in a setup directory.'
    if [[ -e $dir ]]; then
        [[ -d $dir && $(stat -c %u "$dir") == 0 ]] || stop 'Unexpected setup directory owner.'
    fi
done
for name in "$service" "${timers[@]}"; do
    file="$units/$name"
    [[ ! -L $file ]] || stop 'Existing unit link needs manual review.'
    if [[ -e $file ]]; then
        grep -q '^Description=Pi Board USB Restic ' "$file" || stop 'Unit name conflict.'
    fi
done
if [[ -e "$app/worker.py" ]]; then
    grep -q "^\"\"\"Pi Board's standalone local Restic worker" "$app/worker.py" ||
        stop 'Existing worker needs manual review.'
fi
echo 'Daily at 03:00 local time. Full integrity check on the first of each month at 05:00.'
echo 'Sources: /home, /etc, /usr/local and /var/lib/tailscale where present.'
echo 'Only this schedule’s successful snapshots rotate (7 daily, 4 weekly, 6 monthly).'
echo 'The standalone system service runs as root. The web dashboard remains unprivileged.'
echo 'Restic needs its existing password stored in a root-only file on the Pi.'
echo 'Keep an independent recovery copy. The password directory is excluded from these backups.'
echo 'Check for other backup schedules before proceeding. Missed runs can start at boot.'
ask 'Install or refresh this backup schedule?' || exit 0
sudo -v
configured=false
if sudo test -f "$private/settings.json"; then
    sudo test -f "$private/password" || stop 'Existing credentials are incomplete. See BACKUPS.md.'
    configured=true
else
    sudo test ! -e "$private/password" || stop 'Existing credentials need manual review.'
    sudo test ! -e "$reports/backup.json" || stop 'Old reports found. See BACKUPS.md.'
    mountpoint -q /mnt/pi-backup || stop 'Mount the existing USB drive at /mnt/pi-backup first.'
    folder=''
    if [[ -r $HOME/.config/pi-board/usb-repository ]]; then
        folder=$(<"$HOME/.config/pi-board/usb-repository")
    fi
    [[ $folder =~ ^[a-zA-Z0-9_-][a-zA-Z0-9._-]{0,100}$ ]] || folder=''
    read -r -p "Existing repository folder under /mnt/pi-backup [$folder]: " choice
    folder=${choice:-$folder}
    [[ $folder =~ ^[a-zA-Z0-9_-][a-zA-Z0-9._-]{0,100}$ ]] || stop 'Enter only the folder name.'
fi
for action in backup check; do
    state=$(systemctl show --property=ActiveState --value "pi-board-restic@$action.service" || true)
    [[ $state != activating && $state != active ]] || stop 'Wait for the running job to finish.'
done
sudo install -d -o root -g root -m 0755 "$app"
sudo install -d -o root -g root -m 0700 "$private"
sudo install -d -o root -g pi-board -m 0750 "$reports"
sudo install -o root -g root -m 0644 schedule/worker.py "$app/worker.py"
if ! $configured; then
    sudo /usr/bin/python3 -IB "$app/worker.py" setup "$folder"
fi
for name in "$service" "${timers[@]}"; do
    sudo install -o root -g root -m 0644 "systemd/$name" "$units/$name"
done
sudo systemd-analyze verify "$units/$service" "$units/${timers[0]}" "$units/${timers[1]}"
sudo systemctl daemon-reload
sudo systemctl enable --now "${timers[@]}"
systemctl --no-pager list-timers "${timers[@]}"
if ask 'Start an encrypted backup now?'; then
    sudo systemctl start --no-block pi-board-restic@backup.service
    echo 'Backup queued. Check Pi Board for the result.'
fi
