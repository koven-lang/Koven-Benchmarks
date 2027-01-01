"""Compare native jq home and executable-relative imports in private trees."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from jq_program_name import digest


def cases(root):
    home = root/'home 目录'
    for path in (home, home/'.jq', home/'alt', root/'bin', root/'lib', root/'lib/jq',
                 root/'alternate', root/'alternate/bin', root/'alternate/lib', root/'src'):
        path.mkdir()
    for base, name in ((home/'.jq','home'), (home/'alt','custom'), (root/'lib/jq','jq'),
                       (root/'lib','parent'), (root/'alternate/lib','other')):
        (base/'pick.jq').write_text('module {origin:"'+name+'"}; def pick: "'+name+'";')
    (home/'.jq/conf.jq').write_text('def conf: "conf";')
    (root/'lib/jq/hidden.jq').write_text('def hidden: "default"; def where: $__loc__;')
    (root/'lib/jq/outer.jq').write_text('include "pick" {search:"./"}; def outer: pick;')
    (root/'lib/jq/data.json').write_text('{"n":3}')
    (root/'src/test').write_text('include "pick"; pick')
    pick = 'include "pick"; pick'
    yield 'raw-defaults', ['get_search_list'], ['~/.jq','$ORIGIN/../lib/jq','$ORIGIN/../lib']
    yield 'raw-tilde', ['-L~/alt','get_search_list'], ['~/alt']
    yield 'home-first', [pick], 'home'
    yield 'meta-home', ['"pick"|modulemeta|.origin'], 'home'
    yield 'tilde-L', ['-L~/.jq','include "conf"; conf'], 'conf'
    yield 'tilde-custom', ['-L', '~/alt', pick], 'custom'
    yield 'tilde-search', ['include "pick" {search:"~/alt"}; pick'], 'custom'
    yield 'tilde-list', ['include "pick" {search:["missing","~/alt"]}; pick'], 'custom'
    yield 'origin', ['include "hidden"; hidden'], 'default'
    yield 'origin-location', ['include "hidden"; where'], {'file':str(root/'lib/jq/hidden.jq'), 'line':1}
    yield 'origin-import', ['import "hidden" as a; a::hidden'], 'default'
    yield 'origin-data', ['import "data" as $a; $a'], [{'n':3}]
    yield 'nested-dot-slash', ['include "outer"; outer'], 'jq'
    yield 'explicit-L', ['-Llib', pick], 'parent'
    yield 'L-replaces-defaults', ['-Lmissing', pick], None
    yield 'search-replaces-defaults', ['include "pick" {search:"missing"}; pick'], None
    yield 'script', ['-f','src/test'], 'home'
    (root/'pick.jq').write_text('def pick: "cwd";')
    yield 'cwd-first', [pick], 'cwd'
    yield 'meta-skip-cwd', ['"pick"|modulemeta|.origin'], 'home'
    (root/'pick.jq').unlink()
    (home/'.jq').rename(home/'previous')
    yield 'jq-first', [pick], 'jq'
    yield 'meta-jq', ['"pick"|modulemeta|.origin'], 'jq'
    yield 'argv0', [pick], 'other', dict(name='alternate/bin/jq')
    yield 'absolute-argv0', [pick], 'other', dict(name=str(root/'alternate/bin/tool'))
    (root/'lib/jq/pick.jq').unlink()
    yield 'parent-fallback', [pick], 'parent'
    yield 'meta-parent', ['"pick"|modulemeta|.origin'], 'parent'
    (home/'jq').mkdir()
    (home/'jq/main.jq').write_text('def cfg: "fallback";')
    yield 'config-fallback', ['cfg'], 'fallback'
    (home/'.jq').write_text('def pick: "config"; def word: pick;')
    yield 'dotfile', ['word'], 'config'
    yield 'dotfile-with-L', ['-Lmissing','word'], 'config'
    yield 'shadow', ['def pick: "main"; [pick,word]'], ['main','config']
    yield 'include-shadow', ['include "pick"; [pick,word]'], ['parent','config']
    yield 'main-location', ['$__loc__'], {'file':'<top-level>', 'line':1}
    (home/'.jq').write_text('def location: $__loc__;')
    yield 'config-location', ['location'], {'file':str(home/'.jq'), 'line':1}
    (home/'helper.jq').write_text('def helper: "relative";')
    (home/'.jq').write_text('include "helper" {search:"./"}; def word: helper;')
    yield 'config-relative', ['word'], 'relative'
    (home/'.jq').write_text('include "absent"; def word: 1;')
    yield 'config-missing', ['42'], None
    for label, expr in (('literal','1'), ('dot','.'), ('after-def','def decl: 3; .')):
        (home/'.jq').write_text(expr)
        yield 'library-'+label, ['42'], None
    (home/'.jq').write_text('def q: input; def allrows: [inputs];')
    yield 'unused-input-file', ['42','does-not-exist'], 42
    yield 'unused-input-pipe', ['42'], 42, dict(stdin=None)
    yield 'uncalled-branch', ['if false then q else 42 end','absent'], 42
    yield 'shadow-input', ['def q: 9; q','absent'], 9
    yield 'used-input', ['q'], 12, dict(stdin=b'12')
    yield 'shared-cursor', ['[q,allrows]'], [12,[13,14]], dict(stdin=b'12 13 14')
    yield 'raw-input', ['-R','allrows'], ['a','b'], dict(stdin=b'a\nb\n')
    (root/'rows').write_text('1 2')
    yield 'used-file', ['allrows','rows'], [1,2]
    (home/'.jq').write_text('def q: $arg;')
    yield 'named-arg', ['--arg','arg','xyz','q'], 'xyz'
    yield 'local-shadow', ['--arg','arg','xyz','1 as $arg | [q,$arg]'], ['xyz',1]
    (home/'.jq').write_text('def q: $ARGS;')
    yield 'named-args', ['--arg','arg','xyz','q'], {'positional':[], 'named':{'arg':'xyz'}}
    (home/'helper.jq').write_text('def helper: [$arg, $ARGS.positional];')
    (home/'.jq').write_text('include "helper" {search:"./"}; def q: helper;')
    yield 'nested-args', ['--argjson','arg','7','--args','q','v'], [7,['v']]
    (root/'suite').write_text('1\nnull\n1\n')
    (home/'.jq').write_text('def q: $ARGS;')
    yield 'suite-unused-args', ['--run-tests','suite'], 1, dict(stdin=None)
    (home/'.jq').write_text('def q: $a;')
    yield 'unused-no-arg', ['42'], 42, dict(stdin=None)
    yield 'shadow-no-arg', ['def q: 42; q'], 42
    yield 'shadow-filter', ['def f(q): q; f(42)'], 42
    (home/'.jq').write_text('def q: missing; def via: q; def q($i): $i;')
    yield 'unused-missing', ['42'], 42
    yield 'unused-overload', ['q(42)'], 42
    (root/'suite').write_text('%%FAIL IGNORE MSG\nif false then via else 42 end\nmissing/0 is not defined\n')
    yield 'suite-used-indirect', ['--run-tests','suite'], 1, dict(stdin=None)
    # Object keys are filters. They must resolve the enclosing q before
    # destructuring introduces any variables, including in unused branches.
    for mode, expr in (
        ('bind', 'if false then ({} as {(q):$v} | $v) else input end'),
        ('nested', 'if false then ({} as {a:[{(q):$v}]} | $v) else 42 end'),
        ('alternative', 'if false then ({} as $x ?// {(q):$v} | $x) else 42 end'),
        ('reduce', 'reduce empty as {(q):$v} (42; $v)'),
        ('foreach', 'foreach empty as {(q):$v} (42; $v)'),
    ):
        (root/'suite').write_text('%%FAIL IGNORE MSG\n'+expr+'\nmissing/0 is not defined\n')
        yield 'suite-key-'+mode, ['--run-tests','suite'], 1, dict(stdin=None)
    # Unlike a single pattern, alternatives pre-bind every variable.
    for name, pattern in (('before', '$k ?// {($k):$v}'), ('after', '{($k):$v} ?// $k')):
        expr = 'if false then ({} as '+pattern+' | $v) else 42 end'
        yield 'alt-key-'+name, [expr], 42, dict(stdin=None)
    yield 'key-shadow', ['def q: "a"; {a:42} as {(q):$v} | $v'], 42
    (home/'.jq').write_text('# empty config')
    yield 'empty-config', ['42'], 42
    (root/'.jq').write_text('def cfg: "cwd";')
    (root/'src/.jq').write_text('def cfg: "file";')
    (root/'src/test').write_text('cfg')
    yield 'empty-home', ['cfg'], 'cwd', dict(home='')
    yield 'empty-home-file', ['-f','src/test'], 'file', dict(home='')
    yield 'missing-home', ['include "missing"; .'], None, dict(home=None)
    yield 'missing-home-L', ['-L~/q','include "missing"; .'], None, dict(home=None)
    yield 'missing-home-search', ['include "missing" {search:["~/q","~/last"]}; .'], None, dict(home=None)
    yield 'missing-home-skip', ['include "pick"; pick'], 'parent', dict(home=None)


def check(ref, app, report):
    identities = [digest(path) for path in (ref,app)]
    if identities[0] == identities[1]:
        raise ValueError('expected distinct jq binaries')
    rows = []
    with TemporaryDirectory(dir=report.parent) as tmp:
        root = Path(tmp)
        for label, args, expected, *options in cases(root):
            opts = options[0] if options else {}
            env = dict(os.environ)
            home = opts.get('home', str(root/'home 目录'))
            if home is None:
                env.pop('HOME', None)
            else:
                env['HOME'] = home
            stdin = opts.get('stdin', b'')
            outcomes = []
            for exe in (ref,app):
                with subprocess.Popen([opts.get('name','bin/jq'),'-nc',*args], executable=exe,
                                      cwd=root, env=env, stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p:
                    try:
                        # Keep the writer open until exit to detect speculative reads.
                        if stdin is None:
                            p.wait(timeout=2)
                        out, err = p.communicate(stdin, timeout=5)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.communicate()
                        outcomes.append((-1,b'',b'blocked'))
                    else:
                        outcomes.append((p.returncode,out,err))
            a,b = outcomes
            if label.startswith('suite-'):
                valid = a[0] == 0 and not a[2] and b'1 of 1 tests passed (0 malformed, 0 skipped)' in a[1]
            elif label.startswith('library-'):
                valid = a[0] == 3 and not a[1] and b'library should only have function definitions' in a[2]
            elif expected is None:
                valid = a[0] == 3 and not a[1] and b'module not found:' in a[2]
            else:
                valid = a[0] == 0 and not a[2] and json.loads(a[1]) == expected
            if not valid:
                raise ValueError((label, a, expected))
            if a != b:
                print(label, a, b)
            rows.append(dict(label=label, exact=a==b, codes=[r[0] for r in outcomes],
                             stdout=[r[1].decode() for r in outcomes], stderr=[r[2].decode() for r in outcomes]))
    if len(rows) != 71 or len({r['label'] for r in rows}) != len(rows):
        raise ValueError(('unexpected case count', len(rows)))
    print('jq home and library roots', sum(r['exact'] for r in rows), '/', len(rows))
    report.write_text(json.dumps(dict(binaries=identities,rows=rows), indent=2)+'\n')
    return int(not all(r['exact'] for r in rows))


if __name__ == '__main__':
    sys.exit(check(*(Path(arg).resolve() for arg in sys.argv[1:])))
