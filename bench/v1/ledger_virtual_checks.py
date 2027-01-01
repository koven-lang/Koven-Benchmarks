"""Check manual balanced virtual postings, lot identity and error amounts.

python3 -B ledger_virtual_checks.py CANDIDATE UPSTREAM_BIN REPO REPORT.json
"""
from itertools import product
import json
from pathlib import Path
import sys

from ledger_cash_checks import OPTIONS
from ledger_lot_checks import digest, evidence, originals, run
from ledger_matching import READER, verify


ORIGINAL = {
    "regress/cov6-xact-fixated-virtual": (25,),
    "regress/coverage-virtual-balance-error": (19,),
    "regress/coverage-xact-virtual-unbalanced": (22,),
    "regress/3314_lot_gains": (33,),
    "regress/unbalanced-remainder-precision": (63,),
    "regress/3314_lots": (34, 43),
    "regress/3314_rounding": (13,),
}
INVENTORY = "f71a4956ba052ddc4a9470eea8d3350b3e03b9bdcfd3e53518d0a807ccc8f4f6"


def journal(*terms):
    return "2024/01/02 Trade\n" + "".join(f"    [{chr(65+i)}]  {term}\n" for i, term in enumerate(terms))


def lots():
    for date, quantity, price in product(("2024-01-02", "2024/01/02", "2024-01-03"),
                                         ("1", "1.00", "2"), ("$2", "$2.00", "1.5 USD")):
        source = ("2024/01/02 Trade\n"
                  f"    [Stock]   1 FOO @ 1 EUR {{{price}}} [2024/01/02]\n"
                  f"    [Offset]  -{quantity} EUR {{{price}}} [{date}]\n")
        for args in (["reg"], ["bal"], ["reg", "--lots"], ["bal", "--lots-actual"]):
            yield "date", source, args
    prices = [("$2", "$2"), ("$2", "$3"), ("$2.50", "$2.5"), ("=$2", "=$2"), ("1.5 USD", "1.50 USD"), ("$0", "$2")]
    details = [("", ""), (" (p)", " (q)"), (" [2024/01/02]", " [2024-01-02]"), (" [2024/01/02]", " [2024-01-03]")]
    for (left, right), (first, last), n in product(prices, details, ("1", "2", "0.5")):
        source = ("2024/01/02 Trade\n"
                  f"    [Stock]   1 FOO @ 1 EUR {{{left}}}{first}\n"
                  f"    [Offset]  -{n} EUR {{{right}}}{last}\n")
        yield "identity", source, ["reg"]


def swaps():
    for terms in (
        ("1 FOO @ 0 EUR {$2}", "1 EUR {=$2}", "-1 EUR {=$2}", "-$1"),
        ("1 FOO @ 2 EUR {$2}", "-2 EUR {$2}", "-1 EUR {=$2}"),
        ("-1 FOO @ 2 EUR {$2}", "2 EUR {=$2}"),
        ("1 FOO {$3} @ 2 EUR {$2}", "-2 EUR {$2}"),
        ("1 FOO @ 2 EUR {$2}", "-2 EUR {$2}", "1 EUR {=$2}"),
        ("1 FOO @ 2 EUR {$2}", "-2 EUR {$2}", "1 EUR {=$2}", "-$2"),
        ("1 FOO @ 2 EUR {$2}", "-2 EUR {$2}", "1 EUR {=$2}", "-1 EUR {=$2}", "-$1"),
    ):
        yield "cost", journal(*terms)
    trades = ["1 FOO @ 2 EUR {$2}", "1 FOO @ 2 EUR {=$2}", "1 FOO @@ 2 EUR {{$4}}",
              "1 FOO {$3} @ 2 EUR {$2}", "1 FOO @ EUR2.5 {$2.00}"]
    offsets = ["2 EUR {$2}", "2 EUR {=$2}", "2 EUR {$3}", "2 EUR", "2 EUR {{$4}}", "$4"]
    for sign, trade, offset, extra in product(("", "-"), trades, offsets, ([], ["$1"], ["-1 EUR"])):
        yield "side", journal(sign + trade, ("" if sign else "-") + offset, *extra)
    for price, trade, offset, extra in product(
            ("$2", "=$2", "$2.00"), ("1 FOO @ 1 EUR", "1 FOO @ 2 EUR", "1 FOO @@ 2 EUR", "1 FOO @ 0 EUR"),
            ("-2 EUR", "-1 EUR", "-2 EUR {$2}", "-1 EUR {=$2}"), ("-$2", "$2", "1 EUR {=$2}")):
        yield "fixed", journal(trade + " {" + price + "}", offset, extra)

    # The same net amount can come from a zero single amount or a
    # component that cancelled after the balance became multi-commodity.
    for a, b in (("1 FOO @ 0 EUR {$2}", "1 EUR {=$2}"), ("1 FOO @ 2 EUR {=$2}", "-2 EUR {=$2}"),
                 ("-1 FOO @ 2 EUR {=$2}", "2 EUR {=$2}"), ("1 FOO @ 2 EUR {$2}", "-2 EUR {$2}")):
        for tail in (["-$1"], ["-1 EUR {=$2}", "-$1"], ["1 EUR {=$2}", "-1 EUR {=$2}", "-$1"],
                     ["1 EUR {=$2}", "-$2"], ["-1 EUR {=$2}"], ["1 EUR {=$2}"]):
            yield "promotion", journal(a, b, *tail)


def precision():
    # Keep the exact positive side for diagnostics but round the net
    # remainder at the settlement currency's precision, including ties.
    for price, offset in product(("2.00 EUR", "EUR2.50", "EUR 2.5", "2.500 EUR"),
                                 ("-$4", "-1 EUR", "-1 EUR {$2}", "-1.00 EUR {$2}", "-1.00 EUR {=$2}")):
        yield "display", journal("1 FOO @ " + price + " {$2}", offset)
    for sign, mode, price, other in product(("", "-"), ("@", "@@"),
                                            ("2.500", "2.555", "2.005", "2.504", "2.5555"),
                                            ("1.00", "2.56", "2.50", "2.01")):
        opposite = "" if sign else "-"
        yield "fraction", journal(f"{sign}1 FOO {mode} {price} EUR {{$2}}", f"{opposite}{other} EUR {{$2}}")
    for price, other in product(("2.005", "2.555", "2.504", "2.556", "2.5001"),
                                ("2.00", "2.01", "2.55", "2.56", "2.50", "2.51")):
        yield "half", journal(f"1 FOO @ {price} EUR {{$2}}", f"-{other} EUR {{$2}}")

    # A zero settlement quantity does not erase the outgoing lot's cost.
    for trade, last in product(("1 FOO {$2} @ 0 EUR {$1}", "1 FOO {$2} @@ 0 EUR {$1}",
                                "-1 FOO {$2} @ 0 EUR {$1}", "1 FOO {$2} @ 0 EUR {1 GBP}"),
                               ("-$2", "$2", "0 EUR {$1}", "-1 EUR {$1}")):
        yield "zero", journal(trade, last)

    buy, offset = "1 FOO @ 1 EUR {$2}", "-1 EUR {$2}"
    yield "magnitude", journal(buy, offset, *(["5000000000 USD", "-5000000000 USD"] * 2))
    yield "intermediate", journal(buy, "1 GBP {=$5000000000}", "1 JPY {=$5000000000}",
                                  "-1 GBP {=$5000000000}", "-1 JPY {=$5000000000}", offset)
    for price, (x, y), sign in product(("$0.000000001", "$0.333333333", "$1.000000001", "$0.123456789"),
                                       (("0.5", "1"), ("0.25", "0.5"), ("1.5", "3")), ("", "-")):
        opposite = "" if sign else "-"
        item = f"{sign}{x} GBP {{={price}}}"
        yield "cancel", journal(buy, item, item, f"{opposite}{y} GBP {{={price}}}", offset)
    for price in ("1.23", "1.00", "1", "1.005", "1.015", "0.00", "0.05"):
        yield "cash", journal(buy, "1 GBP {=$" + price + "}", "-$" + price, offset)
    for qty in ("0.5", "0.3", "0.33", "0.25", "0.1", "1.5", "0.01"):
        yield "mixed", journal(buy, qty + " GBP {=$0.000000001}", "-" + qty + " GBP {=$0.000000002}", offset)

    # Multiplying a per-unit price by a fractional quantity adds the
    # quantity's precision. An explicit total skips that multiplication.
    for sign, mode, quote, fee in product(("", "-"), ("@ 1.5", "@@ 0.75"), ("1", "1.0"),
                                          ("0.24", "0.249", "0.25", "0.251", "0.26")):
        opposite = "" if sign else "-"
        yield "product", journal(sign + "0.5 FOO {$2} " + mode + " EUR {$" + quote + "}",
                                 opposite + "1 GBP {=$" + fee + "}", opposite + "0.75 EUR {$" + quote + "}")
    for mode, quote, fee in product(("@ 1.5", "@@ 0.75"), ("0.75", "0.750", "0.7500"),
                                    ("0.24", "0.249", "0.25", "0.251")):
        yield "total", journal("0.5 FOO {$2} " + mode + " EUR {{$" + quote + "}}",
                               "-1 GBP {=$" + fee + "}", "-0.75 EUR {$1}")
    for qty, basis, fee in product(("0.5", "0.50"), ("1", "1.00"), ("0.249", "0.25", "0.251")):
        yield "basis", journal(qty + " FOO {{$" + basis + "}} @ 1.5 EUR {$1}",
                               "-1 GBP {=$" + fee + "}", "-0.75 EUR {$1}")


def derived():
    yield from lots()
    for group in (swaps, precision):
        for label, text in group():
            yield label, text, ["reg"]
    for first, command in product(("1 FOO @ 1 EUR {$2}", "-1 EUR {$2}"), ("reg", "bal")):
        # Put the two equal and opposite quantities in either order.
        opposite = "-1 EUR {$2}" if first.startswith("1 FOO") else "1 FOO @ 1 EUR {$2}"
        for digits, qty in product(("1.0000000001", "0.0000000001", "0.1234567891"), ("1", "10")):
            term = qty + " GBP {=$" + digits + "}"
            for flag in ("--lots", "--lots-actual", "--lot-prices"):
                yield "wide", journal(first, term, "-" + term, opposite), [command, flag]
    for basis in ("2.49", "2.51", "1.99", "2.5", "2.0", "2.005"):
        for extra in (["1 GBP {=$2}", "-1 GBP {=$2}"], ["1 GBP {=$2}", "-$2"], ["1 GBP {=$0.25}"],
                      ["1 GBP {=$2}"], ["-1 GBP {=$0.5}"]):
            yield "gain", journal("1 FOO {$" + basis + "} @ 1 EUR {$2}", *extra, "-1 EUR {$2}"), ["reg"]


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

    def compare(key, source, args, golden=None):
        data = source.read_bytes() if golden else source.encode()
        inputs = None if golden else data
        argv = [*OPTIONS[:-1], source if golden else "-", *args]
        ref = run(upstream, argv, inputs, env)
        got = run(candidate, argv, inputs, env)
        if golden:
            if ref != golden:
                raise ValueError(("unexpected golden", key, ref, golden))
        elif ref[0] not in (0, 1) or (ref[0] == 0 and ref[2]) or (
                ref[0] == 1 and (ref[1] or not ref[2].endswith(b"Error: Transaction does not balance\n"))):
            raise ValueError(("unexpected reference", key, ref))

        def receipt(result):
            if not golden:
                return evidence(result)
            return evidence((result[0], *(v.replace(bytes(source), b"$FILE") for v in result[1:])))

        rows[key] = dict(source=digest(data), args=args, reference=receipt(ref), candidate=receipt(got), match=ref == got)
        if ref != got:
            print(key, args, source, ref, got)

    for case in originals(repo, RegressTests, ORIGINAL):
        compare(*case)
    seen = set()
    for label, text, args in derived():
        identity = text, tuple(args)
        if identity in seen:
            continue
        seen.add(identity)
        compare(f"{label}/{len(seen)}", text, args)
    inventory = [(k, r["source"], r["args"], r["reference"]) for k, r in rows.items()]
    signature = digest(json.dumps([OPTIONS, inventory], separators=(",", ":")).encode())
    passed = sum(row["match"] for row in rows.values())
    print("virtual", passed, "/", len(rows), "derived", len(seen))
    if signature != INVENTORY:
        raise ValueError(("changed virtual settlement cases", signature))
    output.write_text(json.dumps(dict(binaries=binaries, inventory=signature, cases=rows), indent=2) + "\n")
    return int(passed != len(rows))


if __name__ == "__main__":
    sys.exit(check(*(Path(arg).resolve() for arg in sys.argv[1:])))
