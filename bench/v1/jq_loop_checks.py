"""Compare ordered outputs when a new list replaces the previous loop state."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from jq_program_name import digest, run


def cases():
    for n in (0, 1, 2, 3, 5):
        values = list(range(n))
        yield 'paths', 'combinations', [[0, 1]]*n
        yield 'repeat', 'combinations(2)', values
        yield 'scopes', 'def pair($x;$y): [$x,$y]; pair(.[];.[])', values
        yield 'filters', 'def twice(f): f|f; twice(. + 5)', n
        yield 'list', '[.[] | . + 1]', values
        yield 'fields', '{a:.[],b:.[]}', values
        # The leftmost substitution changes fastest in a product.
        yield 'single', r'"pre\(.[])post"', values
        yield 'double', r'"x\(.[])y\(.[])z"', values
        yield 'unequal', r'"\(.[])\(1,2)"', values
        yield 'triple', r'"\(.[])\(1,2)\(.[])"', values


def check(ref, app, report):
    binaries = [digest(exe) for exe in (ref, app)]
    if binaries[0] == binaries[1]:
        raise ValueError("expected distinct executables")
    rows = []
    with TemporaryDirectory() as work:
        for group, expr, values in cases():
            data = (json.dumps(values)+"\n").encode()
            a, b = [run(exe, 'jq', work, ['-c', expr], data) for exe in (ref, app)]
            if a[0] or a[2] or (values and not a[1]):
                raise ValueError(('unexpected reference', group, expr, a))
            rows.append(dict(group=group, expr=expr, values=values, match=a == b,
                             stdout=[v[1].decode() for v in (a, b)], status=[a[0], b[0]]))
    if len(rows) != 50 or len({(r['expr'], str(r['values'])) for r in rows}) != 50:
        raise ValueError("incomplete loop cases")
    if binaries != [digest(exe) for exe in (ref, app)]:
        raise ValueError("changed binary")
    report.write_text(json.dumps(dict(binaries=binaries, cases=rows), indent=2)+"\n")
    failures = [(r['group'], r['values']) for r in rows if not r['match']]
    print("jq loop results", len(rows)-len(failures), "/", len(rows), failures)
    return int(bool(failures))


if __name__ == '__main__':
    sys.exit(check(*(Path(x).resolve() for x in sys.argv[1:])))
