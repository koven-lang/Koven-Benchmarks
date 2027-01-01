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


def patterns():
    # The body sees the new binding, but all ordinary keys close over
    # the enclosing scope, including under an alias or an array element.
    head = '"a" as $k | '
    pair = '["b",{a:42,b:3}] as [$k,{($k):$v}]'
    nested = '{k:"b",s:{a:42,b:3}} as {$k,s:{($k):$v}}'
    yield head + pair + ' | [$k,$v]', '["b",42]'
    yield head + nested + ' | [$k,$v]', '["b",42]'
    yield head + '{k:{a:42,b:3}} as {$k:{($k):$v}} | [$k.b,$v]', '[3,42]'
    yield head + 'reduce ' + pair + ' (0; .+$v)', '42'
    yield head + 'foreach ' + pair + ' (0; .+$v; [$k,.])', '["b",42]'
    yield head + 'try (["b",1] as [$k,{(error($k)):$v}] | $v) catch .', '"a"'
    # Alternatives share slots initialized to null. Objects bind left
    # to right, arrays right to left. A failed branch restores nulls.
    yield head + nested + ' ?// $x | [$k,$v,$x]', '["b",3,null]'
    yield head + pair + ' ?// [$x] | [$k,$v,$x]', '[null,null,"b"]'
    yield head + '[{a:42,b:3},"b"] as [{($k):$v},$k] ?// $x | [$k,$v,$x]', '["b",3,null]'
    yield head + 'reduce ' + pair + ' ?// [$x] ([]; [$k,$v,$x])', '[null,null,"b"]'
    yield head + 'foreach ' + pair + ' ?// [$x] ([]; [$k,$v,$x])', '[null,null,"b"]'
    yield 'try ([{},{}] as [{(error("left")):$a},{(error("right")):$b}] | 1) catch .', '"right"'
    yield '[1,2] as [$x,$x] | $x', '2'
    yield '[1,2] as [$x,$x] ?// $y | $x', '1'
    # An empty key skips the match. It neither binds a value nor raises
    # an error that could select the next alternative.
    yield '[{} as {(empty):$v} ?// $x | $x]', '[]'
    yield 'reduce [{}] as [{(empty):$v}] (4; .+1)', '4'

    # A key producer must wait while the remaining pattern and body run.
    # Errors, alternatives and first() can all cancel its unread suffix.
    left = '[{},{}] as [{(error("left")):$x},{("a",'
    right = left + 'error("right")):$y}]'
    yield 'try (' + right + ' | 1) catch .', '"left"'
    for op in ('reduce', 'foreach'):
        yield 'try (' + op + ' ' + right + ' (0; .+1)) catch .', '"left"'
    read = left + 'input):$y}]'
    yield 'try (' + read + ' | 1) catch ., [inputs]', '"left"\n[1,2,3,4,5]'
    yield '(' + read + ' ?// $z | 1), [inputs]', '1\n[1,2,3,4,5]'
    before = head + 'first(["b",{a:1}] as [$k,{(if $k=="a" then ("a",'
    after = ') else "a" end):$v}] | $v)'
    yield before + 'error("late")' + after, '1'
    yield before + 'input' + after + ', [inputs]', '1\n[1,2,3,4,5]'
    # With no cancellation the next key runs, even after an empty body.
    yield 'try ({} as {("a",error("late")):$v} | empty) catch .', '"late"'
    yield 'try ({a:1} as {("a",error("late")):$v} | $v) catch .', '1\n"late"'
    keys = '{a:2,b:3} as {("a","b"):$v}'
    yield '(' + keys + ' | [$v,input]), [inputs]', '[2,1]\n[3,2]\n[3,4,5]'
    yield 'reduce ' + keys + ' (0; .+$v)', '5'
    yield 'foreach ' + keys + ' (0; .+$v)', '2\n5'

    # jq's bounded calls use break. A surrounding ?// can intercept
    # that break, abandoning the rest of the key before a fresh attempt.
    yield 'first({a:1} as {("a",input):$v} ?// $z | [$v,$z]),[inputs]', '[1,null]\n[null,{"a":1}]\n[1,2,3,4,5]'
    yield 'limit(2; ' + keys + ' ?// $z | [$v])', '[2]\n[3]\n[null]'
    yield 'nth(1; ' + keys + ' ?// $z | [$v])', '[3]\n[null]'
    yield 'label $l | 1 as $k ?// $x | if $k then break $l else $x end', '1'
    yield '1 as $a ?// $b | if $a then first(1,2) else 3 end', '1'

    # A retry can intercept a downstream error or an outer stop before
    # the inner nth stops. The retried value must still stop that source.
    source = 'inputs as $x ?// $y | [$x,$y]'
    for call in ('first(nth(0; @))', 'limit(1; nth(0; @))', 'first(@)', 'nth(0; @)'):
        yield call.replace('@', source) + ', [inputs]', '[1,null]\n[null,1]\n[2,3,4,5]'
    yield '(try (first(' + source + ') | if .[0] then error("oops") else . end) catch .), [inputs]', '[null,1]\n[2,3,4,5]'
    yield 'first(nth(1; ' + source + ')), [inputs]', '[2,null]\n[null,2]\n[3,4,5]'

    # In a path the first access must belong to the current value. A
    # failed match must not update a path or request another key first.
    bad = '{a:1,b:2} as {("a",error("late")):$v} ?// $z | .[$v]'
    for op in (' = 1', ' |= 2'):
        yield 'try ((' + bad + ')' + op + ') catch .', '"Cannot index null with null"'
    yield 'try path([{},{}] as [$x,$y] | .[$x]) catch .', '"Invalid path expression near attempt to access element 1 of [{},{}]"'
    yield '(try path({} as {("a",input):$x} ?// $z | .[$x]) catch .), [inputs]', '"Cannot index null with null"\n[1,2,3,4,5]'
    yield 'try path({} as {(error("key")):$x} | .[$x]) catch .', '"key"'

    # Pattern lookups are part of the path. Updating the old dot must
    # never silently overwrite a parent after the matcher advanced.
    yield '(. as {a:$x} | .b) = 9', '{"a":{"b":9}}'
    yield '(. as {a:$x} | .) |= 9', '{"a":9}'
    yield 'path(. as {a:{b:$x}} | .c)', '["a","b","c"]'
    yield 'path(. as {a:$x,b:$y} | .)', '["a","b"]'
    yield 'path(. as [$x,$y] | .)', '[1,0]'
    yield 'path(.k | . as {a:$x} | .z)', '["k","a","z"]'
    yield '{a:1} | try ((. as {a:$x} | .) |= 9) catch .', json.dumps('Invalid path expression with result {"a":1}')
    yield '{a:1} | try path(. as {a:$x} | .b) catch .', json.dumps('Invalid path expression near attempt to access element "b" of {"a":1}')
    yield '{a:1} | try path(. as {a:$x,b:$y} | .) catch .', json.dumps('Invalid path expression near attempt to access element "b" of {"a":1}')
    yield '{a:1} | try path(. as {a:$x} | .[]) catch .', json.dumps('Invalid path expression near attempt to iterate through {"a":1}')
    yield '{a:1} | (try path(. as {a:$x} | .[input]) catch .),[inputs]', json.dumps('Invalid path expression near attempt to access element 1 of {"a":1}')+'\n[2,3,4,5]'
    yield '{a:1} | [path(. as {a:$x} | .[empty])]', '[]'
    yield '{a:1} | path(. as {a:$x} ?// $y | .)', '[]'
    yield '{a:{b:1}} | (. as {a:$x} | $x.b) |= .+2', '{"a":{"b":3}}'
    yield '{a:{b:1}} | path(. as {a:$x} | $x as {b:$y} | $y)', '["a","b"]'
    yield '{a:1,b:2} | [path(. as {("a","b"):$x} | $x)]', '[["a"],["b"]]'
    yield '{a:1,b:2} | del(. as {a:$x} | $x)', '{"b":2}'
    yield 'def f: .b; path(. as {a:$x} | f)', '["a","b"]'
    yield '{a:1,b:2} | path(. as {a:$x} ?// $y | .a?)', '["a"]'
    yield '{a:1} | [path(. as {a:$x} | (.a)?)]', '[]'
    yield '{a:1} | try path(. as {a:$x} | .a?) catch .', json.dumps('Invalid path expression near attempt to access element "a" of {"a":1}')
    yield '{a:1} | try path(. as {a:$x} ?// $y | $x.b) catch .', json.dumps('Invalid path expression near attempt to access element "b" of null')
    yield '{a:1} | [path(. as {a:$x} ?// $y | ..)]', '[[],["a"]]'
    yield '{a:1} | path(. as {a:$x} | if . then $x else . end)', '["a"]'
    yield 'path(. as {a:$x} | def f: .b; f)', '["a","b"]'
    yield '{a:1} | try path(. as {a:$x} | $x.b) catch .', json.dumps('Cannot index number with string "b"')
    yield 'try path({a:"012345678901234567890123456789"} as {a:$x} | .) catch .', json.dumps('Invalid path expression near attempt to access element "a" of {"a":"01234567890123456789...')
    yield '{a:null} | [try path(. as {a:$x} | (inputs | if . < 3 then null else . end)) catch .],[inputs]', '[["a"],["a"],"Invalid path expression with result 3"]\n[4,5]'
    # A rejected path must never delete a field or replace the root.
    for source in ('.a // .b', 'limit(1; .a)', 'nth(0; .a)'):
        yield '{a:1,b:2} | try ((. as {a:$x} | ('+source+')) |= empty) catch "rejected"', '"rejected"'
        yield '{a:1,b:2} | try ((. as $x | ('+source+') | $x) = 9) catch "rejected"', '"rejected"'
    yield '(.a // .b) = 9', '{"b":9}'
    yield '{a:1,b:2} | (. as {a:$x} | try .a catch $x) |= empty', '{"b":2}'
    yield '{k:{a:1},b:2} | (.k | . as {a:$x} ?// $y | .?) |= 9', '{"k":9,"b":2}'
    yield '{a:1} | (try path(. as {a:$x} ?// $y | if input==1 then .? else $x end) catch .), [inputs]', '"Invalid path expression with result null"\n[3,4,5]'
    yield '{a:null,b:2} | [path((.a,.b) // .c)]', '[["b"]]'
    yield '{a:1,b:2} | [path(limit(2; .a,.b,.c))]', '[["a"],["b"]]'
    yield '{a:1,b:2} | [path(nth(1; .a,.b,.c))]', '[["b"]]'
    # last(g) reduces to a value. Unlike first(g), it does not retain
    # a child path and it must still validate field reads in g.
    yield '{a:1,b:2} | try ((. as {a:$x} | last(.a)) |= empty) catch "rejected"', '"rejected"'
    yield '{a:1,b:2} | try path(last(.a,.b)) catch .', '"Invalid path expression with result 2"'
    yield '{a:1,b:2} | path(last(.a,.))', '[]'
    yield '{a:1,b:2} | path(. as {a:$x} | last($x))', '["a"]'
    yield '[1,2] | path(nth(-1))', '[-1]'
    yield '{a:1,b:2} | [path(limit(-1; .a,.b))]', '[["a"],["b"]]'
    yield '{a:1} | path(. as {a:$x} ?// $y | first(.)?)', '[]'
    yield '{a:1} | try path(. as {a:$x} | (. | $x)? | .b) catch .', json.dumps('Cannot index number with string "b"')
    # Ignoring an emitted value does not suppress an invalid index.
    yield '{a:1,b:2} | (. as {a:$x} ?// $y | if input==1 then nth(1; .,$x) else . end) = 9,[inputs]', '{"a":9,"b":2}\n[2,3,4,5]'
    yield '{a:1,b:2} | (. as {a:$x} ?// $y | if $x then nth(1; .a,$x) else . end) = 9', '9'
    yield '{a:1,b:2} | path(nth(1; 1,.b))', '["b"]'
    yield '{a:1,b:2} | (. as $x | first(input) | $x) = 9, [inputs]', '9\n[2,3,4,5]'
    for source in ('until(. == 1; .a)', 'while(. != null; .a?) | select(. == 1)',
                   'recurse(.a? // empty) | select(. == 1)', 'recurse(.a?; .!=null) | select(. == 1)',
                   'label $l | .a', 'first(repeat(.a))'):
        yield '{a:1,b:2} | try ((. as $x | ('+source+') | $x) = 9) catch "rejected"', '"rejected"'
        yield '{a:1,b:2} | path('+source+')', '["a"]'
    yield '{a:1,b:2} | try ((. as $x | (foreach .a as $v (.; $v)) | $x) = 9) catch "rejected"', '"rejected"'
    yield '{a:1,b:2} | try ((. as $x | (reduce .a as $v (.; .a)) | $x) = 9) catch "rejected"', '"rejected"'
    # An untraced compound result cannot authorize a root write. On the
    # other hand, first(..) only consumes the seed, not its children.
    for source in ('(.a and true)', '(.a or false)', 'map_values(.)', '(.a |= .)', '(.a += 1)'):
        yield '{a:1,b:2} | try ((. as $x | '+source+' | $x) = 9) catch "rejected"', '"rejected"'
    for source in ('first(..)', 'first(recurse)', 'limit(1; ..)', 'nth(0; ..)'):
        yield '{a:1,b:2} | (. as {a:$x} ?// $y | if input==1 then '+source+' | $x else . end) = 9,[inputs]', '{"a":9,"b":2}\n[2,3,4,5]'
    yield '{a:1} | [try path(. as {a:$x} | .. | $x) catch .]', json.dumps([['a'],'Invalid path expression near attempt to iterate through {"a":1}'],separators=(',',':'))
    # A value-only subexpression must not spuriously retry ?// at
    # the parent. Each update deletes just the selected field.
    for source in ('length', '-1', 'type', 'keys', 'objects', '{c:.a}', '(.a = 9)'):
        yield '{a:1,b:2} | (. as {a:$x} ?// $y | if $x then ('+source+' | $x) else . end) |= empty', '{"b":2}'
    yield '{a:1} | (. as {a:$x} ?// $y | if input==1 then (length | $x) else . end) = 9,[inputs]', '{"a":9}\n[2,3,4,5]'
    yield '{a:1} | try path(. as {a:$x} ?// $y | [$x][]) catch .', '"Invalid path expression near attempt to iterate through [null]"'
    yield '{a:1} | try ((. as {a:$x} ?// $y | if $x then (tostring | $x) else . end) = 9) catch "rejected"', '{"a":9}'
    yield '{a:1,b:2} | (. as {a:$x} ?// $y | if $x then (del(. as $r | [.] | $r) | $x) else . end) |= empty', '{"b":2}'
    yield '{a:1,b:2} | (. as {a:$x} ?// $y | if (try path(. as $r | [.] | $r) catch false) then $x else . end) = 9', '{"a":9,"b":2}'


def streams():
    pair = 'def f($a;$b): [$a,$b]; '
    # Later arguments restart for each earlier value and share stdin with the body.
    yield pair + 'f(1,2;input),[inputs]', '[1,1]\n[2,2]\n[3,4,5]'
    yield pair + 'f(1,2;input,input),[inputs]', '[1,1]\n[1,2]\n[2,3]\n[2,4]\n[5]'
    yield pair + 'f(input,input;input),[inputs]', '[1,2]\n[3,4]\n[5]'
    yield pair + 'f(1,2;inputs),[inputs]', '[1,1]\n[1,2]\n[1,3]\n[1,4]\n[1,5]\n[]'
    yield pair + 'f(false,null;input),[inputs]', '[false,1]\n[null,2]\n[3,4,5]'
    yield pair + 'f(1,2;limit(2;inputs)),[inputs]', '[1,1]\n[1,2]\n[2,3]\n[2,4]\n[5]'
    yield pair + 'f(1,2;0,1)', '[1,0]\n[1,1]\n[2,0]\n[2,1]'
    yield pair + 'f(empty;input),[inputs]', '[1,2,3,4,5]'
    yield pair + 'f(input,input;empty),[inputs]', '[3,4,5]'
    yield 'def f($a;$b;$c): [$a,$b,$c]; f(1,2;input;input),[inputs]', '[1,1,2]\n[2,3,4]\n[5]'
    yield 'def f($a;$b): [$a,$b,input]; f(1,2;input),[inputs]', '[1,1,2]\n[2,3,4]\n[5]'
    yield 'def f($a;$b): [$a,$b,input]; f(input,input;0),[inputs]', '[1,0,2]\n[3,0,4]\n[5]'
    yield pair + '[f(1,2;input)], [inputs]', '[[1,1],[2,2]]\n[3,4,5]'
    yield pair + 'last(f(1,2;input)),[inputs]', '[2,2]\n[3,4,5]'
    # A consumer can stop an earlier parameter, a later one or the body.
    yield pair + 'first(f(inputs;input)),[inputs]', '[1,2]\n[3,4,5]'
    yield pair + 'first(f(1,2;inputs)),[inputs]', '[1,1]\n[2,3,4,5]'
    yield pair + 'limit(2;f(inputs;input)),[inputs]', '[1,2]\n[3,4]\n[5]'
    yield pair + 'IN([2,2];f(1,2;input)),[inputs]', 'true\n[3,4,5]'
    yield pair + 'first(f(1,error("late");input)),[inputs]', '[1,1]\n[2,3,4,5]'
    yield pair + 'first(f(1;input,error("late"))),[inputs]', '[1,1]\n[2,3,4,5]'
    yield pair + 'isempty(f(inputs;input)),[inputs]', 'false\n[3,4,5]'
    yield pair + 'nth(1;f(1,2;input)),[inputs]', '[2,2]\n[3,4,5]'
    # A producer's try cannot catch failures from a later argument or the body.
    yield pair + '(try f(1,error("late");input) catch .),[inputs]', '[1,1]\n"late"\n[2,3,4,5]'
    yield pair + '(try f(1,2;input,error("late")) catch .),[inputs]', '[1,1]\n"late"\n[2,3,4,5]'
    yield pair + '(try f(try 1 catch 9;error("b")) catch .),[inputs]', '"b"\n[1,2,3,4,5]'
    yield 'def f($a;$b): error("body"); try f(try 1;try 2) catch .', '"body"'
    yield pair + 'f(1,2;try error("b") catch input),[inputs]', '[1,1]\n[2,2]\n[3,4,5]'
    # Bare filters re-evaluate in the caller's lexical environment on the current dot.
    yield 'def f($a;g;$b): [$a,g,$b]; f(1,2;input;input),[inputs]', '[1,2,1]\n[2,4,3]\n[5]'
    yield 'def f($a;$b): [$a,b,$b]; f(1,2;input),[inputs]', '[1,2,1]\n[2,4,3]\n[5]'
    yield 'def f($a;$b): 7 | [a,b,$a,$b]; 9 | f(.,2;.)', '[7,2,7,9,9]\n[7,2,7,2,9]'
    yield 'def f($a;$b): 7 as $a | [$a,b,$b]; 9 as $a | f(1,2;$a)', '[7,9,9]\n[7,9,9]'
    yield 'def f(g;$a): [g,$a]; f(input;1,2), [inputs]', '[1,1]\n[2,2]\n[3,4,5]'
    yield 'def g($x;$y): [$x,$y]; def f(a;b): g(a;b); f(1,2;input),[inputs]', '[1,1]\n[2,2]\n[3,4,5]'
    yield 'def f($a;$b): def g: [$a,$b]; g; f(1,2;input),[inputs]', '[1,1]\n[2,2]\n[3,4,5]'
    yield pair + '(label $l | f(1,break $l;input)),[inputs]', '[1,1]\n[2,3,4,5]'
    yield 'def f($a;$b): .[$b]; path(f(1,2;input)),[inputs]', '[1]\n[2]\n[3,4,5]'
    yield 'def f($a;$b): .[$b]; path(f(input,input;input)),[inputs]', '[2]\n[4]\n[5]'
    yield 'def f($a;$b): .[input]; path(f(1,2;input)),[inputs]', '[2]\n[4]\n[5]'
    # Even with one result per parameter a wide call must stay off the native stack.
    params = ';'.join('$x'+str(i) for i in range(512))
    args = ';'.join(['1']*512)
    yield f'def f({params}): $x511; first(f({args}))', '1'
    yield 'def f($a;$b): [$a,$b]; (f(1,2;input) | . + [input]),[inputs]', '[1,1,2]\n[2,3,4]\n[5]'


def failing_streams():
    # Errors retain the output already produced and suppress later reads.
    pair = 'def f($a;$b): [$a,$b]; '
    yield pair + 'f(1,error("x");input)', '[1,1]'
    yield pair + 'f(1,2;input,error("x"))', '[1,1]'
    yield 'def f($a;$b): [$a,$b],error("body"); f(input,input;input)', '[1,2]'
    yield pair + 'f(error("early");input)', ''


def checks():
    for expr, expected in cases():
        yield 'lexical', expr, expected, 0
    for expr, expected in patterns():
        yield 'patterns', expr, expected, 0
    for expr, expected in streams():
        yield 'streams', expr, expected, 0
    for expr, expected in failing_streams():
        yield 'streams', expr, expected, 5


def check(ref, app, report):
    binaries = [digest(exe) for exe in (ref, app)]
    if binaries[0] == binaries[1]:
        raise ValueError('expected distinct binaries')
    data = b'1\n2\n3\n4\n5\n'
    rows = []
    for group, expr, expected, status in checks():
        for flags in (['-nc'], ['-nce', '--raw-output0']):
            args = [*flags, expr]
            a, b = [run(exe, 'jq', report.parent, args, data) for exe in (ref, app)]
            output = (expected+'\n').encode() if expected else b''
            if a[0] != status or bool(a[2]) != bool(status) or (len(flags) == 1 and a[1] != output):
                raise ValueError(('unexpected reference', args, a))
            if a != b:
                print(args, a, b)
            rows.append(dict(group=group, args=args, exact=a == b, codes=[a[0], b[0]],
                             stdout=[r[1].hex() for r in (a, b)],
                             stderr=[r[2].decode() for r in (a, b)]))
    for group, size in (('lexical', 48), ('patterns', 266), ('streams', 88)):
        results = [r for r in rows if r['group'] == group]
        if len(results) != size or len({tuple(r['args']) for r in results}) != size:
            raise ValueError(('incomplete parameter checks', group))
        print('jq parameters', group, sum(r['exact'] for r in results), '/', size)
    if binaries != [digest(exe) for exe in (ref, app)]:
        raise ValueError('changed binary')
    report.write_text(json.dumps(dict(binaries=binaries, stdin=data.decode(), cases=rows), indent=2)+'\n')
    return int(not all(r['exact'] for r in rows))


if __name__ == '__main__':
    sys.exit(check(*(Path(x).resolve() for x in sys.argv[1:])))
