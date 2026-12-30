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
    # A second writer has made data visible while the first one is still pending.
    # A stale simulated EOF here would execute an unrelated destructive close.
    for flush in ('close', 'fflush'):
        args = ['-Escript']
        files = {'d/in': b'old\n', 'out': b'old\n'}
        end = 'print a }' if flush == 'close' else 'print a; close("d//in") }'
        source = ('BEGIN { print "first" > "d/in"; print "second" > "d//in"; '+flush+'("d//in"); '
                  'if ((getline a < "./d/in")==0) { print "corrupt" > "out"; close("out") }; '+end)
        reference, candidate = [invoke(exe,args,source,files,b'',report.parent) for exe in (ref,app)]
        # The upstream descriptor overwrites six bytes without removing the seventh.
        # The local whole-file flush replaces the file. Neither may write to out.
        expected = dict(exit=0, stdout=b'second\n'.hex(), stderr='',
                        files={'d/in': b'first\n\n'.hex(), 'out': b'old\n'.hex()})
        if reference != expected:
            raise ValueError((source, reference, expected))
        local = dict(expected, files={'d/in': b'first\n'.hex(), 'out': b'old\n'.hex()})
        rows.append(dict(args=args, source=source, initial={k:v.hex() for k,v in files.items()},
                         reference=reference, candidate=candidate, match=reference==candidate,
                         contract=candidate==local))
    if len(rows) != 22:
        raise ValueError(len(rows))
    report.write_text(json.dumps(rows, indent=2)+'\n')
    passed = sum(r['match'] for r in rows)
    protected = sum(r['contract'] for r in rows)
    print('output checks', len(rows), 'upstream matches', passed, 'local contract', protected)
    return int(protected != len(rows))


if __name__ == '__main__':
    sys.exit(run(*(Path(x).resolve() for x in sys.argv[1:])))
