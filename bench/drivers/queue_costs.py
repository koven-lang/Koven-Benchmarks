"""Time a batch of pipelined peeks, excluding startup and delayed job insertion.

python3 -B queue_costs.py BEANSTALKD SCAN_SERVER CANDIDATE REPORT.json
"""
from pathlib import Path
import platform
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from record_costs import THREE_ROUNDS, noise_rules, save, sha256_file, statistics, three_way

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"v1"))
from network_checks import packet
from services import ephemeral, server


def measure(root, count, exe, original):
    port = ephemeral() if original else None
    cmd = [exe, "-l", "127.0.0.1", "-p", str(port)] if original else [exe, "jobs", "--serve"]
    indices = [(i*113) % count + 1 for i in range(512)]
    query = b"".join(f"peek {i}\r\n".encode() for i in indices)
    expected = [f"FOUND {i} 1\r\nx\r\n".encode() for i in indices]
    with server(cmd, root, port) as sock, sock.makefile("rb") as stream:
        sock.settimeout(5)
        for start in range(0, count, 64):
            size = min(64, count-start)
            sock.sendall(b"put 7 3600 120 1\r\nx\r\n"*size)
            for i in range(start+1, start+size+1):
                if packet(stream) != f"INSERTED {i}\r\n".encode():
                    raise ValueError(("unexpected insertion", i))
        begin = perf_counter_ns()
        sock.sendall(query)
        observed = [packet(stream) for _ in indices]
        elapsed = (perf_counter_ns() - begin) / 1e6
        if observed != expected:
            raise ValueError("unexpected peek response")
        return elapsed


def check(reference, scan, candidate, report):
    programs = dict(reference=reference, scan=scan, candidate=candidate)
    hashes = {key: sha256_file(path) for key, path in programs.items()}
    if len(set(hashes.values())) != 3 or report.exists():
        raise ValueError("need three distinct binaries and a fresh output path")
    sizes = [16, 2048]
    rows = {n: {side: [] for side in programs} for n in sizes}
    with TemporaryDirectory() as tmp:
        for turn, n, side in three_way(sizes, list(programs)):
            ms = measure(Path(tmp), n, programs[side], side == "reference")
            if turn:
                rows[n][side].append(ms)
    metrics = {}
    for n, group in rows.items():
        metrics[n] = {}
        for side, times in group.items():
            if len(times) != THREE_ROUNDS:
                raise ValueError("round inventory")
            stats = statistics(times)
            metrics[n][side] = dict(**stats, noise=noise_rules("run_wall_ms", stats))
            print(n, side, stats["n"], "median ms", round(stats["median"], 3))
    if hashes != {key: sha256_file(path) for key, path in programs.items()}:
        raise ValueError("server changed during measurement")
    save(report, dict(host=platform.system(), arch=platform.machine(), binaries=hashes,
                      driver=sha256_file(Path(__file__)), wall_ms=rows, stats=metrics))


if __name__ == "__main__":
    check(*(Path(arg).resolve() for arg in sys.argv[1:]))
