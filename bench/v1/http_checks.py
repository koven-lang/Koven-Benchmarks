"""Compare a static file's conditional and byte-range responses on loopback."""
import argparse
from http.client import parse_headers
from pathlib import Path
import tempfile

from services import ephemeral, server


# The same file must yield the same mtime.size validator in both servers.
CASES = (
    ("GET", "bytes=1-3", "same", 304),
    ("GET", "bytes=99-", "same", 304),
    ("HEAD", "bytes=1-3", "same", 304),
    ("GET", "bytes=1-3", "stale", 206),
    ("GET", "bytes=99-", "stale", 416),
    ("GET", "bytes=1-3", "weak", 206),
    ("GET", "bytes=1-3", "wildcard", 206),
    ("GET", "bytes=", "stale", 200),
    ("GET", "bytes=-", "stale", 200),
    ("GET", "bytes=bad", "stale", 200),
    ("GET", "bytes=bad-bad", "stale", 200),
    ("GET", "bytes= 1 - 3", "stale", 206),
    ("GET", "bytes=\t1-\t3", "stale", 206),
    ("GET", "bytes=\u00a01-3", "stale", 206),
    # Only space and tab are padding. A trailing NBSP invalidates the
    # upper bound or prevents an otherwise valid ETag from matching.
    ("GET", "bytes=1-3\u00a0", "stale", 206),
    ("GET", "bytes=1-3\t", "stale", 206),
    ("GET", "bytes=1-3", "nbsp", 206),
    ("GET", "bytes=1-3", "tab", 304),
    ("GET", "bytes=2", "stale", 206),
    ("GET", "other, bytes=2-3", "stale", 206),
    ("GET", "bytes=0-18446744073709551616", "stale", 206),
    ("GET", "bytes=0000000000000000000000000001-3", "stale", 206),
    ("GET", "bytes=-3", "stale", 206),
    ("GET", "bytes=2-", "stale", 206),
    ("GET", "bytes=2-1", "stale", 416),
    ("HEAD", "bytes=1-3", "stale", 206),
    ("GET", "bytes=0-4294967296", "stale", 416),
    ("GET", "bytes=18446744073709551615-1", "stale", 416),
    ("GET", "bytes=18446744073709551616-", "stale", 200),
    ("GET", "bytes=bad-2", "stale", 206),
    ("GET", "bytes=1-bad", "stale", 206),
    ("GET", "bytes=bad", "same", 304),
)


def response(stream, method):
    # Reuse the reader so an illegal HEAD or 304 body is still visible
    # before the next status line, even when buffered with the headers.
    line = stream.readline(4096)
    if not line.startswith(b"HTTP/1.1 ") or not line.endswith(b"\r\n"):
        raise ValueError(("expected HTTP status", line[:80]))
    status = int(line.split()[1])
    fields = parse_headers(stream)
    length = int(fields["Content-Length"])
    if length < 0:
        raise ValueError(("negative Content-Length", length))
    return status, fields, length, 0 if method == "HEAD" or status == 304 else length


def exchange(sock, stream, method, headers=""):
    sock.sendall(f"{method} /a.txt HTTP/1.1\r\nHost: localhost\r\n{headers}\r\n".encode())
    status, fields, length, size = response(stream, method)
    body = stream.read(size)
    if len(body) != size:
        raise ValueError(("truncated body", len(body), size))
    row = (status, length, fields.get("Content-Range"), fields.get("Content-Type"), body)
    return row, fields.get("ETag")


def samples(sock, stream):
    initial, tag = exchange(sock, stream, "GET")
    if not tag or initial[0] != 200 or initial[-1] != b"hello\n":
        raise ValueError(("initial response", initial, tag))
    validators = dict(same=tag, stale='"stale"', weak="W/" + tag, wildcard="*",
                      nbsp=tag + "\u00a0", tab=tag + "\t")
    rows = []
    for method, value, condition, status in CASES:
        headers = f"Range: {value}\r\nIf-None-Match: {validators[condition]}\r\n"
        row, current = exchange(sock, stream, method, headers)
        if current != (None if row[0] == 304 else tag):
            raise ValueError(("unstable validator", method, value, condition, current))
        rows.append(row)
    if exchange(sock, stream, "GET") != (initial, tag):
        raise ValueError("invalid response after final conditional request")
    return tag, rows


def check(candidate, reference):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "a.txt").write_bytes(b"hello\n")
        port = ephemeral()
        with server([reference, "-l", f"http://127.0.0.1:{port}", "-d", root, "-v", "0"], root, port) as sock, sock.makefile("rb") as stream:
            tag, expected = samples(sock, stream)
        with server([candidate, "static"], root) as sock, sock.makefile("rb") as stream:
            candidate_tag, actual = samples(sock, stream)
        if tag != candidate_tag:
            raise ValueError((tag, candidate_tag))
    errors = 0
    for case, ref, result in zip(CASES, expected, actual, strict=True):
        if ref[0] != case[-1] or ref != result:
            print(case, ref, result)
            errors += 1
    print("conditional ranges", len(CASES) - errors, "/", len(CASES))
    return int(bool(errors))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("reference", type=Path)
    args = parser.parse_args()
    raise SystemExit(check(args.candidate.resolve(), args.reference.resolve()))
