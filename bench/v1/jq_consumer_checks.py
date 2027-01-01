"""Check stopping a producer through an outer filter against native jq."""
import json
from pathlib import Path
import sys

from jq_program_name import digest, run


def cases():
    # A second parameter or replay of a left substitution can consume
    # another record. Observe the unread suffix, including on path errors.
    sources = [
        ('def f($a;$b): $b; ', 'f(1,2;input)'),
        ('def f($a;$b): .[$b]; ', 'f(1,2;input)'),
        ('', r'"\(inputs)"'),
        ('', r'"\(input)\(1,2)"'),
    ]
    for op in (
        'first({a: @})', 'limit(1; {a: @})', 'nth(0; @ | .)', 'isempty(@ | .)',
        'any(@; true)', 'all(@; false)', 'first(path(@))', 'path(first(@))',
        'first({a:@} | .a)', 'first(@ | .)', 'first(@)', 'nth(0; @)', 'isempty(@)',
        'first(while(. < 2; @))', 'first((@ | tostring))', 'first((@ | .) // .)',
        'IN(1; @)', 'first({a:(@ // 0)})', '[0] | map_values(@)', '[0] | .[] |= @',
    ):
        for prefix, source in sources:
            expr = prefix + '(' + op.replace('@', source) + ')'
            yield expr + ', [inputs]', b'1\n2\n3\n4\n5\n'
            # With two inputs an extra read also changes the exit code.
            yield expr + ', input', b'1\n2\n'
    # A nested last must not re-enter the interpreter for every level.
    for size in (110, 115, 120, 124, 125, 126, 127):
        for start, end in ((r'"\(last(', '))"'), ('last(', ')'), ('last([', '][])')):
            yield start*size + '.' + end*size, b''
    for body in ('nth(0;f($x-1))', 'isempty(f($x-1))',
                 'any(f($x-1);true)', 'all(f($x-1);false)'):
        yield 'def f($x): if $x==0 then 0 else ' + body + ' end; f(224)', b''
    for expr in (
        'isempty(while(. < 2; input))', 'nth(0,1;inputs)', 'nth(0;repeat(input))',
        'first(path(.[inputs] | .a))', 'path(first(.[input] , .[input]))',
        'first({(inputs|tostring): input})', 'first({a: inputs, b: input})',
        'any(inputs; . == 1, error("tail"))', 'all(inputs; . != 1, error("tail"))',
        'any(inputs; input>1)', 'all(inputs; input>1)', '[10,20] | map_values(input,input)',
        '[inputs], [inputs], [input_filename,input_line_number]',
    ):
        yield '(' + expr + '), [inputs]', b'1\n2\n3\n4\n5\n'


def check(ref, app, report):
    binaries = [digest(exe) for exe in (ref, app)]
    if binaries[0] == binaries[1]:
        raise ValueError('expected distinct binaries')
    rows = []
    for expr, data in cases():
        for flags in (['-nc'], ['-nce', '--raw-output0']):
            args = [*flags, expr]
            a, b = [run(exe, 'jq', report.parent, args, data) for exe in (ref, app)]
            if a[0] not in (0, 1, 5) or bool(a[2]) != (a[0] == 5):
                raise ValueError(('reference', args, a))
            if a != b:
                print(args, a, b)
            rows.append(dict(args=args, stdin=data.decode(), exact=a == b, codes=[a[0], b[0]],
                             stdout=[r[1].hex() for r in (a, b)],
                             stderr=[r[2].decode() for r in (a, b)]))
    if len(rows) != 396 or len({tuple(r['args']) for r in rows}) != 396:
        raise ValueError('incomplete consumer checks')
    if binaries != [digest(exe) for exe in (ref, app)]:
        raise ValueError('changed binary')
    report.write_text(json.dumps(dict(binaries=binaries, cases=rows), indent=2)+'\n')
    print('jq consumers', sum(r['exact'] for r in rows), '/', len(rows))
    return int(not all(r['exact'] for r in rows))


if __name__ == '__main__':
    sys.exit(check(*(Path(x).resolve() for x in sys.argv[1:])))
