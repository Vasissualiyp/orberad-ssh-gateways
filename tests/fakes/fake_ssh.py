"""The fake ssh: control sockets on top of core's fake of another machine.

A master is "open" when its socket path is listed in the JSON array $ORBERAD_FAKE_MASTERS and
exists. A destination listed in $ORBERAD_FAKE_HANG never answers. As OpenSSH does, `-S` with a
dead master and no `-O` falls back to a new connection, logged as a line ["new-login",
destination], unless `ProxyCommand=false` is given: then it fails without connecting.
"""

from __future__ import annotations

import json
import os
import sys
import time

from orberad.testing import fakessh

GONE = "Control socket connect({}): No such file or directory"


def main(argv: list[str]) -> int:
    log = os.environ.get("ORBERAD_FAKESSH_LOG")
    destination = argv[argv.index("--") + 1]
    hanging = destination in os.environ.get("ORBERAD_FAKE_HANG", "").split(",")
    sock = argv[argv.index("-S") + 1] if "-S" in argv else None
    masters = json.loads(os.environ.get("ORBERAD_FAKE_MASTERS", "[]"))
    missing = sock is not None and (sock not in masters or not os.path.exists(sock))
    if missing and "-O" not in argv and "ProxyCommand=false" not in argv:
        if log:
            with open(log, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(["new-login", destination]) + "\n")
        return fakessh.main(argv)
    if "-O" in argv or missing or hanging:
        if log:
            with open(log, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(argv) + "\n")
        if hanging:
            time.sleep(4)  # past every timeout of the tests, then gone by itself
            return 255
        if missing:
            print(GONE.format(sock), file=sys.stderr)
            return 255
        return 0  # -O check never runs anything
    return fakessh.main(argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
