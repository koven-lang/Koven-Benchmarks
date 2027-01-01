"""Run pinned bbolt writers and compare closed snapshots through two native CLIs."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import select
import signal
import struct
import subprocess
import tempfile


def interrupted(create, root, size, mode):
    # Keep the pipe open until the child reaches the requested transaction boundary.
    with subprocess.Popen([create, str(size), mode], cwd=root, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as proc:
        try:
            if not select.select([proc.stdout], [], [], 10)[0]:
                raise TimeoutError(mode)
            if proc.stdout.readline() != f'ready {mode}\n'.encode():
                raise ValueError(('wrong boundary', mode))
            proc.kill()
            if proc.wait(timeout=10) != -signal.SIGKILL:
                raise ValueError(('unexpected termination', mode, proc.returncode))
        finally:
            if proc.poll() is None:
                proc.kill()


def cases(db, size, old, txn=None):
    state = b'old' if old else b'new'
    yield ['info', db], f'Page Size: {size}\n'.encode()
    yield ['check', db], b'OK\n'
    yield ['buckets', db], b'records\n'
    yield ['keys', db, 'records'], (b'00ff\narchived\npayload\nstate\n' if old else b'payload\npending\nstate\n')
    yield ['get', db, 'records', 'state'], (state if txn is None else str(txn).encode()) + b'\n'
    yield ['get', db, 'records', 'payload', '--format=bytes'], state * 4096 + b'\n'
    yield ['get', db, 'records', 'pending'], b'Error: Error key not found' if old else b'new\n'
    yield ['get', db, 'records', '00FF', '--parse-format=hex'], b'binary\n' if old else b'Error: Error key not found'
    yield ['keys', db, 'records', 'archived'], b'value\n' if old else b'Error: bucket not found'
    yield ['get', db, 'records', 'archived', 'value'], b'visible\n' if old else b'Error: bucket not found'
    # Bucket-as-value and value-as-bucket are both misses, of different kinds.
    yield ['get', db, 'records', 'archived'], b'Error: Error key not found'
    yield ['keys', db, 'records', 'state'], b'Error: bucket not found'


def execute(app, root, args):
    result = subprocess.run([app, *args], cwd=root, capture_output=True, timeout=10)
    return result.returncode, result.stdout, result.stderr


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def generation_images(root, size):
    probeable = size >= 1024 and (size & (size - 1)) == 0
    roots = []
    for txn in range(2, 12):
        file = root / f'tx-{txn}.db'
        data = file.read_bytes()
        active = (txn % 2) * size
        previous = size - active
        ids = tuple(struct.unpack_from('<Q', data, off + 64)[0] for off in (active, previous))
        if ids != (txn, txn - 1):
            raise ValueError(('unexpected meta pair', file, ids))
        roots.append(struct.unpack_from('<Q', data, active + 32)[0])
        if txn >= 9:
            yield file.name, txn
        if txn < 10:
            continue

        # Between data sync and meta publication only the new data pages
        # are present. A partial publication also leaves the old checksum.
        old = (root / f'tx-{txn-1}.db').read_bytes()
        if data[previous:previous+size] != old[previous:previous+size] or data[2*size:] == old[2*size:]:
            raise ValueError(('commit did not replace only one meta and change data', file))
        for label, cut in [('unpublished', 0), ('partial', 72)]:
            # When page 0 is invalid the upstream reader probes only powers
            # of two from 1 KiB. Custom sizes need an intact first meta.
            if cut and not active and not probeable:
                continue
            image = root / f'{label}-{txn}.db'
            image.write_bytes(data[:active+cut] + old[active+cut:active+size] + data[active+size:])
            yield image.name, txn - 1

    if not set(roots[:-2]).intersection(roots[-2:]):
        raise ValueError(('no late root page reuse', roots))

    if probeable:
        # The latest commit is on page 1. An invalid page-0 size must
        # not overflow the reader before it can probe the second page.
        damaged = bytearray(data)
        damaged[24:28] = b'\xff' * 4
        file = root / 'invalid-first-size.db'
        file.write_bytes(damaged)
        yield file.name, 11


def verify(root, size, programs):
    if programs.generations:
        subprocess.run([programs.create, str(size), 'generations'], cwd=root, check=True, timeout=10)
        images = {db: (txn % 2 == 0, txn) for db, txn in generation_images(root, size)}
        expected_count = 8 if size in (4096, 16384) else 6
        inputs = {p.name: digest(p) for p in root.iterdir()}
    else:
        subprocess.run([programs.create, str(size), 'snapshot'], cwd=root, check=True, timeout=10)
        for mode in ('before', 'after'):
            interrupted(programs.create, root, size, mode)
        images = {'old.db': (True, None), 'snapshot.db': (False, None),
                  'before.db': (True, None), 'after.db': (False, None)}
        expected_count = 4
        inputs = {name: digest(root / name) for name in images}
    rows = []
    for db, (old, txn) in images.items():
        for args, expected in cases(db, size, old, txn):
            ref = execute(programs.reference, root, args)
            if expected.startswith(b'Error:'):
                ok = ref[:2] == (1, b'') and ref[2].startswith(expected)
            else:
                ok = ref == (0, expected, b'')
            if not ok:
                raise ValueError(('unexpected restart state', args, ref[0], ref[1][:80], ref[2][:80]))
            candidate = execute(programs.candidate, root, args)
            row = dict(args=args, match=ref == candidate, exit=ref[0], stdout=sha256(ref[1]).hexdigest(),
                       stderr=sha256(ref[2]).hexdigest())
            if not row['match']:
                row.update(candidate_exit=candidate[0], error=repr(candidate[2][:100]),
                           output=sha256(candidate[1]).hexdigest())
            rows.append(row)
    total = 12 * expected_count
    if len(rows) != total or len({tuple(r['args']) for r in rows}) != total:
        raise ValueError('incomplete transaction matrix')
    if {p.name: digest(p) for p in root.iterdir()} != inputs:
        raise ValueError('reader modified the snapshots')
    return dict(size=size, inputs=inputs, passed=sum(r['match'] for r in rows), total=len(rows), rows=rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('candidate', 'reference', 'create'):
        parser.add_argument(name, type=lambda p: Path(p).resolve(strict=True))
    parser.add_argument('--generations', action='store_true',
                        help='read reused pages before and after simulated meta publication')
    programs = parser.parse_args()
    binaries = {k: v for k, v in vars(programs).items() if isinstance(v, Path)}
    hashes = {k: digest(v) for k, v in binaries.items()}
    if hashes['candidate'] == hashes['reference']:
        raise ValueError('candidate and reference must be different binaries')
    results = []
    sizes = (4096, 16384, 6144, 3000, 512, 256)
    for size in sizes:
        with tempfile.TemporaryDirectory() as root:
            results.append(verify(Path(root), size, programs))
    if hashes != {k: digest(v) for k, v in binaries.items()}:
        raise ValueError('transaction binaries changed during replay')
    print(json.dumps(dict(programs=hashes, results=results), indent=2))
    raise SystemExit(int(any(r['passed'] != r['total'] for r in results)))
