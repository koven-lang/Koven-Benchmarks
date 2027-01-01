"""Differential checks for automatic index discovery and output directory side effects."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from io_cases import open_errors, output_aliases, sequential_errors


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
        # Upstream trusts a zero trailer even with data. Compare a valid
        # zero-record split here and check false trailers separately.
        yield cmd, b"\r\n\n" if cmd[0] == "split" else rows, b"\0"*8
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


def run(app, reference, command, data, idx, preset=None, blocked=None, layout="existing"):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        out = root/"out"
        if layout == "existing":
            out.mkdir()
        elif layout == "link":
            (root/"other").mkdir()
            out.symlink_to("other", target_is_directory=True)
        elif layout == "nested":
            (out/"inner").mkdir(parents=True)
        elif layout == "file":
            out.write_bytes(b"PRECIOUS")
        elif layout != "missing":
            raise ValueError(("unknown layout", layout))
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
        elif idx in ("fresh", "stale", "old-data") or isinstance(idx, tuple):
            if idx == "old-data":
                (root/name).write_bytes(data + b"A,1\n")
            subprocess.run([reference, "index", name], cwd=root, check=True, timeout=5)
            if idx in ("stale", "old-data"):
                (root/name).write_bytes(data)
                os.utime(sidecar, (900, 900))
                os.utime(root/name, (1000, 1000))
            elif isinstance(idx, tuple):
                for path, ns in zip((root/name, sidecar), idx):
                    os.utime(path, ns=(0, ns))
                    if path.stat().st_mtime_ns != ns:
                        raise ValueError(("unsupported mtime", ns))
        elif idx is not None:
            sidecar.write_bytes(idx)
            if data is not None:
                # Synthetic indexes must reach content validation, even across clock changes.
                os.utime(root/name, (900, 900))
                os.utime(sidecar, (1000, 1000))
        proc = subprocess.run([app, *command, name], cwd=root, capture_output=True, input=b"", timeout=5)
        outputs = {str(p.relative_to(root)): p.read_bytes().hex() for p in sorted(root.rglob("*")) if p.is_file()}
        if layout != "existing":
            for p in root.rglob("*"):
                if p.is_symlink():
                    outputs[str(p.relative_to(root))] = "link " + str(p.readlink())
                elif p.is_dir():
                    outputs[str(p.relative_to(root))] = "dir"
        return [proc.returncode, proc.stdout.hex(), proc.stderr.decode(), outputs]


def split_aliases(candidate, reference):
    # Guard all chunk destinations before truncating even the first one.
    for name in ("a.csv", "a.csv.idx"):
        for link in (os.link, os.symlink):
            with tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                (root/"a.csv").write_bytes(b"k,v\nA,1\nB,2\n")
                subprocess.run([reference, "index", "a.csv"], cwd=root, check=True, timeout=5)
                (root/"out").mkdir()
                (root/"out/0.csv").write_bytes(b"PRECIOUS")
                link(root/name, root/"out/1.csv")
                before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
                got = subprocess.run([candidate, "split", "-s1", "-j1", "out", "a.csv"],
                                     cwd=root, capture_output=True, timeout=5)
                after = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
                if got.returncode != 1 or b"aliases" not in got.stderr or before != after:
                    raise ValueError(("split alias", name, link.__name__, got, before, after))


def indexed_outputs(candidate, reference):
    data = b"k,v\nA,1\nA,2\n"
    for cmd in (["stats", "-j1"], ["sample", "2"]):
        for dest in ("existing", "new"):
            for idx in ("stale", "fresh"):
                args = reference, cmd + ["-o", dest], data, idx
                expected, actual = [run(app, *args) for app in (reference, candidate)]
                if actual != expected or (idx == "stale" and (expected[0] != 1 or expected[3][dest])):
                    raise ValueError(("indexed output", cmd, dest, idx, expected, actual))
        # An invalid command must not truncate an existing output.
        for extra in (["--bogus"], ["-o", "new"], ["-dXX"], ["extra.csv"]):
            got = run(candidate, reference, cmd + ["-o", "existing", *extra], data, "stale")
            if got[0] != 1 or got[3]["existing"] != b"old".hex() or "new" in got[3]:
                raise ValueError(("invalid command output", cmd, extra, got))
        # Protect input and sidecar, even when the output is another name
        # for the same inode. Use a single FIFO reader to catch a second open.
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/"a.csv").write_bytes(data)
            subprocess.run([reference, "index", "a.csv"], cwd=root, check=True, timeout=5)
            os.link(root/"a.csv", root/"alias")
            (root/"link").symlink_to("a.csv.idx")
            for dest in ("a.csv", "alias", "link"):
                before = {f.name: f.read_bytes() for f in root.iterdir()}
                got = subprocess.run([candidate, *cmd, "-o", dest, "a.csv"], cwd=root,
                                     capture_output=True, timeout=5)
                if got.returncode != 1 or before != {f.name: f.read_bytes() for f in root.iterdir()}:
                    raise ValueError(("aliased output", cmd, dest, got))
            os.mkfifo(root/"fifo")
            want = subprocess.run([reference, *cmd, "a.csv"], cwd=root, check=True,
                                  capture_output=True, timeout=5).stdout
            with subprocess.Popen(["/bin/cat", "fifo"], cwd=root, stdout=subprocess.PIPE) as reader:
                try:
                    subprocess.run([candidate, *cmd, "-o", "fifo", "a.csv"], cwd=root,
                                   capture_output=True, check=True, timeout=5)
                    if reader.communicate(timeout=5)[0] != want or reader.returncode:
                        raise ValueError(("FIFO output", cmd))
                finally:
                    if reader.poll() is None:
                        reader.kill()
                        reader.wait()
            sidecar = root/"a.csv.idx"
            sidecar.chmod(0)
            try:
                for app in (reference, candidate):
                    (root/"existing").write_bytes(b"old")
                    result = subprocess.run([app, *cmd, "-o", "existing", "a.csv"], cwd=root,
                                            capture_output=True, check=True, timeout=5)
                    if result.stdout or result.stderr or (root/"existing").read_bytes() != want:
                        raise ValueError(("unreadable index", cmd, result))
            finally:
                sidecar.chmod(0o600)
            # A stale index takes precedence over a malformed input row.
            (root/"a.csv").write_bytes(data + b"B\n")
            os.utime(root/"a.csv.idx", (900, 900))
            for app in (reference, candidate):
                (root/"existing").write_bytes(b"old")
                got = subprocess.run([app, *cmd, "-o", "existing", "a.csv"], cwd=root,
                                     capture_output=True, timeout=5)
                if (got.returncode != 1 or not got.stderr.startswith(b"The CSV file was modified")
                        or (root/"existing").read_bytes()):
                    raise ValueError(("index precedence", cmd, got))
            (root/"a.csv").unlink()
            for app in (reference, candidate):
                (root/"existing").write_bytes(b"old")
                got = subprocess.run([app, *cmd, "-o", "existing", "a.csv"], cwd=root,
                                     capture_output=True, timeout=5)
                if (got.returncode != 1 or got.stderr != b"No such file or directory (os error 2)\n"
                        or (root/"existing").read_bytes()):
                    raise ValueError(("orphan index", cmd, got))


def split_counts(candidate, reference):
    # A false zero or header-only count must not turn a populated CSV into
    # a successful no-op, whether the offsets were removed or retained.
    rows = b"key,v\nA,1\nA,1\nB,2\n"
    offsets = b"".join(n.to_bytes(8, "big") for n in (0, 6, 10, 14))
    invalid = [(rows, prefix + count.to_bytes(8, "big"))
               for count in (0, 1) for prefix in (b"", offsets[:8], offsets)]
    # Even an accurate low count must have exactly that many offsets.
    invalid.extend([(b"", bytes(16)), (b"key,v\n", (1).to_bytes(8, "big"))])
    for flags in ([], ["-n"]):
        for paths in ([], ["--paths"]):
            cmd = ["split", *flags, *paths, "out"]
            for data, idx in invalid:
                got = run(candidate, reference, cmd, data, idx, "0.csv")
                files = {"a.csv": data.hex(), "a.csv.idx": idx.hex(),
                         "existing": b"old".hex(), "out/0.csv": b"PRECIOUS".hex()}
                if got[:2] != [1, ""] or "index" not in got[2] or got[3] != files:
                    raise ValueError(("false split count", cmd, idx, got))
        for data in (b"", b"key,v\n"):
            got = run(candidate, reference, ["split", *flags, "--paths", "out"], data, "fresh",
                      layout="missing")
            expected = b"out/0.csv\n" if flags and data else b""
            if got[:3] != [0, expected.hex(), ""] or "out" in got[3]:
                raise ValueError(("valid split paths", flags, data, got))


def index_boundaries(candidate, reference):
    split_counts(candidate, reference)
    split_aliases(candidate, reference)
    indexed_outputs(candidate, reference)
    for cmd in (["sample", "-o", "existing", "--", "-0"], ["partition", "1[", "out"],
                ["partition", '"', "out"], ["partition", "unknown", "out"]):
        want, got = [run(app, reference, cmd, b"k,v\nA,1\nB,2\n", "stale", layout="missing")
                     for app in (reference, candidate)]
        if want[0] != 1 or want != got:
            raise ValueError(("argument order", cmd, want, got))
    data = b"k,v\nA,1\nA,2\n"
    # filetime 0.1 compares unsigned whole seconds. Cross a second by
    # just one nanosecond and test both directions across the Unix epoch.
    for csv_ns, idx_ns, stale in ((999999999, 0, False), (1000000000, 999999999, True),
                                  (-1, 0, True), (0, -1, False), (-1000000000, -1000000001, True)):
        for cmd in (["split", "-s1", "-j1", "out"], ["frequency", "-j1", "-sk"],
                    ["slice", "-s1"], ["count"], ["stats", "-j1"], ["sample", "2"]):
            args = reference, cmd, data, (csv_ns, idx_ns), "1.csv"
            expected, actual = [run(app, *args) for app in (reference, candidate)]
            if expected[0] != int(stale) or actual != expected:
                raise ValueError(("index time", cmd, csv_ns, idx_ns, expected, actual))
    # Candidate-only safety check. A matching count cannot justify
    # overwriting chunks with missing or inconsistent seek offsets.
    for offsets in (b"", b"".join(n.to_bytes(8, "big") for n in (0, 4, 7))):
        idx = offsets + (3).to_bytes(8, "big")
        got = run(candidate, reference, ["split", "-s1", "out"], data, idx, "1.csv")
        files = {k: v for k, v in got[3].items() if k.startswith("out/")}
        if got[0] != 1 or not got[2] or files != {"out/1.csv": b"PRECIOUS".hex()}:
            raise ValueError(("invalid split index", got))


def split_directories(candidate, reference, output):
    rows = b"k,v\nA,1\nB,2\n"
    nested = ["--filename", "inner/{}.csv"]
    # A stale or empty index must not hide the creation of the output root.
    # In contrast, a bad size fails before mkdir and a template does not mkdir.
    cases = [
        ("missing", "out/new", [], rows, None, 0),
        ("missing", "out/new", [], rows, "fresh", 0),
        ("missing", "out/new", [], rows, "stale", 1),
        ("missing", "out/new", [], b"k,v\n", "fresh", 0),
        ("missing", "out", [], None, None, 1),
        ("missing", "out", ["-s0"], rows, None, 1),
        ("missing", "out", nested, rows, None, 1),
        ("nested", "out", nested, rows, None, 0),
        ("file", "out", [], rows, None, 1),
        ("file", "out/new", [], rows, None, 1),
        ("link", "out", [], rows, None, 0),
    ]
    checks = []
    for layout, path, flags, data, idx, code in cases:
        cmd = ["split", "-j1", *flags, path]
        want, got = [run(app, reference, cmd, data, idx, layout=layout) for app in (reference, candidate)]
        if want[0] != code or want != got:
            raise ValueError(("split directory", cmd, layout, idx, want, got))
        checks.append(dict(command=cmd, layout=layout, index=idx, reference=want, direct=got))
    output.with_name("split_directories.json").write_text(json.dumps(checks, indent=2) + "\n")
    print("split directories", len(checks), "/", len(cases))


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
        if actual != expected:
            failed = True
            print("sentinel mismatch", command, idx, preset, actual[0], actual[2].strip(), actual[3])
        guards.append(dict(command=command, index=idx, preset=preset, reference=expected, direct=actual,
                           match=expected == actual, guarded=actual == expected))
    output.write_text(json.dumps(rows + guards, indent=2) + "\n")
    if len(guards) != 31:
        raise ValueError("incomplete sentinel inventory")
    print("sentinels", sum(r["guarded"] for r in guards), "/", len(guards),
          "direct matches", sum(r["match"] for r in guards))
    split_directories(candidate, reference, output)
    index_boundaries(candidate, reference)
    print("index time boundaries and malformed split guards passed")
    open_errors(candidate, reference)
    output_aliases(candidate, reference)
    sequential_errors(candidate, reference)
    print("link errors, index directories and output aliases passed")
    sys.exit(int(failed))
