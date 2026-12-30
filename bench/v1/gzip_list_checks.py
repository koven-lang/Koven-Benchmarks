"""Compare pigz listing, status, and file preservation on native streams."""
import argparse
import gzip
import os
from pathlib import Path
import subprocess
import tempfile
import zlib

from gzip_checks import output_snapshot

ENV = {k: v for k, v in os.environ.items() if k not in ("GZIP", "PIGZ")}
ENV["LC_ALL"] = "C"


def named(data, name):
    # Exercise FEXTRA, FNAME, FCOMMENT and FHCRC in one RFC 1952 header.
    raw = gzip.compress(data, mtime=0)
    head = raw[:3] + b"\x1e" + raw[4:10] + b"\x02\0xy" + name + b"\0note\0"
    return head + (zlib.crc32(head) & 65535).to_bytes(2, "little") + raw[10:]


def run(exe, args, data, files, timeout=10):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        for name, value in files.items():
            (root / name).write_bytes(value)
        before = output_snapshot(root)
        proc = subprocess.run([exe, *args], cwd=root, env=ENV, input=data,
                              capture_output=True, timeout=timeout)
        if output_snapshot(root) != before:
            raise ValueError((exe, args, "changed files"))
        return proc.returncode, proc.stdout, proc.stderr


def check_paths(exe, reference, data):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "ok.gz").write_bytes(data)
        (root / "hard.gz").hardlink_to(root / "ok.gz")
        (root / "link.gz").symlink_to("ok.gz")
        (root / "empty").mkdir()
        (root / "dir").mkdir()
        (root / "dir" / "alias.gz").symlink_to("../ok.gz")
        (root / "broken.gz").symlink_to("missing")
        (root / "dir.gz").write_bytes(data)
        (root / "dir" / "x.gz").write_bytes(data)
        (root / "dir" / "x.z").symlink_to("x.gz")
        cases = [
            ["-l", "empty", "empty/", "ok.gz"],
            ["-l", "dir", "ok.gz"], ["-lt", "dir/", "ok.gz"], ["-lt", ".", "ok.gz"],
            ["-lt", "dir/alias.gz", "ok.gz"], ["-l", "dir/alias", "ok.gz"],
            ["-lt", "broken", "dir/x", "ok.gz"], ["-lc", "dir/alias", "ok.gz"],
            ["-ltf", "dir/alias.gz", "ok.gz"], ["-lf", "broken.gz", "ok.gz"],
            ["-lt", "link", "hard", "./ok.gz"], ["-lc", "link", "hard", "./ok.gz"],
        ]
        # A case-only regular file must never cause an exact link to be followed.
        if not (root / "OK.gz").exists():
            (root / "OK.gz").symlink_to("ok.gz")
            cases.append(["-lt", "OK", "ok.gz"])

        def observe(program, command):
            before = output_snapshot(root)
            nested = output_snapshot(root / "dir")
            result = subprocess.run([program, *command], cwd=root, env=ENV, input=b"",
                                    capture_output=True, timeout=10)
            if output_snapshot(root) != before or output_snapshot(root / "dir") != nested:
                raise ValueError((program, command, "changed files or aliases"))
            return result.returncode, result.stdout, result.stderr

        for args in cases:
            expected = observe(reference, args)
            # A listing ignores the local target. In particular it must not
            # imply -c, which would change how symbolic links are handled.
            for command in (args, ["--bytes-to", "./link.gz", *args]):
                actual = observe(exe, command)
                if actual != expected:
                    raise ValueError((command, actual, expected))
        print(len(cases), "directory and link checks passed with and without a destination")


def check_aliases(exe, reference, text):
    # The host decides whether differently cased names resolve. A missing
    # spelling must fall through to the next suffix on case-sensitive volumes.
    broken = text[:-8] + bytes(8)
    files = {"x.GZ": text, "X-gz": broken, "Earlier.Z": broken, "earlier.gz": text,
             "Bare": text, "bare.gz": broken, "ok.gz": text, "Keep": b"unchanged"}
    cases = [
        ["-l", "x"], ["-lt", "X"], ["-l", "./X.gz"], ["-l", "x.GZ"],
        ["-lt", "earlier", "ok.gz"], ["-l", "earlier"], ["-lt", "bare"],
        ["-lt", "Earlier.Z", "./ok", "x", "ok.gz"], ["-l", "absent", "ok.gz"],
    ]
    failures = []
    for args in cases:
        expected = run(reference, args, b"", files)
        for target in (None, "./x.GZ", "keep", "unused"):
            actual_args = args if target is None else [args[0], "--bytes-to", target, *args[1:]]
            actual = run(exe, actual_args, b"", files)
            if actual != expected:
                failures.append((actual_args, expected, actual))
    if failures:
        raise ValueError((len(failures), "alias differences", failures[0]))
    print(f"{len(cases)} alias cases and {3*len(cases)} explicit destinations passed")


def verify(exe, reference):
    text = gzip.compress(b"abc", mtime=0)
    check_paths(exe, reference, text)
    check_aliases(exe, reference, text)
    large = gzip.compress(bytes(range(256))*250, mtime=0)
    empty = gzip.compress(b"", mtime=0)
    member = named(b"example" * 130, b"../saved/name.txt")
    broken = text[:-8] + bytes(8)
    unknown = text[:2] + b"\x09" + text[3:]
    bad_head = bytearray(member)
    bad_head[12] ^= 1
    files = {"a.gz": text, "a": b"keep", "b.tgz": large, "record": member,
             "pair.gz": large + text, "bad.gz": broken, "-d.gz": empty, "junk": b"plain"}
    cases = [
        (["-l"], text), (["--list", "-"], empty), (["-l", "a.gz"], b""),
        (["-lc", "record", "-", "a.gz", "b.tgz"], large),
        (["--list", "--", "-d.gz"], b""), (["-lfd", "a.gz"], b""),
        (["-l", "pair.gz"], b""), (["-l"], text + large),
        (["--test", "--list", "record", "pair.gz", "-"], empty),
        (["-lt"], text + member + large), (["-tl", "b.tgz"], b""),
        (["-l"], named(b"hi", b"a"*50)), (["-lt"], named(b"hi", b"\xffname")),
        (["-l"], text[:-4] + b"\xff"*4),
        (["-l", "bad.gz"], b""), (["-lt", "bad.gz", "a.gz"], b""),
        (["-lt"], text[:-4] + bytes(4)), (["-lt"], text[:-1]),
        (["-l", "junk", "a.gz", "missing", "record"], b""),
        (["-l"], b""), (["-l"], text[:12]), (["-l"], b"bad"),
        (["-l", "b"], b""), (["-l"], text[:10] + b"1234" + bytes(4) + (64).to_bytes(4, "little")),
        (["-l", "-", "-"], text), (["-ltd"], broken), (["-ldt"], broken),
        (["-l"], unknown), (["-lt"], unknown), (["-lt"], text[:10]),
        (["-lt"], text + text[:11]), (["-l"], bad_head), (["-lt"], bad_head),
        (["-lt"], text + broken), (["-lt"], member + b"trailing junk"),
        (["-lt"], empty + empty), (["-l"], named(b"hi", b"b"*48)),
    ]
    # Non-testing -l uses ISIZE even when the stream disagrees. Exercise
    # decimal ties on both sides of the binary64 representation.
    for size in (1999, 1997, 1995, 1963, 2001):
        cases.append((["-l"], text[:10] + bytes(size+4) + (2000).to_bytes(4, "little")))
    failures = 0
    for index, (args, data) in enumerate(cases):
        expected = run(reference, args, data, files)
        actual = run(exe, args, data, files)
        if expected != actual:
            print(index, args, "expected", expected, "actual", actual)
            failures += 1
    if failures:
        raise ValueError(f"{failures}/{len(cases)} listing cases differed")
    print(f"{len(cases)} upstream gzip listing cases passed, including unchanged files")

    # --bytes-to is a local extension. Listing must never create its target,
    # even with -f or when the destination points to an input.
    for flag in ("-l", "-lt", "-lf", "-ld"):
        expected = run(reference, [flag, "a.gz"], b"", files)
        for target in ("a.gz", "created", "a"):
            args = [flag, "--bytes-to", target, "a.gz"]
            actual = run(exe, args, b"", files)
            if actual != expected:
                raise ValueError((args, actual, expected))
    print("12 explicit destination checks passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pigz", type=Path)
    parser.add_argument("upstream", type=Path)
    options = parser.parse_args()
    verify(options.pigz.resolve(), options.upstream.resolve())
