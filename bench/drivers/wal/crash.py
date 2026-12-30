"""Kill a local queue writer at WAL boundaries and recover isolated copies."""
import argparse
from pathlib import Path
from select import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile

from probe import after, sha, sources

V1 = Path(__file__).resolve().parents[2] / "v1"
sys.path.insert(0, str(V1))
from queue_cases import REVISION
from queue_persistence import request, start
from check import write_json_atomic
from wal_replay import recovery


# Leave exactly one short record after job 1. A new put must roll over,
# an update must reserve a future delete, and deletion fits exactly.
BODY = bytes(range(256))*15 + bytes(range(75))
ACTIONS = {
    "put": (b"put 2 0 60 1\r\nb", b"INSERTED 2"),
    "bury": (b"bury 1 9", b"BURIED"),
    "release": (b"release 1 8 3600", b"RELEASED"),
    "kick": (b"kick-job 1", b"KICKED"),
    "delete": (b"delete 1", b"DELETED"),
}

STAGES = ('allocation sync','directory sync','segment write','segment publish','segment sync')


def instrument(project, out):
    shutil.copytree(project, out)
    path = out/'src/server/wal.ko'
    source = path.read_text()
    for target, var in zip(STAGES, ('synced','linked','result','published','synced'), strict=True):
        marker = f'if ({var} is Err) walFailure("{target}")'
        source = after(source, marker, f'if (this.live == 1) stopAt("{target}")')
    path.write_text(source+"""
// Test-only handshake. The controller kills this process or resumes
// the actual writer, keeping its live client socket open throughout.
fun stopAt(point: String): Unit {
    println(point)
    val next = stdin.readLine(8)
    if (next is Err || next.success != "go") walFailure("checkpoint")
}
""")


def message(child):
    if not select([child.stdout], [], [], 10)[0]:
        raise TimeoutError("missing WAL checkpoint")
    line = child.stdout.readline()
    if not line:
        raise ValueError(("writer stopped", child.stderr.read()))
    return line.decode().strip()


def stop_writer(exe, folder, op, stop):
    cmd, ack = ACTIONS[op]
    path = folder/"binlog.1"
    folder.mkdir()
    argv = [exe, "jobs", "--serve", "65535", "--wal", folder, "4096"]
    with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          cwd=folder) as child:
        try:
            port = int(message(child))
            with socket.create_connection(("127.0.0.1", port), 5) as sock, sock.makefile("rb") as stream:
                delay = 3600 if op == "kick" else 0
                request(sock, stream, f"put 1 {delay} 60 {len(BODY)}\r\n".encode()+BODY, b"INSERTED 1")
                if op in ("bury", "release"):
                    request(sock, stream, b"reserve", f"RESERVED 1 {len(BODY)}\r\n".encode()+BODY)
                prior = path.read_bytes()
                if (len(prior) != 4096 or prior[95:4012] != BODY+b"\r\n" or prior[4012:] != bytes(84)
                        or (folder/"binlog.2").exists()):
                    raise ValueError("wrong initial reservation")
                if stop == "ack":
                    request(sock, stream, cmd, ack)
                else:
                    sock.sendall(cmd+b"\r\n")
                    for point in (STAGES[2:] if op == "delete" else STAGES):
                        reached = message(child)
                        if reached != point:
                            raise ValueError((op, stop, point, reached))
                        if stop == "resume" and reached == "segment write":
                            # Preserve the exact pre-publication bytes from the
                            # same process that will subsequently acknowledge.
                            shutil.copytree(folder, folder.parent/"pending")
                        if reached == stop:
                            break
                        child.stdin.write(b"go\n")
                        child.stdin.flush()
                    else:
                        if stop != "resume":
                            raise ValueError(("unreachable checkpoint", op, stop))
                        if stream.readline() != ack+b"\r\n":
                            raise ValueError(("missing acknowledgement", op, stop))
                child.kill()
                if child.wait(timeout=5) != -signal.SIGKILL or child.stderr.read():
                    raise ValueError(("unexpected writer exit", op, stop, child.returncode))
                if stream.read(1):
                    raise ValueError(("unexpected reply before checkpoint", op, stop))
        finally:
            if child.poll() is None:
                child.kill()

    image = path.read_bytes()
    if image[:4012] != prior[:4012] or len(image) != 4096:
        raise ValueError("acknowledged prefix changed")
    paths = sorted(folder.glob("binlog.*"))
    expected = 1 if op == "delete" else 2
    if len(paths) != expected or any(p.stat().st_size != 4096 or
                                   p.read_bytes()[:4] != b"\x07\0\0\0" for p in paths):
        raise ValueError(("wrong segment layout", op, stop))
    if op != "delete" and (op != "put" or stop in STAGES[:2]):
        if paths[1].read_bytes()[4:] != bytes(4092):
            raise ValueError("nonempty reservation")
    if (op == "put" or stop in STAGES[:2]) and image != prior:
        raise ValueError("tail changed before write")
    if stop not in STAGES[:2]:
        full = op == "put"
        record = paths[1].read_bytes()[4:] if full else image[4012:]
        length = 7 if full else 0
        if record[0] != (255 if stop == "segment write" else length):
            raise ValueError("wrong publication byte")
        pos = 4 + length
        state = {"put": 1, "delete": 0, "kick": 1, "bury": 3, "release": 4}[op]
        if (int.from_bytes(record[pos:pos+8], "little") != (2 if full else 1)
                or record[pos+76] != state or (full and record[91:] != b"b\r\n"+bytes(3998))):
            raise ValueError("wrong durable record")
    return {p.name: sha(p) for p in paths}


def verify(reader, exe, directory, hashes, op, stage):
    # Never let one reader compact the other reader's evidence.
    folder = directory/reader
    shutil.copytree(directory/"writer", folder)
    def snapshot():
        return {p.name: sha(p) for p in folder.glob("binlog.*")}
    if snapshot() != hashes:
        raise ValueError("segment copy changed")
    if stage == "segment write" and reader == "koven":
        stopped = subprocess.run([exe, "jobs", "--serve", "65535", "--wal", folder, "4096"],
                                 cwd=folder, capture_output=True, timeout=5)
        if (stopped.returncode != 1 or stopped.stderr != b"queue log: invalid name length\n"
                or snapshot() != hashes):
            raise ValueError("unpublished record did not fail closed")
        return "rejected unpublished marker"
    visible = stage in ("segment publish", "segment sync", "ack")
    effect = op if visible else None
    state = {"bury":"buried", "release":"delayed", "delete":None}.get(effect,"ready")
    if op == "kick" and not visible:
        state = "delayed"
    pri = {"bury":9, "release":8}.get(effect,1)
    with start(reader, exe, folder) as sock, sock.makefile("rb") as stream:
        for i, payload, status, priority in [(1, BODY, state, pri),
                                             (2, b"b", "ready" if effect == "put" else None, 2)]:
            found = f"FOUND {i} {len(payload)}\r\n".encode()+payload
            request(sock, stream, f"peek {i}".encode(), found if status else b"NOT_FOUND")
            if not status:
                continue
            reply = request(sock, stream, f"stats-job {i}".encode())
            stats = dict(line.split(": ",1) for line in reply.decode().splitlines() if ": " in line)
            if (stats["state"] != status or int(stats["pri"]) != priority or
                    (status == "delayed" and not 3500 <= int(stats["time-left"]) <= 3600)):
                raise ValueError((reader, op, stage, i, stats))
    if reader == "koven" and any(sha(folder/k) != v for k,v in hashes.items()):
        raise ValueError("replay altered an input segment")
    return "new" if visible else "prior"


def marker_collisions(root, reference, clean, paused):
    # A damaged but acknowledged record must not be silently discarded
    # even at the end of the last nonempty segment.
    def contents(folder):
        return {p.name: p.read_bytes() for p in folder.glob("binlog.*")}

    rows = {}
    for op in ACTIONS:
        directory = root/(op+"-resume")
        directory.mkdir()
        healthy = stop_writer(paused, directory/"writer", op, "resume")
        damaged = directory/"damaged"
        damaged.mkdir()
        copy = damaged/"writer"
        shutil.copytree(directory/"writer", copy)
        name, offset = ("binlog.2", 4) if op == "put" else ("binlog.1", 4012)
        with (copy/name).open("r+b") as segment:
            segment.seek(offset)
            segment.write(b"\xff")
        pending = directory/"pending"
        if contents(pending) != contents(copy):
            raise ValueError(("damaged acknowledgement differs from pending record", op))
        broken = {p.name: sha(p) for p in copy.glob("binlog.*")}
        rows[op] = dict(segment=name, offset=offset, acknowledged=healthy, corrupted=broken,
                        pending={p.name: sha(p) for p in pending.glob("binlog.*")})
        for side, exe in (("koven", clean), ("reference", reference)):
            rows[op][side] = dict(healthy=verify(side, exe, directory, healthy, op, "ack"),
                                  corrupted=verify(side, exe, damaged, broken, op, "segment write"))
        print(op, "acknowledged record with one damaged byte equals pending image", flush=True)
    return rows


def compare(root, reference, clean, paused):
    rows = {}
    for op in ACTIONS:
        stages = STAGES[2:] if op == "delete" else STAGES
        for stop in (*stages, "ack"):
            key = op+"-"+stop.replace(" ","-")
            directory = root/key
            directory.mkdir()
            image = stop_writer(clean if stop == "ack" else paused, directory/"writer", op, stop)
            readers = {side:verify(side, exe, directory, image, op, stop)
                       for side, exe in (("koven", clean), ("reference", reference))}
            rows[key] = dict(segments=image, readers=readers, acknowledged=stop == "ack")
            print(key, readers, flush=True)
    if len(rows) != 28:
        raise ValueError("incomplete crash matrix")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("compiler", "work", "out"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    compiler, work, out = args.compiler.resolve(), args.work.resolve(), args.out.resolve()
    source = V1/"network"
    upstream = work/"upstream/beanstalkd"
    reference = upstream/"beanstalkd"
    legacy = work/"extended/legacy-bin/real-1.4.6"
    if subprocess.check_output(["git","rev-parse","HEAD"], cwd=upstream, text=True).strip() != REVISION:
        raise ValueError("unexpected beanstalkd revision")
    out.mkdir(parents=True)

    def identity():
        drivers = [Path(__file__), Path(__file__).with_name("probe.py"),
                   *(V1/file for file in ("wal_replay.py", "queue_persistence.py", "queue_cases.py",
                                          "network_checks.py", "services.py"))]
        return dict(compiler=sha(compiler), source=sources(source), reference=sha(reference),
                    legacy=sha(legacy), drivers={d.name: sha(d) for d in drivers})

    before = identity()
    clean, paused = out/"server", out/"paused"
    instrument(source, out/"probe")
    for project, exe in ((source, clean), (out/"probe", paused)):
        subprocess.run([compiler, "build", "--project", project/"project.toml",
                        "--entry", "server.run", "-o", exe], cwd=out, check=True)
    binaries = {p.name: sha(p) for p in (clean, paused)}
    if len({*binaries.values(), before["reference"], before["legacy"]}) != 4:
        raise ValueError("expected four distinct binaries")
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        root = Path(tmp)
        results = compare(root, reference, clean, paused)
        collisions = marker_collisions(root, reference, clean, paused)
        restart = root/"restart"
        restart.mkdir()
        cross = recovery(restart, work, clean, True)
    if identity() != before or binaries != {p.name: sha(p) for p in (clean, paused)}:
        raise ValueError("replay inputs changed")
    report = dict(inputs=before, binaries=binaries, revision=REVISION, crashes=results, cross=cross,
                  marker_collisions=collisions)
    write_json_atomic(out/"receipt.json", report)
    print("28 process interruptions, 5 marker collisions and 6 cross-restarts (v5/v7) verified")


if __name__ == "__main__":
    main()
