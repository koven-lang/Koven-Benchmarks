"""Check odd-token precedence when a nonblocking tsort input fails before EOF."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile


ODD = b"tsort: odd number of tokens in input\n"
READ = b"tsort: ferror <stdin>: Resource temporarily unavailable\n"
GENERIC = b"tsort: ferror <stdin>: could not read standard input\n"


def cases():
    # Darwin discards an incomplete line on EAGAIN. glibc returns that line.
    # Each column records the observed sbase diagnostic on the respective host.
    yield b"", READ, READ
    yield b"a", READ, ODD
    yield b"a ", READ, ODD
    yield b"a\n", ODD, ODD
    yield b"a\nb", ODD, READ
    yield b"a\nb ", ODD, READ
    yield b"a b\nc", READ, ODD
    yield b"a b\nc ", READ, ODD
    yield b"a b c", READ, ODD
    yield b"a b c ", READ, ODD
    yield b"a\0b", READ, ODD
    yield b"a\0b\n", ODD, ODD
    yield b"a\0b\nc", ODD, READ
    yield b"a\0b\nc ", ODD, READ
    yield b"a\nb\0c", ODD, READ
    yield b"a\nb\0c\n", READ, READ
    yield b"a\n\0c\n", ODD, ODD
    yield b"a b\n\0c", READ, READ
    yield b"a\rb", READ, READ
    yield b"a\r", READ, ODD
    yield b"a\n\n", ODD, ODD
    yield b"a\n\nb \t", ODD, READ
    yield b"a b\na\0ignore", READ, ODD
    yield b"a b\n\0ignore\na\0", READ, ODD


def run(exe, data, glibc=False, target=None):
    env = dict(os.environ, LC_ALL="C")
    env.pop("KOVEN_TSORT_GETLINE", None)
    if glibc:
        env["KOVEN_TSORT_GETLINE"] = "glibc"
    flags = [] if target is None else ["--bytes-to", target]
    reader, writer = os.pipe()
    try:
        os.set_blocking(reader, False)
        # Keep the writer open so the next read gets EAGAIN, never EOF.
        if os.write(writer, data) != len(data):
            raise ValueError("incomplete input")
        p = subprocess.run(["tsort", *flags], executable=exe, stdin=reader, capture_output=True,
                           env=env, timeout=5)
    finally:
        os.close(reader)
        os.close(writer)
    if p.returncode != 2 or p.stdout or (target is not None and target.exists()):
        raise ValueError((data, flags, p.returncode, p.stdout, p.stderr))
    return p.stderr


def reference(sbase):
    glibc = "CS_GNU_LIBC_VERSION" in os.confstr_names and os.confstr("CS_GNU_LIBC_VERSION")
    if not glibc and sys.platform != "darwin":
        raise ValueError("expected Darwin or glibc")
    host = {}
    for data, darwin_error, glibc_error in cases():
        expected = glibc_error if glibc else darwin_error
        host[data] = expected
        if run(sbase, data) != expected:
            raise ValueError((data, "unexpected sbase diagnostic", expected))
    print(glibc or "Darwin", "sbase diagnostics verified")
    return host


def check(exe, target, host):
    for glibc in (False, True):
        generic = same_priority = exact = 0
        for count, (data, darwin_error, glibc_error) in enumerate(cases(), 1):
            expected = glibc_error if glibc else darwin_error
            direct = run(exe, data, glibc)
            same_priority += (direct == ODD) == (host[data] == ODD)
            exact += direct == host[data]
            if expected == READ and direct == GENERIC:
                generic += 1  # IoError.Other does not expose errno.
            elif direct != expected:
                raise ValueError((data, glibc, expected, direct))
            if run(exe, data, glibc, target) != direct:
                raise ValueError((data, glibc, "different file-output diagnostic"))
        if count != 24 or len(host) != count:
            raise ValueError("read error inventory")
        print("glibc" if glibc else "default", count, "policy checks per output mode,",
              generic, "generic read errors, host priority", same_priority, "/", count,
              "host diagnostics", exact, "/", count)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    parser.add_argument("sbase", type=Path)
    args = parser.parse_args()
    host = reference(args.sbase.resolve())
    with tempfile.TemporaryDirectory() as folder:
        check(args.executable.resolve(), Path(folder) / "output", host)
