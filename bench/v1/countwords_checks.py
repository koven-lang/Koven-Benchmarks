"""Check Go simple.go against countwords.run. Only ties may be reordered."""
import argparse
import base64
from hashlib import sha256
from itertools import groupby
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile

REV = "d8c5cf3af2f58f4ca8b4f6d59cfd3329f815c453"
TOO_LONG = (1, b"", b"bufio.Scanner: token too long\n")


def ties(out):
    # Python str.split() treats U+001C..U+001F as whitespace. Go keeps them.
    groups = groupby(out.splitlines(keepends=True), lambda line: line.rpartition(b" ")[2])
    return b"".join(line for _, group in groups for line in sorted(group))


def original(base):
    for name in ("small.txt", "no_end_newline.txt"):
        yield name, (base / name).read_bytes(), False
    for end in (b" ", b"\t", "\u3000".encode(), b""):
        for n in range(65532, 65537):
            yield f"{n}-{end.hex()}", b"X" * n + end, n + len(end) > 65536 or n >= 65536


def extra():
    yield "empty", b"", False
    # The Scanner limit applies to the pending word, not skipped whitespace.
    yield "long-space", b" " * 65537 + b"B b", False
    yield "long-unicode-space", "\u3000".encode() * 21846 + b"x X", False
    yield "ties", b"z b Z y b X x Y a a A f g h d d", False
    yield "nul", b"\0a \0A \0b x\0y X\0Y x\0z", False
    yield "controls", b"x\x1cy \x1dy a\x1eb A\x1eB c\x1f", False
    yield "replacement", b"\xff \xef\xbf\xbd \x80 \xc0\xaf \xed\xa0\x80 \xf4\x90\x80\x80 \xe2\x82", False
    yield "fold", "İ i ı Σ σ ς ǅ ǆ ẞ ß SS K K 𐐀 𐐨".encode(), False
    yield "joiners", "a\u0085b A\u2060B a\u200bb a\ufeffb A\u2007b".encode(), False
    for n in range(65533, 65536):
        yield f"two-byte-separator-{n}", b"first " + b"x" * n + b"\xc2\xa0z", n + 2 > 65536
    for n in (65535, 65536):
        yield f"malformed-{n}", b"\xff" * n, n == 65536
        yield f"non-bmp-{n}", b"x" * (n - 4) + "😀".encode(), n == 65536
    # Reject the entire input without printing counts from a valid prefix.
    yield "overlong", b"ok " + b"x" * (8 * 1024 * 1024) + b" end", True
    yield "cross-limit", b"z " + b"x" * 65535 + "😀".encode() + b" end", True
    yield "truncated", b"ok " + b"x" * 65535 + b"\xf0\x80", True
    # Group into words so every scalar passes through the scanner without
    # introducing a million distinct keys or exceeding the token limit.
    scalars = "".join(chr(i) for i in range(0x110000) if not 0xD800 <= i <= 0xDFFF)
    yield "scalars", b" ".join(scalars[i:i + 8192].encode() for i in range(0, len(scalars), 8192)), False
    yield "byte-pairs", b" ".join(i.to_bytes(2, "big") for i in range(65536)), False


def run(exe, data):
    p = subprocess.run([exe], input=data, capture_output=True, timeout=180)
    return p.returncode, p.stdout, p.stderr


def directory_input(exe, directory):
    fd = os.open(directory, os.O_RDONLY)
    try:
        p = subprocess.run([exe], stdin=fd, capture_output=True, timeout=5)
        return p.returncode, p.stdout, p.stderr
    finally:
        os.close(fd)


def descriptor_input(exe, fd):
    # Some hosts reopen /dev/stdin as a reader and then wait indefinitely.
    try:
        p = subprocess.run([exe], stdin=fd, capture_output=True, timeout=5)
    except subprocess.TimeoutExpired:
        return None
    return p.returncode, p.stdout, p.stderr


def write_only(exe):
    # Pass the pipe's write end as fd 0. Keep the other end alive until exit.
    reader, writer = os.pipe()
    with os.fdopen(reader, "rb"), os.fdopen(writer, "wb"):
        return descriptor_input(exe, writer)


def socket_eof(exe):
    # A readable socket can also fail to reopen via /dev/stdin on Darwin.
    reader, peer = socket.socketpair()
    with reader, peer:
        peer.shutdown(socket.SHUT_WR)
        return descriptor_input(exe, reader)


def positioned_input(exe):
    # Ignore the prefix at fd 0's inherited offset. The first 64 KiB read
    # ends one byte into a three-byte separator between the two spellings.
    with tempfile.TemporaryFile() as source:
        source.write(b"ignored " + b" " * 65534 + b"A\xe2\x80\x80a")
        source.seek(len(b"ignored "))
        return descriptor_input(exe, source)


def nonblocking_pipe(exe, prefix, tail):
    # Delay the next bytes with a live writer. Keep the parent's reader open
    # so a child exiting during the write still yields its actual diagnostic.
    rd, wr = os.pipe()
    with os.fdopen(rd, "rb") as reader, os.fdopen(wr, "wb", buffering=0) as writer:
        os.set_blocking(rd, False)
        writer.write(prefix)
        with subprocess.Popen([exe], stdin=reader, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p:
            try:
                try:
                    out, err = p.communicate(timeout=0.25)
                    return "before tail", (p.returncode, out, err)
                except subprocess.TimeoutExpired:
                    writer.write(tail)
                    writer.close()
                out, err = p.communicate(timeout=5)
                return "after tail", (p.returncode, out, err)
            finally:
                if p.poll() is None:
                    p.kill()


def open_pipe(exe, data):
    # Do not send EOF until the scanner has had time to report its error.
    with subprocess.Popen([exe], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p:
        # communicate() bounds the write as well as the wait. Its closing stdin
        # must not signal EOF before the first observation.
        with os.fdopen(os.dup(p.stdin.fileno()), "wb"):
            try:
                out, err = p.communicate(data, timeout=2)
                return "before EOF", (p.returncode, out, err)
            except subprocess.TimeoutExpired:
                if not p.stdin.closed:
                    p.kill()
                    p.communicate()
                    raise TimeoutError("pipe input was not fully delivered")
                phase = "after EOF"
        try:
            out, err = p.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()
            p.communicate()
            raise
        return phase, (p.returncode, out, err)


def pipe_cases():
    short = b"x" * 65535
    yield "65535", short, ("after EOF", (0, short + b" 1\n", b""))
    yield "65536", short + b"x", ("before EOF", TOO_LONG)
    yield "prefix", b"ok " + short + b"x", ("before EOF", TOO_LONG)
    yield "64 MiB + 3", b" " * (64 * 1024 * 1024) + b"A A", ("after EOF", (0, b"a 2\n", b""))


def memory(ref, candidate):
    # Keep the vocabulary fixed while increasing the input. Measure the
    # programs individually, excluding any Python process feeding a pipe.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
    from bench_run import invoke, linux_launcher

    failures = 0
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        launcher = linux_launcher(work) if sys.platform == "linux" else None
        source = work / "input"
        for size in (65536, 2**20, 64 * 2**20, 64 * 2**20 + 3):
            # One oversized word or exactly two short words after padding.
            oversized = size == 65536
            suffix = b"" if oversized else b"A A"
            block = (b"x" if oversized else b" ") * 65536
            blocks, tail = divmod(size - len(suffix), len(block))
            with source.open("wb") as stream:
                for _ in range(blocks):
                    stream.write(block)
                stream.write(block[:tail] + suffix)
            code, out, err = TOO_LONG if oversized else (0, b"a 2\n", b"")
            for label, exe in (("Go", ref), ("Koven", candidate)):
                row = invoke([exe], work, 60, out, err, launcher, stdin_path=source)
                if row["timed_out"] or row.get("error") or not row["peak_rss_kib"]:
                    raise ValueError((label, size, row))
                # invoke.ok requires exit zero, even on an expected scanner error.
                ok = (row["exit_code"] == code and all(
                    row[key + "_len"] == len(data) and base64.b64decode(row[key + "_b64"]) == data
                    for key, data in (("stdout", out), ("stderr", err))))
                print("file bytes", size, label, "RSS KiB", row["peak_rss_kib"], "match", ok)
                if not ok and label == "Go":
                    raise ValueError(("unexpected Go result", size, row))
                failures += not ok
    return failures


def check(args):
    args.candidate = args.candidate.resolve()
    base = args.upstream / "countwords"
    ref = (args.upstream / "bin/countwords").resolve()
    if ref.samefile(args.candidate):
        raise ValueError("expected distinct binaries")
    if subprocess.check_output(["git", "-C", base, "rev-parse", "HEAD"], text=True).strip() != REV:
        raise ValueError("wrong countwords checkout")
    subprocess.run(["git", "-C", base, "diff", "--quiet", "HEAD", "--", "simple.go", "normalize.py",
                    "small.txt", "no_end_newline.txt", "kjvbible.txt", "output.txt"], check=True)
    legacy = json.loads(args.receipt.read_bytes()) if args.receipt else None
    if legacy is not None and (legacy["upstream"] != REV or legacy["reference"] != sha256(ref.read_bytes()).hexdigest()
                   or len(legacy["small"]) != 22):
        raise ValueError("reference changed since the prior replay")
    failures = 0
    for label, cases, count in (("original", original(base), 22), ("extra", extra(), 21)):
        passed = 0
        for total, (name, data, invalid) in enumerate(cases, 1):
            code, out, err = run(ref, data)
            if (invalid and (code, out, err) != TOO_LONG) or (not invalid and (code or err)):
                raise ValueError(("unexpected Go result", name, code, err))
            expected = (code, ties(out), err)
            if label == "original" and legacy is not None:
                item = legacy["small"][name]
                if (item["input"] != sha256(data).hexdigest() or
                        item["reference"] != [code, sha256(expected[1]).hexdigest(), err.decode()]):
                    raise ValueError(("prior case changed", name))
            rc, raw, errors = run(args.candidate, data)
            if (rc, ties(raw), errors) == expected:
                passed += 1
            else:
                print("mismatch", name, rc, errors[:100])
        if total != count:
            raise ValueError(("case inventory", label, total))
        print(label, passed, "/", total)
        failures += total - passed
    expected = directory_input(ref, base)
    if expected != (1, b"", b"read /dev/stdin: is a directory\n"):
        raise ValueError("unexpected Go directory input result")
    actual = directory_input(args.candidate, base)
    print("directory stdin", actual == expected)
    failures += actual != expected
    if args.corpus:
        data = (base / "kjvbible.txt").read_bytes() * 10
        golden = (base / "output.txt").read_bytes()
        if legacy is not None and (legacy["input"] != sha256(data).hexdigest() or
                       legacy["output"] != sha256(golden).hexdigest()):
            raise ValueError("corpus changed")
        for exe in (ref, args.candidate):
            code, out, err = run(exe, data)
            normal = subprocess.run([sys.executable, base / "normalize.py"], input=out,
                                    check=True, capture_output=True, timeout=30).stdout
            if (code, normal, err) != (0, golden, b"") or ties(out) != golden:
                raise ValueError(("10x corpus mismatch", exe))
        print("10x Go and Koven", golden.count(b"\n"), "lines", sha256(golden).hexdigest())
    if args.limits:
        for name, probe, expected in (
            ("write-only pipe", write_only, (1, b"", b"read /dev/stdin: bad file descriptor\n")),
            ("readable socket EOF", socket_eof, (0, b"", b"")),
            ("file offset and split separator", positioned_input, (0, b"a 2\n", b"")),
        ):
            if probe(ref) != expected:
                raise ValueError(("unexpected Go descriptor result", name))
            actual = probe(args.candidate)
            print(name, "Go", expected, "Koven", actual if actual is not None else "timeout")
            failures += actual != expected
        for name, data, expected in pipe_cases():
            if open_pipe(ref, data) != expected:
                raise ValueError(("unexpected Go open pipe result", name))
            phase, result = open_pipe(args.candidate, data)
            print("open pipe", name, "Go", expected[0], "Koven", phase, "streams match", result == expected[1])
            if result != expected[1]:
                print("Koven", result[0], result[1][:80], result[2][:80])
            failures += (phase, result) != expected
    if args.nonblocking:
        for name, prefix, tail, output in (
            ("empty until EOF", b"", b"", b""),
            ("empty until data", b"", b"A a", b"a 2\n"),
            ("complete word", b"A ", b"a", b"a 2\n"),
            ("split word", b"TE", b"A tea", b"tea 2\n"),
            ("split scalar", b"\xc3", b"\x89 \xc3\xa9", b"\xc3\xa9 2\n"),
        ):
            expected = ("after tail", (0, output, b""))
            observed = nonblocking_pipe(ref, prefix, tail)
            if observed != expected:
                raise ValueError(("unexpected Go nonblocking pipe result", name, observed))
            actual = nonblocking_pipe(args.candidate, prefix, tail)
            print("nonblocking pipe", name, "Go", observed, "Koven", actual)
            failures += actual != expected
    if args.memory:
        failures += memory(ref, args.candidate)
    return int(bool(failures))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("upstream", type=Path)
    parser.add_argument("--receipt", type=Path, help="check the previous corpus.json identities")
    parser.add_argument("--corpus", action="store_true", help="verify both programs against output.txt")
    parser.add_argument("--limits", action="store_true", help="require fd 0 parity, early rejection and >64 MiB support")
    parser.add_argument("--nonblocking", action="store_true", help="require fd 0 to wait for delayed pipe input")
    parser.add_argument("--memory", action="store_true", help="compare regular-file results and report child peak RSS")
    sys.exit(check(parser.parse_args()))
