"""Replay Ledger lot valuations, implicit exchanges and balance assignments, with pinned originals and independent journals.

PYTHONPATH=bench/v1 python3 -B ledger_value_lot_checks.py CANDIDATE UPSTREAM_BIN REPO REPORT.json

All cases are compared. A mismatch in any group, including a boundary, exits 1.
"""
from collections import Counter
import json
import os
from pathlib import Path
import shlex
import sys

from ledger_lot_checks import digest, evidence, journal
from ledger_cost_cases import cost_derived, cost_originals, run_report
from ledger_matching import READER, verify

ORIGINAL = "4e81729bd193d04151323eced390feece77c862036019bc110e8d6a2cdedc417"
DERIVED = "814eee913017a985f29667d875212382053edff817bd9f135f1d15b7d20190bb"
FIXTURE = Path("test/regress/balance-assignment-lot-amount.dat")
GROUPS = {
    "gain": ("reg-gain-merged-precision", "reg-gain-average-lot-prices"),
    "basis": ("lot-conversion-basis",),
    "display": ("1645", "512", "958", "coverage-wave2-amount-more", "xact-price-inference-conversion",
                "1032", "1794", "lot-anon-fuzzy-distinct", "lot-anon-price-rendering",
                "total-lot-price-print-inexact", "listing-counts", "coverage-output-comm-lots",
                "coverage-wave2-annotate", "coverage-commodity-compare-lots", "percent-quantity-commodity"),
    "exchange": ("1199", "xact-price-inference-cancel-first", "xact-price-inference-fallback",
                 "xact-price-inference-hours", "xact-price-inference-reversed", "xact-price-inference-zero-sums"),
    "assignment": ("1587", "2355", "balance-assignment-lot-amount"),
    "assertion": ("2318", "coverage-wave9-balance-assert-lot"),
    "control": ("balance-assign-bare-accepted", "balance-assign-bare-intra", "balance-assign-bare-multi",
                "balance-assign-bare-nonzero", "balance-assignment-exact-permissive",
                "balance-assignment-multi-commodity-error", "balance-assert-posting-date",
                "balance-assertion-ignores-later-parsed-posting", "print-zero-balance-assignment"),
}


def upstream_groups(repo, reader):
    for group, names in GROUPS.items():
        for name in names:
            path = repo / "test/regress" / (name + ".test")
            with reader.RegressFile(path) as entry:
                while case := entry.read_test():
                    args = shlex.split(case.command)
                    if group == "display" and not any(arg.startswith("--lot") for arg in args):
                        continue
                    if group == "exchange" and "--lots" not in args:
                        continue
                    key = f"regress/{path.name}#{entry.line_num}"
                    golden = case.exitcode, "".join(case.output or []).encode(), "".join(case.error or []).encode()
                    yield group, key, path, args, golden


ADJACENT = ("cov9-annotate-value-expr", "coverage-wave8-annotate", "lot-annotated-later-cancels")


def originals(repo, reader):
    yield from cost_originals(repo, reader)
    yield from equity_originals(repo, reader)
    yield from upstream_groups(repo, reader)
    root = repo / "test/regress"
    files = sorted(root.glob("lot-value-expr-*.test"))
    files.extend(root / (name + ".test") for name in ADJACENT)
    for path in files:
        with reader.RegressFile(path) as entry:
            while case := entry.read_test():
                args = shlex.split(case.command)
                key = f"regress/{path.name}#{entry.line_num}"
                if path.stem in ADJACENT:
                    if "--lots" not in args:
                        continue
                    group = "adjacent-lots"
                else:
                    group = "original-lots" if "--lots" in args else "original-other"
                golden = case.exitcode, "".join(case.output or []).encode(), "".join(case.error or []).encode()
                yield group, key, path, args, golden


def edge_cases():
    for prefix, header in (("quote", "P 2024/01/01 OTHER 1.00 EUR\n"), ("unit", "D 1.00 EUR\n"), ("none", "")):
        for i, raw in enumerate(("3 ABC {{10 EUR}}", "3 ABC {{10.0 EUR}}", "3 ABC @@ 10.00 EUR",
                                 "3.00 ABC {{=10.000 EUR}}", "3.0000 ABC @@ 10.00 EUR",
                                 "2 ABC {1.234567891234 EUR}", "2 ABC {=1.234567891234 EUR}")):
            data = header.encode() + journal((1, "Broker", raw))
            yield "prices", f"{prefix}-{i}", data, ["bal", "--lots", "Broker"], 0
    # A displayed price copied from the first transaction must cancel it
    # exactly. An adjacent price must not silently close the same position.
    for last in ("98", "99"):
        data = b"D 1.00 GBP\n" + journal((1, "Broker", "48.1716 ABC @@ 86.39 GBP"),
                                         (2, "Broker", "-48.1716 ABC {1.793380331"+last+" GBP} [2024/01/01]"))
        yield "wide", "cancel-"+last, data, ["bal", "--lots", "Broker"], 0

    for name, values in (
        ("repeated", ["2 ABC {$5.00} (first)", "3 ABC {$5.00} (second)"]),
        ("typed", ["2 ABC {5 EUR} [2020/01/02] (batch)", "3 ABC {=5 EUR}"]),
        ("trades", ["2 ABC @ $1.25", "4 ABC @@ $5.00"]),
        ("mixed", ["2 ABC {=5 EUR}", "3 DEF {1 USD}", "3 DEF {2 EUR}"]),
        ("dropped", ["2 ABC (tag)", "4 ABC (other)"]),
        ("filtered", ["1 ABC {$50} (lot)"]),
    ):
        data = journal(*((i, "Broker", raw) for i, raw in enumerate(values, 1)))
        if name == "filtered":
            data = journal((1, "Hidden", "15 HIDDEN")) + data
        for command, field in (("reg", "amount"), ("bal", "total")):
            args = [command, "--lots", "--anon", "Broker", "--format", "%("+field+")\\n"]
            yield "anon", f"anon-{name}-{command}", data, args, 0


def conversion_cases():
    # Both targets are known only after P. With C alone, money becomes the lot.
    for label, quote in (("single", b""), ("both", b"P 2024/01/01 box $50\n")):
        data = (b"C 1.00 box = 100 pcs\n" + quote +
                b"2024/01/02 Order\n    Stock    0.20 box\n    Cash    $-10.00\n")
        for command in ("reg", "equity"):
            yield "units", label+"-"+command, data, [command, "--lots"], 0

    # The original quantities straddle the threshold only after aggregation.
    # An outgoing trade reverses the change in displayed denomination.
    header = b"D 1.00 USD\nC 1.00 box = 100 pcs\n"
    for label, trades in (
        ("mixed", ((1, "Store", "0.75 box @@ 15 USD"), (1, "Store", "50 pcs @ 0.20 USD"))),
        ("fixed", ((1, "Store", "1 box {=20 USD} (gift)"),)),
        ("parent", ((1, "A", "0.75 box @@ 15 USD"), (1, "B", "50 pcs @ 0.20 USD"))),
        ("reverse", ((1, "Store", "1 box @@ 20 USD"), (1, "Store", "-25 pcs @@ 5 USD"))),
    ):
        source = header + journal(*trades)
        for command in ("bal", "reg"):
            for base in (False, True):
                args = [command, "--lots", "Assets"]
                if base:
                    args.append("--base")
                yield "units", f"{label}-{command}-{'base' if base else 'auto'}", source, args, 0

    # Opening balances are a journal for re-import. Unlike balance and
    # register, equity keeps the smaller unit even for a complete case.
    chain = header + b"C 1.0 case = 10 box\n" + journal((1, "Store", "2.5 case @ 100 USD"))
    for command in ("bal", "reg", "equity"):
        yield "units", "chain-"+command, chain, [command, "--lots", "Store"], 0


def report_cases():
    data = b"""2025/05/06 Quoted
    Assets:Hold    2 "Fund 7" {"USD 3"5.00}
    Assets:Cash    "USD 3"-10.00

2025/05/07 Second lot
    Assets:Hold    3 "Fund 7" {"USD 3"20.00}
    Assets:Cash

2025/05/08 Exchange
    Assets:Hold    5 STOCK @ "USD 3"3.00
    Assets:Cash
"""
    yield "reports", "commodity-0", data, ['commodities', '--count', '--lots'], 0
    yield "reports", "commodity-1", data, ['commodities', '--lot-prices'], 0
    yield "reports", "commodity-2", data, ['commodities', '--count', '--lots-actual'], 0
    yield "reports", "commodity-3", data, ['commodities', '--count'], 0
    yield "reports", "commodity-4", data, ['commodities', '--count', '--lot-dates'], 0
    data = b"""2025/03/05 Total
    Assets:Unit    4 "FUND 2" {{60}}
    Equity:Unit

2025/03/06 Unit
    Assets:Rate    4% {60}
    Equity:Rate

2025/03/07 Total fixed
    Assets:Share    2% {{=40}}
    Equity:Share
"""
    yield "reports", "rate-0", data, ['bal', '--lots', '--flat', '--no-total', '^Assets:'], 0
    yield "reports", "rate-1", data, ['bal', '--lots', '--flat', '--no-total', '^Equity:'], 0
    data = b"""2025/01/01 High
    Hold:A    4 ZZZ {$12}
    Hold:Z

2025/01/02 Low
    Hold:A    2 ZZZ {$9}
    Hold:Z
"""
    yield "reports", "sort-0", data, ['bal', '--sort', 'amount', '--lots'], 0
    yield "reports", "sort-1", data, ['bal', '--sort', 'amount,-account', '--lots'], 0
    yield "reports", "sort-2", data, ['bal', '--sort', 'amount', '--lots', '-e', '2025/01/02'], 0
    data = b"""commodity USD
    value 1 USD

P 2025/01/02 EUR USD1.200

2025/01/03 Trade
    Assets:Unit    5 ABC {=USD4}
    Equity
"""
    yield "reports", "value-0", data, ['reg', 'Assets', '--lots'], 0
    yield "reports", "value-1", data, ['bal', 'Assets', '--lots'], 0
    for price in ("0.333333", "0.33333333"):
        for rev in (False, True):
            units = ("3 W {{$1}}", "1 W {{$"+price+"}}")
            if rev:
                units = units[::-1]
            data = b"D $1.00\n" + journal((1, "Broker", units[0]), (2, "Broker", units[1]))
            for cmd in ("reg", "bal"):
                yield "total", f"{price}-{rev}-{cmd}", data, [cmd, "--lots", "Broker"], 0
    # Commodity directives already pass through the report valuation
    # path. Reapplying a literal loses the alias or converts the target.
    for symbol, flag in (("AAA", ["-V"]), ("FOO", ["-X", "FOO"])):
        data = b"commodity EUR\n    alias FOO\ncommodity AAA\n    value 2 FOO\n\n"
        if symbol == "FOO":
            data = b"commodity FOO\n    value 2 EUR\n\n"
        data += journal((1, "Held", f"3 {symbol}"))
        yield "valuation", "declared-" + symbol, data, ["bal", *flag, "Held"], 0


def cross_cases():
    for digits in ("3.33", "3.333333333", "3.333333334", "3.3333333333", "3.3333333334"):
        for reverse in (False, True):
            pair = ("3.0000 ABC @@ 10.00 USD", "-3.0000 ABC {"+digits+" USD} [2024/01/01]")
            if reverse:
                pair = pair[::-1]
            data = journal((1, "Broker", pair[0]), (1, "Broker", pair[1]))
            for mask in (False, True):
                flags = ["--anon", "--format", "%(total)\\n"] if mask else []
                key = f"{digits}-{reverse}-{mask}"
                empty = digits in ("3.33", "3.333333333", "3.3333333333")
                yield "cross", key, data, ["bal", "--lots", "Broker", *flags], "empty" if empty else 0
    for position, multi in enumerate("ABC"):
        lines = ["2024/01/01 Mixed"]
        for i, name in enumerate("ABC"):
            lines.append(f"    Hold:{name}    {30-i*10} ABC {{$10}}")
            if name == multi:
                lines.append(f"    Hold:{name}    50 ABC {{$11}}")
        data = ("\n".join(lines) + "\n    Equity\n").encode()
        yield "sort", f"mix-{position}", data, ["bal", "--lots", "Hold", "--sort", "amount"], 0
    data = b"2024/01/01 Split\n    Broker    1 ABC {$10}\n    Cash    $-5\n    Other    $-5\n"
    yield "listing", "split-cash", data, ["commodities", "--count", "--lots"], 0
    # The last digit of the @ price decides whether the @@ trade is
    # the only possible match at nine decimal places.
    for quantity in ("10", "10.0000"):
        for end in ("1", "5"):
            trade = quantity + " ABC @ 3.333333333" + end + " USD"
            total = "3.0000 ABC @@ 10.00 USD"
            sale = " ABC {3.333333333 USD} [2024/01/01]"
            for split in (False, True):
                lots = (trade, total, "-3.0000"+sale) if split else (trade, "-"+quantity+sale)
                data = b"D 1.00000 USD\n" + journal(*((1, "Broker", row) for row in lots))
                key = f"wide-{quantity}-{end}-{split}"
                expected = "empty" if end == "1" and not split else 0
                yield "precision", key, data, ["bal", "--lots", "Broker"], expected


def equity_originals(repo, reader):
    for filename in ("baseline/opt-equity.test", "regress/1073.test"):
        path = repo / "test" / filename
        with reader.RegressFile(path) as entry:
            while case := entry.read_test():
                key = f"{filename}#{entry.line_num}"
                golden = case.exitcode, "".join(case.output or []).encode(), "".join(case.error or []).encode()
                yield "equity", key, path, shlex.split(case.command), golden


def equity_cases():
    # The most recent purchase is first in the input and most expensive.
    # Account filters must also exclude a later, unrelated transfer from the date.
    data = b"""D 1000.00 EUR

2023/09/22 * Buy
    Assets:Broker      2 ABC @ 10.00 EUR
    Assets:Bank

2023/09/03 Buy
    Assets:Broker      3 ABC @ 2.00 EUR
    Assets:Bank

2023/09/05 Buy
    Assets:Broker      1 ABC @ 2.00 EUR
    Assets:Bank

2023/10/01 Move
    Assets:Bank:Cash   5.00 EUR
    Assets:Bank

2024/01/01 Credit
    Assets:Card        3.00 USD
    Income
"""
    for label, args in (
        ("parent-child", []),
        ("dates", ["--lot-dates", "--date-format", "%d.%m.%Y"]),
        ("display", ["--display", "amount>0"]),
        ("scaled", ["--lots", "--amount", "amount*2"]),
        ("combine", ["--lot-prices", "Broker"]),
        ("separate", ["--lots", "Broker"]),
        ("cleared", ["--cleared", "--lots"]),
        ("window", ["--begin", "2023/09/04", "--end", "2023/10/01"]),
        ("zero", ["Card", "Income"]),
        ("empty", ["Missing"]),
        ("format", ["--lot-prices", "--format", "%D %P %A %t %T\\n"]),
    ):
        yield "equity", "equity-"+label, data, ["reg", "--equity", *args], "empty" if label == "empty" else 0
    yield "control", "ordinary-equity", data, ["equity", "Broker", "--lots"], 0
    # Real and virtual rows may share a name. Only balanced rows affect the offset.
    virtual = b"""2024/06/01 A
    Assets:Broker      4 ABC
    (Assets:Broker)    3 ABC
    [Assets:Broker]    2 ABC
    [Equity]          -2 ABC
    Equity
"""
    yield "equity", "virtual", virtual, ["reg", "--equity", "Assets"], 0
    dates = b"""2024/01/10=2024/02/01 A
    Assets:Broker    1 ABC @ 3 EUR
    Assets:Bank

2024/01/12 B
    Assets:Broker    2 ABC @ 3 EUR  ; [2024/01/22]
    Assets:Bank
"""
    for label, opts in (("posting", []), ("effective", ["--effective"])):
        yield "equity", label, dates, ["reg", "--equity", "--lots", *opts], 0

    # Opening subtotals share one count, then each explicit offset advances
    # the average from the last account. With depth, even the offsets form
    # a single compound subtotal and all accounts share a running balance.
    sales = b"""D 1000.00 GBP

2024/02/10 Buy
    Assets:Stock    2 ABC @ 0.90 GBP
    Assets:Cash

2024/02/11 Buy
    Assets:Stock    2 ABC @ 1.00 GBP
    Assets:Cash
"""
    for label, args in (
        ("avg-format", ["--average", "-F", "%A %t %T\\n"]),
        ("avg-lots", ["--average", "--lots"]),
        ("depth-one", ["--depth", "1"]),
        ("depth-lots", ["--depth", "2", "--lots", "-F", "%A %t %T\\n"]),
        ("depth-average", ["--depth", "2", "--average"]),
        ("depth-filter", ["--depth", "1", "Stock"]),
    ):
        yield "equity", label, sales, ["reg", "--equity", *args], 0
    yield "equity", "avg-mixed", data, ["reg", "--equity", "--average", "--lots"], 0
    yield "equity", "depth-parent", data, ["reg", "--equity", "--depth", "2"], 0
    yield "equity", "depth-virtual", virtual, ["reg", "--equity", "--depth", "1"], 0
    yield "equity", "depth-effective", dates, ["reg", "--equity", "--depth", "2", "--effective"], 0
    # A sibling can separate a parent from its child in lexical order.
    split = b"""2024/02/10 Mix
    Assets:A        4 ABC
    Assets:A-Other  5 ABC
    Assets:A:Cash   3 USD
    Equity         -9 ABC
    Equity         -3 USD
"""
    yield "equity", "depth-siblings", split, ["reg", "--equity", "--depth", "2"], 0
    # An actual account with the generated offset's name stays separate.
    named = b"""2024/02/10 Mix
    Assets:Bank    1 ABC
    Equity:Opening Balances
"""
    yield "equity", "depth-names", named, ["reg", "--equity", "--depth", "2", "Opening"], 0


def chain_cases():
    # Explicit s overrides the built-in time unit. A gain uses historical
    # cost while the acquisition lot retains more digits than a cash total.
    sale = b"""C 1.00s = 100c
C 1.00G = 100s
D 1.00G

2024/01/01 Start
    Assets  9600c
    Equity

2024/01/02 Buy
    Items    "Token" 1 @ 12034c
    Assets

2024/01/03 Sale
    Assets    17580c
    Items    "Token" -1 {1.2034G} @ 17580c
    Income    -5546c
"""
    # Mixed denominations must produce a single offset. The order of
    # price lots follows their reduced cost, independent of symbol order.
    mixed = b"""C 1.00B = 10a
C 1.00A = 10B
D 1.00A

2025/05/01 Purchase
    Assets:Stock    "Rug" 2 @ 105a
    Assets:Stock    "Rug" 1 @ 2B
    Assets:Bank

2025/05/02 Return
    Assets:Bank    1.16A
    Assets:Stock    "Rug" -1 {10.5B} @ 116a
    Income    -11a
"""
    for name, data in (("sale", sale), ("mixed", mixed)):
        for option in ("lots", "lot-prices", "lot-dates"):
            args = ["reg", "-F", "%(justify(scrub(total_expr), 41, 41, true))\\n", "--"+option]
            yield "chain", name+"-"+option, data, args, 0

    # A C declaration maps units, not market prices. Decimal counterpostings
    # keep the stated settlement precision, even below one display tick.
    for label, trade in (("tiny", "1Z @ 0.2b"), ("trailing", "2Z @ 3.25b")):
        data = f"C 1.00B = 10b\n\n2025/01/01 Buy\n    Assets  {trade}\n    Bank\n".encode()
        yield "chain", label, data, ["reg", "--lots"], 0

    # Expressions read the reduced quantities, including a typed zero.
    # Scrubbed columns promote each row and total independently.
    metric = b"""C 1.00dm = 100mm
C 1.00dam = 100dm
D 1.00dam

2020/11/11 Example
    Assets:One    15075mm
    Assets:Two    -140dm
    Assets:Three

2020/11/12 Example
    Inventory    "Toybox" 1 @ 175dm
    Assets:Three
"""
    for name, fmt in (("raw", "%(amount) %(total)"), ("columns", "%t %T"),
                      ("both", "%(amount) %t %(total) %T")):
        yield "chain", "metric-"+name, metric, ["reg", "--lots", "-F", fmt+"\\n"], 0

    # The second inferred cost rounds the combined balance. It can also
    # generate a correction for the preceding fractional balance.
    combined = b"""C 1.00B = 10b

2025/01/01 Buy
    Assets  1Z @ 0.2b
    Bank

2025/01/02 Buy
    Assets  2Z @ 3.25b
    Bank
"""
    yield "chain", "combined", combined, ["reg", "--lots"], 0
    converted = b"C 1.00B = 10b\n\n2025/01/01 Buy\n    Assets  2Z @ 0.325B\n    Bank\n"
    yield "chain", "converted", converted, ["reg", "--lots"], 0

    # A nonintegral purchase can require more places than the price
    # specifies. Only an exactly representable product keeps that scale.
    for label, quantity, rate in (
        ("round-half", "1.50", "0.5"), ("round-quarter", "1.5", "1.75"),
        ("exact", "1.50", "0.50"), ("whole", "1.50", "1"),
        ("stated", "1.50", "1.0"), ("inexact", "1.25", "1.0"),
    ):
        data = f"C 1.00B = 10b\n\n2025/01/01 Buy\n    Assets  {quantity}Z @ {rate}b\n    Bank\n".encode()
        yield "chain", "quantity-"+label, data, ["reg", "--lots", "Bank"], 0
        if label == "round-half":
            yield "chain", "quantity-unround", data, ["reg", "--lots", "--unround", "Bank"], 0


def gain_cases():
    # Merging a lot with an unconverted cost must keep the latter's
    # extra digits. A repeated payment can change just the price label.
    for quantity, price in (("100.00", "5"), ("80.00", "2.5"), ("73", "2.05"), ("100.0", "5.00")):
        for rate, value in (("0.333333", "33.33"), ("0.2", "20.00")):
            purchase = f"2024/01/01 Purchase\n    Assets:Stock    {quantity} EUR @ {price}\n    Assets:Cash\n\n"
            payment = f"2024/02/01 Payment\n    Assets:Cash    -100 @ {rate} EUR\n    Assets:Stock    {value} EUR\n"
            data = purchase + payment
            for opts in ("", "--lots", "--lot-dates", "--lot-prices", "--average-lot-prices",
                         "--average-lot-prices --lot-dates"):
                args = ["reg", "--gain", *opts.split()]
                yield "gain", f"gain-{quantity}-{rate}-{opts}", data.encode(), args, 0
            repeated = data + payment.replace("02/01", "03/01")
            for opt in ("--no-rounding", "--lot-dates"):
                args = ["reg", "--gain", "--average-lot-prices", opt]
                yield "gain", f"repeat-{quantity}-{rate}-{opt}", repeated.encode(), args, 0


def cross_gain_cases():
    # A selected holding outside the cash trade still contributes its
    # converted value and the cost in the original denomination.
    cash = "2024/01/02 Pay cash\n    Assets:Cash    -100 @ 0.2 EUR\n    Assets:Euros   20.00 EUR\n\n"
    stock = "2024/01/03 Outside\n    Assets:Stock    20 GBP\n    Equity\n"
    base = cash + stock
    for price in ("9 EUR", "9 USD"):
        data = f"P 2024/01/01 GBP {price}\n\n" + base
        for scope in ([], ["Assets"]):
            for flag in ("--lots", "--lot-notes", "--average-lot-prices"):
                yield "gain-market", f"{price}-{len(scope)}-{flag}", data.encode(), ["reg", "--gain", flag, *scope], 0
    # Revalue the selected net holding even if no quotation existed on
    # the purchase date. A later posting must see the new balance.
    second = stock.replace("01/03", "01/05")
    later = "P 2024/01/04 GBP 11 EUR\n"
    for name, initial, tail in (("late", "", ""), ("change", "9 EUR", ""), ("switch", "9 USD", ""),
                                ("between", "9 EUR", second), ("offset", "9 EUR", "")):
        quote = f"P 2024/01/01 GBP {initial}\n" if initial else ""
        source = (quote + later + "\n" + base + "\n" + tail).encode()
        for option in ("--lots", "--average-lot-prices", "--no-revalued"):
            scope = [] if name == "offset" else ["Assets"]
            yield "gain-market", f"reprice-{name}-{option}", source, ["reg", "--gain", option, *scope], 0


def derived():
    yield from cost_derived()
    yield from cross_gain_cases()
    yield from equity_cases()
    yield from chain_cases()
    yield from gain_cases()
    yield from edge_cases()
    yield from conversion_cases()
    yield from report_cases()
    yield from cross_cases()
    # Same price, no date or tag. Expression text orders $11 before $9.
    explicit = journal((1, "Stock", "2 XYZ {$3} (($9))"), (2, "Stock", "3 XYZ {$3} (($11))"),
                       (3, "Stock", "6 XYZ {$3} (($9))"), (4, "Stock", "1 XYZ {$3}"))
    arithmetic = journal((1, "Stock", "2 XYZ {$3} ((9 + 1))"), (2, "Stock", "3 XYZ {$3} ((10 + 1))"),
                         (3, "Stock", "4 XYZ {$3} ((9+1))"), (4, "Stock", "1 XYZ {$3} ((9 + 1))"))
    fixed = journal((1, "Stock", "2 XYZ {=$3} (($9))"), (2, "Stock", "3 XYZ {$3} (($9))"),
                    (3, "Stock", "4 XYZ {=$3} (($11))"), (4, "Stock", "1 XYZ {$3} (($11))"))
    # Value:: gives the total, not a unit price. A plain lot keeps its first
    # value across holders. A completely unannotated quantity has no such alias.
    first = journal((1, "One", "2 XYZ {$3}  ; VALUE:: $18"), (2, "Two", "3 XYZ {$3}  ; VALUE:: $33"),
                    (3, "One", "6 XYZ {$3}"))
    late = journal((1, "One", "2 XYZ {$3}"), (2, "Two", "3 XYZ {$3}  ; Value:: $33"),
                   (3, "One", "6 XYZ {$3}"))
    bare = journal((1, "One", "2 XYZ  ; VALUE:: $18"), (2, "One", "3 XYZ  ; VALUE:: $33"),
                   (3, "One", "6 XYZ"))
    for name, data in (("explicit", explicit), ("arithmetic", arithmetic), ("fixed", fixed),
                       ("first", first), ("late", late), ("bare", bare)):
        for report in ("bal", "reg"):
            yield "derived-lots", name + "-" + report, data, [report, "--lots", "Assets"], 0
        for flag in ("", "--lot-prices"):
            yield "strip", name + (flag or "-plain"), data, ["bal", "Assets", *flag.split()], 0

    # An explicit valuation and a tagged lot converge only when their values agree.
    for value in ("9", "11"):
        tagged = "3 XYZ {$3}  ; Value:: $33"
        named = f"2 XYZ {{$3}} ((${value}))"
        for order, pair in (("named", (named, tagged)), ("tagged", (tagged, named))):
            data = journal((1, "One", pair[0]), (2, "One", pair[1]), (3, "Two", "6 XYZ {$3}"))
            for report in ("bal", "reg"):
                yield "collision", f"{order}-{value}-{report}", data, [report, "--lots", "Assets"], 0

    # Separate the valuation option itself from the assertion in upstream's case.
    buy = journal((1, "Stock", "4 XYZ @ $3"))
    for flag in ("--value-expr", "--account-value-expr", "--commodity-value-expr"):
        yield "option", flag, buy, [flag, "$11", "bal", "--lots", "Assets"], 0

    for quantity in (3, 1):
        check = f"2024/01/05 Check\n    Assets:Stock    0 XYZ = {quantity} XYZ {{$3}} (($11))\n"
        yield "assertion", f"expect-{quantity}", explicit + check.encode(), ["bal", "--lots", "Assets"], int(quantity != 3)


    for name, body in (("cents", "3 XYZ {$8}  ; Value:: $10.00"),
                       ("trailing", "3 XYZ {$8}  ; Value:: $21.00"),
                       ("signed", "3 XYZ {$8}  ; Value:: $-21"),
                       ("suffix", "3 XYZ {$8}  ; Value:: 6 EUR"),
                       ("zero", "3 XYZ {$8}  ; Value:: $0"),
                       ("fixed-tag", "2 XYZ {=$3}  ; Value:: $18"),
                       ("undated", "3 XYZ (($9))"),
                       ("tagged", "2 XYZ (tag)  ; Value:: $18"),
                       ("dated", "2 XYZ [2020/01/01]  ; Value:: $18")):
        data = journal((1, "Held", body))
        for flag in ("--lots", "-V", "--lots-actual", "--lot-tags", "--lot-dates", "--lot-prices"):
            yield "projection", name + flag, data, ["bal", "Held", flag], 0

    # Post the difference after an implicit exchange. A later assignment
    # must not add the target quantity on top of the entire opening lot.
    opening = b"2020/01/01 Buy\n    Assets:Broker    10 AAPL\n    Assets:Cash     $-50\n\n"
    for action, clause, status in (("adjust", "= 12", 0), ("correct", "0 AAPL = 10", 0), ("reject", "0 AAPL = 0", 1)):
        data = opening + f"2020/01/02 Check\n    Assets:Broker    {clause} AAPL {{$5}} [2020/01/01]\n".encode()
        if action == "adjust":
            data += b"    Equity\n"
        for flag in ("", "--lots", "-V"):
            yield "implicit", "implicit-" + action + flag, data, ["bal", *flag.split(), "Broker"], status

    # An inferred cost and a valuation are separate. The same valuation
    # reaches both the adjustment and the closing transfer.
    for name, legs in (("shared", "10 AAPL  ; Value:: $70"),
                       ("split", "6 AAPL\n    Assets:Broker    4 AAPL")):
        for quantity in (0, 12):
            data = (f"2020/01/01 Buy\n    Assets:Broker    {legs}\n    Assets:Cash    $-50\n\n"
                    f"2020/01/02 Adjust\n    Assets:Broker    = {quantity} AAPL {{$5}} [2020/01/01]\n    Equity\n")
            for flag in ("--lots", "-V"):
                yield "implicit", name + str(quantity) + flag, data.encode(), ["bal", flag, "Broker"], 0

    register = ["reg", "Assets", "--lots", "--format", "%(account) %(amount)\\n"]
    for name, amounts, target in (
        ("plain-increase", ["2 XYZ"], "7 XYZ"),
        ("plain-decrease", ["7 XYZ"], "2 XYZ"),
        ("plain-unchanged", ["5 XYZ"], "5 XYZ"),
        ("plain-other-unit", ["5 XYZ", "6 EUR"], "2 XYZ"),
        ("single-implicit", ["6 XYZ @@ $24"], "0"),
        ("single-left", ["3 XYZ", "2 XYZ {$8}"], "3 XYZ"),
        ("single-partial", ["6 XYZ {$8}"], "3 XYZ"),
        ("two-lots", ["4 XYZ {$8}", "6 XYZ {$7}"], "0"),
        ("different-tags", ["4 XYZ {$8} (b)", "6 XYZ {$8} (a)"], "1 XYZ {$8} (a)"),
        ("fixed-only", ["4 XYZ {=$8}", "6 XYZ {$8}"], "0 XYZ {=$8}"),
        ("date-only", ["4 XYZ @ $8", "6 XYZ @ $8"], "0 XYZ {$8} [2024/01/01]"),
        ("explicit-formula", ["2 XYZ {$8} (($7))", "6 XYZ {$8} (($9))"], "0 XYZ {$8} (($7))"),
    ):
        data = journal(*((i, "Held", amount) for i, amount in enumerate(amounts, 1)))
        data += f"2024/01/04 Adjust\n    Assets:Held    = {target}\n    Assets:Moved\n".encode()
        yield "plain" if name.startswith("plain") else "derived", name, data, register, 0

    # The second assignment must see the transferred lot and its original date.
    transfer = journal((1, "Held", "6 XYZ @ $4"))
    transfer += b"2024/01/03 Move\n    Assets:Held    = 0\n    Assets:Moved\n\n"
    transfer += b"2024/01/04 Split\n    Assets:Moved    = 2 XYZ {$4} [2024/01/01]\n    Assets:Last\n"
    yield "derived", "reassign-transfer", transfer, register, 0

    for name, amount, target, error in (
        ("correct", "0 XYZ", "4 XYZ {$8}", 0),
        ("wrong-price", "0 XYZ", "4 XYZ {$7}", 1),
        ("wrong-amount", "0 XYZ", "3 XYZ {$8}", 1),
        ("other-lot", "1 XYZ {$7}", "5 XYZ {$8}", 1),
        ("other-plain", "1 XYZ", "5 XYZ {$8}", 1),
    ):
        data = journal((1, "Held", "4 XYZ {$8}"), (2, "Held", "6 XYZ {$9}"))
        data += f"2024/01/03 Assert\n    Assets:Held    {amount} = {target}\n    Assets:Moved\n".encode()
        yield "check", name, data, register, error

    # Reporting uses the original assignment, while the next assertion must see
    # the posted lot. Ordering a two-lot failure must not depend on posting order.
    for name, amount, target, args, status in (
        ("tag-inherited", "4 XYZ {$8}  ; Value:: $28", "0 XYZ = 4 XYZ {$8} (($7))", ["bal", "--lots", "Held"], 0),
        ("print-named", "4 XYZ {$8}", "= 2 XYZ {$8}", ["print"], 0),
        ("wrong-high", "4 XYZ {$8}", "1 XYZ {$9} = 5 XYZ {$8}", ["bal", "--lots", "Held"], 1),
        ("plain-actual", "4 XYZ @ $8", "= 0", ["bal", "--lots-actual", "Moved"], 0),
    ):
        data = journal((1, "Held", amount))
        data += f"2024/01/04 Adjust\n    Assets:Held    {target}\n    Assets:Moved\n".encode()
        yield "boundary", name, data, args, status


def portable(result, source):
    # The upstream reader expands $FILE in expected diagnostics. Compare
    # native bytes before normalizing the path for portable evidence.
    if not isinstance(source, Path):
        return result
    name = str(source).encode()
    return result[0], result[1].replace(name, b"$FILE"), result[2].replace(name, b"$FILE")


def identity(cases):
    items = [(group, key, digest(source.read_bytes() if isinstance(source, Path) else source), args,
              evidence(portable(expected, source)) if isinstance(expected, tuple) else expected)
             for group, key, source, args, expected in cases]
    return digest(json.dumps(items, separators=(",", ":")).encode())


def check(candidate, upstream, repo, output):
    verify(repo, [Path("test/RegressTests.py"), Path("test/LedgerHarness.py")], READER)
    sys.path.insert(0, str(repo / "test"))
    import RegressTests
    from LedgerHarness import LedgerHarness, sanitized_env
    RegressTests.harness = LedgerHarness(upstream, repo)
    env = sanitized_env()
    original, extra = list(originals(repo, RegressTests)), list(derived())
    original_id = digest((identity(original) + digest((repo / FIXTURE).read_bytes())).encode())
    if (original_id, identity(extra)) != (ORIGINAL, DERIVED):
        raise ValueError(("changed case inventory", original_id, identity(extra)))
    options = ["--args-only", "--columns=80", "--now=" + RegressTests.NOW]
    rows, summary = {}, {}
    cwd = Path.cwd()
    os.chdir(repo)  # Honor the explicit relative -f path in balance-assignment-lot-amount.
    try:
        for group, key, source, args, expected in original + extra:
            if key in rows:
                raise ValueError(("duplicate", key))
            on_disk = isinstance(source, Path)
            operands = [] if "-f" in args else ["-f", source if on_disk else "-"]
            argv = [*options, *operands, *args]
            data = b"" if on_disk else source
            ref = run_report(upstream, argv, data, env)
            if on_disk:
                valid = ref == expected
            elif expected == "empty" or key in ("zero-V", "cancel-98") or (group == "implicit" and key.startswith(("shared0", "split0"))):
                valid = ref == (0, b"", b"")
            elif expected == "unbalanced":
                valid = ref[0] == 1 and not ref[1] and b"Transaction does not balance" in ref[2]
            elif expected == "currency":
                valid = ref[0] == 1 and not ref[1] and b"Adding amounts with different commodities" in ref[2]
            elif expected:
                valid = ref[0] == expected and not ref[1] and b"Balance assertion off by" in ref[2]
            else:
                valid = not ref[0] and ref[1] and not ref[2]
            if not valid:
                raise ValueError(("invalid reference", key, ref, expected))
            actual = run_report(candidate, argv, data, env)
            if actual[0] < 0:
                raise ValueError(("signal", key, actual[0]))
            result = "matched" if actual == ref else "unsupported" if actual[0] == 64 else "different"
            summary.setdefault(group, Counter())[result] += 1
            ref, actual = portable(ref, source), portable(actual, source)
            row = rows[key] = dict(group=group, args=args, source=digest(source.read_bytes() if on_disk else data),
                                   reference=evidence(ref), candidate=evidence(actual), result=result)
            if result != "matched":
                row["diff"] = {stream: [left.decode(errors="replace"), right.decode(errors="replace")]
                               for stream, left, right in zip(("stdout", "stderr"), ref[1:], actual[1:]) if left != right}
    finally:
        os.chdir(cwd)
    report = dict(identity=ORIGINAL, derived_identity=DERIVED, upstream=digest(upstream.read_bytes()),
                  candidate=digest(candidate.read_bytes()), summary=summary, cases=rows)
    with output.open("x") as out:
        json.dump(report, out, indent=2, sort_keys=True)
        out.write("\n")
    print(json.dumps(summary))
    return int(any(row["result"] != "matched" for row in rows.values()))


if __name__ == "__main__":
    sys.exit(check(*(Path(arg).resolve() for arg in sys.argv[1:])))
