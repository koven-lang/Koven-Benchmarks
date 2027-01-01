"""Compare inherited input, UTF-8 boundaries and multiple batches of worker threads."""
from pathlib import Path
import socket
import subprocess
import sys
import tempfile

from mapreduce_costs import digest, rust_reference, sha256_file
from check import sum_u32
from mapreduce_oracle import compare, execute, MODES, reduction, write_json_atomic


def offset_reader(cmd, data):
    with tempfile.TemporaryFile() as f:
        prefix = b"ignored!"
        f.write(prefix + data)
        f.seek(len(prefix))
        p = subprocess.run(cmd, stdin=f, capture_output=True, timeout=20)
        if f.tell() != len(prefix) + len(data):
            raise ValueError("did not consume exactly the remaining input")
        return p.returncode, p.stdout, p.stderr


def split_reader(cmd, data):
    # Separate datagrams force short reads without assumptions about scheduling.
    a, b = socket.socketpair(type=socket.SOCK_DGRAM)
    with a, b:
        for block in (data[:3], data[3:4], data[4:21], data[21:], b""):
            b.send(block)
        p = subprocess.run(cmd, stdin=a, capture_output=True, timeout=10)
        return p.returncode, p.stdout, p.stderr


def cases():
    yield "long-space", b" " * 1048577 + b"12 34", execute
    yield "long-number", b"2" * 1048577 + b" 4", execute
    for count in (257, 513):
        yield f"batch-{count}", b" ".join(str(i).encode() for i in range(count)), execute
    yield "offset", b"2 3456", offset_reader
    yield "two-byte", b" " * 65534 + b"5\xc2\x856 7", execute
    yield "three-first", b" " * 65534 + b"8\xe2\x80\x829", execute
    yield "three-second", b" " * 65533 + b"1\xe2\x80\x822", execute
    yield "short", b"99\xe2\x80\x82" + b"1" * 15 + b"\xc2\xa03", split_reader


def check(up, app, output):
    if sum_u32([0xffffffff, 2]) != 1 or sum_u32([0x7fffffff, 1]) != 0x80000000:
        raise ValueError("incorrect u32 wraparound")
    seen = {}
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        src = rust_reference(up, root)
        ref = root / "reference"
        for name, data, reader in cases():
            # Supply the same bytes over a plain pipe for the Rust oracle.
            status, raw, err = execute([ref], data)
            if status or err:
                raise ValueError(("Rust reference", name, status, err[:128]))
            expected = reduction(raw)
            modes = {mode: compare([app, "--stdin", *args], data, expected, 1, reader)
                     for mode, args in MODES.items()}
            seen[name] = dict(size=len(data), input=digest(data), expected=digest(expected), modes=modes)
        source = sha256_file(src)
        binary = sha256_file(ref)
    # No partial output on invalid data, even after the first batch.
    bad = {}
    for suffix in (b"x", b"\x1e", b"\xf0\x90\x80\x80", b"\xc2", b"\xe2\x80", b"\xed\xa0\x80", b"\xff"):
        data = b"2 " * 257 + suffix
        err = b"" if suffix in (b"x", b"\x1e", b"\xf0\x90\x80\x80") else b"error: File.readText: file is not valid UTF-8\n"
        bad[suffix.hex()] = {mode: execute([app, "--stdin", *args], data) == (1, b"", err)
                             for mode, args in MODES.items()}
    rows = [result for case in seen.values() for result in case["modes"].values()]
    checks = [passed for case in bad.values() for passed in case.values()]
    if len(rows) != 27 or len(checks) != 21:
        raise ValueError("case inventory")
    passed = sum(result["failed"] == 0 for result in rows)
    print("mapreduce streams", passed, "/", len(rows), "rejections", sum(checks), "/", len(checks))
    write_json_atomic(output, dict(driver=sha256_file(Path(__file__)), source=source, reference=binary,
                                   candidate=sha256_file(app), cases=seen, invalid=bad))
    return int(passed != len(rows) or not all(checks))


if __name__ == "__main__":
    sys.exit(check(*(Path(arg).resolve() for arg in sys.argv[1:])))
