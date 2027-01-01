"""Time HTTP responses on loopback, with one server process per request.

Usage: python3 -B http_costs.py MONGOOSE AA8A263_SERVER CURRENT_SERVER OUTPUT_DIR
"""
import os
from pathlib import Path
import platform
import select
import signal
import socket
import subprocess
import sys
import tempfile
import time

from record_costs import digest, run_metrics, save, sha256_file, three_way

V1 = Path(__file__).resolve().parents[1] / "v1"
sys.path.insert(0, str(V1))
from http_file_checks import request, stamp
from services import ephemeral


def connect(proc, port):
    if port is None:
        deadline = time.monotonic()+5
        line = bytearray()
        while not line.endswith(b"\n"):
            left = deadline-time.monotonic()
            if left <= 0 or not select.select([proc.stdout], [], [], left)[0]:
                raise TimeoutError("missing server port")
            chunk = os.read(proc.stdout.fileno(), 7)
            if not chunk or len(line)+len(chunk) > 6:
                raise ValueError("invalid server port line")
            line.extend(chunk)
        port = int(line)
    for _ in range(100):
        if proc.poll() is not None:
            raise RuntimeError("server stopped before connect", proc.stderr.read())
        try:
            return socket.create_connection(("127.0.0.1", port), timeout=8)
        except ConnectionRefusedError:
            time.sleep(.01)
    raise TimeoutError("server not ready")


def sample(exe, reference, folder, case, size):
    port = ephemeral() if reference else None
    args = (["-l", f"http://127.0.0.1:{port}", "-d", folder, "-v", "0"]
            if reference else ["static"])
    method = "HEAD" if case == "head" else "GET"
    span = f"{size-4}-" if case == "tail" else ""
    with subprocess.Popen([exe, *args], cwd=folder, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        try:
            with connect(proc, port) as client, client.makefile("rb") as stream:
                start = time.monotonic_ns()
                result = request(client, stream, "large.bin", method=method, span=span)
                wall = (time.monotonic_ns() - start) / 1e6
                # Read EOF outside the measured interval. An illegal body
                # after HEAD or extra bytes after GET must not go unnoticed.
                client.shutdown(socket.SHUT_WR)
                if stream.read(1):
                    raise ValueError("unexpected bytes after response")
            # The upstream tutorial keeps listening after a successful response.
            if reference:
                proc.terminate()
            deadline = time.monotonic()+5
            while True:
                pid, status, usage = os.wait4(proc.pid, os.WNOHANG)
                if pid:
                    break
                if time.monotonic() >= deadline:
                    raise TimeoutError("server did not exit")
                time.sleep(.002)
            proc.returncode = os.waitstatus_to_exitcode(status)
            if proc.returncode not in ((0, -signal.SIGTERM) if reference else (0,)):
                raise RuntimeError(proc.returncode, proc.stderr.read())
        finally:
            if proc.returncode is None:
                proc.kill()
    # CPU and RSS cover the process lifetime. Wall time covers the request
    # through the last byte and the client-side digest, excluding startup.
    return result, dict(wall_ms=wall, cpu_ms=(usage.ru_utime + usage.ru_stime)*1000,
                        peak_rss_kib=usage.ru_maxrss / (1024 if sys.platform == "darwin" else 1))


def measure(apps, out, folder):
    out.mkdir()
    paths = {**apps, "driver": Path(__file__), "request": V1/"http_file_checks.py",
             "reader": V1/"http_checks.py", "metrics": Path(__file__).with_name("record_costs.py")}
    hashes = {name: sha256_file(p) for name, p in paths.items()}
    if len({hashes[k] for k in apps}) != 3:
        raise ValueError("expected distinct programs")
    src = folder/"large.bin"
    block = bytes(range(256))*4096
    with src.open("wb") as file:
        for _ in range(32):
            file.write(block)
    tag = stamp(src, 1_700_000_000_123_456_789)
    size = src.stat().st_size
    data = sha256_file(src)
    # Reproduce aa8a263's 32-bit content validator once, outside timing.
    code = 0
    for _ in range(32):
        for byte in block:
            code = (code*257 + byte) & 0xffffffff
    old_tag = f'"{code}.{size}"'
    cases = {"head": (200, size, None, digest(b"")), "get": (200, size, None, data),
             "tail": (206, 4, f"bytes {size-4}-{size-1}/{size}", digest(block[-4:]))}
    save(out/"checks.json", dict(host=platform.platform(), hashes=hashes, file=data, tag=tag, old_tag=old_tag, cases=cases))
    for label in "ab":
        rows = []
        for turn, case, side in three_way(cases, list(apps)):
            reply, cost = sample(apps[side], side == "reference", folder, case, size)
            status, validator, length, span, encoding, mime, body = reply
            # The historical implementation used a content-derived ETag.
            # Record that mismatch separately, and require the new validator.
            if ((status, length, span, body) != cases[case] or encoding is not None
                    or mime != "text/plain; charset=utf-8" or not validator
                    or validator != (old_tag if side == "previous" else tag)):
                raise ValueError((case, side, turn, reply))
            rows.append(dict(case=case, side=side, turn=turn, validator=validator,
                             tag_match=validator == tag, **cost))
        if (sha256_file(src) != data or any(sha256_file(p) != hashes[k] for k, p in paths.items())):
            raise ValueError("input changed")
        summary = {}
        for case in cases:
            for side in apps:
                stats = run_metrics([r for r in rows if r["case"] == case and r["side"] == side])
                summary[case+"/"+side] = stats
                print(label, case, side, *(round(m["median"], 3) for m in stats.values()),
                      stats["wall_ms"]["noise"], flush=True)
        save(out/f"batch-{label}.json", dict(samples=rows, summary=summary))


if __name__ == "__main__":
    reference, previous, current, output = (Path(a).resolve() for a in sys.argv[1:])
    with tempfile.TemporaryDirectory() as tmp:
        measure(dict(reference=reference, previous=previous, current=current), output, Path(tmp))
