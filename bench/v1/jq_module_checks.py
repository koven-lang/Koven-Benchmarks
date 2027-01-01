"""Run the module, destructuring, path and assignment sections of jq 1.7.1's jq.test."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from corpora import digest, execute


def section(tests, ref, app, suite, name, count):
    runs = []
    for binary in (ref, app):
        with TemporaryDirectory() as tmp:
            (Path(tmp) / name).write_bytes(suite)
            runs.append(execute([binary, "-L", tests / "modules", "--run-tests", name], tmp, b""))
    code, out, err = runs[0]
    summary = f"{count} of {count} tests passed (0 malformed, 0 skipped)\n".encode()
    if code or err or out.count(b"Test #") != count or not out.endswith(summary):
        raise ValueError(("unexpected upstream report", name, code, out[-180:], err[:180]))
    exact = runs[0] == runs[1]
    print("jq.test", name, f"{count}/{count}" if exact else "report differs")
    return dict(suite=digest(suite), streams=[(c, digest(o), digest(e)) for c, o, e in runs], exact=exact)


def check(root, ref, app, report):
    tests = root / "tests"
    source = (tests / "jq.test").read_bytes()
    if digest(source) != "35aade216e95e78e63e77011fb4588856a5d04d6ac7be572ad382a3430d8b4d5":
        raise ValueError("unexpected jq.test")
    lines = source.splitlines(keepends=True)
    record = section(tests, ref, app, b"".join(lines[1582:1664]), "modules.test", 20)
    record["binaries"] = [digest(p.read_bytes()) for p in (ref, app)]
    record["bindings"] = section(tests, ref, app, b"".join(lines[776:893]), "bindings.test", 19)
    # --run-tests evaluates filters inside another generator. Ordinary
    # try must still catch a path error after that path has ended.
    record["paths"] = section(tests, ref, app, b"".join(lines[954:1150]), "paths.test", 41)
    report.write_text(json.dumps(record, indent=2) + "\n")
    return int(not (record["exact"] and record["bindings"]["exact"] and record["paths"]["exact"]))


if __name__ == "__main__":
    sys.exit(check(*(Path(p).resolve() for p in sys.argv[1:])))
