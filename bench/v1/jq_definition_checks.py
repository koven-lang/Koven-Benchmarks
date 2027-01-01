"""Compare sequential definitions with jq, separately pin Koven's nested limits."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from jq_program_name import digest, run


def module_cases(work):
    # Metadata lists the first appearance of each name/arity. Execution
    # still sees later bindings, and earlier closures keep their own scope.
    (work / 'shadow.jq').write_text(
        'def z: 8; def a: z; def z: 4; def z($v): $v+a; def _b: 3; def z(g): g+z;')
    yield 'signatures', ['-L.', '-nc', '"shadow" | modulemeta | .defs'], '["z/0","a/0","z/1","_b/0"]'
    yield 'reuse', ['-L.', '-nc', 'import "shadow" as m; [m::z,m::a,m::z(2)]'], '[4,8,6]'
    # Count the final key definition as well as the numbered fillers.
    for depth, total in [(d, n) for d in (1, 4, 8) for n in (254, 255, 256, 257)] + [(5, 1001)]:
        for i in range(depth):
            head = '' if i == 0 else f'include "part{i-1}";\n'
            value = '1' if i == 0 else f'key{i-1} + 1'
            body = ''.join(f'def fn{i}_{j}: {j};\n' for j in range(total-1))
            (work / f'part{i}.jq').write_text(f'{head}#\n{body}def key{i}: {value};\n')
        yield f'module-{depth}x{total}', ['-L.', '-nc', f'include "part{depth-1}"; key{depth-1}'], str(depth)


def prefix(n):
    return ''.join(f'def fn{j}: {j};\n' for j in range(n))


def filters():
    for size in (255, 256, 257):
        yield f'inline-{size}', prefix(size)+f'[fn0,fn{size-1}]', f'[0,{size-1}]'
    defs = prefix(600)
    yield 'capture', 'def x: 3; def y: x; '+defs+'def x: 7; [x,y]', '[7,3]'
    yield 'overload', 'def x($v): $v; '+defs+'def x: 7; [x(5),x]', '[5,7]'
    yield 'filter', 'def f(g;$x): [g,$x]; '+defs+'f(3;4)', '[3,4]'
    yield 'outer', 'def f($x): '+defs+'def g: $x; g; f(9)', '9'
    yield 'restore', 'def f: 8; [('+defs+'def f: 4; f), f]', '[4,8]'
    yield 'self', defs+'def f: if . == 0 then . else . - 1 | f end; 4 | f', '0'
    yield 'paths', '[1]|paths('+defs+'true)', '[0]'
    yield 'combinations', '[[1]]|combinations('+defs+'1)', '[[1]]'
    yield 'sub', '"a"|sub("a";'+defs+'"b")', '"b"'
    yield 'key', '{} as {('+defs+'"missing"): $v} | $v', 'null'
    # The first colon cannot start a function name, with or without parameters.
    for position, head in (('first', ''), ('second', 'def f:1; '), ('late', defs)):
        for form, text in (('bare', 'def :: : 4; '), ('parameter', 'def ::($x): $x; ')):
            yield position+'-'+form, head + text + ('f' if position == 'second' else '1'), None
    # Each invalid reference must still point to the token on the right line.
    for label, text in (
            ('value-leak', 'def a($x): $x;\ndef b: $x; b'),
            ('filter-leak', 'def a(g): g;\ndef b: g; b'),
            ('forward', 'def a: missing;\ndef missing: 1; a'),
            ('tail', 'def a: 1;\ndef b: a; bad'),
            ('missing-expression', 'def only: 1;')):
        yield label, defs + text, None


def check(ref, app, report):
    identities = [digest(path) for path in (ref, app)]
    if identities[0] == identities[1]:
        raise ValueError('expected distinct binaries')
    rows = []
    with TemporaryDirectory(dir=report.parent) as work:
        root = Path(work)
        def compare(label, args, expected):
            a, b = [run(exe, 'jq', root, args) for exe in (ref, app)]
            if expected is None:
                valid = a[0] == 3 and not a[1] and b'jq: 1 compile error' in a[2]
            else:
                valid = a == (0, (expected+'\n').encode(), b'')
            if not valid:
                raise ValueError((label, a))
            if a != b:
                print(label, a, b)
            rows.append(dict(label=label, codes=[a[0], b[0]], exact=a==b,
                             stderr=[sha256(row[2]).hexdigest() for row in (a,b)]))
        for label, args, expected in module_cases(root):
            compare(label, args, expected)
        for label, expr, expected in filters():
            compare(label, ['-nc',expr], expected)
        # Independent implementation bounds: jq itself permits deeper nesting.
        limits = []
        for n in (255, 256, 257):
            for name, expr in (('parens', '('*n+'1'+')'*n),
                               ('bodies', 'def x: '*n+'1'+'; 1'*n)):
                want = (0, b'1\n', b'') if n == 255 else (
                    3, b'', b'jq: error: Too many nested expressions\njq: 1 compile error\n')
                result = run(app, 'jq', root, ['-nc',expr])
                if result != want:
                    raise ValueError(('changed nesting limit', name, n, result))
                limits.append(dict(kind=name, depth=n, status=result[0]))
    if len(rows) != 39 or len(set(row['label'] for row in rows)) != len(rows):
        raise ValueError('unexpected definition inventory')
    report.write_text(json.dumps(dict(binaries=identities, rows=rows, limits=limits), indent=2)+'\n')
    print('definitions', sum(r['exact'] for r in rows), '/', len(rows), 'local nesting checks', len(limits))
    return int(not all(r['exact'] for r in rows))


if __name__ == '__main__':
    sys.exit(check(*(Path(arg).resolve() for arg in sys.argv[1:])))
