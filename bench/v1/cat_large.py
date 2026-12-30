"""Run cat_large.py KOVEN SBASE to compare large files and partial output."""
from hashlib import sha256
import os
from pathlib import Path
import resource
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
        original = digest(bulk)
        dest = work / "output"

        def run(exe, args, mode):
            dest.write_bytes(PREFIX)
            with dest.open("ab") as output:
                proc = subprocess.run(["cat", *args], executable=exe, cwd=work, stdout=output,
                                      stderr=subprocess.STDOUT if mode == "merge" else subprocess.PIPE,
                                      preexec_fn=limit_output if mode == "limit" else None,
                                      timeout=30, input=b"\0stdin\xff")
            return proc.returncode, digest(dest), proc.stderr

        rows = [
            (["dir/bulk"], "file", 0),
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

            def redirected(exe, name):
                dest.write_bytes(PREFIX)
                with dest.open("ab") as output, bulk.open("rb", buffering=0) as source:
                    source.seek(1)
                    proc = subprocess.run(["cat", name], executable=exe, cwd=work, stdin=source,
                                          stdout=output, stderr=subprocess.PIPE, timeout=30)
                    return proc.returncode, digest(dest), proc.stderr, source.tell()

            # A single capped attempt consumes limit+1 bytes even on failure.
            # A second open would share the advanced offset and lose the prefix.
            for name in ("-", "/dev/stdin", "/dev/fd/0", "fds/0"):
                ref, got = redirected(reference, name), redirected(candidate, name)
                if ref[0] or ref[1][0] != len(PREFIX) + original[0] - 1 or ref[2] or ref[3] != original[0]:
                    raise ValueError(("unexpected descriptor result", name, ref))
                fallback = (1, (len(PREFIX), sha256(PREFIX).hexdigest()),
                            f"cat: open {name}: file is larger than maxBytes\n".encode(), 2**26 + 2)
                if got not in (ref, fallback):
                    raise ValueError(("unexpected offset or partial output", name, got))
                print("offset stdin", name, "matches", got == ref, "offset", got[3])
        return int(bool(failures))


if __name__ == "__main__":
    sys.exit(check(*(Path(p).resolve() for p in sys.argv[1:])))
