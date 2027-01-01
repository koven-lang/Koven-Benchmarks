"""File read limits must abort before an AWK fallback can destroy the input."""
from pathlib import Path
from awk_input_checks import invoke
from hashlib import sha256
import json, os, subprocess, sys, tempfile

SIZE = 67108865
FIRST = b'one\ntwo\n'
FALLBACK = 'BEGIN { if ((getline t)<0) print "fallback" > ARGV[1] }'
RETRY = 'BEGIN { print (getline t); print (getline t), t }'


def snapshot(path):
    size = path.stat().st_size
    with path.open('rb') as f:
        digest = sha256()
        while block := f.read(1 << 20):
            digest.update(block)
    return dict(size=size, sha256=digest.hexdigest())


def trial(exe, args, source, root):
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp)
        (work/'script').write_text(source)
        (work/'tail').write_text('next\n')
        if args[1]=='large':
            path = work/'large'
            with path.open('wb') as f:
                f.write(FIRST)
                f.truncate(SIZE)
            before = snapshot(path)
        else:
            (work/'loop').symlink_to('loop')
            before = None
        p = subprocess.run([exe,*args],input=b'stdin\n',capture_output=True,cwd=work,timeout=8)
        if args[1] == 'loop' and os.readlink(work/'loop') != 'loop':
            raise ValueError("loop link changed after failed input")
        after = snapshot(path) if before else None
        if p.returncode < 0:
            raise ValueError((exe,args,p))
        return dict(exit=p.returncode,stdout=p.stdout.hex(),stderr=p.stderr.hex(),before=before,after=after)


def run(ref, app, report):
    rows = []
    redirected = FALLBACK.replace('getline t', 'getline t < ARGV[1]')
    for flag in ('-fscript', '-Escript'):
        for source, name, extra in ((FALLBACK, 'large', []), (redirected, 'large', []),
                                    (RETRY, 'large', []), (RETRY, 'loop', []), (RETRY, 'loop', ['tail'])):
            args = [flag, name, *extra]
            reference = trial(ref, args, source, report.parent) if source != RETRY else None
            if reference and (reference['exit'] or reference['stdout'] or reference['stderr']
                              or reference['before'] != reference['after']):
                raise ValueError(reference)
            actual = trial(app, args, source, report.parent)
            message = b'file is larger than maxBytes\n' if name == 'large' else b'too many levels of symbolic links\n'
            protected = (actual['exit'] == 1 and not actual['stdout'] and actual['stderr'] == message.hex()
                         and actual['before'] == actual['after'])
            rows.append(dict(args=args, source=source, reference=reference, candidate=actual, protected=protected))

    # A runtime error ends the script, but must not drop prior output.
    for path in ('file=1', 'ordinary'):
        for initial in ({}, {path:b'prior\n'}):
            for abort in ('print 1/0', 'print (getline x < ARGV[1])', 'NF=-1', 'NF=1000001',
                          'ARGC=1000001', '$1000001=1', 'printf "%q",1', 'printf "%"', 'printf "%s"',
                          'OUTPUTMODE="bad"', 'INPUTMODE="csv header=bad"', 'INPUTMODE="csv separator=xx"',
                          's="["; print ("test" ~ s)', 'print @"no"'):
                source = 'BEGIN { print "pending" > ARGV[1]; '+abort+'; print "unreachable" }'
                a, b = [invoke(exe,['-Escript', path],source,initial,b'',report.parent) for exe in (ref,app)]
                if a['exit'] != 1 or not a['stderr'] or a['stdout'] or a['files'] != {path:b'pending\n'.hex()}:
                    raise ValueError((source, a))
                rows.append(dict(source=source, path=path, initial={k:v.hex() for k,v in initial.items()},
                                 reference=a, actual=b, protected=a == b))
    # The direct interpreter rejects unsupported commands without running
    # them. It must still preserve earlier file writes on the way out.
    for statement in ('"printf hello" | getline s', 'print "hello" | "printf hello"; close("printf hello")'):
        for op in (">", ">>"):
            source = 'BEGIN { print "written" '+op+' "f"; '+statement+' }'
            actual = invoke(app, ["-Escript"], source, {"f": b"protected\n"}, b"", report.parent)
            prefix = b"protected\n" if op == ">>" else b""
            expected = dict(exit=64, stdout="", stderr=b"goawk: unsupported: external command printf hello\n".hex(),
                            files={"f": (prefix+b"written\n").hex()})
            rows.append(dict(source=source, actual=actual, protected=actual == expected))
    if len(rows) != 70:
        raise ValueError("missing local file protection cases")
    report.write_text(json.dumps(rows, indent=2)+'\n')
    print('local protections', sum(row['protected'] for row in rows), '/', len(rows))
    return int(not all(row['protected'] for row in rows))


if __name__ == '__main__':
    sys.exit(run(*(Path(x).resolve() for x in sys.argv[1:])))
