"""Run cat_large.py KOVEN SBASE to compare large files and partial output."""
from hashlib import sha256
import os
from pathlib import Path
import resource
import select
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory

from cat_checks import PREFIX


def digest(path):
    result = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return path.stat().st_size, result.hexdigest()


def limit_output():
    # Fail a write after 64 KiB. The child must report EFBIG and stop before
    # opening the next operand. The limit applies to the child alone.
    limit = len(PREFIX) + 65536
    resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)


def short_read(exe, work, args):
    # The writer waits for the first bytes before supplying more. A whole-file
    # read or a short read mistaken for EOF violates this exchange.
    with subprocess.Popen(["cat", *args], executable=exe, cwd=work, bufsize=0,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as proc:
        try:
            proc.stdin.write(PREFIX)
            if not select.select([proc.stdout], [], [], 5)[0]:
                return False
            first = proc.stdout.read(len(PREFIX))
            out, err = proc.communicate(b"tail\xff", timeout=5)
            return (first, out, err, proc.returncode) == (PREFIX, b"tail\xff", b"", 0)
        finally:
            if proc.poll() is None:
                proc.kill()


def read_error(exe, work):
    # Keep the writer open so the next read fails with EAGAIN, not EOF.
    rd, wr = os.pipe()
    try:
        os.set_blocking(rd, False)
        os.write(wr, PREFIX)
        p = subprocess.run(["cat", "-", "tail"], executable=exe, cwd=work,
                           stdin=rd, capture_output=True, timeout=5)
        return p.returncode, p.stdout, p.stderr
    finally:
        os.close(rd)
        os.close(wr)


def check(candidate, reference):
    if candidate.samefile(reference):
        raise ValueError("expected distinct executables")
    os.environ["LC_ALL"] = "C"
    with TemporaryDirectory() as folder:
        work = Path(folder)
        (work / "head").write_bytes(b"before\0")
        (work / "tail").write_bytes(b"after\xff")
        (work / "link").symlink_to("x"*257)
        (work / "dir").mkdir()
        bulk = work / "dir" / "bulk"
        with bulk.open("wb") as stream:
            for i in range(64):
                stream.write(bytes([i]) * 1048576)
            stream.write(b"\xff\0end")
        (work / "alias").symlink_to("dir/bulk")
        original = digest(bulk)
        dest = work / "output"

        def run(exe, args, mode):
            dest.write_bytes(PREFIX)
            with dest.open("ab") as output:
                proc = subprocess.run(["cat", *args], executable=exe, cwd=work, stdout=output,
                                      stderr=subprocess.STDOUT if mode == "merge" else subprocess.PIPE,
                                      preexec_fn=limit_output if mode == "limit" else None,
                                      timeout=30, input=bulk.read_bytes() if mode == "pipe" else b"\0stdin\xff")
            return proc.returncode, digest(dest), proc.stderr

        rows = [
            (["dir/bulk"], "file", 0),
            (["alias"], "file", 0),
            (["-", "-"], "pipe", 0),
            (["head", "missing", "./dir//bulk", "-", "dir", "tail", "-"], "merge", 1),
            (["-u", "head", str(bulk), "head/child", "tail"], "file", 1),
            (["head", "dir/bulk", "x"*257, "tail"], "merge", 1),
            (["dir/bulk", "missing"], "limit", 1),
        ]
        failures = 0
        for args, mode, code in rows:
            ref = run(reference, args, mode)
            if mode == "limit":
                if ref[1][0] != len(PREFIX) + 65536 or ref[2] != b"cat: write <stdout>: File too large\n":
                    raise ValueError(("unexpected limit", args, ref))
            elif ref[1][0] < original[0] + len(PREFIX):
                raise ValueError(("short reference", args, ref))
            if ref[0] != code:
                raise ValueError(("unexpected reference", args, ref))
            got = run(candidate, args, mode)
            if got != ref:
                failures += 1
                print(args, ref, got)
            if digest(bulk) != original:
                raise ValueError("input changed")
        print("large and partial", len(rows) - failures, "/", len(rows))

        for args in (["-", "-"], ["/dev/stdin"]):
            if not short_read(reference, work, args):
                raise ValueError(("unexpected reference short read", args))
            matched = short_read(candidate, work, args)
            failures += int(not matched)
            print("short read", args, "matches", matched)

        # A read failure retains the prefix and continues with the next
        # operand. IoErrorKind.Other does not expose the host errno.
        ref, got = read_error(reference, work), read_error(candidate, work)
        if ref[:2] != (1, PREFIX + b"after\xff") or not ref[2].startswith(b"cat: read <stdin>: "):
            raise ValueError(("unexpected read error", ref))
        generic = b"cat: read <stdin>: could not read standard input\n"
        if got[:2] != ref[:2] or got[2] not in (ref[2], generic):
            failures += 1
            print("unexpected read error", got)
        print("read error prefix and status match", got[:2] == ref[:2], "diagnostic matches", got[2] == ref[2])

        # Keep unresolved differences separate from the strict file cases.
        # The host also reports Other on a link to an overlong component.
        ref = run(reference, ["link"], "file")
        got = run(candidate, ["link"], "file")
        if ref[0] != 1 or ref[2] != b"cat: open link: File name too long\n":
            raise ValueError(("unexpected link error", ref))
        if got not in (ref, (1, ref[1], b"cat: open link: file operation failed\n")):
            raise ValueError(("unexpected link diagnosis", got))
        print("link to long name matches", got == ref)
        if sys.platform == "darwin":
            (work / "fds").symlink_to("/dev/fd")

            def redirected(exe, name, limited=False):
                dest.write_bytes(PREFIX)
                with dest.open("ab") as output, bulk.open("rb", buffering=0) as source:
                    source.seek(1)
                    proc = subprocess.run(["cat", name], executable=exe, cwd=work, stdin=source,
                                          stdout=output, stderr=subprocess.PIPE, timeout=30,
                                          preexec_fn=limit_output if limited else None)
                    return proc.returncode, digest(dest), proc.stderr, source.tell()

            # All aliases must preserve the inherited offset and consume the
            # complete remainder, even beyond the former whole-file limit.
            for name in ("-", "/dev/stdin", "/dev/fd/0", "fds/0"):
                ref, got = redirected(reference, name), redirected(candidate, name)
                if ref[0] or ref[1][0] != len(PREFIX) + original[0] - 1 or ref[2] or ref[3] != original[0]:
                    raise ValueError(("unexpected descriptor result", name, ref))
                failures += int(got != ref)
                print("offset stdin", name, "matches", got == ref, "offset", got[3])

            # After a write error, only the chunk that hit the limit may have
            # been read ahead. sbase uses BUFSIZ (1024 on Darwin).
            ref, got = redirected(reference, "-", True), redirected(candidate, "-", True)
            if ref[0] != 1 or ref[3] != 1 + 65536 + 1024:
                raise ValueError(("unexpected read-ahead", ref))
            failures += int(got != ref)
            print("partial stdin matches", got == ref, "offset", got[3])
        return int(bool(failures))


if __name__ == "__main__":
    sys.exit(check(*(Path(p).resolve() for p in sys.argv[1:])))
