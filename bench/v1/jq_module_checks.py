"""Run the module section of jq 1.7.1's jq.test with its original fixtures."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from corpora import digest, execute


def check(root, ref, app, report):
    tests = root / "tests"
    source = (tests / "jq.test").read_bytes()
    if digest(source) != "35aade216e95e78e63e77011fb4588856a5d04d6ac7be572ad382a3430d8b4d5":
        raise ValueError("unexpected jq.test")
    suite = b"".join(source.splitlines(keepends=True)[1582:1664])
    runs = []
    for binary in (ref, app):
        with TemporaryDirectory() as tmp:
            (Path(tmp) / "modules.test").write_bytes(suite)
            runs.append(execute([binary, "-L", tests / "modules", "--run-tests", "modules.test"], tmp, b""))
    code, out, err = runs[0]
    if (code or err or out.count(b"Test #") != 20 or
            not out.endswith(b"20 of 20 tests passed (0 malformed, 0 skipped)\n")):
        raise ValueError(("unexpected upstream module report", code, out[-180:], err[:180]))
    record = dict(suite=digest(suite), binaries=[digest(p.read_bytes()) for p in (ref, app)],
                  streams=[(c, digest(o), digest(e)) for c, o, e in runs], exact=runs[0] == runs[1])
    report.write_text(json.dumps(record, indent=2) + "\n")
    print("jq.test module section", "20/20" if record["exact"] else "report differs")
    return int(not record["exact"])


if __name__ == "__main__":
    sys.exit(check(*(Path(p).resolve() for p in sys.argv[1:])))
