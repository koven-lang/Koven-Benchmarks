"""Separate numeric equality from the host's choice of a representative."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from sort_numeric_checks import run


def samples():
    # Historical sbase rows with eight distinct spellings of numeric zero.
    yield 'sort/152', b'a?\na!\n!a\na\nz\nY\nb\x01\nb\n'
    yield 'sort/154', 'ß tab\nÉ 1\né 0\n😀 3\n中 2\n- 4\nβ .7\nΒ 10\n'.encode()
    for count in (2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 15, 16, 17, 24, 31, 32, 33, 39, 40, 41, 48, 64, 128, 512):
        rows = [f'0 value_{i:04d}\n'.encode() for i in range(count)]
        yield f'sequential/{count}', b''.join(rows)
        yield f'reversed/{count}', b''.join(reversed(rows))


def selected(executable, data, lines):
    code, out, err = run(executable, ['-nu'], data)
    if code or err or out not in lines:
        raise ValueError(('expected one input line', code, out, err))
    return lines.index(out)


def mixed_inputs():
    yield "two-blocks", [b"0 a", b"0 b", b"0 c", b"0 d", b"1 e", b"1 f", b"1 g", b"1 h"]
    for n in (7, 8, 9, 16, 31, 40, 41, 128, 512):
        for pattern, keys in (("alternating", [i % 2 for i in range(n)]),
                              ("blocks", [i * 3 // n - 1 for i in range(n)]),
                              ("scattered", [(i * 5 % 7) - 3 for i in range(n)])):
            # Different spellings have the same exact integral value.
            rows = [f"{k}{('', '.0', 'e0')[i % 3]} row_{i}".encode() for i, k in enumerate(keys)]
            yield f"{pattern}/{n}", rows
            yield f"{pattern}-reversed/{n}", rows[::-1]


def mixed(reference, candidate, probe):
    results = {}
    for label, rows in mixed_inputs():
        data = b"".join(row+b"\n" for row in rows)
        positions = {row: i for i, row in enumerate(rows)}
        keys = [float(row.split()[0]) for row in rows]
        if len(positions) != len(rows):
            raise ValueError(("duplicate row", label))
        for direction, flag in (("forward", "-nu"), ("reverse", "-nru")):
            ordered = sorted(set(keys), reverse=direction == "reverse")
            stable = [keys.index(key) for key in ordered]
            p = subprocess.run([probe, direction, *rows], capture_output=True, check=True, timeout=5)
            native = list(map(int, p.stdout.splitlines()))
            if p.stderr or any(i < 0 or i >= len(rows) for i in native) or [keys[i] for i in native] != ordered:
                raise ValueError(("invalid qsort result", label, direction, p))
            selected_rows = []
            for exe in (reference, candidate):
                code, out, err = run(exe, [flag], data)
                if code or err or not out.endswith(b"\n"):
                    raise ValueError((label, flag, code, out, err))
                selected_rows.append([positions[row] for row in out[:-1].split(b"\n")])
            ref, actual = selected_rows
            if ref != native or actual != stable:
                raise ValueError((label, flag, ref, native, actual, stable))
            results[label+"/"+direction] = dict(input=sha256(data).hexdigest(), flag=flag,
                                                 qsort=native, first=stable, reference=ref,
                                                 candidate=actual, exact=ref == actual)
    if len(results) != 110:
        raise ValueError("mixed-key inventory")
    return results


def check(original, candidate, probe, output):
    binaries = [original, candidate, probe]
    identities = [sha256(path.read_bytes()).hexdigest() for path in binaries]
    if len(set(identities)) != 3:
        raise ValueError('expected distinct programs')
    result = subprocess.run([probe], input=b'', capture_output=True, check=True, timeout=5)
    pairs = [tuple(map(int, line.split())) for line in result.stdout.splitlines()]
    if result.stderr or [n for n, _ in pairs] != list(range(2, 513)) or any(not 0 <= i < n for n, i in pairs):
        raise ValueError('incomplete qsort probe')
    positions = dict(pairs)
    cases = {}
    for name, data in samples():
        lines = data.splitlines(keepends=True)
        n = len(lines)
        if n != len(set(lines)) or name in cases:
            raise ValueError(('non-unique input', name))
        ref = selected(original, data, lines)
        actual = selected(candidate, data, lines)
        cases[name] = dict(input=sha256(data).hexdigest(), lines=n, qsort=positions[n],
                           reference=ref, candidate=actual, exact=ref == actual)
        if ref != positions[n] or actual not in (0, ref):
            raise ValueError(('unexplained representative', name, cases[name]))
    groups = mixed(original, candidate, probe)
    if len(cases) != 52 or identities != [sha256(path.read_bytes()).hexdigest() for path in binaries]:
        raise ValueError('inputs changed during replay')
    output.write_text(json.dumps(dict(programs=identities, cases=cases, mixed=groups), indent=2)+'\n')
    print('same representatives for mixed keys', sum(x['exact'] for x in groups.values()), '/', len(groups))
    print('same representative', sum(x['exact'] for x in cases.values()), '/', len(cases))


if __name__ == '__main__':
    check(*(Path(s).resolve() for s in sys.argv[1:]))
