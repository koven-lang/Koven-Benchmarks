"""Recovery checks for short WAL records before and after prefix collection."""
import shutil
import subprocess

from probe import sha
from queue_persistence import request, start


def snapshot(folder):
    return {p.name: sha(p) for p in sorted(folder.glob("binlog.*"))}


def reject(service, folder, reason):
    before = snapshot(folder)
    run = subprocess.run([service, "jobs", "--serve", "65535", "--wal", folder, "4096"],
                         cwd=folder, capture_output=True, timeout=5)
    if (run.returncode != 1 or run.stdout or run.stderr != f"queue log: {reason}\n".encode()
            or snapshot(folder) != before):
        raise ValueError(("unsafe WAL recovery", folder.name, run.returncode, run.stderr[:120]))
    return dict(reason=reason, segments=before)


def put(sock, stream, i, n, ttr=60):
    request(sock, stream, f"put {i} 0 {ttr} {n}\r\n".encode()+b"x"*n, f"INSERTED {i}".encode())


def short_updates(root, engines):
    # A one-byte id change must not silently delete a different live job.
    # Job 2 has a different body size; job 3 differs from job 1 in TTR.
    rows = {}
    for writer, exe in engines.items():
        folder = root/("short-" + writer)
        folder.mkdir()
        with start(writer, exe, folder) as sock, sock.makefile("rb") as stream:
            put(sock, stream, 1, 1)
            put(sock, stream, 2, 3)
            put(sock, stream, 3, 1, 41)
            request(sock, stream, b"delete 1", b"DELETED")
        raw = (folder/"binlog.1").read_bytes()
        version, width, size = (5, 8, 85) if writer == "legacy" else (7, 4, 84)
        pos = 4 + 3*(size+len(b"default")+2) + 5 + width
        if (int.from_bytes(raw[:4], "little") != version or raw[pos-width:pos] != bytes(width)
                or int.from_bytes(raw[pos:pos+8], "little") != 1 or raw[pos+76] != 0
                or int.from_bytes(raw[pos+32:pos+36], "little") != 3):
            raise ValueError(("unexpected delete layout", writer))
        # Verify the unmodified image with each reader, independently.
        for reader in ("koven", "reference"):
            dest = root/f"healthy-{writer}-{reader}"
            shutil.copytree(folder, dest)
            with start(reader, engines[reader], dest) as sock, sock.makefile("rb") as stream:
                request(sock, stream, b"peek 1", b"NOT_FOUND")
                request(sock, stream, b"peek 2", b"FOUND 2 3\r\nxxx")
                request(sock, stream, b"peek 3", b"FOUND 3 1\r\nx")
        cases = (("other-body", 0, 2), ("other-ttr", 0, 3), ("unknown", 0, 4),
                 ("length", 32, 4), ("creation", 42 if version == 5 else 43, None))
        for case, offset, value in cases:
            damaged = bytearray(raw)
            if value is None:
                damaged[pos+offset] ^= 1
            else:
                damaged[pos+offset] = value
            key = f"{writer}-{case}"
            dest = root/key
            dest.mkdir()
            (dest/"binlog.1").write_bytes(damaged)
            reason = "orphan update" if case == "unknown" else "inconsistent update"
            rows[key] = reject(engines["koven"], dest, reason)
        # After applying the first deletion, a second one for that
        # same id cannot be explained by collection of an older prefix.
        duplicate = root/f"duplicate-{writer}"
        duplicate.mkdir()
        start_at = pos - width
        end = start_at + size
        (duplicate/"binlog.1").write_bytes(raw[:end]+raw[start_at:end]+raw[end+size:])
        rows[duplicate.name] = reject(engines["koven"], duplicate, "orphan update")
    gap = root/"missing-middle"
    gap.mkdir()
    with start("koven", engines["koven"], gap) as sock, sock.makefile("rb") as stream:
        for i in range(1, 4):
            put(sock, stream, i, 2800)
    # The second file contained an acknowledged job. Losing it must not
    # be mistaken for collection of an unreferenced prefix.
    (gap/"binlog.2").unlink()
    rows[gap.name] = reject(engines["koven"], gap, "missing segment")
    if len(rows) != 19:
        raise ValueError("incomplete rejection matrix")
    return rows


def migration(root, engines):
    # The v7 writer compacts job 1 into segment 3. The intervening bury
    # record must be skipped, not treated as an impossible orphan.
    source = root/"migrated"
    source.mkdir()
    with start("reference", engines["reference"], source) as sock, sock.makefile("rb") as stream:
        for i, n in enumerate((1, 3000, 3000, 1, 3000), 1):
            put(sock, stream, i, n)
            if i == 4:
                request(sock, stream, b"reserve", b"RESERVED 1 1\r\nx")
                request(sock, stream, b"bury 1 5", b"BURIED")
        for i in (2, 3, 5):
            request(sock, stream, f"delete {i}".encode(), b"DELETED")
        request(sock, stream, b"peek-buried", b"FOUND 1 1\r\nx")
    if (source/"binlog.1").exists():
        raise ValueError("writer did not collect segment 1")
    short = (source/"binlog.2").read_bytes()[3191:]
    if short[:12] != bytes(4) + (1).to_bytes(8, "little") or short[80] != 3:
        raise ValueError("expected orphaned bury before migration")
    return source


def retired(root, engines, writer):
    # A live task in the second segment allows upstream to collect the
    # first segment while retaining its obsolete short records.
    source = root/("retired-" + writer)
    source.mkdir()
    with start(writer, engines[writer], source) as sock, sock.makefile("rb") as stream:
        put(sock, stream, 1, 3000)
        put(sock, stream, 2, 1200, 41)
        request(sock, stream, b"delete 1", b"DELETED")
        request(sock, stream, b"peek 2", b"FOUND 2 1200\r\n"+b"x"*1200)
    if (source/"binlog.1").exists():
        raise ValueError(("writer did not retire segment 1", writer))
    raw = (source/"binlog.2").read_bytes()
    width, size = (8, 85) if writer == "legacy" else (4, 84)
    start_at = 4 + size + len(b"default") + 1202
    if raw[start_at:start_at+width+8] != bytes(width)+(1).to_bytes(8, "little") or raw[start_at+width+76]:
        raise ValueError("expected orphaned delete")
    return source


def collected_prefix(root, engines):
    rows = {}
    for writer in ("legacy", "reference", "migrated"):
        src = migration(root, engines) if writer == "migrated" else retired(root, engines, writer)
        prior = snapshot(src)
        rows[writer] = prior
        for reader in ("reference", "koven"):
            folder = root/f"suffix-{writer}-{reader}"
            shutil.copytree(src, folder)
            if snapshot(folder) != prior:
                raise ValueError("changed migration source")
            # After collection the only payload left is 1200 bytes.
            # The deleted 3000-byte job cannot block a lower restart limit.
            limit = None if writer == "migrated" else 1500
            with start(reader, engines[reader], folder, limit=limit) as sock, sock.makefile("rb") as stream:
                if writer == "migrated":
                    request(sock, stream, b"peek-buried", b"FOUND 1 1\r\nx")
                    request(sock, stream, b"peek-ready", b"FOUND 4 1\r\nx")
                    for i in (2, 3, 5):
                        request(sock, stream, f"peek {i}".encode(), b"NOT_FOUND")
                else:
                    request(sock, stream, b"peek 1", b"NOT_FOUND")
                    request(sock, stream, b"peek 2", b"FOUND 2 1200\r\n"+b"x"*1200)
            if reader == "koven" and any(sha(folder/k) != digest for k, digest in prior.items()):
                raise ValueError("Koven altered a retained segment")
    return rows
