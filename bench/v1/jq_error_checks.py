"""Check jq input-local exceptions, output prefixes and -e across records."""
import json
from pathlib import Path
import sys

from jq_program_name import digest, run


def cases():
    yield 'error("x")', b'1\n2\n', 5
    yield 'error', b'null\nfalse\n{"a":1}\n"x\\u0000z"\n', 5
    yield '.,error("x"),42', b'1\n2\n', 5
    yield 'try (.,error("x")) catch .', b'1\n2\n', 0
    yield 'try error("x") catch empty', b'1\n2\n', 4
    yield '(try . catch 0) | error("outside")', b'1\n2\n', 5
    yield 'error("first")', b'1\ninvalid\n2\n', 5
    yield 'error("unused")', b'', 4
    yield '(.,error("x")) | .', b'1\n2\n', 5
    yield 'try ((.,error("x")) | .) catch .', b'1\n2\n', 0
    yield '(1,2,error("x")) | error("outer")', b'1\n2\n', 5
    yield '(.,error("x")) | input', b'1\n2\n', 5
    yield 'last(1,error("x"))', b'1\n2\n', 5
    yield 'reduce (1,error("x")) as $x (0; .+$x)', b'1\n2\n', 5
    # An unfinished aggregate cannot run a downstream filter or satisfy first.
    late = 'INDEX((1,error("late")); .)'
    yield late+' | .', b'1\n', 5
    yield late+' | error("outer")', b'1\n', 5
    yield 'try ('+late+' | input) catch .', b'1\n', 0
    for op in (late, 'INDEX(error("x"))', 'JOIN({};error("x"))',
               'debug(error("x"))', 'del(error("x"))', 'pick(error("x"))'):
        yield f'try ({op} | .) catch empty', b'[1]\nfalse\n', 4
        yield f'try ({op} | input) catch empty', b'[1]\nfalse\n', 4
        yield f'try first({op}) catch .', b'[1]\n', 0
    # A complete path or join result survives a later error. A single
    # JOIN row cannot be delivered until all its keys have been read.
    yield 'try (path(.[0],error("x")) | .) catch .', b'[1]\n', 0
    yield 'try (JOIN({};.[];.;(.,error("x"))) | .) catch .', b'["a"]\n', 0
    yield 'try (JOIN({};.[];(.,error("x"))) | .) catch .', b'["a"]\n', 0
    yield 'JOIN({};.[];(., "b"))', b'["a"]\n', 0
    yield 'JOIN({};.[];empty)', b'["a"]\n', 0
    yield 'try (JOIN({};.[];.) | .) catch .', b'["a",1]\n', 0
    yield 'try (JOIN({};.) | .) catch .', b'["a",1]\n', 0
    yield 'try (debug(1,error("x")) | .) catch .', b'[1]\n', 0
    # Object construction must complete the current field combination
    # before a later error in a key or value can be observed.
    for tail in ('empty', 'error("second")'):
        for suffix in ('.', 'input', 'error("outer")'):
            yield 'try ({a:(1,error("x")),b:'+tail+'} | '+suffix+') catch empty', b'[1]\nfalse\n', 4
    for expr in ('{a:(1,error("x")),b:2}', '{a:(1,error("x")),b:error("second")}',
                 '{a:(1,error("x")),b:(2,error("second")),c:3}', '{a:(1,2),b:(3,error("x"))}',
                 '{(("key",error("x"))):77,b:2}', '{a:last(1,error("x")),b:2}'):
        yield 'try ('+expr+' | .) catch .', b'1\n', 0
        yield '[try '+expr+' catch .]', b'1\n', 0
    yield 'try first({a:(1,error("x")),b:empty}) catch .', b'1\n', 0
    yield 'first({a:(1,2),b:input}), [inputs]', b'1\n2\n3\n', 0
    yield '{a:(1,input),b:input}', b'1\n2\n3\n4\n', 0
    yield 'try {a:(if . then (1,error("x")) else 0 end),b:2} catch .', b'1\n', 0
    yield 'try {a:(if . then (1,error("x")) else 0 end),b:error("y")} catch .', b'1\n', 0
    yield 'try ({a:(if . then (1,error("x")) else 0 end),b:2} | error("z")) catch .', b'1\n', 0
    yield 'try {(.):empty} catch .', b'1\n', 4
    yield '{'+','.join(f'k{i}:{i}' for i in range(256))+'} | length', b'1\n', 0
    # A break after a field value must wait for that complete object.
    for body in ('try (.,break $x)', 'if . then (.,break $x) else . end'):
        yield 'label $x | {a: ('+body+')}', b'1\n2\n', 0
        yield 'label $x | {a: ('+body+'),b:empty}', b'1\n2\n', 4
        yield 'label $x | first({a: ('+body+')}), 3', b'1\n2\n', 0
        yield 'label $x | try ({a: ('+body+')} | error("outer")) catch .', b'1\n2\n', 0
    # A nested try and a path reduction must also discard failed accumulators.
    yield 'try (path(last(.[0],error("x"))) | input) catch empty', b'[1]\nfalse\n', 4
    yield 'try (path(last(.,error("x"))) | .) catch .', b'1\n', 0
    yield 'try first(path(last(.,error("x")))) catch .', b'1\n', 0
    for op in ('last(1,error("x"))', 'reduce (1,error("x")) as $i (0; .+$i)',
               'isempty(error("x"))', 'map(.)', 'keys', 'any(error("x");.)', 'all(error("x");.)'):
        yield f'[try ({op}) catch .]', b'false\n', 0
    # Non-comma producers can return several values followed by a label
    # break. Only a complete result counts, and first can cancel the break.
    pair = b'["a","b"]\n'
    for expr, status in (
            ('path(.[0],.[1],break $x)', 0),
            ('{a:path(.[0],.[1],break $x)}', 0),
            ('JOIN({};.[];.;(1,false,break $x))', 1),
            ('JOIN({};.[];.;(false,1,break $x))', 0),
            ('.[0] | test(("a","b",break $x))', 1),
            ('first(path(.[0],.[1],break $x)),42', 0),
            ('limit(2;path(.[0],.[1],break $x)),42', 0),
            ('last(1,2,break $x)', 4),
            ('reduce (1,2,break $x) as $i (0; .+$i)', 4),
            ('isempty(last(1,break $x))', 4),
            ('any((true,break $x);.)', 0),
            ('all((false,break $x);.)', 1),
            ('any(1;(true,break $x))', 0),
            ('all(1;(false,break $x))', 1),
            ('foreach .[] as $i (0; (1,2,break $x))', 0),
            ('foreach .[] as $i (0; last(1,break $x))', 4),
            ('foreach .[] as $i ((1,break $x); .+1)', 0)):
        yield 'label $x | '+expr, pair, status
    yield 'try (foreach .[] as $i (0; (1,2,error("x")))) catch .', pair, 0
    yield 'try (foreach .[] as $i (0; (1,2,error("x"))) | error("outer")) catch .', pair, 0
    yield 'label $x | try (path(.[0],.[1],break $x) | error("outer")) catch .', pair, 0
    # A failed record can write a prefix, but that prefix must not
    # replace the last successful result when the next input is empty.
    expr = 'if .==1 then true,error("x") elif .==2 then empty else . end'
    for data, code in ((b'1\ntrue', 0), (b'1\nfalse', 1), (b'1\nnull', 1),
                       (b'1\n2', 4), (b'false\n1\n2', 1), (b'true\n1\n2', 0),
                       (b'false\n1', 5)):
        yield expr, data, code
    yield 'if .==1 then error("x") else . end', b'1\n"\\u0000"\nfalse\n', 1
    yield 'if .==1 then error("x") else . end', b'"\\u0000"\n1\n', 5


def check(ref, app, report):
    identities = digest(ref), digest(app)
    if identities[0] == identities[1]:
        raise ValueError('reference and candidate binaries must differ')
    rows = []
    for expr, data, code in cases():
        for flags in (['-c'], ['-ce'], ['-ce', '--raw-output0']):
            args = [*flags, expr]
            a, b = [run(exe, 'jq', report.parent, args, data) for exe in (ref, app)]
            if a[0] != (0 if flags == ['-c'] and code in (1, 4) else code):
                raise ValueError(('reference exit status', args, data, a))
            if a != b:
                print(args, data, a, b)
            rows.append(dict(args=args, data=data.decode(), codes=[a[0], b[0]],
                             stdout=[r[1].hex() for r in (a, b)],
                             stderr=[r[2].decode() for r in (a, b)], exact=a == b))
    if len(rows) != 348 or len({(tuple(r['args']), r['data']) for r in rows}) != 348:
        raise ValueError('incomplete error checks')
    if identities != (digest(ref), digest(app)):
        raise ValueError('executable changed during replay')
    report.write_text(json.dumps(rows, indent=2)+'\n')
    print('jq errors', sum(r['exact'] for r in rows), '/', len(rows))
    return int(not all(r['exact'] for r in rows))


if __name__ == '__main__':
    sys.exit(check(*(Path(arg).resolve() for arg in sys.argv[1:])))
