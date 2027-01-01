"""Compare sbase and Koven tsort across read boundaries and inherited offsets."""
import argparse
import os
from pathlib import Path
import socket
import subprocess
import tempfile


def cases():
    block = 65536
    yield "split-byte-name", b" " * (block - 1) + b"\xff\x80 x x \xff\x80", 1
    yield "split-pair", b"a" + b" " * (block - 1) + b"b", 0
    yield "nul-tail", b"a" + b" " * (block - 2) + b"\0" + b"z" * block + b"\nb", 0
    yield "odd-after-nul", b"a b c\0" + b"d" * block, 2
    yield "long-name", b"\x80" * (2 * block + 1) + b" end", 0
    yield "long-whitespace", b" " * (64 << 20) + b"a b\n", 0


def run(exe, args, path, offset):
    with path.open("rb") as source:
        source.seek(offset)
        p = subprocess.run(["tsort", *args], executable=exe, stdin=source, capture_output=True,
                           env=dict(os.environ, LC_ALL="C"), timeout=30)
        return p.returncode, p.stdout, p.stderr, source.tell()


def short_reads(exe, args):
    # Datagram boundaries force short reads without relying on sleeps or pipe timing.
    reader, writer = socket.socketpair(type=socket.SOCK_DGRAM)
    with reader, writer:
        for part in (b"a", b"\xff\0", b"ignored", b"\n", b"b", b""):
            writer.send(part)
        p = subprocess.run(["tsort", *args], executable=exe, stdin=reader, capture_output=True,
                           env=dict(os.environ, LC_ALL="C"), timeout=5)
        return p.returncode, p.stdout, p.stderr


def check(exe, sbase, folder):
    path = folder / "input"
    target = folder / "output"
    prefix = b"ignored\n"
    count = 0
    for name, data, code in cases():
        for args in ([path], [], ["-"]):
            # An odd prefix makes a descriptor reopened at byte zero observable.
            offset = 0 if args == [path] else len(prefix)
            path.write_bytes(prefix[:offset] + data)
            expected = run(sbase, args, path, offset)
            pos = 0 if not offset else offset + len(data)
            if expected[0] != code or expected[3] != pos:
                raise ValueError((name, args, "unexpected upstream status or position"))
            if run(exe, args, path, offset) != expected:
                raise ValueError((name, args, "stdout, stderr, status or position mismatch"))
            actual = run(exe, ["--bytes-to", target, *args], path, offset)
            output = target.read_bytes() if target.exists() else None
            if actual != (code, b"", expected[2], pos) or output != (None if code == 2 else expected[1]):
                raise ValueError((name, args, "file output, stderr, status or position mismatch"))
            target.unlink(missing_ok=True)
            count += 1
    expected = short_reads(sbase, [])
    if expected != (0, b"a\xff\nb\n", b"") or short_reads(exe, []) != expected:
        raise ValueError("split token or NUL tail lost on short reads")
    if short_reads(exe, ["--bytes-to", target]) != (0, b"", b"") or target.read_bytes() != expected[1]:
        raise ValueError("file output mismatch on short reads")
    if count != 18:
        raise ValueError("input inventory")
    print(count, "file/offset inputs and short reads matched sbase on stdout and file output")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    parser.add_argument("sbase", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        check(args.executable.resolve(), args.sbase.resolve(), Path(folder))
