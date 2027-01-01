"""Exercise queue restarts with real v5/v7 logs on loopback."""
import argparse
from pathlib import Path
import shutil
import sys
import subprocess
import tempfile

from probe import sha, sources

V1 = Path(__file__).resolve().parents[2] / "v1"
sys.path.insert(0, str(V1))
from check import write_json_atomic
from queue_cases import REVISION, legacy_bin
from queue_persistence import request, start

from updates import collected_prefix, short_updates, snapshot


def check_padding(root, engines):
    # Keep the two acknowledged deletes in the same segment as their puts.
    # An all-zero hole before the second delete is not end-of-log padding.
    rows = {}
    for writer, exe in engines.items():
        src = root/writer
        src.mkdir()
        with start(writer, exe, src) as sock, sock.makefile("rb") as stream:
            for i in (1, 2, 3):
                request(sock, stream, b"put 1 0 60 1\r\nx", f"INSERTED {i}".encode())
            for i in (1, 2):
                request(sock, stream, f"delete {i}".encode(), b"DELETED")
        raw = (src/"binlog.1").read_bytes()
        version, width, size = (5, 8, 85) if writer == "legacy" else (7, 4, 84)
        first = 4 + 3*(size + len(b"default") + len(b"x\r\n"))
        for offset, i in ((first, 1), (first+size, 2)):
            record = raw[offset:offset+size]
            if (int.from_bytes(raw[:4], "little") != version or record[:width] != bytes(width)
                    or int.from_bytes(record[width:width+8], "little") != i or record[width+76] != 0):
                raise ValueError(("unexpected delete", writer, offset))
        control = root/(writer+"-control")
        shutil.copytree(src, control)
        with start("koven", engines["koven"], control) as sock, sock.makefile("rb") as stream:
            for i in (1, 2):
                request(sock, stream, f"peek {i}".encode(), b"NOT_FOUND")
            request(sock, stream, b"peek 3", b"FOUND 3 1\r\nx")
        full_id = 4 + width + len(b"default")
        for case, begin, end in (("zero-id", first+width, first+width+8),
                                 ("zero-full-id", full_id, full_id+8),
                                 ("hole", first, first+size)):
            key = writer+"-"+case
            folder = root/key
            shutil.copytree(src, folder)
            path = folder/"binlog.1"
            path.chmod(0o600)
            path.write_bytes(raw[:begin]+bytes(end-begin)+raw[end:])
            before = snapshot(folder)
            cmd = [engines["koven"], "jobs", "--serve", "65535", "--wal", folder, "4096"]
            run = subprocess.run(cmd, cwd=folder, capture_output=True, timeout=5)
            if (run.returncode != 1 or run.stderr != b"queue log: invalid zero padding\n"
                    or snapshot(folder) != before):
                raise ValueError(("accepted damaged log or changed evidence", key))
            rows[key] = before
    return rows


def cycle(folder, engines, order):
    folder.mkdir()
    rows = []
    messages = {}
    for generation, side in enumerate(order):
        old = snapshot(folder)
        with start(side, engines[side], folder) as sock, sock.makefile("rb") as stream:
            # Recheck every earlier acknowledgement, including ids below the
            # first surviving full record after upstream has collected files.
            for i, body in messages.items():
                if i <= len(messages)-2:
                    request(sock, stream, f"peek {i}".encode(), b"NOT_FOUND")
                else:
                    expected = f"RESERVED {i} {len(body)}\r\n".encode()+body
                    request(sock, stream, b"reserve-with-timeout 0", expected)
                    request(sock, stream, f"delete {i}".encode(), b"DELETED")
                    request(sock, stream, f"peek {i}".encode(), b"NOT_FOUND")
            if generation:
                request(sock, stream, b"reserve-with-timeout 0", b"TIMED_OUT")
            # Each pair needs two files. Keep the last generation empty.
            if generation+1 < len(order):
                for j in (1, 2):
                    i = len(messages)+1
                    body = bytes([generation, j])*1400
                    command = f"put {j} 0 60 {len(body)}\r\n".encode()+body
                    request(sock, stream, command, f"INSERTED {i}".encode())
                    messages[i] = body
        current = snapshot(folder)
        created = current.keys()-old.keys()
        version = 5 if side == "legacy" else 7
        if len(created) != (2 if generation+1 < len(order) else 1) or any(
                (folder/p).read_bytes()[:4] != version.to_bytes(4, "little") for p in created):
            raise ValueError(("wrong rollover", side, generation, created))
        retained = old.keys() & current.keys()
        if side == "reference" and retained:
            raise ValueError(("old files still pinned", generation, retained))
        if any(old[p] != current[p] for p in retained):
            raise ValueError(("modified old log", generation))
        rows.append(dict(writer=side, generation=generation, segments=current,
                         retired=sorted(old.keys()-current.keys())))
    # The readers must each see exactly the drained image. Do not let one
    # collect the other's logs before it has checked every deleted job.
    for reader in ("reference", "koven"):
        dest = folder.with_name(folder.name+"-"+reader)
        shutil.copytree(folder, dest)
        if snapshot(dest) != current:
            raise ValueError("drained copy changed")
        with start(reader, engines[reader], dest) as sock, sock.makefile("rb") as stream:
            for i in messages:
                request(sock, stream, f"peek {i}".encode(), b"NOT_FOUND")
            request(sock, stream, b"reserve-with-timeout 0", b"TIMED_OUT")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("compiler", "work", "out"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    compiler, work, out = args.compiler.resolve(), args.work.resolve(), args.out.resolve()
    upstream = work/"upstream/beanstalkd"
    if subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=upstream, text=True).strip() != REVISION:
        raise ValueError("unexpected beanstalkd revision")
    out.mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        root = Path(tmp)
        engines = dict(koven=out/"server", reference=upstream/"beanstalkd", legacy=legacy_bin(work, root))

        def identity():
            inputs = [Path(__file__), Path(__file__).with_name("probe.py"), Path(__file__).with_name("updates.py"),
                      *(V1/f for f in ("queue_cases.py", "queue_persistence.py", "network_checks.py", "services.py"))]
            return dict(source=sources(V1/"network"), compiler=sha(compiler), revision=REVISION,
                        drivers={p.name: sha(p) for p in inputs}, reference=sha(engines["reference"]),
                        legacy=sha(engines["legacy"]))

        before = identity()
        subprocess.run([compiler, "build", "--project", V1/"network/project.toml",
                        "--entry", "server.run", "-o", engines["koven"]], cwd=out, check=True)
        binary = sha(engines["koven"])
        padding = check_padding(root, engines)
        updates = short_updates(root, engines)
        suffixes = collected_prefix(root, engines)
        print("short record rejections", len(updates), "retained prefixes removed", len(suffixes), flush=True)
        k, r = "koven", "reference"
        orders = {"v5-koven": ["legacy"]+[k,r]*3, "v5-reference": ["legacy"]+[r,k]*3,
                  "v7-koven": [k,r]*3+[k], "v7-reference": [r,k]*3+[r],
                  "only-koven": [k]*7, "only-reference": [r]*7}
        cases = {}
        for name, order in orders.items():
            cases[name] = cycle(root/name, engines, order)
            print(name, [len(row["segments"]) for row in cases[name]], flush=True)
        if identity() != before or binary != sha(engines["koven"]):
            raise ValueError("changed inputs")
    write_json_atomic(out/"receipt.json", dict(inputs=before, binary=binary, rejected=padding,
                                               updates=updates, suffixes=suffixes, cases=cases))


if __name__ == "__main__":
    main()
