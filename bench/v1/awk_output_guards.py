"""A failed output open must never enable a destructive getline fallback."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


SOURCE = ('BEGIN { print "bad" > ARGV[1]; if ((getline a < ("./" ARGV[1])) {test}) '
          '{ print "corrupt" > "out"; close("out") } }')


def trial(exe, kind, test, root):
    with tempfile.TemporaryDirectory(dir=root) as temp:
        work = Path(temp)
        out = work/'out'
        out.write_bytes(b'old\n')
        target = work/'blocked'
        path = target.name
        if kind == 'loop':
            target.symlink_to(path)
        elif kind == 'long':
            path = 'x'*300
        elif kind == 'readonly':
            target.write_bytes(b'prior\n')
            target.chmod(0o444)
        else:
            target.mkdir()
            target.chmod(0o555 if kind == 'no-write' else 0)
            if kind != 'dir':
                path += '/child'
        try:
            p = subprocess.run([exe,SOURCE.replace('{test}', test),path], input=b'', capture_output=True, timeout=8, cwd=work)
        finally:
            if kind in ('dir', 'no-access', 'no-write'):
                target.chmod(0o700)
        if kind == 'readonly' and target.read_bytes() != b'prior\n':
            raise ValueError('read-only target overwritten')
        if kind in ('dir', 'no-access', 'no-write') and list(target.iterdir()):
            raise ValueError('unexpected output file')
        return dict(exit=p.returncode, stdout=p.stdout.hex(), stderr=p.stderr.hex(), out=out.read_bytes().hex())


def run(ref, app, report):
    rows = []
    cases = ['loop', 'long']
    if os.geteuid() != 0:
        cases += ['dir', 'no-access', 'no-write', 'readonly']
    else:
        print('skipping four permission cases as root')
    checks = [(kind, '== 0') for kind in cases]
    # On an unresolvable path even the error branch must be unreachable.
    checks.extend((kind, '< 0') for kind in cases if kind not in ('no-write', 'readonly'))
    if 'readonly' in cases:
        checks.extend([('readonly', '> 0'), ('readonly', '< 0')])
    for kind, test in checks:
        reference, candidate = [trial(exe,kind,test,report.parent) for exe in (ref,app)]
        if reference['exit'] != 1 or reference['stdout'] or not reference['stderr'] or reference['out'] != b'old\n'.hex():
            raise ValueError((kind,reference))
        protected = (candidate['exit'] == 1 and not candidate['stdout'] and bool(candidate['stderr'])
                     and candidate['out'] == reference['out'])
        rows.append(dict(kind=kind, test=test, reference=reference, candidate=candidate, protected=protected))
    report.write_text(json.dumps(rows, indent=2)+'\n')
    print('failed-open guards', sum(r['protected'] for r in rows), '/', len(rows))
    return int(any(not r['protected'] for r in rows))


if __name__ == '__main__':
    sys.exit(run(*(Path(x).resolve() for x in sys.argv[1:])))
