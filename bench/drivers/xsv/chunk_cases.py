"""Compare indexed reader resets and partial writes independently of file_cases."""
import json
import os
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


def long_names(candidate, reference):
    # Use the actual filesystem. Its per-component limit can count bytes
    # or Unicode units. Keep later rows out of earlier files on a failed open.
    cases = []
    for key in ("x"*251, "x"*252, "x"*300, "é"*128, "界"*256):
        for flags in ([], ["-n"]):
            for template in ("{}.csv", "p-{}.csv"):
                header = b"" if flags else b"k,v\n"
                data = header + b"A,1\nC,2\n" + key.encode() + b",3\nA,4\nC,5\nB,6\n"
                command = ["partition", *flags, "1", "out", "--filename", template]
                sentinel = template.format("B")
                expected, got = [run(app, reference, command, data, None, preset=sentinel)
                                 for app in (reference, candidate)]
                failed = expected[0] == 1
                if failed:
                    files = expected[3]
                    if (files["out/"+sentinel] != b"PRECIOUS".hex()
                            or files["out/"+template.format("A")] != (header+b"A,1\n").hex()
                            or files["out/"+template.format("C")] != (header+b"C,2\n").hex()
                            or "File name too long" not in expected[2]):
                        raise ValueError(("unexpected reference failure", command, expected))
                elif expected[:3] != [0, "", ""]:
                    raise ValueError(("unexpected reference success", command, expected[:3]))
                protected = (got[:2] == expected[:2] and got[3] == expected[3]
                             and bool(got[2]) == failed)
                cases.append(dict(command=command, scalar=key[0], count=len(key), failed=failed,
                                  reference=expected[2], direct=got[2], match=got == expected,
                                  protected=protected))
    if len(cases) != 20 or {row["failed"] for row in cases} != {True, False}:
        raise ValueError("missing long filename control")
    return cases


def writer(app, kind, flags):
    with tempfile.TemporaryDirectory() as temp:
        out = Path(temp)/"out"
        out.mkdir()
        extra = []
        if kind in ("dot", "nested"):
            prefix = "./" if kind == "dot" else "sub/"
            extra = ["--filename", prefix+"{}.csv"]
            if kind == "nested":
                out = out/"sub"
                out.mkdir()
        target = out/"X.csv"
        if kind == "loop":
            target.symlink_to(target.name)
        else:
            if kind in ("alias", "readonly-link"):
                target.symlink_to("other")
                target = out/"other"
            target.write_bytes(b"KEEP")
            if kind in ("readonly", "readonly-link", "dot", "nested"):
                target.chmod(0o400)
        (out/"B.csv").write_bytes(b"PRECIOUS")
        data = (b"" if flags else b"k,v\n") + b"A,1\nX,2\nA,3\nB,4\n"
        p = subprocess.run([app, "partition", *flags, "1", "out", *extra], cwd=temp,
                           input=data, capture_output=True, timeout=5)
        if kind == "nested" and list(out.parent.iterdir()) != [out]:
            raise ValueError(("unexpected output outside subdirectory", app))
        files = {f.name: ("link", str(f.readlink())) if f.is_symlink() else ("file", f.read_bytes().hex())
                 for f in out.iterdir()}
        return dict(code=p.returncode, stdout=p.stdout.hex(), stderr=p.stderr.decode(), files=files)


def writers(candidate, reference):
    cases = []
    for kind in ("readonly", "loop", "writable", "alias", "readonly-link", "dot", "nested"):
        for flags in ([], ["-n"]):
            expected, got = [writer(app, kind, flags) for app in (reference, candidate)]
            failed = kind in ("readonly", "loop", "readonly-link", "dot", "nested")
            if expected["code"] != int(failed) or expected["stdout"] or bool(expected["stderr"]) != failed:
                raise ValueError(("expected non-root file access", kind, expected))
            if failed:
                header = b"" if flags else b"k,v\n"
                if (expected["files"]["A.csv"] != ("file", (header + b"A,1\n").hex())
                        or expected["files"]["B.csv"] != ("file", b"PRECIOUS".hex())):
                    raise ValueError(("unexpected upstream side effects", expected))
            protected = bool(got["stderr"]) == failed and dict(got, stderr=expected["stderr"]) == expected
            cases.append(dict(kind=kind, flags=flags, protected=protected, match=got == expected,
                              reference=expected["stderr"], direct=got["stderr"]))
    return cases


def fifo(app):
    # A zero-byte probe still opens and closes a FIFO. A single reader
    # must get the CSV, never early EOF followed by a blocked second open.
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder)/"out"
        out.mkdir()
        os.mkfifo(out/"X.csv")
        data = b"k,v\nA,1\nX,2\nA,3\nB,4\n" + b"A,44\n"*1000
        with subprocess.Popen(["/bin/cat", out/"X.csv"], stdout=subprocess.PIPE, stderr=subprocess.PIPE) as reader:
            try:
                result = subprocess.run([app, "partition", "1", "out"], input=data, cwd=folder,
                                        capture_output=True, timeout=5)
                output, err = reader.communicate(timeout=5)
            finally:
                if reader.poll() is None:
                    reader.kill()
                    reader.communicate()
        if (reader.returncode or err or output != b"k,v\nX,2\n" or result.returncode
                or result.stdout or result.stderr or not (out/"X.csv").is_fifo()
                or (out/"A.csv").read_bytes() != b"k,v\nA,1\nA,3\n" + b"A,44\n"*1000
                or (out/"B.csv").read_bytes() != b"k,v\nB,4\n"):
            raise ValueError(("FIFO read", result, reader.returncode, output, err))


def limit_output():
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (16384, 16384))


def flush_order(app):
    # The Rust HashMap has no fixed drop order. Keep Koven's prior
    # last-use order when two names denote one inode.
    for last in ("A", "B"):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "out"
            out.mkdir()
            (out / "A.csv").touch()
            os.link(out / "A.csv", out / "B.csv")
            other = "B" if last == "A" else "A"
            rows = ["A,1", "B,2", other + ",3", last + ",4"]
            data = ("k,v\n" + "\n".join(rows) + "\n").encode()
            want = ("k,v\n" + "".join(row + "\n" for row in rows if row.startswith(last))).encode()
            p = subprocess.run([app, "partition", "1", "out"], input=data, cwd=folder,
                               capture_output=True, timeout=5)
            if (p.returncode or p.stdout or p.stderr or not (out / "A.csv").samefile(out / "B.csv")
                    or (out / "A.csv").read_bytes() != want):
                raise ValueError(("aliased partitions", last, p))


def repeated_write_failure(app):
    # A's second row overflows an existing buffer. B must still flush,
    # and the failure must stop the reader before the next key opens.
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / "out"
        out.mkdir()
        (out / "C.csv").write_bytes(b"keep")
        data = b"k,v\nA,1\nB,2\nA," + b"3" * 35000 + b"\nC,4\n"
        result = subprocess.run([app, "partition", "1", "out"], cwd=folder, input=data,
                                preexec_fn=limit_output, capture_output=True, timeout=10)
        first = b"k,v\nA,1\nA," + b"3" * 35000
        if (result.returncode != 1 or result.stdout or not result.stderr
                or (out / "A.csv").read_bytes() != first[:16384]
                or (out / "B.csv").read_bytes() != b"k,v\nB,2\n"
                or (out / "C.csv").read_bytes() != b"keep"):
            raise ValueError(("failed repeat write", app, result))


def write_limit(app, size=40009):
    # size includes the header and the first record for key A. B and C
    # distinguish an error during the record from one on final flush.
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        out = root/"out"
        out.mkdir()
        (out/"B.csv").write_bytes(b"PRECIOUS")
        data = b"key,v\nA," + b"1"*(size-9) + b"\nB,2\nC,3\n"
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
    # xsv buffers exactly 32 KiB per key. A final flush error is ignored
    # on drop, but one more byte must fail before B or C can be opened.
    for size in (32768, 32769):
        want, got = [write_limit(app, size) for app in (reference, candidate)]
        if (want["exit"] != int(size > 32768) or not want["prefix"]
                or want["created"] != (size == 32768) or bool(got["stderr"]) != bool(want["stderr"])
                or dict(got, stderr=want["stderr"]) != want):
            raise ValueError(("partition buffer boundary", size, want, got))
    flush_order(candidate)
    repeated_write_failure(reference)
    repeated_write_failure(candidate)
    print("last-use order and repeat-write boundaries passed")
    fifo(reference)
    fifo(candidate)
    print("FIFO single reader", "passed")
    names = long_names(candidate, reference)
    output.with_name("long_names.json").write_text(json.dumps(names, indent=2) + "\n")
    print("long names protected", sum(x["protected"] for x in names), "/", len(names))
    targets = writers(candidate, reference)
    output.with_name("writers.json").write_text(json.dumps(targets, indent=2) + "\n")
    print("writer side effects", sum(x["protected"] for x in targets), "/", len(targets))
    sys.exit(int(not protected or any(not row["match"] for row in rows)
                 or any(not x["protected"] for x in names)
                 or any(not x["protected"] for x in targets)))
