"""Compare jq interpolation prefixes, cancellation and unread inputs."""
import json
from pathlib import Path
import sys

from jq_program_name import digest, run


def cases():
    # Every complete string before a failure survives. An enclosing
    # array instead discards its incomplete result.
    for expr in (
        r'"pre\(1,2,error("late"))post"',
        r'"\(1,error("left"))/\(2,3)"',
        r'"\(1,2)/\(3,error("right"))"',
        r'"\(error("left"))/\(error("right"))"',
        r'"\(empty)\(error("right"))"',
        r'"\(1,2 | if .==2 then error("late") else . end)!"',
        r'"\(1,error("late"))!" | error("outer")',
        r'"\(try 1 catch 2)!" | error("outer")',
    ):
        yield expr, 5
        yield f'try ({expr}) catch .', 0
    for expr in (
        r'try ["a\(1,error("late"))b"] catch .',
        r'label $s | "a\(1,break $s)b"',
        r'first("x\(1,error("late"))y")',
        r'limit(2;"\(1,2)\(3,error("late"))")',
        r'try "\("a\(1,error("nested"))b")!" catch .',
        r'def format(f): f; @uri "x\(1)y"',
        r'def format($f): $f + .; "x\("a","b")y"',
        r'@html "<\("<",">")>"',
        r'@csv "x\([1,2],["a","b"])y"',
        r'try @json "x\([1],{},error("late"))y" catch .',
    ):
        yield expr, 0
    # Wide templates must not place one pipeline per substitution on
    # the native call stack. Check both literals and generated values.
    for part in (r'\(.)', r'x\(1)', r'\(.a.b)', r'\(1+1)'):
        yield '"' + part*128 + '"', 0
    yield 'def format(f): tostring; "' + r'\(.)'*128 + '"', 0
    yield 'def format(f): tostring,42; first("' + r'\(.)'*128 + '")', 0
    yield r'"\('*100 + '.' + ')"'*100, 0
    # A wider dispatch frame can exhaust the native stack even in
    # pipelines without any substitutions.
    yield '. | '*110+'.', (0, 1)
    yield r'"\(. as $x | '*100 + '.' + ')"'*100, 0
    # first must cancel every formatter before invalid or effectful
    # second results. With no limit the valid prefix remains visible.
    yield r'def format(f): tostring, 42; first("\(1)\(2)")', 0
    yield r'def format(f): tostring, 42; "\(1)\(2)"', 5
    yield r'def format(f): tostring, (input|tostring); first("\(1)\(2)"), [inputs]', 0
    yield r'first("\(1)\(inputs as $x | $x)"), [inputs]', 0
    yield r'def f(g): g; first("\(input):\(f(inputs))"), [inputs]', 0
    # Only the zero-argument builtin empty can be folded out of a comma.
    yield r'def empty(f): inputs; first("\(1,empty(2))"), [inputs]', 0
    yield r'def empty: inputs; first("\(1,empty)"), [inputs]', 0
    # A bare parameter name still invokes the argument filter. Only
    # its $-binding keeps the value captured on entry to the function.
    yield r'def format($s): s; "a\(1)b"', 0
    yield r'def format($input): input; "\("text")", [inputs]', 0
    yield r'def format($input): input; @uri "\("uri")", [inputs]', 0
    yield r'def format($type): type; "\("text")", [inputs]', 0
    yield r'def f($s): [s,$s]; f(input), [inputs]', 0
    yield r'def f($s): 5|[s,$s]; f(.)', 0
    yield r'def f($s;$t): [s,$s,t,$t]; f(input;input), [inputs]', 0
    yield '"' + r'\(range(1))'*128 + '"', 0
    yield '"' + r'\(1|tostring|ascii_downcase|ascii_upcase)'*50 + '"', 0
    yield 'def f(g): g; "' + r'\(f(.))'*192 + '"', 0
    yield '"' + r'\(1|tostring|ascii_downcase|ascii_upcase|length)'*192 + '"', 0
    yield '"' + r'\([1] | .[])'*192 + '"', 0
    yield 'def format(f): .|tostring; first("' + r'\(.)'*192 + '")', 0
    yield r'def f(g): g; first("\(1)\(f(inputs))"), [inputs]', 0
    yield r'def f: inputs; first("\(1)\(f)"), [inputs]', 0
    # The rightmost generator is entered first. Each result restarts
    # its left neighbour. Read the suffix to expose speculative reads.
    for expr in (
        r'"\(input):\(input)"',
        r'"\(input):\(input):\(input)"',
        r'"\(input):\(1,2)"',
        r'"\(input):\(input,input)"',
        r'"\(input):\(empty)"',
        r'first("x\(input,input)y")',
        r'first("x\(inputs)y")',
        r'first("x\(input)y\(inputs)z")',
        r'limit(2;"x\(inputs)y")',
        r'IN("2";"\(inputs)")',
        r'try "x\(input,error("late"))y" catch input',
        r'try "x\(input)y\(error("stop"))" catch input',
        r'try ("x\(inputs)y" | error("stop")) catch input',
        r'try ["x\(inputs)y" | error("stop")] catch input',
        r'first("\(input):\(inputs|.)")',
        r'first("\(input):\(inputs|select(.>1))")',
        r'first("\(input):\(inputs|.,.)")',
        r'first("\(input):\(input,input)")',
        r'try "\(input)abc\(input,2)def\(input,4)" catch .',
        r'first("x\(inputs)y" | select(.=="x2y"))',
        r'def format(f): inputs | tostring; first("x\(1)y")',
        r'def format(f): "a",error("late"); try "x\(1)y" catch .',
        r'def f(g): "x\(g)y"; first(f(inputs))',
    ):
        yield f'({expr}), [inputs]', 0
    yield '['*224 + '.' + ']'*224, 0
    yield r'nth(0;"\(inputs)"), [inputs]', 0
    yield r'isempty("\(input):\(input,inputs)"), [inputs]', 0
    yield r'def parent(f): def child: f; first("\(child)\(1)"); parent(inputs), [inputs]', 0
    yield r'def parent(f): def format(g): f|tostring; first("\(1)\(2)"); parent(inputs), [inputs]', 0
    yield 'def format(f): (tostring|.),42; first("' + r'\(.)'*128 + '")', 0
    # A shared callee appears twice syntactically. Only the branch
    # actually selected should run, even with deeply nested definitions.
    defs = ''.join(f'def f{i+1}: if true then f{i} else f{i} end; ' for i in range(23))
    yield 'def f0: .; ' + defs + r'"\(f23)"', 0


def stream_cases():
    # Use distinct values so reversing evaluation or consuming an extra
    # input changes stdout even if the width and status stay unchanged.
    data = ''.join(f'{i}\n' for i in range(1, 517)).encode()
    for code, width in (('input | .+1 | tostring', 64), ('input|tostring', 128),
                        ('first(inputs)', 128), ('input as $v | $v', 256),
                        ('input // 0', 192), ('try input', 192),
                        ('input | (. * 2) | (. + 1)', 512)):
        yield '"' + (r'\(' + code + ')|')*width + '", [inputs]', data
    for code in ('inputs', 'input,input', 'range(2)', '1,2'):
        yield 'first("' + (r'\(' + code + ')')*4 + '"), [inputs]', b'1\n2\n3\n4\n5\n6\n'


def check(ref, app, report):
    binaries = [digest(exe) for exe in (ref, app)]
    if binaries[0] == binaries[1]:
        raise ValueError('expected distinct binaries')
    data = b'1\n2\n3\n4\n5\n'
    rows = []
    inputs = [(expr, status, data) for expr, status in cases()]
    inputs.extend((expr, 0, raw) for expr, raw in stream_cases())
    for expr, status, data in inputs:
        for flags in (['-nc'], ['-nce', '--raw-output0']):
            args = [*flags, expr]
            a, b = [run(exe, 'jq', report.parent, args, data) for exe in (ref, app)]
            expected = status[len(flags)-1] if isinstance(status, tuple) else status
            if a[0] != expected or bool(a[2]) != (status == 5):
                raise ValueError(('unexpected reference', args, a))
            if a != b:
                print(args, a, b)
            rows.append(dict(args=args, stdin=data.decode(), exact=a == b, codes=[a[0], b[0]],
                             stdout=[r[1].hex() for r in (a, b)],
                             stderr=[r[2].decode() for r in (a, b)]))
    if len(rows) != 196 or len({tuple(r['args']) for r in rows}) != 196:
        raise ValueError('incomplete interpolation checks')
    if binaries != [digest(exe) for exe in (ref, app)]:
        raise ValueError('changed binary')
    report.write_text(json.dumps(dict(binaries=binaries, cases=rows), indent=2)+'\n')
    print('jq interpolation', sum(r['exact'] for r in rows), '/', len(rows))
    return int(not all(r['exact'] for r in rows))


if __name__ == '__main__':
    sys.exit(check(*(Path(x).resolve() for x in sys.argv[1:])))
