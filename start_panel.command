#!/bin/zsh

set -e
cd -- "$(dirname -- "$0")"

if ! command -v python3 >/dev/null 2>&1; then
    print -u2 "Python 3 was not found. Install Python 3.8 or later."
    exit 1
fi

receiver_host=${1:-192.168.1.155}
panel_url=http://127.0.0.1:8770/
launcher_pid=$$
mkdir -p media

(
    for attempt in {1..30}; do
        kill -0 "$launcher_pid" 2>/dev/null || exit 0
        if curl --fail --silent --max-time 1 --output /dev/null "$panel_url"; then
            open "$panel_url"
            exit 0
        fi
        sleep 0.2
    done
) &

exec python3 onkyo_web.py --host "$receiver_host" --bind 127.0.0.1 --media ./media
