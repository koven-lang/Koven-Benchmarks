"""Compare plot columns, defaults and diagnostics with pinned Ledger.

python3 -B ledger_plot_checks.py CANDIDATE UPSTREAM_BIN REPO REPORT.json
"""
import json
from pathlib import Path
import sys

from ledger_cash_cases import HEADER, MAXIMUM, MODES, purchase, receipt, rounded_cases
from ledger_cash_checks import OPTIONS
from ledger_lot_checks import digest, evidence, originals, run
from ledger_matching import READER, verify


# End-test lines in the pinned report files and adjacent journal diagnostics.
ORIGINAL = {
    "baseline/opt-amount-data": (8,),
    "baseline/opt-plot-amount-format": (8,),
    "baseline/opt-plot-total-format": (8,),
    "baseline/opt-total-data": (8,),
    "regress/1688": (22,),
    "regress/2985": (27,),
    "regress/2987": (35,),
    "regress/5D92A5EB": (34,),
    "regress/616": (18,),
    "regress/620": (14, 19),
    "regress/647D5DB9": (15,),
    "regress/7C44010B": (30,),
    "regress/984": (36,),
    "regress/9EB10714": (43,),
    "regress/cov2-option-chars": (15, 21),
    "regress/coverage-reg-amount-data": (16,),
    "regress/coverage-reg-total-data": (16,),
    "regress/coverage-report-new-3": (28, 35),
    "regress/coverage-report-plot-data": (14, 19),
    "regress/coverage-wave11-report-amount-data": (17, 24),
    "regress/coverage-wave7-normalize": (21, 26),
    "regress/coverage-wave9-report-opts-a": (50, 57),
    "regress/display-total-lot-annotations": (76,),
    "regress/plot-period-revaluation-points": (25, 32),
    "regress/register-base-rounding": (43,),
    "regress/coverage-misspelled-account": (16,),
    "regress/cov6-xact-misspelled-acct": (16,),
    "regress/cov6-txact-post-no-account": (12,),
    "regress/coverage-multi-null-posts": (13,),
}
INVENTORY = "5ab7e9ca809cf09815ba874fbc6000dce6a58e4e1ed48b4cec43fca1464babb9"
COLLAPSED = "regress/2985.test#27"
UNSUPPORTED = (64, b"", b"unsupported: expression account('Allocation:Cash').total\n")


def derived():
    # Both columns observe the same journal. Only the total accumulates.
    for name, source, _ in rounded_cases():
        if name.endswith("/reg"):
            for command in ("reg", "bal"):
                for column in ("-j", "-J"):
                    yield name[:-4], source, [command, "Cash", "--round", column]
    for value in ("1.234", "1.236", "1.295", "0.003", "0.005", "1.200", "1.789", MAXIMUM):
        source = HEADER + purchase(1, value) + receipt(2, "$1.00")
        for mode, flags in MODES:
            for column in ("-j", "-J"):
                yield "precision/" + mode, source, ["reg", "Cash", *flags, column]

    tree = "".join(receipt(day, amount).replace("Cash", account)
                   for day, account, amount in [(1, "A:B", "$1.20"), (2, "A:C", "$3.45"),
                                                (3, "A", "$1.01"), (4, "D", "$0.55")])
    virtual = tree.replace("A:B", "[A:B]").replace("A:C", "[A:C]").replace("Equity", "[Equity]")
    virtual = virtual.replace("A  $", "[A]  $").replace("D  $", "[D]  $")
    for label, source in (("tree", tree), ("multi", tree.replace("$3.45", "3.45 EUR")),
                          ("reverse", tree.replace("01/01", "01/07")), ("virtual", virtual)):
        for column in ("-j", "-J"):
            for flags in ("", "--flat", "^A", "--depth 1", "--collapse", "--display-total amount",
                          "--average", "--percent", "--no-total", "--end 2024/01/03", "--sort date",
                          "--empty", "-V", "--invert", "-F x", "--prepend-format X --append-format Y",
                          "--force-color", "--round", "--group-by payee", "--monthly", "--effective", "--dc"):
                yield label, source, ["bal", column, *flags.split()]

    # A direct posting and a child can cancel. Option order affects
    # whether the display expression sees the child or the whole family.
    one = "2024/01/01 X\n    A    $1\n    B\n"
    split = one.replace("    A ", "    A:B ") + "2024/01/02 X\n    A:C    $2\n    B\n"
    mixed = split.replace("    A:C ", "    A ")
    for label, source in (("one", one), ("split", split), ("mixed", mixed), ("cancel", mixed.replace("$2", "$-1"))):
        for column in ("-J", "-j"):
            for flags in ("--percent --display-total amount", "--display-total amount --percent",
                          "--percent --total amount", "--total amount --percent", "--average --flat ^A",
                          "--average ^A", "--flat --average", "--percent --average", "--percent --average ^A",
                          "--average --percent ^A", "--basis ^A", "--dc --basis ^A", "--dc --amount amount ^A",
                          "--basis --dc ^A", "--dc ^A", "--total amount ^A", "--display-total amount ^A",
                          "--amount amount --dc ^A", "--percent --flat ^A", "--display-total total --percent",
                          "--average --display-total amount ^A", "--display-total amount --average ^A",
                          "--percent --display-total total", "--dc --percent ^A", "--percent --dc ^A"):
                yield label, source, ["bal", column, *flags.split()]


def check(candidate, upstream, repo, output):
    verify(repo, [Path("test/RegressTests.py"), Path("test/LedgerHarness.py")], READER)
    sys.path.insert(0, str(repo / "test"))
    import RegressTests
    from LedgerHarness import LedgerHarness, sanitized_env
    RegressTests.harness = LedgerHarness(upstream, repo)
    env = sanitized_env()
    binaries = [digest(exe.read_bytes()) for exe in (candidate, upstream)]
    if binaries[0] == binaries[1]:
        raise ValueError("expected distinct Ledger executables")
    rows = {}
    failures = 0

    def compare(key, args, source, golden=None):
        nonlocal failures
        data = source.read_bytes() if golden else source.encode()
        stdin = None if golden else data
        argv = ["--args-only", "--columns=80", "--now=" + RegressTests.NOW, "-f", source] if golden else OPTIONS
        ref = run(upstream, argv + args, stdin, env)
        if (golden and ref != golden) or ref[0] not in (0, 1) or (ref[0] and not ref[2]):
            raise ValueError(("unexpected upstream", key, ref, golden))
        got = run(candidate, argv + args, stdin, env)

        def portable(result):
            if not golden:
                return evidence(result)
            # Compare raw output first. Only the receipt omits checkout paths.
            return evidence((result[0], *(part.replace(bytes(source), b"$FILE") for part in result[1:])))

        rows[key] = dict(source=digest(data), args=args, reference=portable(ref), candidate=portable(got),
                         match=got == ref)
        if got != ref and not (key == COLLAPSED and got == UNSUPPORTED):
            failures += 1
            print(key, args, ref, got)

    for key, source, args, golden in originals(repo, RegressTests, ORIGINAL):
        compare(key, args, source, golden)
    count = len(rows)
    seen = set()
    for name, source, args in derived():
        identity = (source, tuple(args))
        if identity in seen:
            continue
        seen.add(identity)
        compare(f"{name}/{len(seen)}", args, source)
    inventory = [(key, row["source"], row["args"], row["reference"]) for key, row in rows.items()]
    signature = digest(json.dumps(inventory, separators=(",", ":")).encode())
    print("plot", count, "original", len(seen), "derived", sum(r["match"] for r in rows.values()),
          "matched", int(not rows[COLLAPSED]["match"]), "unsupported", failures, "different")
    if signature != INVENTORY:
        raise ValueError(("changed plot inventory", signature))
    output.write_text(json.dumps(dict(binaries=binaries, inventory=signature, cases=rows), indent=2) + "\n")
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(check(*(Path(arg).resolve() for arg in sys.argv[1:])))
