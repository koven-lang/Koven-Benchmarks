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


def rename_peer():
    # The writer only opens when AWK reaches getline, after opening all
    # tested descriptors. Publish the replacement before releasing AWK.
    if (not stat.S_ISFIFO(os.lstat("gate").st_mode) or os.path.lexists("moved") or
            not os.path.samefile("f", "hard") or os.readlink("link") != "f"):
        raise ValueError("invalid rename fixture")
    with open("gate", "wb", buffering=0) as gate:
        os.rename("f", "moved")
        with open("f", "xb") as replacement:
            replacement.write(b"new\n")
        gate.write(b"go\n")


def rename_cases():
    for alias in ("./f", "link", "hard"):
        # The initial record consumes the available bytes, not EOF. A read
        # through the original descriptor must still see the flushed append.
        source = (f'BEGIN {{ print "one" >> "f"; getline a < "{alias}"; getline g < "gate"; '
                  f'print fflush("f"); n=(getline b < "{alias}"); print a,n,b; '
                  f'if (n!=1 || b!="one") print "bad" > "safe"; close("{alias}"); '
                  f'getline c < "{alias}"; print c }}')
        reopened = "seed" if alias == "hard" else "new"
        yield "rename-read-"+alias, source, f"0\nseed 1 one\n{reopened}\n", "seed\none\n", "new\n"

        # The first operator for each spelling fixes its descriptor's mode.
        # Explicit close order avoids Go's unordered map iteration on exit.
        for op, expected in ((">", "N\n"), (">>", "new\nN\n")):
            source = (f'BEGIN {{ print "A" > "f"; print "B" >> "{alias}"; getline g < "gate"; '
                      f'print "C" >> "f"; print "D" > "{alias}"; print close("f"); '
                      f'print "N" {op} "f"; print close("f"); print close("{alias}") }}')
            yield "rename-write-"+alias+op, source, "0\n0\n0\n", "A\nC\nB\nD\n", expected

    # A plain delimiter is final; a regex ending near this buffer's edge
    # can consume more bytes. GoAWK requests EOF to disambiguate it.
    for rs, expected in (("d", "see 6"), ("ed", "se 6"), ("e+d", "s 1"),
                         ("[d]", "see 6"), ("(d)", "see 6"), ("[d-d]", "see 6"),
                         ("d|d", "see 6"), ("[dd]", "see 6"), ("ed|ed", "se 6"),
                         ("e{2}d", "s 6"), ("[df]", "see 1"), ("d|f", "see 1"),
                         ("d{1}|d", "see 1"), ("e{2}d|eed", "s 1"), ("d{1}|d{1}", "see 6"),
                         ("(?:d){1}|d", "see 1"), ("(?:ed){1}|ed", "se 1"),
                         ("e{2}d|e{1}e{1}d", "s 1")):
        source = (f'BEGIN {{ RS="{rs}"; print "live" >> "f"; getline a < "link"; '
                  'getline g < "gate"; close("f"); getline b < "link"; print a,length(b); '
                  f'if (length(b)!={expected[-1]}) print "bad" > "safe" }}')
        yield "rename-rs-"+rs, source, expected+"\n", "seed\nlive\n", "new\n"

    source = ('BEGIN { print "" >> "f"; fflush("f"); RS=""; print "live" >> "f"; '
              'getline a < "link"; getline g < "gate"; close("f"); getline b < "link"; print a,b }')
    yield "rename-paragraph", source, "seed live\n", "seed\n\nlive\n", "new\n"

    # A previous flush advances this writer's offset. Truncation by a new
    # alias leaves a hole before its next write to the same open inode.
    source = ('BEGIN { print "first" > "f"; fflush("f"); print "A" >> "link"; '
              'print "B" > "hard"; getline g < "gate"; print "last" > "f"; '
              'close("hard"); close("f"); close("link") }')
    yield "rename-offset", source, "", "B\n\0\0\0\0last\nA\n", "new\n"

    # A scanner that has already reported EOF does not resume on append.
    source = ('BEGIN { print "one" >> "f"; getline a < "link"; print (getline b < "link"); '
              'getline g < "gate"; close("f"); print (getline b < "link") }')
    yield "rename-eof", source, "0\n0\n", "seed\none\n", "new\n"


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
        if kind.startswith("rename-"):
            (work/"f").write_bytes(b"seed\n")
            (work/"safe").write_bytes(b"keep\n")
            (work/"link").symlink_to("f")
            os.link(work/"f", work/"hard")
            os.mkfifo(work/"gate")
            peer_cmd = [sys.executable, "-B", SELF, "--rename-peer"]
        elif kind.startswith("denied"):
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
        if kind.startswith("rename-"):
            initial["moved"] = initial.pop("f")
            replacement = final.pop("f", None)
            row["replaced"] = bool(replacement and replacement[0] != initial["moved"][0])
            for name in ("f", "moved", "safe"):
                path = work/name
                row[name] = path.read_bytes().hex() if path.is_file() else None
        row["intact"] = initial == final
        if "out" in initial:
            row["out"] = ((work/"out").read_bytes().hex() if "out" in final
                          and stat.S_ISREG(final["out"][1]) else None)
        return row


CANCEL_SIGNALS = (signal.SIGHUP, signal.SIGTERM, signal.SIGINT)


def cancel(signum, frame):
    # Let each trial reclaim its independent sessions before removing the FIFO.
    raise SystemExit(128 + signum)


def checks():
    for kind, source, out, err in cases():
        expected = dict(app=result(int(bool(err)), out, err), intact=True)
        if kind.startswith("denied"):
            expected["out"] = b"old\n".hex()
        else:
            expected["peer"] = result(out="" if kind == "read" else "first\nlast\n")
        yield kind, source, expected
    for kind, source, out, moved, new in rename_cases():
        yield kind, source, dict(app=result(out=out), peer=result(), intact=True, replaced=True,
                                 f=new.encode().hex(), moved=moved.encode().hex(), safe=b"keep\n".hex())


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
    for kind, source, expected in checks():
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
    if sys.argv[1:] == ["--rename-peer"]:
        sys.exit(rename_peer())
    if sys.argv[1:2] == ["--relay"]:
        sys.exit(relay(*sys.argv[2:]))
    if sys.argv[1:2] == ["--gated-peer"]:
        sys.exit(gated_peer(sys.argv[2].startswith("flush")))
    sys.exit(main())
