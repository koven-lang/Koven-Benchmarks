"""Compare periodic register fields with the pinned Ledger CLI."""
import json
from pathlib import Path
import sys

from ledger_cash_checks import OPTIONS
from ledger_lot_checks import digest, evidence, run
from ledger_matching import READER, verify


def journal(layout):
    lines = []
    for month, group in enumerate(layout.split(","), 1):
        for index, name in enumerate(group):
            lines.append(f"2024/{month:02}/{index+1:02} X\n    A:{name}    ${month*10+index}\n    Bank\n")
    return "".join(lines)


def fields(accounts, column="total", quote="'"):
    return "|".join(f"%(account({quote}{name}{quote}).{column})" for name in accounts) + r"\n"


def cases(repo):
    # The original test is checked unchanged by ledger_plot_checks. Use
    # its journal here for lookups from other accounts and both plot modes.
    original = (repo / "test/regress/2985.test").read_text().split("test reg --no-pager", 1)[0]
    for account in ("Allocation:Cash", "Allocation:Equities", "Allocation", "Assets:Checking", "Assets", "Income:Payroll"):
        for quote in ("'", '"'):
            for column, flag in (("total", "-J"), ("amount", "-j")):
                yield original, ["--collapse", "--plot-" + column + "-format",
                                 fields([account], quote=quote), flag, "--monthly", "^Allocation:"]

    for layout in ("X,X,X,X,X", "X,Y,X,Y", "Y,X,Y,X", "X,XY,Y,Y", "XX,Y,X,Y", "X,X,XY,X",
                   "X,Y,XY,Y,X,Y", "XY,YX,Y,X", "XY,XY,XY", "Y,X,XX,Y,Y,X", "X,X,Y,X", "X,Y,X,Y,Y"):
        names = ["A", "A:X", "Bank"] + (["A:Y"] if "Y" in layout else [])
        for collapse in ([], ["--collapse"]):
            for period in ("--monthly", "--weekly"):
                for column in ("amount", "total"):
                    yield journal(layout), [period, *collapse, "-F", fields(names, column), "^A:"]

    for layout in ("X,X,X,X", "X,Y,X,Y", "Y,X,Y,X", "X,XY,Y,X", "YX,Y,X,Y", "X,X,Y,X", "Y,X,X,Y"):
        for collapse in ([], ["--collapse"]):
            for option in ("", "--head 2", "--tail 2", "--empty", "--sort amount", "--invert",
                           "^A:X", "--begin 2024/02/01"):
                for account in ("A:X", "A"):
                    args = ["-F", fields([account]), "--monthly", *collapse, *option.split()]
                    yield journal(layout), args if option == "^A:X" else [*args, "^A:"]

    for numbers in (("$10", "$-10", "$2", "$3"), ("10 EUR", "12 EUR", "-22 EUR", "10 EUR"),
                    ("10", "-3", "2", "4"), ("$10", "3 EUR", "$-10", "$5"),
                    ("$10.50", "$10.21", "$-2.71", "$1.00")):
        source = journal("X,X,X,X")
        for index, val in enumerate(numbers, 1):
            source = source.replace("$" + str(index*10), val)
        for collapse in ([], ["--collapse"]):
            for column in ("total", "amount"):
                for quote in ("'", '"'):
                    yield source, ["--monthly", *collapse, "-F", fields(["A:X"], column, quote), "^A:"]

    # A child invalidates its parent. Suppressed periods still invalidate
    # cached totals, but display filters can prevent a collapsed visit.
    cancel = journal("Y,X,Y").replace("$20\n    Bank", "$20\n    Bank\n2024/02/02 X\n    A:X    $-20\n    Bank")
    for source, name, extra in (
        (journal("X,Z,X").replace("A:Z ", "A "), "A", []),
        (cancel, "A:Y", []),
        (journal("X,X,X").replace("$20", "$0"), "A:X", ["--head", "1"]),
        (journal("X,X,X"), "A:X", ["--display", "date > [2024/01/02]"]),
    ):
        fmt = fields([name])
        if extra:
            fmt = fmt[:-2] + "|" + fields([name], "amount")
        for period, option, suffix in (("--monthly", "-F", []), ("--weekly", "--plot-total-format", ["-J"])):
            yield source, [period, "--collapse", *extra, option, fmt, *suffix, "^A"]

    for layout in ("Y,X,Y", "X,X,X", "X,XY,X", "Y,XY,Y", "X,Y,X,Y", "Y,X,X,Y", "X,XX,Y", "X,Y,XX", "X,Y,X,X"):
        second = layout.split(",")[1]
        names = ["A:X", "A"] + (["A:Y"] if "Y" in layout else [])
        source = journal(layout)
        samples = [source.replace("$20", "$0"), source.replace("$20\n    Bank\n",
                   f"$20\n    Bank\n2024/02/01 Other\n    A:{second[0]}   $-20\n    Bank\n")]
        if second == "XY":
            samples.append(source.replace("$21", "$-20"))
        for sample in samples:
            for flags in ("", "--empty", "--head 1", "--tail 1", "--sort amount"):
                for collapse in ([], ["--collapse"]):
                    yield sample, ["--monthly", *collapse, *flags.split(), "-F", fields(names), "^A:"]

    combined = fields(["A:X"])[:-2] + "|" + fields(["A:X"], "amount")
    for collapse in ([], ["--collapse"]):
        for extra in (["--head", "1"], ["--tail", "1"], ["--head", "-1"], ["--tail", "-1"], []):
            for date in ("date > [2024/01/02]", "date < [2024/04/01]"):
                yield journal("X,X,X,X"), ["--monthly", *collapse, "--display", date, *extra, "-F", combined, "^A"]
        mixed = journal("XX,X,X").replace("$11", "2 EUR")
        yield mixed, ["--monthly", *collapse, "--display", "date > [2024/01/02]", "-F", combined, "^A"]
    for extra in (["--collapse", "--depth", "2"], ["--collapse-if-zero"]):
        yield journal("X,X,X"), ["--monthly", *extra, "-F", combined, "^A"]
    for layout in ("XY,X,X", "X,X,X"):
        yield journal(layout), ["--monthly", "--collapse", "-F", fields(["<Total>"]), "^A"]

    # Only a later collapsed row can invalidate a sorted synthetic total.
    combined_total = fields(["<Total>"])[:-2] + "|" + fields(["<Total>"], "amount")
    for layout in ("XY,XY,XY", "X,XY,XY", "X,X,XY", "XY,X,XY", "XY,XY,X,XY,X", "X,XY,X,X", "X,XY,XY,X"):
        for extra in ([], ["--sort", "amount"], ["--head", "1"], ["--tail", "1"]):
            yield journal(layout), ["--monthly", "--collapse", *extra, "-F", combined_total, "^A"]
    for depth in ([], ["--depth", "2"]):
        for extra in (["--display", "date > [2024/01/02]"], ["--display", "date > [2024/01/02]", "--tail", "1"],
                      ["--sort", "amount"]):
            yield journal("X,X,X"), ["--monthly", "--collapse-if-zero", *depth, *extra, "-F", combined, "^A"]

    for name, column in (("Z", "total"), ("A:Foo", "amount"), ("空", "total")):
        yield journal("X,X,X"), ["--monthly", "--collapse", "-F", fields([name], column), "^A:"]


def check(app, ref, repo, output):
    verify(repo, [Path("test/RegressTests.py"), Path("test/LedgerHarness.py")], READER)
    sys.path.insert(0, str(repo / "test"))
    from LedgerHarness import sanitized_env
    env = sanitized_env()
    rows = []
    seen = set()
    for source, args in cases(repo):
        data = source.encode()
        key = digest(data), tuple(args)
        if key in seen:
            raise ValueError(("repeated account query", key))
        seen.add(key)
        expected = run(ref, [*OPTIONS, "reg", *args], data, env)
        actual = run(app, [*OPTIONS, "reg", *args], data, env)
        if expected[0] not in (0, 1) or not (expected[2] if expected[0] else expected[1]):
            raise ValueError(("unexpected reference", args, expected))
        if expected != actual:
            print(key, expected, actual)
        rows.append(dict(source=key[0], args=args, reference=evidence(expected),
                         candidate=evidence(actual), match=actual == expected))
    fingerprint = digest(json.dumps([(r["source"], r["args"], r["reference"]) for r in rows]).encode())
    passed = sum(r["match"] for r in rows)
    print("period account fields", passed, "/", len(rows), fingerprint)
    if fingerprint != "c062a12a7e3f96c9c16ab0fa01e5b259c3ad26dd3ffe45d49acd4f9e49bebc50":
        raise ValueError("account fields or reference changed")
    output.write_text(json.dumps(dict(inventory=fingerprint, binaries=[digest(p.read_bytes()) for p in (app, ref)],
                                     cases=rows), indent=2) + "\n")
    return int(passed != len(rows))


if __name__ == "__main__":
    sys.exit(check(*(Path(x).resolve() for x in sys.argv[1:])))
