"""Compare bbolt info on sparse snapshots and guard local metadata checks."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import struct
import subprocess
import tempfile

from bolt_transactions import execute


def reseal(data, at, field, value):
    out = bytearray(data)
    struct.pack_into('<Q', out, at + field, value)
    # Keep the checksum valid, so the newest transaction must still be checked.
    h = 0xcbf29ce484222325
    for byte in out[at + 16:at + 72]:
        h = (h ^ byte) * 0x100000001b3 & 0xffffffffffffffff
    struct.pack_into('<Q', out, at + 72, h)
    return out


def verify(root, size, programs):
    subprocess.run([programs.create, str(size), 'snapshot'], cwd=root, check=True, timeout=10)
    data = (root / 'snapshot.db').read_bytes()
    db = root / 'info.db'
    rows = []

    def check(label, image, length, valid):
        with db.open('wb') as f:
            f.write(image)
            f.truncate(length)
        args = ['info', db.name]
        expected = (1, b'', b'invalid value\n')
        if valid:
            expected = execute(programs.reference, root, args)
            if expected != (0, f'Page Size: {size}\n'.encode(), b''):
                raise ValueError((label, expected))
        before = db.stat()
        actual = execute(programs.candidate, root, args)
        after = db.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError(('input changed', label))
        rows.append(dict(label=label, size=size, length=length, match=actual == expected,
                         exit=actual[0], stderr=repr(actual[2][:120])))

    large = (64 << 20) + 1
    check('sparse', data, large, True)
    # The committed extent itself must cross the old cap. Extra padding
    # alone cannot distinguish a real length check from a clamped one.
    pages = large // size + 1
    check('at-end', reseal(data, size, 56, pages), pages * size, True)
    # Losing the newer commit is recoverable only when its checksum
    # fails. A valid checksum with an out-of-bounds root must still fail.
    earlier = bytearray(data)
    earlier[size + 72] ^= 1
    check('first-only', earlier, large, True)
    broken = bytearray(data)
    broken[24:28] = b'\xff' * 4
    if size == 4096:
        check('second-only', broken, large, True)
    broken[size + 72] ^= 1
    check('neither', broken, large, False)
    if struct.unpack_from('<Q', data, size + 64)[0] <= struct.unpack_from('<Q', data, 64)[0]:
        raise ValueError('expected the latest commit on page 1')
    limit = struct.unpack_from('<Q', data, size + 56)[0]
    check('truncated', data, size * limit - 1, False)
    check('root', reseal(data, size, 32, limit), large, False)
    check('freelist', reseal(data, size, 48, 1), large, False)
    check('high-water', reseal(data, size, 56, large // size + 1), large, False)
    newer = reseal(data, 0, 64, struct.unpack_from('<Q', data, size + 64)[0] + 1)
    check('newer-first-root', reseal(newer, 0, 32, 1), large, False)
    # macOS duplicates a pre-positioned descriptor. The physical file
    # length includes the discarded prefix, so it cannot justify the root.
    with db.open('wb') as f:
        f.write(bytes(size * limit))
        f.write(data[:2 * size])
    (root / 'fds').symlink_to('/dev/fd')
    (root / 'link').symlink_to('/dev/fd/0')
    for path in ('/dev/fd/0', 'fds/0', 'link'):
        with db.open('rb') as src:
            src.seek(size * limit)
            proc = subprocess.run([programs.candidate, 'info', path], cwd=root,
                                  stdin=src, capture_output=True, timeout=10)
        ok = (proc.returncode, proc.stdout, proc.stderr) == (1, b'', b'invalid value\n')
        rows.append(dict(label=path, size=size, match=ok, exit=proc.returncode))
    return rows


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('candidate', 'reference', 'create'):
        parser.add_argument(name, type=lambda p: Path(p).resolve(strict=True))
    programs = parser.parse_args()
    checks = []
    for width in (4096, 3000):
        with tempfile.TemporaryDirectory() as root:
            checks.extend(verify(Path(root), width, programs))
    print(json.dumps(dict(programs={k: sha256(p.read_bytes()).hexdigest() for k, p in vars(programs).items()},
                          passed=sum(r['match'] for r in checks), total=len(checks), rows=checks), indent=2))
    raise SystemExit(int(any(not r['match'] for r in checks)))
