"""Compare indexed reader resets and partial writes independently of file_cases."""
import json
from pathlib import Path
import resource
import signal
import subprocess
import sys
import tempfile

from file_cases import run


def splits():
    bom = b"\xef\xbb\xbf"
    rows = bom + b"k,v\n" + b"".join(bom + row for row in (b"A,1\n", b"B,2\n", b"C,3\n", b"D,4\n"))
    for flags in ([], ["-n"]):
        for size in ("-s1", "-s2"):
            for idx in ("fresh", None):
                yield ["split", *flags, size, "-j1", "out"], rows, idx
        # Reset can expose a quote or consume an entire empty line. The
        # following chunk must still start at the original index offset.
        prefix = b"key\na\n" if flags else b"key\na\nb\n"
        for tail in (b'"c\nd"\ne\nf\n', b"\ne\nf\n", b'"c"\n' + bom + b'd\n'):
            yield ["split", *flags, "-s2", "-j1", "out"], prefix + bom + tail, "fresh"
        for sep in (b"\r\n", b"\n\n"):
            yield ["split", *flags, "-s1", "-j1", "out"], sep.join([b"k", b"a", bom+b"b"]), "fresh"
    yield ["split", "-s1", "-j1", "--filename", "p-{}.tsv", "out"], b'k,v\na,1\n'+bom+b'"b\t",\xff\n', "fresh"
    yield ["split", "-s1", "-j1", "out"], b"k\na\n"+bom, "fresh"


def partitions():
    # A later key cannot open its writer. Prior keys must contain only
    # complete records from before this point, even if repeated later.
    for data in (b"A,1\nB,2\nA,3\nC,4\n", b"A!,1\nA?,2\nA!,3\nB,4\nA?,5\nA!,6\n",
                 b"A,\xff\nB,2\nA,3\nbad\n", b"B,1\nA,2\n"):
        for flags in ([], ["-n"]):
            yield ["partition", *flags, "1", "out"], (b"" if flags else b"k,v\n") + data, None


def limit_output():
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (16384, 16384))


def write_limit(app):
    # The first row overflows the writer before the next two keys are seen.
    # Neither an existing destination nor a new one should be touched.
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        out = root/"out"
        out.mkdir()
        (out/"B.csv").write_bytes(b"PRECIOUS")
        data = b"key,v\nA," + b"1"*40000 + b"\nB,2\nC,3\n"
        (root/"a.csv").write_bytes(data)
        proc = subprocess.run([app, "partition", "1", "out", "a.csv"], cwd=root,
                              preexec_fn=limit_output, capture_output=True, timeout=5)
        prefix = (out/"A.csv").read_bytes()
        return dict(exit=proc.returncode, stdout=proc.stdout.hex(), stderr=proc.stderr.decode(),
                    prefix=prefix == data[:16384], later=(out/"B.csv").read_bytes().hex(),
                    created=(out/"C.csv").exists())


if __name__ == "__main__":
    candidate, reference, output = (Path(x).resolve() for x in sys.argv[1:])
    rows = []
    for cases, count in ((splits, 20), (partitions, 8)):
        checks = []
        for command, data, idx in cases():
            setup = dict(preset="A.csv", blocked="B.csv") if cases is partitions else {}
            expected = run(reference, reference, command, data, idx, **setup)
            actual = run(candidate, reference, command, data, idx, **setup)
            if expected[0] != int(bool(setup)):
                raise ValueError(("unexpected reference exit", command, expected))
            checks.append(dict(command=command, index=idx, **setup, reference=expected,
                               direct=actual, match=expected == actual))
        if len(checks) != count:
            raise ValueError("incomplete case inventory")
        print(cases.__name__, sum(row["match"] for row in checks), "/", count)
        rows.extend(checks)
    output.write_text(json.dumps(rows, indent=2) + "\n")
    expected, actual = write_limit(reference), write_limit(candidate)
    if (expected["exit"] != 1 or expected["stdout"] or not expected["stderr"]
            or not expected["prefix"] or expected["later"] != b"PRECIOUS".hex() or expected["created"]):
        raise ValueError(("unexpected reference write limit", expected))
    # V1 reports a generic file size or quota error. Compare side effects separately.
    protected = bool(actual["stderr"]) and dict(actual, stderr=expected["stderr"]) == expected
    guard = dict(reference=expected, direct=actual, match=expected == actual, protected=protected)
    output.with_name("write_limit.json").write_text(json.dumps(guard, indent=2) + "\n")
    print("write limit protected", protected, "direct match", guard["match"])
    sys.exit(int(not protected or any(not row["match"] for row in rows)))
