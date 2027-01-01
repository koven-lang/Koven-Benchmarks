"""Compare native validators and streamed binary ranges with pinned Mongoose."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import tempfile

from http_checks import response
from services import ephemeral, server


def request(sock, stream, name, method="GET", tag="", span="", gzip=False):
    headers = f"If-None-Match: {tag}\r\n" if tag else ""
    if span:
        headers += f"Range: bytes={span}\r\n"
    if gzip:
        headers += "Accept-Encoding: gzip\r\n"
    sock.sendall(f"{method} /{name} HTTP/1.1\r\nHost: localhost\r\n{headers}\r\n".encode())
    status, fields, length, remaining = response(stream, method)
    digest = sha256()
    while remaining:
        block = stream.read(min(65536, remaining))
        if not block:
            raise ValueError(("truncated body", method, name, remaining))
        digest.update(block)
        remaining -= len(block)
    return (status, fields.get("ETag"), length, fields.get("Content-Range"),
            fields.get("Content-Encoding"), fields.get("Content-Type"), digest.hexdigest())


def stamp(path, ns):
    os.utime(path, ns=(ns, ns))
    info = path.stat()
    return f'"{info.st_mtime_ns // 1_000_000_000}.{info.st_size}"'


def samples(sock, stream, root, fixtures):
    sock.settimeout(12)
    now = 1_700_000_000_123_456_789
    for name in ("a.txt", "gzip.txt", "gzip.txt.gz", "empty.js"):
        (root / name).write_bytes((fixtures / name).read_bytes())
    path = root / "a.txt"
    tag = stamp(path, now)
    # A validator must be interchangeable between the two servers.
    yield "initial", request(sock, stream, path.name)
    yield "matched", request(sock, stream, path.name, tag=tag)
    yield "head", request(sock, stream, path.name, "HEAD", tag)
    yield "range", request(sock, stream, path.name, tag=tag, span="1-2")
    stamp(path, now + 1234)
    yield "nanos", request(sock, stream, path.name, tag=tag)
    stamp(path, now + 1_000_000_000)
    yield "touch", request(sock, stream, path.name, tag=tag)
    path.write_bytes(b"HELLO\n")
    stamp(path, now)
    yield "preserved", request(sock, stream, path.name, tag=tag)
    path.write_bytes(b"changed length")
    stamp(path, now)
    yield "size", request(sock, stream, path.name, tag=tag)
    stamp(path, -1_200_000_000)
    yield "before-epoch", request(sock, stream, path.name)
    plain = stamp(root / "gzip.txt", now)
    encoded = stamp(root / "gzip.txt.gz", now + 2_000_000_000)
    yield "variant", request(sock, stream, "gzip.txt", tag=plain, gzip=True)
    yield "variant-match", request(sock, stream, "gzip.txt", tag=encoded, gzip=True)
    yield "variant-range", request(sock, stream, "gzip.txt", span="1-4", gzip=True)
    stamp(root / "empty.js", now)
    yield "empty", request(sock, stream, "empty.js")
    yield "empty-range", request(sock, stream, "empty.js", span="0-")
    big = root / "large.bin"
    with big.open("wb") as out:
        out.write(b"begin\0")
        out.seek(262141)
        out.write(b"cross-block")
        out.seek(64 * 1024 * 1024)
        out.write(b"\xffend")
    tag = stamp(big, now)
    yield "large-head", request(sock, stream, big.name, "HEAD")
    yield "large-304", request(sock, stream, big.name, tag=tag)
    yield "large-cross", request(sock, stream, big.name, span="262141-262151")
    yield "large-tail", request(sock, stream, big.name, span="67108864-")
    yield "large-past", request(sock, stream, big.name, span="67108868-")
    yield "large-full", request(sock, stream, big.name)
    # A distant range previously crossed the five-second write deadline.
    offset = 320 * 1024 * 1024
    with big.open("r+b") as out:
        out.seek(offset)
        out.write(b"tail")
    stamp(big, now)
    yield "distant", request(sock, stream, big.name, span=f"{offset}-")
    with big.open("r+b") as out:
        out.truncate(2**32 + 127)
    stamp(big, now)
    yield "wide-head", request(sock, stream, big.name, "HEAD")
    yield "wide-range", request(sock, stream, big.name, "HEAD", span=f"{2**32}-")
    yield "reuse", request(sock, stream, "a.txt")


def main(candidate, upstream):
    failed = False
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        fixtures = upstream / "mongoose/test/data"
        port = ephemeral()
        ref = [upstream / "bin/mongoose", "-l", f"http://127.0.0.1:{port}", "-d", root, "-v", "0"]
        with server(ref, root, port) as sock, sock.makefile("rb") as stream:
            expected = dict(samples(sock, stream, root, fixtures))
        statuses = [200, 304, 304, 304, 304, 200, 304, 200, 200, 200, 304, 206,
                    200, 416, 200, 304, 206, 206, 416, 200, 206, 200, 206, 200]
        if ([r[0] for r in expected.values()] != statuses or
                expected["distant"][-1] != sha256(b"tail").hexdigest() or
                expected["wide-head"][2] != 2**32 + 127 or expected["wide-range"][2] != 127):
            raise ValueError("changed reference workload")
        for mode in ([], ["--serve"]):
            with server([candidate, "static", *mode], root) as sock, sock.makefile("rb") as stream:
                actual = dict(samples(sock, stream, root, fixtures))
            wrong = [key for key in expected if expected[key] != actual[key]]
            print(candidate.name, mode, "matched", len(expected)-len(wrong), "/", len(expected), wrong, flush=True)
            for name in wrong:
                print(name, expected[name], actual[name])
            failed |= bool(wrong)
    return int(failed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("upstream", type=Path)
    args = parser.parse_args()
    raise SystemExit(main(args.candidate.resolve(), args.upstream.resolve()))
