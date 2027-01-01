"""Compare single and multi-page reads from closed sparse bbolt snapshots."""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile

from bolt_info_checks import reseal
from bolt_transactions import digest, execute


def verify(root, size, programs):
    subprocess.run([programs.create, str(size), 'snapshot'], cwd=root, check=True, timeout=10)
    seed = (root / 'snapshot.db').read_bytes()
    # Find the committed leaf from its bucket entry, independent of page width.
    start = struct.unpack_from('<Q', seed, size+32)[0] * size
    flags, delta, kn, vn = struct.unpack_from('<4I', seed, start+16)
    key = start+16+delta
    if not flags & 1 or seed[key:key+kn] != b'records' or vn != 16:
        raise ValueError('unexpected root')
    leaf = struct.unpack_from('<Q', seed, key+kn)[0]
    extra = struct.unpack_from('<I', seed, leaf*size+12)[0]
    if not extra:
        raise ValueError('expected overflow leaf')
    rows = []
    if size == 3000:
        # These diagnostics are Koven's existing CLI contract, independent
        # of the reference's page-size support and the --bytes-to adapter.
        width_error = b"page size is not a multiple of 16\n"
        conflict = ["page-item", "snapshot.db", str(leaf), "2", "--key-only", "--value-only"]
        original = digest(root / "old.db")
        for args, message in (
            (["dump", "snapshot.db", "999"], width_error),
            (["dump", "snapshot.db", "bad"], width_error),
            (["dump", "snapshot.db", "bad", "2"], width_error),
            (conflict + ["--format=bytes", "--bytes-to=old.db"], b"output exists\n"),
            (conflict, b"the --key-only or --value-only flag may be set, but not both\n"),
        ):
            got = execute(programs.candidate, root, args)
            rows.append(dict(size=size, args=args, match=got == (1, b"", message),
                             exit=got[0], stderr=repr(got[2]), source="diagnostic"))
        if digest(root / "old.db") != original:
            raise ValueError("existing destination changed")

    def check(name, data, length, cases, pos=0, payload=b'', valid=True):
        path = root / name
        with path.open('xb') as f:
            f.write(data)
            if payload:
                f.seek(pos)
                f.write(payload)
            f.truncate(length)
        path.chmod(0o400)
        before = digest(path)
        for cmd, *tail in cases:
            args = [cmd, name, *map(str, tail)]
            if valid:
                expected = execute(programs.reference, root, args)
                if expected[0] or not expected[1] or expected[2]:
                    raise ValueError((args, expected[0], expected[2]))
            else:
                expected = (1, b'', b'invalid value\n')
            actual = execute(programs.candidate, root, args)
            rows.append(dict(size=size, args=args, match=actual == expected,
                             exit=actual[0], stderr=repr(actual[2][:120])))
        if digest(path) != before:
            raise ValueError(('snapshot changed', name))

    def cases(id):
        return [('page', id), ('page', id, '--format-value=bytes'),
                ('page-item', id, 0, '--value-only', '--format=bytes'),
                ('page-item', id, 1, '--key-only'), ('page-item', id, 2)]

    large = (64 << 20) + 1
    queries = [('page', 0), ('page', 1), *cases(leaf)]
    if size % 16 == 0:
        queries += [('dump', 0), ('dump', 1), ('dump', leaf), ('dump', leaf+1)]
    check('padded.db', seed, large, queries)
    # A logical page spanning several physical pages begins beyond the old cap.
    # Update only the copy's bucket pointer, leaf ID and committed high water mark.
    remote = large//size + 1
    end = remote + extra + 1
    data = reseal(seed, size, 56, end)
    struct.pack_into('<Q', data, key+kn, remote)
    body = bytearray(seed[leaf*size:(leaf+extra+1)*size])
    struct.pack_into('<Q', body, 0, remote)
    # File order differs from output order. A requested overflow tail
    # may be inside a leaf already read, or a separate dump target.
    top = start//size
    queries = cases(remote) + [
        ('page', 0, 1), ('page', 1, '', 0, 1), ('page', top, leaf, 1, top),
        ('page', leaf, leaf+1, 0, leaf), ('page', remote, top, 0, remote, '--format-value=bytes'),
        ('page', remote+1, remote, top, remote+1),
    ]
    if size % 16 == 0:
        queries += [('dump', remote), ('dump', 1, 0, 1), ('dump', top, leaf, leaf+1, leaf),
                    ('dump', remote+1, remote, 1, remote+1)]
    check('remote.db', data, size*end, queries, size*remote, body)
    # Each explicit list must be validated before writing the first page.
    for arg, reason in [(end, b'page out of bounds\n'), ('x', b'expected an integer\n')]:
        args = ['page', 'remote.db', '1', str(arg)]
        actual = execute(programs.candidate, root, args)
        rows.append(dict(size=size, args=args, match=actual == (1, b'', reason),
                         exit=actual[0], stderr=repr(actual[2][:120]), source='diagnostic'))
    # This page would fit on its own. The two meta pages must count
    # towards the 64 MiB retained by a multi-page request.
    oversized = bytearray(data)
    struct.pack_into('<QHHI', oversized, 2*size, 2, 0, 0, (64 << 20)//size-1)
    check('budget.db', oversized, size*end, [('page', 1, 2)], valid=False)
    if size == 4096:
        # Page 4 contains an arbitrary binary value. Inside that value the
        # raw CLI can also interpret page 5 as a page extending past page 4.
        overlap = bytearray((root / 'old.db').read_bytes())
        if overlap[5*size:5*size+16] not in b'old'*6:
            raise ValueError('expected payload inside overflow leaf')
        struct.pack_into('<QHHI', overlap, 5*size, 5, 2, 0, 3)
        check('overlap.db', overlap, len(overlap), [
            ('check',), ('page', 4, 5), ('page', 5, 4), ('page', 5, 4, 8), ('dump', 5, 4),
        ])
        # Chains can extend again through the newly read tail. Count the
        # union, including both meta pages, exactly once at the budget limit.
        cap = (64 << 20)//size
        chain = reseal(data, 0, 56, end)
        struct.pack_into('<QHHI', chain, 2*size, 2, 2, 0, 3)
        struct.pack_into('<QHHI', chain, 3*size, 3, 2, 0, 4)
        struct.pack_into('<QHHI', chain, 7*size, 7, 2, 0, cap-8)
        check('chain.db', chain, size*end, [('page', 7, 3, 2, 7)])
        struct.pack_into('<I', chain, 7*size+12, cap-7)
        check('chain-over.db', chain, size*end, [('page', 7, 3, 2, 7)], valid=False)
    check('truncated.db', data, size*end-1, [('page', remote)], size*remote, body, False)
    check('overflow.db', reseal(data, size, 56, end-1), size*end,
          [('page', remote), ('page-item', remote, 0)], size*remote, body, False)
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
    if len(checks) != 68:
        raise ValueError("incomplete page inventory")
    print(json.dumps(dict(programs={k: digest(p) for k, p in vars(programs).items()},
                          passed=sum(r['match'] for r in checks), total=len(checks), rows=checks), indent=2))
    raise SystemExit(int(any(not r['match'] for r in checks)))
