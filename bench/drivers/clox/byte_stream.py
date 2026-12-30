"""Feed lox.stream over V1's text-only stdin. No Lox or line parsing here."""
from contextlib import contextmanager
from pathlib import Path
import os
import select
import signal
import subprocess
import sys


@contextmanager
def session(app):
    # Keep the relay and interpreter in one group so timeouts stop both.
    command = [sys.executable, "-B", Path(__file__).resolve(), app]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, start_new_session=True) as child:
        try:
            yield child
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)


def capture(app, data):
    with session(app) as child:
        out, err = child.communicate(data, timeout=5)
        return child.returncode, out, err


def relay(app):
    # stdout and stderr are inherited. Do not wait for an input newline,
    # rewrite an ending, or decode partial UTF-8 in the host process.
    with subprocess.Popen([app], stdin=subprocess.PIPE) as child:
        try:
            while child.poll() is None:
                if not select.select([0], [], [], 0.25)[0]:
                    continue
                data = os.read(0, 4096)
                if not data:
                    break
                child.stdin.write(data.hex().encode("ascii") + b"\n")
                child.stdin.flush()
            child.stdin.close()
            return child.wait()
        finally:
            if child.poll() is None:
                child.kill()


if __name__ == "__main__":
    app, = sys.argv[1:]
    raise SystemExit(relay(Path(app).resolve(strict=True)))
