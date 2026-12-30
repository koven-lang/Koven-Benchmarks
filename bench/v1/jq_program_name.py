"""Replay SPEC-1539 atoms on stdin and with native or host-supplied argv[0].

Usage: python3 -B jq_program_name.py REF APP ATOMS_JSON REPORT_JSON
Use subprocess executable= to set argv[0] independently of the binary path.
"""
from hashlib import sha256
import json
from pathlib import Path
import platform
import subprocess
import sys
from tempfile import TemporaryDirectory


CORPUS = 'd34cb7cd5f4c55874d549c8f12110b8a7de557e836f077585e9bdf15787e3332'
NAMES = ('jq', '/opt/probe/bin/jq', 'alias-jq')
OPTIONS = ['-nc', '--slurpfile', 'x', 'input', '$x']


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def run(binary, name, work, options=OPTIONS, data=b'', host=False):
    args = ['--host-program', name] if host else []
    p = subprocess.run([name, *args, *options], executable=binary, input=data, cwd=work,
                       capture_output=True, timeout=5)
    return p.returncode, p.stdout, p.stderr


def stdin_cases(atoms):
    for atom in atoms:
        yield bytes.fromhex(atom['input']), atom['rejected']
    # A closing delimiter or separator rejects an immediately adjacent atom.
    # Whitespace or a completed container allows earlier output to survive.
    for suffix in (b']', b'}', b':', b','):
        for prefix in (b'1', b'1 ', b'[]', '"雪"\ntrue'.encode()):
            yield prefix + suffix, True


def input_edges(ref, app, work):
    # Parsing a positional input uses line buffers. --slurpfile reads the
    # entire byte sequence, even when a NUL precedes the final line ending.
    bom = b'\xef\xbb\xbf'
    cases = [bom*2+b'1', bom*3+b'1', b' '+bom+b'1', bom+b'1true']
    for text in (b'1\0true', b'true\0', b'1\0', b'true\0false', b'1\0true 2', b'"x\0y"'):
        cases.extend((text, text+b'\n'))
    # A full 4095-byte read also lacks a newline. The next read survives.
    cases.extend((b'1\0'+b' '*4093+b' 2\n', b'true\0'+b' '*4090+b' 2\n'))
    rows = []
    for data in cases:
        (Path(work) / 'input').write_bytes(data)
        for options in (['-c', '.'], ['-nc', 'first(inputs)'], OPTIONS):
            stdin = b'' if options == OPTIONS else data
            a, b = [run(exe, 'jq', work, options, stdin) for exe in (ref, app)]
            if a[0] not in (0, 2 if options == OPTIONS else 5) or bool(a[0]) != bool(a[2]):
                raise ValueError(('byte boundary reference', options, data, a))
            if a != b:
                print('byte boundary', options, data[:24], a, b)
            rows.append(dict(input=sha256(data).hexdigest(), options=options,
                             statuses=[a[0], b[0]], exact=a == b))
    return rows


def check(ref, app, corpus, report):
    if digest(corpus) != CORPUS:
        raise ValueError('expected the original 24-case SPEC-1539 receipt')
    identities = dict(reference=digest(ref), candidate=digest(app))
    if identities['reference'] == identities['candidate']:
        raise ValueError('reference and candidate binaries must differ')
    results = []
    streams = []
    names = (*NAMES, str(ref))
    diagnostics = []
    with TemporaryDirectory(dir=report.parent) as work:
        edges = input_edges(ref, app, work)
        atoms = json.loads(corpus.read_bytes())
        for data, rejected in stdin_cases(atoms):
            a, b = [run(exe, 'alias-jq', work, ['-c', '.'], data) for exe in (ref, app)]
            if a[0] != (5 if rejected else 0) or bool(a[2]) != rejected:
                raise ValueError(('stdin reference', data, a))
            streams.append(dict(input=data.hex(), statuses=[a[0], b[0]],
                                stdout=[sha256(r[1]).hexdigest() for r in (a, b)],
                                stderr=[r[2].decode() for r in (a, b)], exact=a == b))
        # Option failures also print the name in their help text. A normal
        # input parse error still uses jq even when the host provides a name.
        for options, data in ((['--arg'], b''), (['--argjson', 'x', 'bad'], b''),
                              (['--rawfile', 'x', 'absent'], b''), (['-f', 'absent'], b''),
                              (['-c', '.'], b'1true')):
            name = '别名 jq'
            a = run(ref, name, work, options, data)
            b = run(app, name, work, options, data, host=True)
            if a[0] != (5 if data else 2) or a[1] or not a[2]:
                raise ValueError(('diagnostic reference', options, a))
            diagnostics.append(dict(options=options, argv0=name, exact=a == b))
        for atom in atoms:
            data = bytes.fromhex(atom['input'])
            (Path(work) / 'input').write_bytes(data)
            rejected = atom['rejected']
            for name in names:
                a = run(ref, name, work)
                b = run(app, name, work)
                adapted = run(app, name, work, host=True)
                if (a[:2] != b[:2] or [a[0], b[0]] != atom['statuses'] or
                        sha256(a[1]).hexdigest() != atom['stdout'][0]):
                    raise ValueError(('exit or stdout', atom['input'], name, a, b))
                prefix = (name + ': ').encode() if rejected else b''
                if not a[2].startswith(prefix):
                    raise ValueError(('reference argv[0] not preserved', name, a))
                body = a[2][len(prefix):]
                named = (b'jq: ' if rejected else b'') + body
                if sha256(named).hexdigest() != atom['named_stderr']:
                    raise ValueError(('reference diagnostic changed', name, a))
                # A repaired binary may echo argv[0]. Only the known literal jq
                # prefix is accepted otherwise, always with the complete body.
                if b[2] not in (a[2], named):
                    raise ValueError(('candidate prefix or body', name, a, b))
                results.append(dict(input=atom['input'], argv0=name, status=a[0],
                                    stdout=sha256(a[1]).hexdigest(),
                                    reference_stderr=a[2].decode(), candidate_stderr=b[2].decode(),
                                    exact=a == b, adapted=adapted == a))
    if identities != dict(reference=digest(ref), candidate=digest(app)):
        raise ValueError('executable changed during replay')
    summary = {}
    for name in names:
        group = [row for row in results if row['argv0'] == name]
        summary[name] = dict(total=len(group), rejected=sum(row['status'] == 2 for row in group),
                             exact=sum(row['exact'] for row in group),
                             adapted=sum(row['adapted'] for row in group),
                             prefix_only=sum(not row['exact'] for row in group))
    record = dict(system=platform.system(), machine=platform.machine(), binaries=identities,
                  corpus=CORPUS, driver=digest(Path(__file__)), options=OPTIONS,
                  summary=summary, rows=results, stdin=streams, diagnostics=diagnostics, edges=edges)
    with report.open('x') as out:
        json.dump(record, out, indent=2, ensure_ascii=False)
        out.write('\n')
    print(summary)
    for label, group in (('stdin atoms', streams[:len(atoms)]), ('delimiters', streams[len(atoms):])):
        print(label, sum(row['exact'] for row in group), '/', len(group))
    print('diagnostics', sum(row['exact'] for row in diagnostics), '/', len(diagnostics))
    print('byte boundaries', sum(row['exact'] for row in edges), '/', len(edges))
    return int(not all(row['exact'] for row in streams + diagnostics + edges) or
               not all(row['adapted'] for row in results))


if __name__ == '__main__':
    sys.exit(check(*(Path(arg).resolve() for arg in sys.argv[1:])))
