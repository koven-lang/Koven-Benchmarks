"""Compare source suspension at assignment, reduction and builtin boundaries."""
import json
from pathlib import Path
import sys

from jq_program_name import digest, run


def cases():
    # The second argument and the left substitution must restart only
    # when the corresponding consumer requests the next value.
    for prefix, source in (('def f($a;$b): $b; ', 'f(1,2;input)'),
                           ('', r'"\(input)\(1,2)"')):
        for wrapper in (
            'try (reduce @ as $x (0;error("stop"))) catch .',
            'try (reduce @ as $x (0;$x|error("stop"))) catch .',
            'label $s | reduce @ as $x (0; break $s)',
            'first(foreach 1 as $x (0; @))',
            'first(foreach @ as $x (0; $x))',
            'first(foreach 1 as $x (@;.))',
            'first(foreach 1 as $x (0; 1; @))',
            'first(@[0:1])', 'first([1,2]|index(@))',
            'first(1|tostring|split(@|tostring))',
            'first(1|tostring|test(@|tostring))',
            'first({a:1}|setpath(["a"];@))',
            'first(1|.=@)', 'first(.a=@)',
            'first(0|truncate_stream(@|[[.],1]))', 'first(fromstream(@|[[],.]))',
            'first(JOIN({};@;tostring))', 'first(JOIN({};@;tostring;.))',
            'first(JOIN({};1;tostring;@))', 'first(JOIN((@|{});1;tostring))',
            'try INDEX(@;error("e")) catch .', 'first(walk(@))',
            'first({a:1}|walk(@))', 'first([1]|pick(.[@]))',
        ):
            yield prefix + '(' + wrapper.replace('@', source) + '), input'
    for wrapper in (
        'first(until(. > 0; @))', 'nth(1;recurse(@))',
        'first([1,2][@:3])', 'first(1|indices(@))',
        'first(while(. < 1; @))', 'nth(1;while(. < 1; @))', 'first(recurse(@))',
        'try JOIN({};1;@) catch .', 'try JOIN({};1;@;.) catch .',
        'first(.a += @)', 'first(.a //= @)', 'first([1,2]|rindex(@))',
        'first([1,2]|nth(@))', 'first(pow(@;2))', 'first(pow(2;@))',
        'first(fma(2;@;1))', 'first([1,2]|bsearch(@))',
    ):
        yield 'def f($a;$b): $b; (' + wrapper.replace('@', 'f(1,2;input)') + '), input'
    for expr in (
        '(.[input] = input)', '(.[input] += input)', 'setpath([input];input)',
        'first(reduce (1,2) as $x ((input,input);.+$x))',
        'first(foreach (input,input) as $x (0; $x, input; .))',
        'first(foreach (1,2) as $x (0;input,input; .+1))',
        'first(while(. < 2; input)|.)', 'isempty(while(. < 2; input)|.)',
        'limit(2;recurse(input))', 'nth(1;recurse(input; .<3))',
        'first(path(.[input,input:]))',
        'first((input,input) as $v | {key: $v})',
    ):
        yield '(' + expr + '), [inputs]'

    # recurse emits its seed once. Only update results run the predicate.
    yield 'recurse(empty;true,true)'
    yield 'recurse(empty;false)'
    yield 'first(recurse(empty;input)),input'
    yield '1|recurse(select(.<3)|.+1;true,false)'
    yield '1|recurse(select(.<3)|.+1;true,true)'
    # A break or error in one replacement cancels the remaining paths.
    yield '[1]|(label $s|.[0,0:input]|=break $s),input'
    yield '[1]|(try (.[0,0:input]|=error("stop")) catch .),input'
    yield '[1,2]|(.[0,1]|= (input,input))'
    yield '[1,2,3]|(.[0,2]|=empty)'
    # A postfix ? skips one failed index. Parentheses protect the stream.
    yield '1|.[:0,input]?,input'
    yield '1|(.[:0,input])?,input'
    yield '[1]|.[:("bad",input)]?,input'
    yield '1|.[0,input]?,input'
    yield 'try (1|.[:error("stop")]?) catch .'
    # Nested ordering keys must not re-enter the native evaluator.
    yield 'def f: select(.>0)|[.-1]|sort_by(f); 100|f'
    yield '[.]|sort_by('*120+'.'+')|.[0]'*120

    # JOIN/2 returns one array per table. A bounded consumer can cancel
    # later tables, including their input reads and errors.
    yield 'first([1]|JOIN(({},input|{});tostring)),[inputs]'
    yield 'first([1]|JOIN(({},error("late"));tostring)),[inputs]'
    yield '[1]|JOIN(({"1":"a"},{"1":"b"});tostring)'
    yield '[]|JOIN(({},{});tostring)'
    yield '[1]|[JOIN(empty;tostring)]'
    yield '[1]|JOIN(({},error("late"));tostring)'
    # Longer forms keep emitting individual rows.
    yield 'first([1,2]|JOIN(({},input|{});.[];tostring)),[inputs]'
    yield 'first([1,2]|JOIN(({},input|{});.[];tostring;.[0])),[inputs]'


def check(ref, app, report):
    binaries = [digest(exe) for exe in (ref, app)]
    if binaries[0] == binaries[1]:
        raise ValueError('expected distinct binaries')
    rows = []
    data = b'1\n2\n'
    for expr in cases():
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
    if len(rows) != 202 or len({tuple(r['args']) for r in rows}) != 202:
        raise ValueError('incomplete demand checks')
    if binaries != [digest(exe) for exe in (ref, app)]:
        raise ValueError('changed binary')
    report.write_text(json.dumps(dict(binaries=binaries, cases=rows), indent=2)+'\n')
    print('jq demands', sum(r['exact'] for r in rows), '/', len(rows))
    return int(not all(r['exact'] for r in rows))


if __name__ == '__main__':
    sys.exit(check(*(Path(x).resolve() for x in sys.argv[1:])))
