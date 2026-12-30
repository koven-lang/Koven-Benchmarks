"""Check native gzip streams and output preservation without a host I/O adapter."""
import argparse
import gzip
import os
from pathlib import Path
import stat
import subprocess
import tempfile

BINARY = bytes(range(256))
TEXT = b"no final newline"
ENV = {k: v for k, v in os.environ.items() if k not in ("GZIP", "PIGZ")}


def check(result, expected):
    if (result.returncode, result.stdout, result.stderr) != (0, expected, b""):
        raise ValueError((result.args, result.returncode, result.stdout[:40], result.stderr[:160]))


def stream(exe, work, data, *args, expected=None):
    result = subprocess.run([exe, *args], cwd=work, env=ENV, input=data, capture_output=True, timeout=5)
    if expected is None:
        # Encoders may differ in metadata and block layout. Compare the payload.
        if not result.stdout.startswith(b"\x1f\x8b") or gzip.decompress(result.stdout) != data:
            raise ValueError((result.args, result.returncode, "bad gzip output", result.stderr[:160]))
        expected = result.stdout
    check(result, expected)


def pipeline(encoder, decoder, work):
    with (work / "input").open("rb") as source:
        with subprocess.Popen([encoder, "-c"], cwd=work, env=ENV, stdin=source,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                out = subprocess.run([decoder, "-d", "-c"], cwd=work, env=ENV, stdin=proc.stdout,
                                     capture_output=True, timeout=5)
                proc.stdout.close()
                proc.wait(timeout=5)
                errors = proc.stderr.read()
                if proc.returncode or errors:
                    raise ValueError((encoder, proc.returncode, errors[:160]))
                check(out, BINARY)
            finally:
                if proc.poll() is None:
                    proc.kill()


def output_snapshot(root):
    # Never open links, devices or pipes while checking for side effects.
    files = {}
    for p in root.iterdir():
        info = p.lstat()
        content = (p.read_bytes() if stat.S_ISREG(info.st_mode) else
                   os.readlink(p) if stat.S_ISLNK(info.st_mode) else None)
        files[p.name] = (info.st_mode, info.st_ino, info.st_nlink, info.st_mtime_ns, content)
    return files


def verify_outputs(exe, require_case_sensitive=False):
    # Local no-clobber policy. A case-only collision is rejected even on
    # case-sensitive hosts unless the exact spelling exists and -f permits it.
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        member = gzip.compress(BINARY, mtime=0)
        for name in ("link.gz", "regular.gz", "Exact.gz"):
            (work / name).write_bytes(member)
        for name in ("Keep", "Regular", "pack", "Exact"):
            (work / name).write_bytes(TEXT)
        (work / "Link").symlink_to("Keep")
        (work / "Pack.GZ").symlink_to("Keep")
        (work / "Dangling").symlink_to("absent")
        os.link(work / "Keep", work / "Hard")
        os.mkfifo(work / "Pipe")
        (work / "Dir").mkdir()
        # On a case-sensitive volume both names exist. An exact regular
        # destination must win over a similarly spelled link in either order.
        sensitive = not (work / "EXACT").exists()
        if sensitive:
            (work / "EXACT").symlink_to("Keep")
        elif require_case_sensitive:
            raise ValueError("exact output precedence requires a case-sensitive test directory")
        cases = [
            ["-d", "--bytes-to", "link", "link.gz"],
            ["-df", "--bytes-to", "./link", "link.gz", "regular.gz"],
            ["-d", "link.gz"], ["-df", "link.gz"], ["-f", "pack"],
            ["-d", "regular.gz"], ["-df", "regular.gz"],
            ["-d", "Exact.gz"],
        ]
        for name in ("Link", "Regular", "regular", "dangling", "hard", "dir", "pipe"):
            cases.append(["-df", "--bytes-to", name, "link.gz"])
        before = output_snapshot(work)
        # An exact destination can still be a later input under a case alias.
        checks = [(args, b"output exists\n") for args in cases]
        checks.append((["-f", "Exact", "eXact.gz"], b"output would replace input\n"))
        for args, error in checks:
            result = subprocess.run([exe, *args], cwd=work, env=ENV, input=b"",
                                    capture_output=True, timeout=5)
            actual = result.returncode, result.stdout, result.stderr
            after = output_snapshot(work)
            changed = [k for k in before.keys() | after.keys() if before.get(k) != after.get(k)]
            if actual != (2, b"", error) or changed:
                raise ValueError((args, actual, "changed", sorted(changed)))
        stream(exe, work, b"", "-df", "Exact.gz", expected=b"")
        after = output_snapshot(work)
        if after.pop("Exact")[-1] != BINARY or after != {k: v for k, v in before.items() if k != "Exact"}:
            raise ValueError("forced output changed other files")
        print(len(checks), "output conflicts rejected and exact forced output passed",
              "(case-only link present)" if sensitive else "(case-insensitive volume)")


def verify(exe, reference):
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        for data in (BINARY, TEXT, b""):
            stream(exe, work, data, "-c")
            stream(exe, work, gzip.compress(data, mtime=0), "-d", "-c", expected=data)
        member = gzip.compress(BINARY, mtime=0)
        archive = member + gzip.compress(TEXT, mtime=0)
        stream(exe, work, archive, "-d", expected=BINARY + TEXT)
        stream(exe, work, archive, "-t", expected=b"")

        # A successful file command may only create its own regular output.
        def write_file(name, data, *args):
            before = output_snapshot(work)
            stream(exe, work, data, *args, expected=b"")
            after = output_snapshot(work)
            output = after.pop(name, None)
            if after != before or output is None or not stat.S_ISREG(output[0]):
                raise ValueError((exe, args, "changed inputs or unexpected output"))
            return output[-1]

        (work / "input").write_bytes(BINARY)
        if gzip.decompress(write_file("input.gz", b"", "input")) != BINARY:
            raise ValueError("wrong derived file")
        single = write_file("single", member, "-d", "--bytes-to", "single")
        both = write_file("both", b"", "-d", "--bytes-to", "both", "input.gz", "input.gz")
        if single != BINARY or both != BINARY * 2:
            raise ValueError("wrong --bytes-to output")
        print(exe, "11 direct checks passed")
        # The unprivileged CI user can create files here but cannot enumerate
        # the directory. A failed collision check must not authorize a write.
        if os.geteuid() != 0:
            blind = work / "blind"
            blind.mkdir(mode=0o700)
            before = output_snapshot(work)
            blind.chmod(0o300)
            try:
                result = subprocess.run([exe, "-d", "--bytes-to", "blind/out"], cwd=work,
                                        env=ENV, input=member, capture_output=True, timeout=5)
            finally:
                blind.chmod(0o700)
            actual = result.returncode, result.stdout, result.stderr
            if (actual != (2, b"", b"cannot inspect output directory\n")
                    or output_snapshot(work) != before or any(blind.iterdir())):
                raise ValueError((exe, "unreadable output directory", actual))
            print(exe, "unreadable output directory preserved")
        if reference:
            pipeline(exe, reference, work)
            pipeline(reference, exe, work)
            print(exe, "2 upstream pipes passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("minigzip", type=Path, help="gzip.minigzip entry")
    parser.add_argument("pigz", type=Path, help="gzip.run entry")
    parser.add_argument("--upstream", type=Path, help="also pipe to and from bin/minigzip and pigz/pigz")
    parser.add_argument("--require-case-sensitive", action="store_true",
                        help="require an exact output and its case-only link to coexist")
    args = parser.parse_args()
    root = args.upstream.resolve() if args.upstream else None
    verify(args.minigzip.resolve(), root and root / "bin/minigzip")
    verify(args.pigz.resolve(), root and root / "pigz/pigz")
    verify_outputs(args.pigz.resolve(), args.require_case_sensitive)
