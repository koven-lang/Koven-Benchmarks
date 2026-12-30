"""Check retained declarations, live byte transport and temporary REPL storage."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import byte_stream
from session import expect

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
from bench_run import invoke, linux_launcher


def result(command, data):
    p = subprocess.run(command, input=data, capture_output=True, timeout=20)
    return p.returncode, p.stdout, p.stderr


def live(reference, stream):
    steps = [(b"var n=1;\r\n", b"> "), (b" " * 1023, b"> "),
             (b'print "\xff";\n', b"\xff\n> "), (b'n=n+6;\0n=0;\n', b"> ")]
    tail = b"print n;"
    want = b"> " + b"".join(out for _, out in steps) + b"7\n> \n"
    if result([reference], b"".join(data for data, _ in steps) + tail) != (0, want, b""):
        raise ValueError("unexpected clox transcript")
    with byte_stream.session(stream) as child:
        expect(child.stdout.fileno(), b"> ")
        for data, prompt in steps:
            child.stdin.write(data)
            child.stdin.flush()
            expect(child.stdout.fileno(), prompt)
        child.stdin.write(tail)
        child.stdin.close()
        expect(child.stdout.fileno(), b"7\n> \n")
        if child.wait(timeout=5) or child.stderr.read() or child.stdout.read():
            raise ValueError("extra output or failed byte relay")
    # Force packet boundaries inside a UTF-8 scalar and between CR and LF.
    pieces = (b'print "\xe4', b'\xb8\xad";\r', b'\n')
    packets = b"".join(part.hex().encode() + b"\n" for part in pieces)
    if result([stream], packets) != result([reference], b"".join(pieces)):
        raise ValueError("packet boundary changed input bytes")
    for packet in (b"0\n", b"zz\n", b"\n"):
        if result([stream], packet) != (65, b"> ", b"Invalid clox input packet.\n"):
            raise ValueError(("accepted malformed input", packet))
    if result([stream, "file"], b"") != (64, b"", b"Usage: clox-stream\n"):
        raise ValueError("unexpected argument handling")


def check(reference, candidate, replay, stream, output):
    live(reference, stream)
    source = (b'fun make(x){ fun f(){print x;} return f;}\nvar saved=make("kept");\n'
              b'class Box {get(){print this.v;}}\nvar b=Box();\nb.v="b"+"ox";\n'
              b'var show=b.get;\nvar x=nil;\nx="al"+"ive";\n')
    tail = b'saved();show();print x;\n'
    rows = []
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        path = Path(tmp) / "input"
        launcher = linux_launcher(Path(tmp)) if sys.platform == "linux" else None
        data = (source + b'fun late(){print "late";} missing;\nclass C {} missing;\n'
                b'fun bad(){var x=;}\n"tmp";\nlate();print C;\n' + tail)
        path.write_bytes(data)
        ref = result([reference], data)
        if ref[0] or not ref[1].endswith(b"late\nC\n> kept\nbox\nalive\n> \n") or not ref[2]:
            raise ValueError(("unexpected clox lifetime", ref))
        if byte_stream.capture(stream, data) != ref:
            raise ValueError("lost retained value in byte stream")
        for cmd in ([candidate], [replay, path]):
            if result(cmd, b"" if cmd[0] == replay else data) != ref:
                raise ValueError(("lost retained value", cmd))
        # Observe RSS; platform-dependent peaks are not acceptance thresholds.
        for name, line in (("scalar", b"print 1+2;\n"), ("invalid", b"fun bad(){var x=;}\n"),
                           ("instance", b"Box();\n"), ("method", b"b.get();\n"),
                           ("undefined", b'missing="' + b"a"*700 + b'";\n'),
                           ("string", b'"' + b"a"*700 + b'";\n')):
            for size in (100, 12000):
                data = source + line*size + tail
                path.write_bytes(data)
                status, out, err = result([reference], data)
                if status or not out.endswith(b"kept\nbox\nalive\n> \n"):
                    raise ValueError(("unexpected reference", name, size))
                r = invoke([str(candidate)], Path(tmp), 45, out, err, launcher, stdin_path=path)
                if not r["ok"]:
                    raise ValueError((name, size, r))
                rows.append(dict(case=name, count=size, peak_rss_kib=r["peak_rss_kib"]))
                print(rows[-1], flush=True)
    output.write_text(json.dumps(rows, indent=2)+"\n")


if __name__ == "__main__":
    check(*(Path(arg).resolve() for arg in sys.argv[1:]))
