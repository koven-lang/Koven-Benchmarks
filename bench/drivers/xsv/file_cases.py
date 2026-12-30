"""Differential checks for automatic index discovery and existing output directories."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def cases():
    rows = b"key,v\nA,1\nA,1\nB,2\n"
    for command in (["frequency", "-j1", "-o", "existing"], ["split", "out"]):
        for idx in (None, b"", b"X"*7, b"\0"*8):
            yield command, None, idx
        for idx in (None, b"", b"X"*7, "fresh"):
            yield command, rows, idx
    yield ["partition", "key", "out"], None, None
    for cmd in (["split", "-s1", "out"], ["partition", "key", "out"]):
        for data in (b"key,v\n", b"key,v\nA,1\nB\n", b"key,v\r\nA,\xff\r\nA,2,3\r\n", b"key,v\n\xff,1\n\xfe,2\n\xff,3\n"):
            yield cmd, data, None
        yield cmd + ["--filename", "p-{}.tsv"], b'key\tv\nA\ta,b\nB\t"x\ty"\n', None
        for pattern in ("abc", "{}{}"):
            yield cmd + ["--filename", pattern], rows, None
    for data in (b"", b"key,v\n"):
        for idx in (None, "fresh"):
            for flags in ([], ["-n"]):
                yield ["split", *flags, "out"], data, idx
    for cmd, option in ((["split", "out"], "--size"), (["partition", "key", "out"], "--prefix-length")):
        yield cmd + ["--filename", "abc"], None, None
        yield cmd + ["--filename", "abc"], b"key,v\n", None
        yield cmd + [option, "invalid"], None, None
        yield cmd + [option, "18446744073709551615"], rows, None
        yield cmd, rows, b"\0"*8
    yield ["split", "-s0", "out"], None, None
    yield ["split", "-s0", "out"], rows, None
    for limit in (0, 1, 2, 3, 4, 99):
        yield ["partition", "-p", str(limit), "key", "out"], "key,v\néa,1\nêb,2\n你,3\n他,4\n😀,5\n—,6\na—b,7\na b,8\n".encode(), None


def sentinels():
    header = b"k,v\n"
    rows = header + b"A,1\nB,2\n"
    for flags in (["--help"], ["-h"], ["--bogus"], ["--size", "1", "-s", "2"],
                  ["-j2", "--jobs=1"], ["-nn"], ["-dXX"], ["--output", "foo"], ["out"]):
        yield ["split", *flags, "out"], header, None, "0.csv"
    for idx in (None, "fresh", "directory", "old-data"):
        yield ["split", "out"], header, idx, "0.csv"
    for idx in (None, "directory", "stale", "fresh"):
        yield ["split", "-s1", "out"], rows, idx, "0.csv"
    yield ["split", "-s1", "out"], rows, "stale", "1.csv"
    # Invalid flags must not open the first writer, even when valid commands
    # preserve raw bytes or write complete rows before a length error.
    short = header + b"A,1\nB\n"
    binary = header + b"A,\xff\n"
    for flags in (["--help"], ["-h"], ["-p1", "--prefix-length", "3"],
                  ["--filename", "{}.csv", "--filename={}.csv"], ["-nn"],
                  ["-dXX"], ["--size", "1"], ["--output", "foo"], ["--prefix-lenght", "1"]):
        yield ["partition", *flags, "1", "out"], short, None, "A.csv"
    yield ["partition", "--bogus", "1", "out"], binary, None, "A.csv"
    yield ["partition", "1", "out", "a.csv"], short, None, "A.csv"
    for data in (short, binary):
        yield ["partition", "-p1", "1", "out"], data, None, "A.csv"


def run(app, reference, command, data, idx, preset=None, blocked=None):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root/"out").mkdir()
        (root/"existing").write_bytes(b"old")
        name = "a.tsv" if data and data.startswith(b"key\t") else "a.csv"
        if data is not None:
            (root/name).write_bytes(data)
        if preset:
            (root/"out"/preset).write_bytes(b"PRECIOUS")
        if blocked:
            (root/"out"/blocked).mkdir()
        sidecar = root/(name+".idx")
        if idx == "directory":
            sidecar.mkdir()
        elif idx in ("fresh", "stale", "old-data"):
            if idx == "old-data":
                (root/name).write_bytes(data + b"A,1\n")
            subprocess.run([reference, "index", name], cwd=root, check=True, timeout=5)
            if idx in ("stale", "old-data"):
                (root/name).write_bytes(data)
                os.utime(sidecar, (900, 900))
                os.utime(root/name, (1000, 1000))
        elif idx is not None:
            sidecar.write_bytes(idx)
        proc = subprocess.run([app, *command, name], cwd=root, capture_output=True, input=b"", timeout=5)
        outputs = {str(p.relative_to(root)): p.read_bytes().hex() for p in sorted(root.rglob("*")) if p.is_file()}
        return [proc.returncode, proc.stdout.hex(), proc.stderr.decode(), outputs]


if __name__ == "__main__":
    candidate, reference, output = (Path(x).resolve() for x in sys.argv[1:])
    rows = []
    for i, (command, data, idx) in enumerate(cases()):
        expected = run(reference, reference, command, data, idx)
        actual = run(candidate, reference, command, data, idx)
        rows.append(dict(command=command, reference=expected, direct=actual, match=expected == actual))
        if expected != actual:
            print(i, command, "want", expected[0], expected[2].strip(), list(expected[3]), "got", actual[0], actual[2].strip(), list(actual[3]))
    if len(rows) != 57:
        raise ValueError("incomplete file case inventory")
    passed = sum(row["match"] for row in rows)
    print("direct file checks", passed, "/", len(rows))
    failed = passed != len(rows)
    guards = []
    for command, data, idx, preset in sentinels():
        expected = run(reference, reference, command, data, idx, preset)
        actual = run(candidate, reference, command, data, idx, preset)
        want = expected
        # V1 cannot distinguish equal-content sidecars with different mtimes.
        # Refuse every indexed overwrite before opening even the first chunk.
        if idx in ("fresh", "stale") and data.count(b"\n") > 1:
            files = {p: v for p, v in expected[3].items() if not p.startswith("out/")}
            files["out/"+preset] = b"PRECIOUS".hex()
            want = [1, "", "Cannot verify index freshness before overwriting output.\n", files]
        if actual != want:
            failed = True
            print("sentinel mismatch", command, idx, preset, actual[0], actual[2].strip(), actual[3])
        guards.append(dict(command=command, index=idx, preset=preset, reference=expected, direct=actual,
                           match=expected == actual, guarded=actual == want))
    output.write_text(json.dumps(rows + guards, indent=2) + "\n")
    if len(guards) != 31:
        raise ValueError("incomplete sentinel inventory")
    print("sentinels", sum(r["guarded"] for r in guards), "/", len(guards),
          "direct matches", sum(r["match"] for r in guards))
    sys.exit(int(failed))
