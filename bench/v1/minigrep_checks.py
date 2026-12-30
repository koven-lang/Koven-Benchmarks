"""Compare Rust Book 12-24 with three Koven entries (macOS and Linux).

Usage: python3 -B minigrep_checks.py RUST_BOOK_CHECKOUT ORIGINAL DIRECT LIBRARY ADAPTED OUT_JSON
Run the host adapter alone with --bridge ADAPTED [QUERY [PATH ...]].
Only DIRECT counts as a direct CLI match. The bridge receives the same argv and
environment as Rust and translates IGNORE_CASE into the ADAPTED entry's switch.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


REVISION = "0dc9b6b273e51160f839868c1b8287a4e4221cec"
LISTING = "listings/ch12-an-io-project/listing-12-24/src"
SOURCES = {
    "main.rs": "a29f60f0cc1eeaaed6af1fc77a28f01b8c84d795d5f2ee9688b9a216d7fce9be",
    "lib.rs": "f58facf28db47d7a2054cf8d95d53a79408e3887b4fc5a077e7822e9c4f271a9",
}
BOOK = b"Rust:\nsafe, fast, productive.\nPick three.\nTrust me."
MATCHES = (0, b"Rust:\nTrust me.\n", b"")
# Permit only the exact observed outcomes, and only for the named direct cases.
GAPS = {f"env-{key}": (0, b"", b"") for key in ("empty", "zero", "one", "unicode")}


def direct_cases():
    args = ["rUsT", "input"]
    yield "book-sensitive", ["duct", "input"], b"Rust:\nsafe, fast, productive.\nPick three.\nDuct tape.", None
    yield "unset", args, BOOK, None
    for name, value in (("empty", b""), ("zero", b"0"), ("one", b"1"),
                        ("unicode", "否".encode()), ("invalid-utf8", b"\xff")):
        yield "env-" + name, args, BOOK, value
    yield "trailing-switch", args + ["--ignore-case"], BOOK, None
    yield "extra-args", args + ["unused", "--ignore-case"], BOOK, None
    yield "two-args", ["--ignore-case", "input"], b"x--ignore-case\n", None
    yield "missing-args", [], None, None
    yield "missing-path", ["rust"], None, None
    yield "missing-file", ["rust", "missing"], None, None
    yield "invalid-text", ["a", "input"], b"a\n\xff", None
    yield "lines", ["", "input"], b"a\0x\r\n\r\n\n\r", None
    yield "empty", ["", "input"], b"", None
    yield "nul", ["b", "input"], b"a\0b\n", None
    yield "directory", ["a", "."], None, None
    yield "non-directory", ["a", "input/child"], b"file", None
    yield "beyond-64MiB", ["needle", "large.txt"], None, None


def bridge(exe, args):
    # Config::build takes only the first two arguments. Never turn a missing
    # path into a filename or interpret a user's trailing switch as an option.
    args = args[:2]
    value = os.environb.pop(b"IGNORE_CASE", None)
    if len(args) == 2 and value is not None:
        try:
            value.decode("utf-8")  # Rust env::var().is_ok() accepts even "" and "0".
        except UnicodeDecodeError:
            pass
        else:
            args.append("--ignore-case")
    os.execv(exe, [exe, *args])


def bridge_edges():
    yield "env-missing-path", ["rUsT"], None, b"1"
    yield "env-switch-file", ["rUsT", "--ignore-case"], BOOK, b"1"
    yield "invalid-env-switch", ["rUsT", "input", "--ignore-case"], BOOK, b"1\xff"


def insensitive_cases():
    yield "book-insensitive", ["rUsT", "input"], BOOK, b"1"
    sigma = "Σ\nαΣ\nαΣ'Α\nαΣ́\nαΣ’\nΣΣ\n"
    for index, (query, data) in enumerate([
        ("ΟΣ", "ΟΣ\nΟς\nΟσ\nΟΣΑ\nΌΣ\nΟΣ́\n"), ("σ", sigma), ("ς", sigma),
        ("İ", "I\ni\ni̇\nİ\nı\n"), ("i", "İ\nI\nı\n"), ("ß", "ß\nẞ\nSS\nss\n"),
        ("ǅ", "ǅ\nǆ\nǄ\n"), ("k", "K\nK\nk\n"), ("𐐀", "𐐨\n𐐀\n"),
        ("\U00016ea0", "\U00016ebb\n\U00016ea0\n"), ("β", "Β\r\nβ\r\nβ\0Β"),
        ("é", "É\nÉ\né\n"), ("", "a\r\nb\r\n\n\r"),
    ]):
        yield f"unicode-{index}", [query, "input"], data.encode(), b"1"


def digest(path):
    h = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def run(exe, args, work, value, via_bridge=False):
    env = {} if value is None else {b"IGNORE_CASE": value}
    cmd = [sys.executable, "-B", Path(__file__).resolve(), "--bridge", exe] if via_bridge else [exe]
    p = subprocess.run([*cmd, *args], cwd=work, env=env, input=b"", capture_output=True, timeout=30)
    return p.returncode, p.stdout, p.stderr


def result(args, value, outcome):
    code, out, err = outcome
    return dict(argv=args, IGNORE_CASE_hex=None if value is None else value.hex(), exit=code,
                stdout=sha256(out).hexdigest(), stderr=sha256(err).hexdigest())


def compare(work, binaries, modes, case):
    name, args, data, value = case
    fixture = None
    if data is not None or name == "beyond-64MiB":
        path = work / ("input" if name == "non-directory" else args[1])
        if data is None:
            with path.open("wb") as stream:
                stream.seek(64 * 1024 * 1024)
                stream.write(b"\nneedle\n")
        else:
            path.write_bytes(data)
        fixture = dict(name=path.name, size=path.stat().st_size, sha256=digest(path))
    ref = run(binaries["original"], args, work, value)
    error = name in ("missing-args", "missing-path", "env-missing-path", "missing-file",
                     "invalid-text", "directory", "non-directory")
    if ref[0] != int(error) or bool(ref[2]) != error or (error and ref[1]):
        raise ValueError(f"invalid reference status or streams: {name}")
    if name == "book-sensitive" and ref != (0, b"safe, fast, productive.\n", b""):
        raise ValueError("unexpected case_sensitive result")
    if (name in ("book-insensitive", "env-switch-file") or name in GAPS) and ref != MATCHES:
        raise ValueError(f"reference did not enable IGNORE_CASE: {name}")
    for mode in modes:
        argv = args + ["--ignore-case"] if mode == "adapted" else args
        env = value if mode in ("direct", "bridge") else None
        exe = binaries["adapted"] if mode == "bridge" else binaries[mode]
        got = run(exe, argv, work, env, via_bridge=mode == "bridge")
        status = "match" if got == ref else "unexpected"
        if status != "match" and mode == "direct" and got == GAPS.get(name):
            status = "known_gap"
        yield dict(name=name, mode=mode, file=fixture, status=status,
                   original=result(args, value, ref), candidate=result(argv, env, got))


def check(source, original, direct, library, adapted, output):
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source, text=True).strip()
    if revision != REVISION or any(digest(source/LISTING/key) != value for key, value in SOURCES.items()):
        raise ValueError("unexpected Rust Book revision or listing 12-24 sources")
    binaries = dict(original=original, direct=direct, library=library, adapted=adapted)
    rows = []
    for modes, cases in [(("direct", "bridge"), direct_cases()), (("bridge",), bridge_edges()),
                         (("library", "adapted"), insensitive_cases())]:
        for case in cases:
            with tempfile.TemporaryDirectory() as tmp:
                rows.extend(compare(Path(tmp), binaries, modes, case))
    counts = {}
    for mode, total in (("direct", 20), ("bridge", 23), ("library", 14), ("adapted", 14)):
        selected = [row for row in rows if row["mode"] == mode]
        if len(selected) != total or len({row["name"] for row in selected}) != total:
            raise ValueError(f"incomplete {mode} case inventory")
        counts[mode] = {key: sum(row["status"] == key for row in selected)
                        for key in ("match", "known_gap", "unexpected")}
        print(mode, counts[mode], [row["name"] for row in selected if row["status"] != "match"])
    report = dict(revision=revision, sources=SOURCES, driver=digest(Path(__file__)),
                  binaries={key: digest(path) for key, path in binaries.items()}, counts=counts, cases=rows)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return int(any(row["status"] == "unexpected" for row in rows))


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--bridge":
        bridge(sys.argv[2], sys.argv[3:])
    if len(sys.argv) != 7:
        sys.exit(__doc__)
    sys.exit(check(*(Path(arg).resolve() for arg in sys.argv[1:])))
