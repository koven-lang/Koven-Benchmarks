"""Compare Ledger's date and metadata assertions, including expected failures."""
from itertools import chain
from pathlib import Path
import json
import re
import shlex
import sys

from ledger_item_cases import (
    anonymous_guards, auto_cases, average_cases, calendar_cases, definition_cases, field_cases, late_cases,
    export_cases, print_cases, rule_cases, scope_cases,
    string_cases, tag_cases, tag_error_cases,
)
from ledger_lot_checks import digest, evidence, run
from ledger_matching import READER, verify
from ledger_value_lot_checks import portable


DATES = ("balance-assert", "auto-xact", "effective", "post-date", "aux-date", "auxdate",
         "1811.test", "post-value-date", "auto-post", "automated")
META = re.compile(r"tag\(|meta\(|(?:-S|--sort).*?(?:-V|--market)|(?:-V|--market).*?(?:-S|--sort)")
SOURCES = "6bcce08c2d8b43656c97e0356c3e36fef22301fd04032bc35d08c015df8259fe"
DERIVED = "f603e90a60a7b66271547379b7bf280c961a9fda8b7de2b5d94b46f0be6b9dee"
EXPECTED = {"dates": 159, "metadata": 174, "derived": 478}


def sources(repo):
    for folder in ("baseline", "manual", "regress"):
        for path in sorted((repo / "test" / folder).glob("*.test")):
            data = path.read_bytes()
            dates = any(token in path.name for token in DATES)
            meta = any(token in data for token in (b"tag(", b"meta(", b"--sort", b" -S"))
            if dates or meta or b"aux_date" in data or b"--effective" in data:
                yield path.relative_to(repo), dates, meta


def originals(repo, reader):
    files = list(sources(repo))
    verify(repo, [f for f, _, _ in files], SOURCES)
    for name, dates, meta in files:
        path = repo / name
        with reader.RegressFile(path) as tests:
            while case := tests.read_test():
                cmd = case.command
                if not cmd.startswith(("reg ", "register ", "bal ", "balance ", "select ", "print ")) and \
                        cmd.strip() not in ("reg", "register", "bal", "balance", "print"):
                    continue
                args = shlex.split(cmd)
                groups = []
                if dates or "--effective" in args or "aux_date" in cmd:
                    groups.append("dates")
                if meta and cmd.startswith(("reg ", "register ")) and META.search(cmd):
                    groups.append("metadata")
                if not groups:
                    continue
                key = f"{name.parent.name}/{name.name}#{tests.line_num}"
                if any(x in args for x in ("|", "-f", "--script", "--init-file", "--import", "--output", "-o",
                                           "--file", "--args-file", ">")):
                    raise ValueError(("unexpected command", key, args))
                golden = (case.exitcode, "".join(case.output or []).encode(), "".join(case.error or []).encode())
                yield key, path, args, golden, groups


def derived():
    cases = chain(calendar_cases(), export_cases(), print_cases(), average_cases(), late_cases(), field_cases(),
                  scope_cases(), rule_cases(), auto_cases(), tag_cases(), tag_error_cases(), definition_cases(),
                  string_cases())
    for key, journal, args, status in cases:
        yield key, journal.encode(), args, status, ["derived"]


def check(app, ref, repo, output):
    verify(repo, [Path("test/RegressTests.py"), Path("test/LedgerHarness.py")], READER)
    sys.path.insert(0, str(repo / "test"))
    from LedgerHarness import LedgerHarness, sanitized_env
    import RegressTests as reader
    reader.harness = LedgerHarness(ref, repo)
    env = sanitized_env()
    binaries = [digest(exe.read_bytes()) for exe in (ref, app)]
    if binaries[0] == binaries[1]:
        raise ValueError("expected distinct executables")
    rows = {}
    seen = set()
    readbacks = {}
    extra = list(derived())
    inventory = [(key, digest(data), args, status) for key, data, args, status, _ in extra]
    if digest(json.dumps(inventory).encode()) != DERIVED:
        raise ValueError("changed derived inputs")
    for key, source, args, expected, groups in chain(originals(repo, reader), extra):
        file = isinstance(source, Path)
        data = digest(source.read_bytes() if file else source)
        identity = (source if file else data, tuple(args))
        if key in rows or (not file and identity in seen):
            raise ValueError(("duplicate", key))
        seen.add(identity)
        argv = ["--args-only", "--columns=80", "--now=" + reader.NOW, "-f", source if file else "-", *args]
        a, b = [run(exe, argv, b"" if file else source, env) for exe in (ref, app)]
        if file:
            if a != expected:
                raise ValueError(("upstream fixture changed", key, a, expected))
        else:
            # None requires a nonempty result. Zero denotes a deliberately
            # empty report. Warnings still require successful output.
            diagnostic = expected == "warning"
            status = 0 if diagnostic else (expected or 0)
            if (a[0] != status or bool(a[2]) != (diagnostic or status != 0) or
                    (status == 0 and bool(a[1]) != (expected != 0))):
                raise ValueError(("invalid reference", key, a))
        if b[0] < 0:
            raise ValueError(("candidate crashed", key, b))
        # Compare native bytes, then normalize the fixture path only for stored evidence.
        rows[key] = dict(data=data, args=args, groups=groups, match=a == b,
                         reference=evidence(portable(a, source)), candidate=evidence(portable(b, source)))
        # Only generated journals are piped to Ledger, never arbitrary
        # candidate output. Verify the entire export against Ledger first.
        if not file and key.startswith("export/") and args[0] == "print" and a == b:
            fields = r"%(tag('Ref'))|%(tag('Ref2'))|%(tag('Tax'))|%(tag('Total'))|%(tag('Count'))|%(tag('Plan'))|%(amount)\n"
            selection = ["--generated", "Food", "Budget"] if "--generated" in args else ["Food"]
            query = [*argv[:5], "reg", *selection, "-F", fields]
            before, after = [run(ref, query, data_in, env) for data_in in (source, b[1])]
            if before != after or before[0] or not before[1] or before[2]:
                raise ValueError(("export lost tags or amount", key))
            readbacks[key] = evidence(after)
    print("export readbacks", len(readbacks), "/", 27)
    guards = {}
    for key, journal, args in anonymous_guards():
        data = journal.encode()
        argv = ["--args-only", "--columns=80", "--now=" + reader.NOW, "-f", "-", "reg", "--anon", *args]
        actual = run(app, argv, data, env)
        if (key in guards or actual[0] != 64 or actual[1] or not actual[2].startswith(b"unsupported: anonymous")
                or any(value in actual[2] for value in (b"private", b"Hidden Payee", b"Coffee", b"CODE"))):
            raise ValueError(("anonymous guard", key))
        guards[key] = dict(data=digest(data), args=args, candidate=evidence(actual))
    if len(guards) != 23:
        raise ValueError("missing anonymous guards")
    print("anonymous restrictions", len(guards))
    if binaries != [digest(exe.read_bytes()) for exe in (ref, app)]:
        raise ValueError("executable changed during replay")
    output.write_text(json.dumps(dict(binaries=binaries, derived=DERIVED, cases=rows, guards=guards, readbacks=readbacks), indent=2) + "\n")
    for group, count in EXPECTED.items():
        selected = [row for row in rows.values() if group in row["groups"]]
        if len(selected) != count:
            raise ValueError(("changed case inventory", group, len(selected), count))
        print(group, sum(row["match"] for row in selected), "/", len(selected))
    if len(rows) != 329 + EXPECTED["derived"]:
        raise ValueError("changed overlap in original assertions")
    failed = [key for key, row in rows.items() if not row["match"]]
    for key in failed:
        print("different", key)
    return int(bool(failed) or len(readbacks) != 27)


if __name__ == "__main__":
    sys.exit(check(*(Path(arg).resolve() for arg in sys.argv[1:])))
