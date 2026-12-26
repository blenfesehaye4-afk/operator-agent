"""Keeps the endpoint running: starts `operator_endpoint.server` and starts it again when its process dies in the middle of a run.

    .venv\\Scripts\\python.exe -m operator_endpoint.keep          # instead of -m operator_endpoint.server, same settings

The new process reads the same data dir, so it goes on where the old one stopped (nothing that arrived is lost, nothing goes out twice:
tests/test_bridge.py, tests/test_relay.py). A refusal to start (a wrong setting, a port in use) ends quickly each time: after five quick ends it gives up and
says so. Ctrl+C stops both. It does not help when the computer sleeps or the tunnel dies.

    .venv\\Scripts\\python.exe -m operator_endpoint.keep --settings FILE

reads the settings from FILE first (one OPERATOR_...=value on each line, # for a remark), so that after a restart of the computer the
same command starts the same agent on the same data. FILE must not hold a secret: name the file of the relay key in it instead."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path

QUICK_S = 20.0        # a process that lived shorter than this did not really start
TOO_MANY = 5


def settings(path: str | Path) -> dict[str, str]:
    """The settings in a file. A line we do not understand, or one with a secret in it, stops the start: a wrong setting must be seen now."""
    out = {}
    for n, line in enumerate(Path(path).read_text(encoding="utf-8-sig").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.fullmatch(r"(OPERATOR_[A-Z_]+)\s*=\s*(.*)", line)
        if not m:
            raise ValueError(f"line {n} of {path} is not OPERATOR_NAME=value")
        if m[1] in ("OPERATOR_SECRET", "OPERATOR_WORLD_TOKEN") or re.search(r"whsec_\w|swrelay\.v\d", m[2]):
            raise ValueError(f"line {n} of {path} holds a secret; set it in the environment, or name its file")
        value = os.path.expandvars(re.sub(r"\s+#.*$", "", m[2]).strip().strip('"'))          # ("%LOCALAPPDATA%\..." is allowed)
        if value:
            out[m[1]] = value
    return out


def keep(cmd: list[str], pause=time.sleep, clock=time.time, say=lambda t: print(t, file=sys.stderr, flush=True)) -> int:
    quick = 0
    while True:
        t0 = clock()
        p = subprocess.Popen(cmd)
        try:
            code = p.wait()
        except KeyboardInterrupt:
            try:
                p.wait(15)
            except (subprocess.TimeoutExpired, KeyboardInterrupt):
                p.kill()
            return 0
        if code == 0:
            return 0                                      # it was stopped on purpose
        quick = quick + 1 if clock() - t0 < QUICK_S else 0          # (one that worked for a while and died is no failed start)
        if quick >= TOO_MANY:
            say(f"the endpoint ended {quick} times right after its start (code {code}): not started again. Read its last message above.")
            return code
        say(f"the endpoint's process ended (code {code}); it is started again on the same data")
        pause(min(2.0 ** quick, 15.0))


def main(argv: list[str]) -> int:
    if argv[:1] == ["--settings"]:
        if len(argv) < 2:
            sys.exit("--settings needs a file")
        try:
            os.environ.update(settings(argv[1]))
        except (OSError, ValueError) as e:
            sys.exit(f"the settings cannot be read: {e}")
        argv = argv[2:]
    return keep([sys.executable, "-m", "operator_endpoint.server", *argv])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
