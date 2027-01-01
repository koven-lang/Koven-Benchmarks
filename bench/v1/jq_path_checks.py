"""Replay native jq origin, search-list and import behavior.

Usage: python3 -B jq_path_checks.py REF APP REPORT_JSON
Compare status, stdout and stderr. Report four unresolved directory-link paths
separately, accepting only the exact lexical spelling or the reference output.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def programs(root):
    child = root / '子 目录'
    child.mkdir()
    (root / 'alias').symlink_to(child, target_is_directory=True)
    for base, value in ((root, 'cwd'), (child, 'child')):
        (base / 'origin.jq').write_text('get_prog_origin')
        (base / 'lib').mkdir()
        (base / 'lib' / 'probe.jq').write_text('def probe: "'+value+'";')
        (base / 'local.jq').write_text('def local: "'+value+'";')
    (root / 'program-link').symlink_to(child / 'origin.jq')
    yield 'inline', root, ['get_prog_origin'], str(root)
    yield 'cwd-alias', root/'alias', ['get_prog_origin'], str(child)
    yield 'cwd-parent', child, ['get_prog_origin'], str(child)
    yield 'inline-with-L', root, ['-Llib','get_prog_origin'], str(root)
    for path, expected in (('origin.jq', root), ('./origin.jq', root), ('子 目录/origin.jq',child),
                            ('./子 目录//origin.jq',child), ('子 目录/../origin.jq',root),
                            (str(child/'origin.jq'),child), ('program-link',root), ('alias/origin.jq',child)):
        label = 'file absolute' if path.startswith('/') else 'file '+path
        yield label, root, ['-f',path], str(expected)
    (child / 'sub').mkdir()
    (root / 'link').symlink_to(child / 'sub', target_is_directory=True)
    yield 'file link/..', root, ['-f','link/../origin.jq'], str(child)
    yield 'library link/..', root, ['-Llink/..','get_search_list'], [str(child)]
    yield 'from-file', root, ['子 目录/origin.jq','--from-file'], str(child)
    yield 'parent', child, ['-f','../origin.jq'], str(root)
    yield 'L-relative', root, ['-L','lib','get_search_list'], [str(root/'lib')]
    yield 'L-absolute', root, ['-L'+str(root/'lib'),'get_search_list'], [str(root/'lib')]
    yield 'L-missing', root, ['-Lmissing','get_search_list'], ['missing']
    yield 'L-alias', root, ['-Lalias','get_search_list'], [str(child)]
    yield 'L-multiple', root, ['-Llib','-L','子 目录/lib','get_search_list'], [str(root/'lib'),str(child/'lib')]
    include = 'include "probe" {search:"lib"}; probe'
    yield 'inline-include', root, [include], 'cwd'
    for case, source, opts, result in (
        ('include', include, [], 'child'),
        ('include-dot', 'include "local" {search:"."}; local', [], 'cwd'),
        ('include-up', 'include "probe" {search:"../lib"}; probe', [], 'cwd'),
        ('include-absolute', 'include "probe" {search:"'+str(child/'lib')+'"}; probe', [], 'child'),
        ('include-L', 'include "probe"; probe', ['-Llib'], 'cwd'),
        ('include-multiple-L', 'include "probe"; probe', ['-Llib','-L子 目录/lib'], 'cwd'),
        ('include-L-search', include, ['-Llib'], 'child'),
        ('include-L-origin', 'include "probe"; [probe,get_prog_origin]', ['-L','lib'], ['cwd',str(child)]),
    ):
        path = child / (case+'.jq')
        path.write_text(source)
        yield case, root, [*opts,'-f',str(path.relative_to(root))], result


def nested(base):
    for d, val in ((base,'cwd'),(base/'src','src'),(base/'src/lib','first'),(base/'src/lib/sub','nested')):
        d.mkdir(exist_ok=True)
        (d/'leaf.jq').write_text('def leaf: "'+val+'";')
    (base/'src/lib/outer.jq').write_text('include "leaf" {search:"sub"}; def outer: [leaf,get_prog_origin];')
    (base/'src/lib/flat.jq').write_text('include "leaf" {search:"."}; def flat: leaf;')
    (base/'src/lib/data.json').write_text('{"id": 3}')
    for label, expr, flags, expect in [
        ('nested', 'include "outer" {search:"lib"}; outer', [], ['nested',str(base/'src')]),
        ('nested-dot', 'include "flat" {search:"lib"}; flat', [], 'cwd'),
        ('file-dot-slash', 'include "leaf" {search:"./"}; leaf', [], 'src'),
        ('file-local', 'include "leaf" {search:"."}; leaf', [], 'cwd'),
        ('import', 'import "leaf" as m {search:"lib"}; m::leaf', [], 'first'),
        ('data', 'import "data" as $v {search:"lib"}; $v', [], [{'id':3}]),
        ('shadow-L', 'include "leaf"; leaf', ['-Lsrc/lib'], 'cwd'),
        ('missing-search-L', 'include "leaf" {search:"missing"}; leaf', ['-Lsrc/lib'], None),
        ('cwd-L', 'include "leaf"; leaf', ['-L.'], 'cwd'),
    ]:
        (base/'src/p.jq').write_text(expr)
        yield label, base, [*flags, '-f','src/p.jq'], expect
    (base / 'src/lib/child.jq').write_text('def child: 3;')
    (base / 'src/extra.jq').write_text('include "child"; child')
    yield 'script-L', base, ['-Llib','-f','src/extra.jq'], 3
    yield 'array-search', base, ['include "child" {search:["absent","src/lib"]}; child'], 3


def libraries(root):
    for name, result in [('jq','.'),('','.'),('/','/'),('///','/'),('/jq','/'),
                         ('./jq','.'),('相 对/命令','相 对'),('../bin/jq','../bin'),
                         ('alias/./jq','alias/.'),('/a//b/c','/a//b'),('/a///jq','/a'),
                         ('bin/sub/jq//','bin/sub'),('a/../jq','a/..'),('jq/','.')]:
        yield 'argv0 '+name, root, ['get_jq_origin'], result, name
    first = root/'one'
    second = root/'two'
    for folder, value in ((root,'cwd'), (first,'first'), (second,'second')):
        folder.mkdir(exist_ok=True)
        (folder/'shared.jq').write_text('module {origin:"'+value+'"}; def shared: "'+value+'";')
        if folder != root:
            (folder/'probe.jq').write_text('def probe: "'+value+'";')
            (folder/'sample.json').write_text('"'+value+'"')
    (second/'late.jq').write_text('def late: "only-second";')
    (first/'pkg/jq').mkdir(parents=True)
    (first/'pkg/jq/main.jq').write_text('def pkg: "main";')
    (first/'pkg/pkg.jq').write_text('def pkg: "nested";')
    (second/'pkg.jq').write_text('def pkg: "flat";')
    (first/'config').write_text('x')
    pair = ['-Lone', '-L', 'two']
    for key, flags, expr, expected in (
        ('default', [], 'get_search_list', ['~/.jq','$ORIGIN/../lib/jq','$ORIGIN/../lib']),
        ('duplicate', ['-Lone','-L./one/','-Lmissing'], 'get_search_list',[str(first),str(first),'missing']),
        ('dot', ['-L.','-Lone/../two'], 'get_search_list',[str(root),str(second)]),
        ('file', ['-Lone/config'], 'get_search_list',[str(first/'config')]),
        ('empty', ['-L',''], 'get_search_list',['']),
        ('order', pair, 'include "probe"; probe','first'),
        ('reverse', ['-Ltwo','-Lone'], 'include "probe"; probe','second'),
        ('second-only', pair, 'include "late"; late','only-second'),
        ('missing-first', ['-Labsent','-Lone'], 'include "probe"; probe','first'),
        ('cwd-first', pair, 'include "shared"; shared','cwd'),
        ('meta', pair, '"shared" | modulemeta | .origin','first'),
        ('meta-second', pair, '"late" | modulemeta | .defs', ['late/0']),
        ('data-first', pair, 'import "sample" as $x; $x',['first']),
        ('import-first', pair, 'import "probe" as a; a::probe','first'),
        ('package', pair, 'include "pkg"; pkg','main'),
        ('no-module', pair, 'include "missing"; .',None),
        ('origin', [], 'include "probe" {search:"$ORIGIN/one"}; probe','first'),
    ):
        yield 'library '+key, root, [*flags,expr],expected,'jq'

    yield 'relative-origin', root, ['-L','$ORIGIN/../one','include "probe"; probe'],'first','two/custom-jq'
    (first/'bad.jq').mkdir()
    (second/'bad.jq').write_text('def bad: 42;')
    yield 'present-directory', root, [*pair,'include "bad"; bad'], None, 'jq'
    (root/'suite').write_text('include "probe"; probe\nnull\n"first"\n')
    yield 'run-tests', root, [*pair,'--run-tests','suite'], True, 'jq'


def search_edges(root):
    one, two, src = root/'one', root/'two', root/'src'
    for folder in (one, two, src):
        folder.mkdir()
    for folder, value in ((root,'cwd'), (src,'script'), (two,'second')):
        (folder/'near.jq').write_text('module {origin:"'+value+'"}; def near: "'+value+'";')
    for folder, value in ((src,'script'), (two,'second')):
        (folder/'test.jq').write_text('def test: "'+value+'";')
    (src/'nested.jq').write_text('include "near" {search:""}; def go: near;')
    yield 'empty-nested', root, ['-Lsrc','include "nested"; go'], 'script'
    yield 'empty-inline', root, ['include "near" {search:""}; near'], 'cwd'
    for label, search in (('empty-file','""'), ('empty-list','["","../two"]')):
        (src/'p.jq').write_text('include "near" {search:'+search+'}; near')
        yield label, root, ['-f','src/p.jq'], 'script'
    (src/'p.jq').write_text('include "test"; test')
    yield 'empty-L', root, ['-L','','-Ltwo','-f','src/p.jq'], 'script'
    # modulemeta has no importing file and skips an empty -L path.
    yield 'empty-meta', root, ['-L','','-Ltwo','"near" | modulemeta | .origin'], 'second'

    # A non-directory jq entry blocks the nested fallback within this root.
    (one/'next').mkdir()
    (one/'next/next.jq').write_text('def go: "nested";')
    (two/'next.jq').write_text('def go: "second";')
    flags = ['-Lone','-Ltwo','include "next"; go']
    yield 'missing-package-dir', root, flags, 'nested'
    (one/'next/jq').write_text('regular file')
    yield 'blocked-package-dir', root, flags, 'second'
    yield 'blocked-package-only', root, ['-Lone','include "next"; go'], None


def lookup_failures(root):
    # Only ENOENT permits the next spelling under this same library.
    # Other lookup failures must continue at the next library instead.
    first, last = root/'first', root/'last'
    (first/'m/jq').mkdir(parents=True)
    last.mkdir()
    (root/'file').write_text('regular')
    for ext, expr in (('jq', 'include "m"; value'), ('json', 'import "m" as $m; $m')):
        def module(place):
            return f'def value: "{place}";' if ext == 'jq' else f'"{place}"'

        (last/f'm.{ext}').write_text(module('last'))
        (first/f'm/m.{ext}').write_text(module('nested'))
        main = first/f'm/jq/main.{ext}'
        main.write_text(module('main'))
        for link, same in ((first/f'm.{ext}', 'main'), (main, 'nested')):
            if link == main:
                main.unlink()
            for label, target in (('missing', root/'absent/child'), ('blocked', root/'file/child'),
                                  ('loop', link.name), ('long', 'x'*256)):
                link.symlink_to(target)
                want = same if label == 'missing' else 'last'
                yield f'{ext}-{same}-{label}', root, ['-Lfirst', '-Llast', expr], want if ext == 'jq' else [want]
                link.unlink()

        if os.geteuid() == 0:
            continue
        # Even with a readable nested module, denied traversal skips this root.
        path = first/f'm.{ext}'
        args = ['-Lfirst', '-Llast', expr]
        hidden = root/'hidden'
        hidden.mkdir(exist_ok=True)
        (hidden/path.name).write_text(module('hidden'))
        for label, folder in (('parent', first), ('link', hidden)):
            if folder == hidden:
                path.symlink_to(hidden/path.name)
            folder.chmod(0)
            try:
                yield f'{ext}-deny-{label}', root, args, 'last' if ext == 'jq' else ['last']
            finally:
                folder.chmod(0o700)
        path.unlink()
        # A visible but unreadable file wins, even with a readable fallback.
        path.write_text(module('first'))
        path.chmod(0)
        yield f'{ext}-deny-file', root, args, None


def check(ref, app, report):
    identities = [sha256(path.read_bytes()).hexdigest() for path in (ref, app)]
    if identities[0] == identities[1]:
        raise ValueError('expected distinct jq binaries')
    rows = []
    for group in (programs, nested, libraries, search_edges, lookup_failures):
        with TemporaryDirectory(dir=report.parent) as work:
            base = Path(work)
            # The stdlib cannot recover the target of a directory link.
            lexical = {'file alias/origin.jq': str(base/'alias'), 'L-alias': [str(base/'alias')],
                       'file link/..': str(base), 'library link/..': [str(base)]}
            for label, cwd, args, expected, *names in group(base):
                argv = [names[0] if names else 'jq', '-nc', *args]
                results = []
                for exe in (ref, app):
                    p = subprocess.run(argv, executable=exe, cwd=cwd, input=b'', timeout=5,
                                       env=dict(os.environ, HOME=work, LC_ALL='C', PWD='/unrelated'), capture_output=True)
                    results.append((p.returncode, p.stdout, p.stderr))
                a, b = results
                if label == 'present-directory':
                    valid = a[0] == 3 and not a[1] and b"error loading data file" in a[2]
                elif label.endswith('-deny-file'):
                    valid = a[0] == 3 and not a[1] and b'Permission denied' in a[2]
                elif expected is None:
                    valid = a[0] == 3 and not a[1] and b'module not found:' in a[2]
                elif label == 'run-tests':
                    valid = a[0] == 0 and not a[2] and b'1 of 1 tests passed' in a[1]
                else:
                    valid = a[0] == 0 and not a[2] and json.loads(a[1]) == expected
                if not valid:
                    raise ValueError((label, argv, a, expected))
                known = False
                if label in lexical and a != b:
                    known = (b[0] == 0 and not b[2] and
                             b[1] == (json.dumps(lexical[label], ensure_ascii=False)+'\n').encode())
                if a != b and not known:
                    print(label, a, b)
                rows.append(dict(label=label, group=group.__name__, exact=a==b, lexical=known,
                                 status=[a[0],b[0]], stdout=[r[1].decode() for r in results],
                                 stderr=[r[2].decode() for r in results]))
    count = 106
    if os.geteuid() == 0:
        print('skipping six permission cases as root')
        count = 100
    if len(rows) != count or len({r['label'] for r in rows}) != len(rows):
        raise ValueError('unexpected case inventory')
    print('jq origin and libraries', sum(r['exact'] for r in rows), '/', len(rows),
          'lexical only', sum(r['lexical'] for r in rows))
    report.write_text(json.dumps(dict(binaries=identities, rows=rows), indent=2)+'\n')
    return int(not all(r['exact'] or r['lexical'] for r in rows))


if __name__ == '__main__':
    sys.exit(check(*(Path(arg).resolve() for arg in sys.argv[1:])))
