"""Observe GoAWK file visibility at open, flush and close, plus rejected writes."""
from hashlib import sha256
import json
import sys
from pathlib import Path

from awk_input_checks import invoke


def cases():
    for op in ('>', '>>'):
        # After a rejected open, even an explicit close must be unreachable.
        for path in ('.', 'dir', 'dir/', 'dir/.', 'dir//', ''):
            files = {'dir/seed': b'', 'out': b'old\n'}
            source = ('BEGIN { print "before"; print "bad" '+op+' ARGV[1]; print "after"; '
                      'print "new" > "out"; close("out"); print 1/0 }')
            reason = 'is a directory' if path else 'no such file or directory'
            err = ('output redirection error: open '+path+': '+reason+'\n').encode()
            yield path, source, files, b'before\n', err, files

        # Use a distinct stream name for the same file. Reopen after each
        # observation so a previously buffered reader cannot affect the result.
        for files in ({}, {'out': b'old\n'}):
            prefix = files.get('out', b'') if op == '>>' else b''
            first = b'1 old\n' if prefix else b'0 \n'
            for flush in ('fflush(ARGV[1])', 'close(ARGV[1])'):
                source = ('BEGIN { print "new" '+op+' ARGV[1]; print (getline a < "./out"), a; '
                          'print close("./out"); print '+flush+'; '
                          'print (getline b < "./out"), b; print close("./out"); print 1/0 }')
                after = b'0\n'+(b'1 old\n' if prefix else b'1 new\n')+b'0\n'
                stdout = first+b'0\n'+after
                yield 'out', source, files, stdout, b'division by zero\n', {'out': prefix+b'new\n'}


def writers():
    for flush in ('close', 'fflush'):
        # The first descriptor overwrites six bytes without removing the seventh.
        # Stale EOF or old data would enable an unrelated destructive close.
        for initial in ({'d/in': b'old\n'}, {'d/seed': b''}):
            files = dict(initial, out=b'old\n')
            source = ('BEGIN { print "first" > "d/in"; print "second" > "d//in"; '+flush+'("d//in"); '
                      'if ((getline a < "./d/in")!=1 || a!="second") { print "corrupt" > "out"; close("out") }; '
                      'print a; close("d//in") }')
            yield source, files, b'second\n', {**files, 'd/in': b'first\n\n'}
        # A valid pending create must not hide an explicitly published sibling.
        for op in ('>', '>>'):
            source = ('BEGIN { print "first" '+op+' "new"; print "second" > "out"; '+flush+'("out"); '
                      'print (getline a < "./out"), a; close("out"); print "last" >> "out" }')
            yield source, {'out': b'old\n'}, b'1 second\n', {'out': b'second\nlast\n', 'new': b'first\n'}

    # Each reopen with > truncates again, even if another output is pending.
    for tail, contents in (('> "./f"; close("./f")', b'two\n'),
                           ('>> "./f"; close("./f")', b'good\ntwo\n'),
                           ('> "./f"; close("./f"); print "X" > "f"; close("f")', b'X\n')):
        source = 'BEGIN { print "ok" > "new"; print "good" > "f"; close("f"); print "two" '+tail+' }'
        yield source, {'f': b'old\n'}, b'', {'f': contents, 'new': b'ok\n'}

    # Replaying the first stream's already flushed prefix would throw away
    # sibling bytes and allow a destructive getline branch.
    for op in ('>', '>>'):
        for word in ('twZ', 'two', 't', 'two-more'):
            source = ('BEGIN { print "x" > "f"; print "'+word+'" > "./f"; fflush("f"); fflush("./f"); '
                      'print "Z" '+op+' "f"; close("f"); close("./f"); '
                      'if ((getline a < "f")==1 && a=="x") { print "corrupt" > "out"; close("out") }; print a }')
            files = {'f': b'old\n', 'out': b'keep\n'}
            result = (word+'\n').encode()[:2]+b'Z\n'+(word+'\n').encode()[4:]
            yield source, files, result.split(b'\n')[0]+b'\n', dict(files, f=result)
    # Offsets are measured in bytes. A later truncation can leave a hole.
    for word, result in (('abcdef', b'abcdZ\n\n'), ('q', b'q\n\x00\x00Z\n')):
        source = ('BEGIN { print "中" > "f"; fflush("f"); print "'+word+'" > "./f"; close("./f"); '
                  'print "Z" > "f"; close("f") }')
        yield source, {}, b'', {'f':result}

    # An empty write after a sibling truncates must not create a sparse tail.
    source = ('BEGIN { print "long" > "f"; fflush("f"); print "y" > "./f"; fflush("./f"); '
              'printf "" > "f"; close("f"); close("./f") }')
    yield source, {'f': b'old\n'}, b'', {'f': b'y\n'}

    # A previously flushed stream may advance before the newly opened
    # truncating writer actually closes. Its post-open bytes must survive.
    for first, result in (('x', b'y\nZ'), ('long', b'y\n\x00\x00\x00Z')):
        source = ('BEGIN { print "'+first+'" > "f"; fflush("f"); print "y" > "./f"; '
                  'printf "Z" > "f"; close("f"); close("./f") }')
        yield source, {'f': b'old\n'}, b'', {'f': result}

    # Use explicit order. GoAWK may flush either stream first for fflush().
    for files in ({}, {'f': b'oldoldold\n'}):
        for left in ('>', '>>'):
            for right in ('>', '>>'):
                for a, b in (('one','second'), ('first','two')):
                    start = 'BEGIN { print "'+a+'" '+left+' "f"; print "'+b+'" '+right+' "./f"; '
                    for first, last in (('f', './f'), ('./f', 'f')):
                        result = files.get('f', b'') if left == right == '>>' else b''
                        for name in (first, last):
                            op, part = (left, a) if name == 'f' else (right, b)
                            data = (part+'\n').encode()
                            result = result+data if op == '>>' else data+result[len(data):]
                        ends = [f'close("{first}"); close("{last}")', f'fflush("{first}"); close("{last}"); close("{first}")']
                        if first == 'f':
                            ends.append('fflush("f"); close("f"); close("./f")')
                        for end in ends:
                            yield start+end+' }', files, b'', {'f': result}


def interrupted():
    source = 'BEGIN { print "ok" > "new"; print "good" > "f"; close("f"); print 1/0 }'
    yield source, {'new': b'ok\n', 'f': b'good\n'}
    # The second open truncates immediately. Even on abort, closing its
    # pending bytes overwrites the earlier explicit append.
    for statements in ('print "ok" >> "f"; print "later" > "./f"', 'print "later" > "./f"; print "ok" >> "f"'):
        for action in ('fflush', 'close'):
            source = 'BEGIN { '+statements+'; '+action+'("f"); print 1/0 }'
            yield source, {'f': b'later\n'}


def boundaries(ref, app, root):
    # A command observes all writes, even when the command exits nonzero.
    # If the alias reader sees EOF it can take an unwanted fallback branch.
    for command, status in (("true", 0), ("false", 1)):
        source = ('BEGIN { print "now" > "f"; print system("'+command+'"); '
                  'if ((getline a < "./f")<=0) print "fallback" > "g"; print a }')
        files = {"f": b"old\n", "g": b"protected\n"}
        args = ["-Escript"]
        a, b = [invoke(exe, args, source, files, b"", root) for exe in (ref, app)]
        expected = dict(exit=0, stdout=f"{status}\nnow\n".encode().hex(), stderr="",
                        files={"f": b"now\n".hex(), "g": files["g"].hex()})
        if a != expected:
            raise ValueError((source, a))
        yield dict(source=source, args=args, reference=a, candidate=b, match=a == b)

    # Bare print sends $0 and ORS separately even in CSV/TSV mode.
    for mode, sep in (("csv", ","), ("tsv", "\\t")):
        for n in (65535, 65536, 65537):
            source = ('BEGIN { $0="'+sep+'" sprintf("%0'+str(n)+'d",7); print > "f"; '
                      'if ((getline a < "./f")>0 && length(a)<length($0)) print "partial" > "g"; print length(a) }')
            args = ["-o",mode,"-Escript"]
            a, b = [invoke(exe,args,source,{"g":b"protected\n"},b"",root) for exe in (ref,app)]
            if a["exit"] or a["stderr"] or a["files"]["g"] != b"protected\n".hex():
                raise ValueError((source,mode))
            for result in (a,b):
                result["files"] = {k: sha256(bytes.fromhex(v)).hexdigest() for k,v in result["files"].items()}
            yield dict(source=source, args=args, reference=a, candidate=b, match=a == b)

    # Truncate through an alias after the CSV encoder has filled the file
    # buffer. The original writer must still hold the unflushed suffix.
    for mode in ("csv", "tsv", "csv separator=中"):
        for n in (65535, 65536, 65537, 131073, 150000):
            for field in (f'sprintf("%{n}s","a")', f'sprintf("%0{n}d",7)', f'"x",sprintf("%0{n}d",7)'):
                source = ('BEGIN { print '+field+', "b" > "f"; printf "z" > "./f"; '
                          'close("./f"); close("f") }')
                args = ["-o", mode, "-Escript"]
                a, b = [invoke(exe, args, source, {}, b"", root) for exe in (ref, app)]
                if a["exit"] or a["stderr"] or a["stdout"] or len(a["files"]["f"]) <= 2*n:
                    raise ValueError((source, mode))
                for result in (a, b):
                    result["files"] = {k: sha256(bytes.fromhex(v)).hexdigest() for k,v in result["files"].items()}
                yield dict(source=source, args=args, reference=a, candidate=b, match=a == b)


def run(ref, app, report):
    rows = []
    for path, source, files, stdout, stderr, result in cases():
        args = ['-Escript', path]
        reference, candidate = [invoke(exe,args,source,files,b'',report.parent) for exe in (ref,app)]
        expected = dict(exit=1, stdout=stdout.hex(), stderr=stderr.hex(),
                        files={k:v.hex() for k,v in result.items()})
        if reference != expected:
            raise ValueError((source, args, reference, expected))
        rows.append(dict(args=args, source=source, initial={k:v.hex() for k,v in files.items()},
                         reference=reference, candidate=candidate, match=reference==candidate))
    for source, files, stdout, result in writers():
        args = ['-Escript']
        reference, candidate = [invoke(exe,args,source,files,b'',report.parent) for exe in (ref,app)]
        expected = dict(exit=0, stdout=stdout.hex(), stderr='', files={k:v.hex() for k,v in result.items()})
        if reference != expected:
            raise ValueError((source, reference, expected))
        rows.append(dict(args=args, source=source, initial={k:v.hex() for k,v in files.items()},
                         reference=reference, candidate=candidate, match=reference==candidate))
    # Runtime errors also drain the writers that have not been closed.
    for source, result in interrupted():
        args = ['-Escript']
        files = {'f': b'old\n'}
        reference, candidate = [invoke(exe,args,source,files,b'',report.parent) for exe in (ref,app)]
        expected = dict(exit=1, stdout='', stderr=b'division by zero\n'.hex(),
                        files={k:v.hex() for k,v in result.items()})
        if reference != expected:
            raise ValueError((source, reference, expected))
        rows.append(dict(args=args, source=source, initial={'f': files['f'].hex()}, reference=reference,
                         candidate=candidate, match=reference==candidate))
    rows.extend(boundaries(ref, app, report.parent))
    if len(rows) != 182:
        raise ValueError(len(rows))
    report.write_text(json.dumps(rows, indent=2)+'\n')
    passed = sum(r['match'] for r in rows)
    print('output checks', len(rows), 'upstream matches', passed)
    return int(passed != len(rows))


if __name__ == '__main__':
    sys.exit(run(*(Path(x).resolve() for x in sys.argv[1:])))
