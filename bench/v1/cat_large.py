"""Run cat_large.py KOVEN SBASE to compare large files and partial output."""
from hashlib import sha256
import os
from pathlib import Path
import resource
import select
import signal
import subprocess
import sys
import time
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


def self_append(candidate, work):
    # sbase can feed its own writes back into the input. Test the safety
    # invariant directly, under both a hard file limit and a timeout.
    source = work / "same"
    source.touch()
    os.link(source, work / "hard")
    (work / "soft").symlink_to(source.name)
    original = bytes(range(251)) * 21
    cases = [
        (["same"], 0), (["hard"], 0), (["soft"], 0),
        (["same", "hard", "soft"] * 3, 0),
        ([], 511), (["-"], 511), (["/dev/stdin"], 511), (["/dev/fd/0"], 511),
    ]
    trials = [(args, offset, original) for args, offset in cases]
    trials.extend((["same", "hard"] * 5, 0, original[:n]) for n in (1, 31, 1023, 1024, 1025))
    for args, offset, data in trials:
        source.write_bytes(data)
        with source.open("rb") as inp, source.open("ab") as out:
            inp.seek(offset)
            p = subprocess.run(["cat", *args], executable=candidate, cwd=work, stdin=inp,
                               stdout=out, stderr=subprocess.PIPE, timeout=5, preexec_fn=limit_output)
        # A positive identity check refuses the alias. On Darwin the
        # descriptor device can differ, so copy only the original extent.
        if p.returncode == 1:
            expected = data
            error = b"".join(f"cat: read {'<stdin>' if name == '-' else name}: input file is output file\n".encode()
                             for name in args or ["-"])
        elif p.returncode == 0:
            start = 0 if sys.platform != "darwin" and args and args[0].startswith("/") else offset
            expected = data + data[start:] * (len(args) or 1)
            error = b""
        else:
            raise ValueError(("self append status", args, p.returncode))
        if source.read_bytes() != expected or p.stderr != error:
            raise ValueError(("self append", args, source.stat().st_size, p.stderr[:120]))

    # Equal length alone is not identity, even when a preceding operand
    # grew stdout to exactly the size of the next input.
    other = work / "different"
    for prefix in (b"", original[:31]):
        source.write_bytes(original)
        other.write_bytes(prefix)
        (work / "prefix").write_bytes(original[len(prefix):])
        with other.open("ab") as out:
            p = subprocess.run(["cat", "prefix", "same"], executable=candidate, cwd=work,
                               stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.PIPE,
                               timeout=5, preexec_fn=limit_output)
        if p.returncode or p.stderr or other.read_bytes() != original * 2 or source.read_bytes() != original:
            raise ValueError(("equal length", len(prefix), p.returncode, p.stderr[:120]))
    print("self append", len(trials), "bounded and 2 equal-size controls passed")


def short_limit():
    resource.setrlimit(resource.RLIMIT_FSIZE, (135, 135))
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)


def append_during_copy(candidate, work):
    source = work / "same"
    # Concurrent appends can make sequential stat calls disagree.
    for name in ("same", "hard", "-"):
        source.write_bytes(b"x" * 3000)
        with source.open("rb") as inp, source.open("ab") as out, source.open("ab") as writer:
            with subprocess.Popen(["cat", name], executable=candidate, cwd=work, stdin=inp, stdout=out,
                                  stderr=subprocess.PIPE, preexec_fn=limit_output) as proc:
                try:
                    for _ in range(1800):
                        os.write(writer.fileno(), b"y")
                    _, err = proc.communicate(timeout=5)
                finally:
                    if proc.poll() is None:
                        proc.kill()
        label = "<stdin>" if name == "-" else name
        size = source.stat().st_size
        refused = (1, f"cat: read {label}: input file is output file\n".encode(), 4800)
        copied = proc.returncode == 0 and not err and 7800 <= size <= 9600
        if (proc.returncode, err, size) != refused and not copied:
            raise ValueError(("concurrent append", name, proc.returncode, size, err[:120]))
    print("3 concurrent append checks bounded")


def independent_growth(candidate, work):
    # A changing input does not establish that stdout aliases it. Preserve
    # at least the entire initial extent even if the input grows on read.
    source = work / "same"
    dest = work / "different"
    data = b"x" * 6000
    source.write_bytes(data)
    with source.open("ab") as writer, dest.open("wb") as out:
        with subprocess.Popen(["cat", "same"], executable=candidate, cwd=work, stdin=subprocess.DEVNULL,
                              stdout=out, stderr=subprocess.PIPE, preexec_fn=limit_output) as proc:
            try:
                for _ in range(1800):
                    os.write(writer.fileno(), b"y")
                _, err = proc.communicate(timeout=5)
            finally:
                if proc.poll() is None:
                    proc.kill()
    result = dest.read_bytes()
    if proc.returncode or err or not result.startswith(data) or not source.read_bytes().startswith(result):
        raise ValueError(("independent append", proc.returncode, len(result), err[:120]))


def partial_offset(candidate, work):
    # A separate input has the same size as stdout after 'prefix'. The
    # first read must not shrink to the 31 bytes originally in stdout.
    source = work / "same"
    source.write_bytes(b"a" * 131)
    dest = work / "different"
    dest.write_bytes(b"x" * 31)
    (work / "prefix").write_bytes(b"p" * 100)
    with source.open("rb") as inp, dest.open("ab") as out:
        p = subprocess.run(["cat", "prefix", "/dev/stdin"], executable=candidate, cwd=work,
                           stdin=inp, stdout=out, stderr=subprocess.PIPE, timeout=5, preexec_fn=short_limit)
        pos = inp.tell()
    if (p.returncode != 1 or p.stderr != b"cat: write <stdout>: File too large\n" or
            dest.read_bytes() != b"x" * 31 + b"p" * 100 + b"a" * 4 or
            pos != (131 if sys.platform == "darwin" else 0)):
        raise ValueError(("partial output offset", p.returncode, p.stderr, pos))


def redirected_alias(candidate, work):
    # Pause on stdin after the first copy and retarget the symlink.
    # A saved pathname must not be treated as a stable file identity.
    source = work / "same"
    source.write_bytes(b"a"*31)
    other = work / "different"
    other.write_bytes(b"b"*211)
    replacement = work / "new-link"
    replacement.symlink_to(other.name)
    args = ["soft", "-", "different"] + ["hard"]*12
    with source.open("ab") as dest:
        with subprocess.Popen(["cat", *args], executable=candidate, cwd=work, stdin=subprocess.PIPE,
                              stdout=dest, stderr=subprocess.PIPE, preexec_fn=limit_output) as proc:
            try:
                # The first alias either contributed 31 bytes or was rejected.
                deadline = time.monotonic()+5
                while source.stat().st_size == 31 and not select.select([proc.stderr], [], [], .01)[0]:
                    if time.monotonic() > deadline:
                        raise TimeoutError("no first operand")
                os.replace(replacement, work / "soft")
                _, err = proc.communicate(timeout=5)
            finally:
                if proc.poll() is None:
                    proc.kill()
    refused = b"cat: read soft: input file is output file\n" + b"cat: read hard: input file is output file\n"*12
    expected = b"a"*62 + b"b"*211 + b"a"*(31*12)
    if (proc.returncode, err, source.read_bytes()) not in (
            (0, b"", expected), (1, refused, b"a"*31+b"b"*211)):
        raise ValueError(("retargeted link", proc.returncode, source.stat().st_size, err[:70]))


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
        self_append(candidate, work)
        append_during_copy(candidate, work)
        independent_growth(candidate, work)
        partial_offset(candidate, work)
        redirected_alias(candidate, work)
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
