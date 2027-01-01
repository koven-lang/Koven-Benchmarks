"""A failed output open must never enable a destructive getline fallback."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


SOURCE = ('BEGIN { print "bad" > ARGV[1]; if ((getline a < ("./" ARGV[1])) {test}) '
          '{ print "corrupt" > "out"; close("out") } }')


def trial(exe, kind, source, root, run=subprocess.run):
    with tempfile.TemporaryDirectory(dir=root) as temp:
        work = Path(temp)
        out = work/'out'
        out.write_bytes(b'old\n')
        target = work/'blocked'
        path = target.name
        if kind in ('loop', 'loop-slash'):
            target.symlink_to(path)
            if kind == 'loop-slash':
                path += '/sub/'
        elif kind in ('file-parent', 'missing-parent'):
            # Both links look identical to a caller that only checks the
            # visible parent. The failed sink knows which lookup failed.
            if kind == 'file-parent':
                (work/'parent').write_bytes(b'keep')
            target.symlink_to('parent/child')
        elif kind == 'long':
            path = 'x'*300
        elif kind in ('readonly', 'link'):
            original = work/'original' if kind == 'link' else target
            original.write_bytes(b'prior\n')
            original.chmod(0o444)
            if kind == 'link':
                target.symlink_to(original.name)
        else:
            target.mkdir()
            target.chmod(0o555 if kind == 'no-write' else 0)
            if kind != 'dir':
                path += '/child'
        try:
            p = run([exe,source,path], input=b'', capture_output=True, timeout=8, cwd=work)
        finally:
            if kind in ('dir', 'no-access', 'no-write'):
                target.chmod(0o700)
        if kind in ('file-parent', 'missing-parent'):
            if os.readlink(target) != 'parent/child':
                raise ValueError("link changed")
            if kind == 'file-parent' and (work/'parent').read_bytes() != b'keep':
                raise ValueError("parent changed")
            if kind == 'missing-parent' and os.path.lexists(work/'parent'):
                raise ValueError("unexpected output parent")
        if kind in ('loop', 'loop-slash') and os.readlink(target) != target.name:
            raise ValueError("loop link changed")
        if kind == 'link' and (not target.is_symlink() or os.readlink(target) != 'original'):
            raise ValueError('symbolic link replaced')
        if kind in ('readonly', 'link') and target.read_bytes() != b'prior\n':
            raise ValueError('read-only target overwritten')
        if kind in ('dir', 'no-access', 'no-write') and list(target.iterdir()):
            raise ValueError('unexpected output file')
        prior = work/'prior'
        return dict(exit=p.returncode, stdout=p.stdout.hex(), stderr=p.stderr.hex(),
                    out=out.read_bytes().hex(), prior=prior.read_bytes().hex() if prior.exists() else None)


def alias_reads(exe, alias, root):
    # A pending create cannot hide a successful, explicit close of another
    # file. The kernel resolves links and "..", even across directory links.
    with tempfile.TemporaryDirectory(dir=root) as temp:
        work = Path(temp)
        (work/'d').mkdir()
        (work/'link').symlink_to('f')
        (work/'f').write_bytes(b'old\n')
        (work/'out').write_bytes(b'keep\n')
        source = ('BEGIN { print "ok" > "new"; print "good" > "f"; close("f"); '
                  'if ((getline a < ARGV[1])!=1 || a!="good") { print "corrupt" > "out"; close("out") }; print a }')
        p = subprocess.run([exe,source,alias], input=b'', capture_output=True, timeout=8, cwd=work)
        return dict(exit=p.returncode, stdout=p.stdout.hex(), stderr=p.stderr.hex(),
                    files={k:(work/k).read_bytes().hex() for k in ('f', 'new', 'out')})


def run(ref, app, report):
    rows = []
    cases = ['loop', 'loop-slash', 'long', 'file-parent', 'missing-parent']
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
        reference, candidate = [trial(exe,kind,SOURCE.replace('{test}',test),report.parent) for exe in (ref,app)]
        if reference['exit'] != 1 or reference['stdout'] or not reference['stderr'] or reference['out'] != b'old\n'.hex():
            raise ValueError((kind,reference))
        protected = (candidate['exit'] == 1 and not candidate['stdout'] and bool(candidate['stderr'])
                     and candidate['out'] == reference['out'])
        if kind in ('file-parent', 'missing-parent', 'loop-slash'):
            protected = protected and candidate == reference
        rows.append(dict(kind=kind, test=test, reference=reference, candidate=candidate, protected=protected))
    for alias in ('link', 'd/../f', './f'):
        reference, candidate = [alias_reads(exe, alias, report.parent) for exe in (ref,app)]
        if reference['exit'] or reference['stdout'] != b'good\n'.hex() or reference['files']['out'] != b'keep\n'.hex():
            raise ValueError((alias,reference))
        rows.append(dict(kind='alias', alias=alias, reference=reference, candidate=candidate, protected=candidate==reference))
    report.write_text(json.dumps(rows, indent=2)+'\n')
    print('failed-open guards', sum(r['protected'] for r in rows), '/', len(rows))
    return int(any(not r['protected'] for r in rows))


if __name__ == '__main__':
    sys.exit(run(*(Path(x).resolve() for x in sys.argv[1:])))
