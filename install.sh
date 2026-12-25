#!/bin/bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
if (( EUID == 0 )); then
    echo 'Run bash install.sh as your normal Pi user, without sudo.' >&2
    exit 1
fi
/usr/bin/python3 -IB deploy.py "$@"
