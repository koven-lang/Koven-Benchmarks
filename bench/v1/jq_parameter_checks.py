"""Compare lexical filters and captured $parameters against native jq."""
import json
from pathlib import Path
import sys

from jq_program_name import digest, run


def cases():
    # A value parameter captures the entry value, but its bare filter
    # still evaluates on the current dot and in its caller's scope.
    yield 'def f($s): [s,$s]; f(input), [inputs]', '[2,1]\n[3,4,5]'
    yield 'def f($s): 5 | [s,$s]; f(.)', '[5,null]'
    yield 'def f($s): [s,$s]; f(1,2)', '[1,2,1]\n[1,2,2]'
    yield 'def f($s): [s,$s]; f(false,null)', '[false,null,false]\n[false,null,null]'
    yield 'def f($s): first(s); f(1,2)', '1\n1'
    yield 'def f($s): [$s,$s]; f(input), [inputs]', '[1,1]\n[2,3,4,5]'
    yield 'def f($s): [s,$s]; 9 as $z | f($z)', '[9,9]'
    yield 'def f($s): 3 as $z | [s,$s]; 9 as $z | f($z)', '[9,9]'
    yield 'def f($s): 4 as $s | [s,$s]; f(9)', '[9,4]'
    yield 'def f($s;$t): [s,$s,t,$t]; f(input;input), [inputs]', '[3,1,4,2]\n[5]'
    yield 'def f(g;$s): [g,s,$s]; f(input;input), [inputs]', '[2,3,1]\n[4,5]'
    yield 'def f($s;g): [g,s,$s]; f(input;input), [inputs]', '[2,3,1]\n[4,5]'
    yield 'def f($s): [s,$s]; first(f(inputs)), [inputs]', '[2,3,4,5,1]\n[]'
    yield 'def f($s): s; first(f(input)), [inputs]', '2\n[3,4,5]'
    yield 'def f($s): try s catch .; f(input), [inputs]', '2\n[3,4,5]'
    # Nested definitions capture the nearest parameter. Returning from
    # the call must restore any builtin or outer definition it shadows.
    yield 'def wrapper($x): def inner: x; [inner,$x]; wrapper(input), [inputs]', '[2,1]\n[3,4,5]'
    yield 'def wrapper($x): def inner($x): x; [inner(input),$x]; wrapper(input), [inputs]', '[3,1]\n[4,5]'
    yield 'def foo($a): def bar($b): [a,b,$a,$b]; bar(input); foo(input), [inputs]', '[3,4,1,2]\n[5]'
    yield 'def x: 7; def f($x): [x,$x]; f(3), x', '[3,3]\n7'
    yield 'def f($input): input; f("text"), [inputs]', '"text"\n[1,2,3,4,5]'
    yield 'def f($type): type; f("hello"), type', '"hello"\n"null"'
    yield 'def f($inputs): first(inputs); f(1), [inputs]', '1\n[1,2,3,4,5]'
    yield 'def f($x): def g(a): a; g(x); f(input), [inputs]', '2\n[3,4,5]'
    yield 'def format($s): s; format("text")', '"text"'


def check(ref, app, report):
    binaries = [digest(exe) for exe in (ref, app)]
    if binaries[0] == binaries[1]:
        raise ValueError('expected distinct binaries')
    data = b'1\n2\n3\n4\n5\n'
    rows = []
    for expr, expected in cases():
        for flags in (['-nc'], ['-nce', '--raw-output0']):
            args = [*flags, expr]
            a, b = [run(exe, 'jq', report.parent, args, data) for exe in (ref, app)]
            if a[0] or a[2] or (len(flags) == 1 and a[1] != (expected+'\n').encode()):
                raise ValueError(('unexpected reference', args, a))
            if a != b:
                print(args, a, b)
            rows.append(dict(args=args, exact=a == b, codes=[a[0], b[0]],
                             stdout=[r[1].hex() for r in (a, b)],
                             stderr=[r[2].decode() for r in (a, b)]))
    if len(rows) != 48 or len({tuple(r['args']) for r in rows}) != 48:
        raise ValueError('incomplete lexical parameter checks')
    if binaries != [digest(exe) for exe in (ref, app)]:
        raise ValueError('changed binary')
    report.write_text(json.dumps(dict(binaries=binaries, stdin=data.decode(), cases=rows), indent=2)+'\n')
    print('jq lexical parameters', sum(r['exact'] for r in rows), '/', len(rows))
    return int(not all(r['exact'] for r in rows))


if __name__ == '__main__':
    sys.exit(check(*(Path(x).resolve() for x in sys.argv[1:])))
