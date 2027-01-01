"""Check jq's read-ahead line number at the 4095-byte fgets boundary."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from jq_program_name import digest, run


def cases():
    yield 'reported', b'1 '.ljust(4095) + b'2\n3\n'
    for end in (4094, 4095, 4096, 8190, 8191):
        # Bare values finish on their delimiter. Strings and containers
        # finish on the closing byte, even if the next read starts with LF.
        for token in (b'1', b'true', b'1 ', b'{}', '"雪"'.encode(), b'"\xff"', b'\xef\xbb\xbf'):
            if token == b'\xef\xbb\xbf':
                data = token + b'[]'.rjust(end - len(token))
            else:
                data = token.rjust(end)
            yield 'boundary', data + b'\n'
    for size in (4093, 4094, 4095, 4096, 8189, 8190):
        yield 'several', b'[]\n' + b'1 '.ljust(size) + b'2\n3'
    yield 'multiline', b'[1,\n' + b'2]'.ljust(4095) + b'3\n'
    yield 'unterminated', b'1 '.ljust(4095) + b'2'
    yield 'compact', b'1 \0'.ljust(4095) + b'2\n'
    yield 'compact', b'1\0'.ljust(4095) + b' 2\n'
    yield 'compact', b'1 \0'.ljust(4095) + b'2 '.ljust(4095) + b'3\n'


def check(ref, app, report):
    binaries = dict(reference=digest(ref), candidate=digest(app))
    if binaries["reference"] == binaries["candidate"]:
        raise ValueError("expected distinct jq executables")
    rows = []
    with TemporaryDirectory(dir=report.parent) as work:
        for group, data in cases():
            (Path(work) / 'input').write_bytes(data)
            for args in (['-c', '[input_line_number,.]'],
                         ['-nc', 'inputs | [input_line_number,.]', 'input']):
                stdin = data if args[0] == '-c' else b''
                a, b = [run(exe, 'jq', work, args, stdin) for exe in (ref, app)]
                if a[0] or a[2] or not a[1]:
                    raise ValueError(('unexpected jq result', group, args, a))
                if a != b:
                    print(group, len(data), args, a, b)
                rows.append(dict(group=group, data=sha256(data).hexdigest(), args=args,
                                 stdout=[r[1].decode() for r in (a, b)], exact=a == b))
    if len(rows) != 94 or len({(row['data'], tuple(row['args'])) for row in rows}) != len(rows):
        raise ValueError('incomplete line checks')
    if binaries != dict(reference=digest(ref), candidate=digest(app)):
        raise ValueError("executable changed during replay")
    with report.open("x") as out:
        json.dump(dict(binaries=binaries, cases=rows), out, indent=2)
        out.write("\n")
    print('jq line numbers', sum(r['exact'] for r in rows), '/', len(rows))
    return int(not all(r['exact'] for r in rows))


if __name__ == '__main__':
    sys.exit(check(*(Path(arg).resolve() for arg in sys.argv[1:])))
