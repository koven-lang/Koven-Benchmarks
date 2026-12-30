"""Observe GoAWK file visibility at open, flush and close, plus rejected writes."""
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
            yield path, source, files, b'before\n', err, files, b'before\n'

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
                # Read actual bytes until commit. A separate writer can make
                # the same file visible under another spelling at any time.
                local = (b'1 old\n0\n' if files else b'-1 \n-1\n')+after
                yield 'out', source, files, stdout, b'division by zero\n', {'out': prefix+b'new\n'}, local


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
    yield source, {'new': b'ok\n', 'f': b'good\n'}, b'good\n'
    # An explicitly committed append must not apply a pending truncation.
    for statements in ('print "ok" >> "f"; print "later" > "./f"', 'print "later" > "./f"; print "ok" >> "f"'):
        for action in ('fflush', 'close'):
            source = 'BEGIN { '+statements+'; '+action+'("f"); print 1/0 }'
            yield source, {'f': b'later\n'}, b'old\nok\n'


def run(ref, app, report):
    rows = []
    for path, source, files, stdout, stderr, result, local in cases():
        args = ['-Escript', path]
        reference, candidate = [invoke(exe,args,source,files,b'',report.parent) for exe in (ref,app)]
        expected = dict(exit=1, stdout=stdout.hex(), stderr=stderr.hex(),
                        files={k:v.hex() for k,v in result.items()})
        if reference != expected:
            raise ValueError((source, args, reference, expected))
        rows.append(dict(args=args, source=source, initial={k:v.hex() for k,v in files.items()},
                         reference=reference, candidate=candidate, match=reference==candidate,
                         contract=candidate==dict(reference, stdout=local.hex())))
    for source, files, stdout, result in writers():
        args = ['-Escript']
        reference, candidate = [invoke(exe,args,source,files,b'',report.parent) for exe in (ref,app)]
        expected = dict(exit=0, stdout=stdout.hex(), stderr='', files={k:v.hex() for k,v in result.items()})
        if reference != expected:
            raise ValueError((source, reference, expected))
        rows.append(dict(args=args, source=source, initial={k:v.hex() for k,v in files.items()},
                         reference=reference, candidate=candidate, match=reference==candidate,
                         contract=candidate==reference))
    # Only the explicitly published stream is committed on a local abort.
    for source, result, committed in interrupted():
        args = ['-Escript']
        files = {'f': b'old\n'}
        reference, candidate = [invoke(exe,args,source,files,b'',report.parent) for exe in (ref,app)]
        expected = dict(exit=1, stdout='', stderr=b'division by zero\n'.hex(),
                        files={k:v.hex() for k,v in result.items()})
        if reference != expected:
            raise ValueError((source, reference, expected))
        local = dict(expected, files={'f': committed.hex()})
        rows.append(dict(args=args, source=source, initial={'f': files['f'].hex()}, reference=reference,
                         candidate=candidate, match=reference==candidate, contract=candidate==local))
    if len(rows) != 129:
        raise ValueError(len(rows))
    report.write_text(json.dumps(rows, indent=2)+'\n')
    passed = sum(r['match'] for r in rows)
    protected = sum(r['contract'] for r in rows)
    print('output checks', len(rows), 'upstream matches', passed, 'local contract', protected)
    return int(protected != len(rows))


if __name__ == '__main__':
    sys.exit(run(*(Path(x).resolve() for x in sys.argv[1:])))
