"""Read-only check before adding a TCP Serve mapping. Consumes Serve JSON via stdin."""
import json
import re
import sys


def available(raw, port):
    if not (1024 <= port <= 65535):
        return False
    try:
        data = json.loads(raw)
    except ValueError:
        return False
    # Search every key and value, including nested foreground/service mappings,
    # host:port and forwarding targets. A false conflict is safer than replacement.
    if data is None:
        return True
    if type(data) is not dict or any(k.lower() == "error" for k in data):
        return False
    return re.search(r"(?<![0-9])0*" + str(port) + r"(?![0-9])", json.dumps(data)) is None


if __name__ == "__main__":
    if (len(sys.argv) != 2 or not re.fullmatch(r"[0-9]{4,5}", sys.argv[1])
            or not available(sys.stdin.read(), int(sys.argv[1]))):
        sys.exit("Stop. Cannot confirm the requested port is absent from Serve configuration.")
    print("No matching port in supplied Serve JSON. Check listeners and tailnet policy separately.")
