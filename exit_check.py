"""Opt-in oneshot. Check the Pi's ordinary IPv4 route, without forcing a tunnel."""
import http.client
import json
import os
from pathlib import Path
import tempfile
import time

REPORT = Path("/run/pi-board-exit/status.json")
MAX_BODY = 4096


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Ambiguous response")
    return result


def check():
    # Direct HTTPS with system certificate and hostname checks. No proxy,
    # redirects, retries, CLI arguments or configurable request targets.
    conn = http.client.HTTPSConnection("ipv4.am.i.mullvad.net", timeout=5,
                                       source_address=("0.0.0.0", 0))
    try:
        conn.request("GET", "/json", headers={"Accept": "application/json", "Connection": "close"})
        with conn.getresponse() as reply:
            if reply.status != 200 or reply.headers.get_content_type() != "application/json":
                return "unknown"
            length = reply.length
            raw = reply.read(MAX_BODY + 1)
            if len(raw) > MAX_BODY or (length is not None and len(raw) != length):
                return "unknown"
            data = json.loads(raw, object_pairs_hook=unique_object)
            if isinstance(data, dict) and type(data.get("mullvad_exit_ip")) is bool:
                return "verified" if data["mullvad_exit_ip"] else "outside"
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        pass
    finally:
        conn.close()
    return "unknown"


def main():
    result = check()
    with tempfile.NamedTemporaryFile(mode="w", dir=REPORT.parent, delete=False) as f:
        json.dump({"time": int(time.time()), "result": result}, f)
        os.fchmod(f.fileno(), 0o640)
    os.replace(f.name, REPORT)


if __name__ == "__main__":
    main()
