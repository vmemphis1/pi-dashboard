#!/bin/bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
stop() { echo "$1" >&2; exit 1; }
(( EUID != 0 )) || stop 'Run bash update.sh as your normal Pi user.'
[[ $(git branch --show-current) == main ]] || stop 'Switch to main first.'
changes=$(git status --porcelain)
[[ -z "$changes" ]] || stop 'Local changes found. Review and save your work before updating.'
case "$(git remote get-url origin)" in
    https://github.com/vmemphis1/pi-dashboard|https://github.com/vmemphis1/pi-dashboard.git|git@github.com:vmemphis1/pi-dashboard.git) ;;
    *) stop 'Expected the pi-dashboard GitHub repository as origin.' ;;
esac
git fetch --no-tags origin refs/heads/main
next=$(git rev-parse --verify 'FETCH_HEAD^{commit}')
git merge-base --is-ancestor HEAD "$next" || stop 'Local history differs from GitHub. Nothing installed.'
if [[ $(git rev-parse HEAD) != "$next" ]]; then
    git --no-pager log --oneline "HEAD..$next"
    git --no-pager diff --stat HEAD "$next"
    read -r -p 'Fast-forward to this version and update Pi Board? [y/N] ' answer
    [[ "$answer" == [Yy] ]] || exit 0
    git merge --ff-only "$next"
else
    echo 'Already on the latest commit. Checking the installed version.'
fi
exec /usr/bin/python3 -IB deploy.py --upgrade
