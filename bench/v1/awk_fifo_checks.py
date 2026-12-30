#!/usr/bin/env python3
"""Opt-in GoAWK FIFO differential checks. Run as a non-root POSIX user."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile
import time

SELF = Path(__file__).resolve()
DENIED = "output redirection error: open pipe: permission denied\n"


def cases():
    yield "read", 'BEGIN { while ((getline x < "pipe") > 0) print x; print close("pipe") }', "first\nlast\n0\n", ""
    for op in (">", ">>"):
        pair = f'print "first" {op} "pipe"; @print "last" {op} "pipe"'
        close = '; print close("pipe")'
        for kind, middle, end, stdout in (
            ("ordinary", "", "", ""),
            ("close", "", close, "0\n"),
            ("stdout", 'print "middle"; ', close, "middle\n0\n"),
            ("gated", 'print "middle"; getline x < "gate"; ', close, "middle\n0\n"),
            ("flush", 'print fflush("pipe"); getline x < "gate"; ', close, "0\n0\n"),
        ):
            source = "BEGIN { " + pair.replace("@", middle) + end + " }"
            if kind == "close":
                source = source.replace('"pipe"', '"./pipe"')
            yield kind + op, source, stdout, ""
        for kind, action in (("system", 'system("echo leaked")'),
                             ("divide", 'print 1/0'),
                             ("close", 'print close("pipe")'),
                             ("overwrite", 'print "corrupt" > "out"; close("out")')):
            yield "denied-" + kind + op, f'BEGIN {{ print "bad" {op} "pipe"; {action} }}', "", DENIED


def relay(bench, app, source):
    # adapted() can block in os.open() before serve() can check its deadline.
    # Only the parent process sets the hard deadline for this process group.
    sys.path.insert(0, bench)
    from awk_stream_checks import adapted
    p = adapted([app, source], cwd=Path.cwd(), input=b"", capture_output=True, timeout=30)
    sys.stdout.buffer.write(p.stdout)
    sys.stderr.buffer.write(p.stderr)
    return p.returncode


def gated_peer(flushed):
    # Rendezvous only after the first print and stdout, before the next print.
    # A nonblocking read sees EAGAIN with a live writer and EOF otherwise.
    fd = os.open("pipe", os.O_RDONLY | os.O_NONBLOCK)
    with open("gate", "wb", buffering=0) as gate:
        first = bytearray()
        while True:
            try:
                data = os.read(fd, 4096)
            except BlockingIOError:
                break
            if not data:
                os.close(fd)
                print("premature EOF before second print", file=sys.stderr)
                gate.write(b"go\n")
                return 1
            first.extend(data)
            os.write(1, data)
        if flushed and first != b"first\n":
            print("first line missing after fflush", file=sys.stderr)
            gate.write(b"go\n")
            return 1
        gate.write(b"go\n")
    os.set_blocking(fd, True)
    while data := os.read(fd, 4096):
        os.write(1, data)
    os.close(fd)
    return 0


def spawn(command, work):
    return subprocess.Popen(command, cwd=work, env=dict(os.environ, LC_ALL="C", TMPDIR=str(work.parent)),
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            start_new_session=True)


def collect(p, deadline):
    expired = False
    try:
        out, err = p.communicate(timeout=max(0.001, deadline-time.monotonic()))
    except subprocess.TimeoutExpired:
        expired = True
        stop(p)
        out, err = p.communicate(timeout=1)
    return dict(exit=p.returncode, stdout=out.decode(errors="backslashreplace"),
                stderr=err.decode(errors="backslashreplace"), timeout=expired)


def stop(p):
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except PermissionError:
        # Darwin can report EPERM when the session leader just exited.
        if p.poll() is None:
            raise
    p.wait(timeout=1)


def result(code=0, out="", err=""):
    return dict(exit=code, stdout=out, stderr=err, timeout=False)


def trial(bench, exe, side, kind, source, timeout):
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)/"work"
        work.mkdir()
        pipe = work/"pipe"
        os.mkfifo(pipe)
        pipe.chmod(0o444 if kind.startswith("denied") else 0o600)
        peer_cmd = ["/bin/cat", "pipe"]
        if kind.startswith("denied"):
            (work/"out").write_bytes(b"old\n")
            peer_cmd = None
        elif kind == "read":
            peer_cmd = ["/bin/sh", "-c", "printf 'first\\nlast\\n' > pipe"]
        elif kind.startswith(("gated", "flush")):
            os.mkfifo(work/"gate")
            peer_cmd = [sys.executable, "-B", SELF, "--gated-peer", kind]
        initial = {f.name: (f.lstat().st_ino, f.lstat().st_mode) for f in work.iterdir()}
        cmd = [exe, source]
        if side == "relay":
            cmd = [sys.executable, "-B", SELF, "--relay", bench, *cmd]
        # A signal can arrive after Popen creates a session but before the
        # caller receives its handle. Defer cancellation until both are known.
        pending = []

        def defer(signum, frame):
            pending.append(signum)

        peer = app = None
        try:
            deadline = time.monotonic() + timeout
            try:
                for sig in CANCEL_SIGNALS:
                    signal.signal(sig, defer)
                if peer_cmd:
                    peer = spawn(peer_cmd, work)
                app = spawn(cmd, work)
            finally:
                for sig in CANCEL_SIGNALS:
                    signal.signal(sig, cancel)
            if pending:
                raise SystemExit(128 + pending[0])
            row = dict(app=collect(app, deadline))
            if peer:
                row["peer"] = collect(peer, deadline)
        finally:
            for p in (app, peer):
                if p and p.poll() is None:
                    stop(p)
        final = {f.name: (f.lstat().st_ino, f.lstat().st_mode) for f in work.iterdir()}
        row["intact"] = initial == final
        if "out" in initial:
            row["out"] = ((work/"out").read_bytes().hex() if "out" in final
                          and stat.S_ISREG(final["out"][1]) else None)
        return row


CANCEL_SIGNALS = (signal.SIGHUP, signal.SIGTERM, signal.SIGINT)


def cancel(signum, frame):
    # Let each trial reclaim its independent sessions before removing the FIFO.
    raise SystemExit(128 + signum)


def main():
    for signum in CANCEL_SIGNALS:
        signal.signal(signum, cancel)
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument("bench", type=Path, help="bench/v1 containing awk_stream_checks.py")
    arg.add_argument("ref", type=Path)
    arg.add_argument("app", type=Path)
    arg.add_argument("report", type=Path)
    arg.add_argument("--timeout", type=float, default=2.0)
    a = arg.parse_args()
    if os.geteuid() == 0 or not 0 < a.timeout <= 60 or a.ref.samefile(a.app):
        arg.error("need non-root, 0 < timeout <= 60 and distinct binaries")
    sides = dict(reference=a.ref.resolve(), direct=a.app.resolve(), relay=a.app.resolve())
    paths = {"reference": a.ref, "candidate": a.app, "checks": a.bench/"awk_stream_checks.py",
             "host": a.bench/"host_awk.py", "watchdog": SELF}
    hashes = {key: hashlib.sha256(path.read_bytes()).hexdigest() for key, path in paths.items()}
    if hashes["reference"] == hashes["candidate"]:
        arg.error("reference and candidate have identical contents")
    rows = []
    for kind, source, out, err in cases():
        expected = dict(app=result(int(bool(err)), out, err), intact=True)
        if kind.startswith("denied"):
            expected["out"] = b"old\n".hex()
        else:
            expected["peer"] = result(out="" if kind == "read" else "first\nlast\n")
        row = dict(kind=kind, source=source, expected=expected)
        for side, exe in sides.items():
            row[side] = trial(a.bench.resolve(), exe, side, kind, source, a.timeout)
            if row[side] != expected:
                print(kind, side, row[side], flush=True)
        rows.append(row)
    counts = {side: sum(r[side] == r["expected"] for r in rows) for side in sides}
    report = dict(hashes=hashes, timeout=a.timeout, total=len(rows), passed=counts, cases=rows)
    a.report.write_text(json.dumps(report, indent=2)+"\n")
    print(len(rows), counts)
    return int(any(n != len(rows) for n in counts.values()))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--relay"]:
        sys.exit(relay(*sys.argv[2:]))
    if sys.argv[1:2] == ["--gated-peer"]:
        sys.exit(gated_peer(sys.argv[2].startswith("flush")))
    sys.exit(main())
