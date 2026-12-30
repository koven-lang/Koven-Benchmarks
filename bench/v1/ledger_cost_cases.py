"""Additional Ledger cost, averaging and printed-lot inputs for ledger_value_lot_checks."""
import re
import shlex

from ledger_lot_checks import run


def cost_originals(repo, reader):
    # Keep the parent suite's existing --lots and --gain assertions separate.
    names = (
        "2948", "524", "1217", "3227", "3231", "unrealized-lot-price-fallback", "cov2-gain-basis", "coverage-basis-balance", "unrealized-basis-exchange",
        "lot-fixated-buy-sale-naming", "lot-fixated-cost-fuzzy", "lot-fixated-cost-named-later",
        "lot-fixated-cost-named-lots", "lot-fixated-cost-neighbour", "lot-fixated-cost-partial-sale",
        "lot-fixated-cost-sale", "lot-fuzzy-match-shape", "lot-prices-fixated-sale", "lot-strip-keeps-fixated",
    )
    printing = ("total-lot-price-print-inexact", "1033", "1794", "3232")
    for section in ("baseline", "manual", "regress"):
        for path in sorted((repo / "test" / section).glob("*.test")):
            cost = section == "regress" and (path.stem in names or path.stem.startswith("3314"))
            printed = section == "regress" and path.stem in printing
            if not cost and not printed and b"--average-lot-prices" not in path.read_bytes():
                continue
            with reader.RegressFile(path) as entry:
                while case := entry.read_test():
                    args = shlex.split(case.command)
                    if cost:
                        group = "cost"
                    elif printed and args[:1] == ["print"]:
                        group = "print-total"
                    elif "--average-lot-prices" in args and "--gain" not in args:
                        group = "average"
                    else:
                        continue
                    key = f"{section}/{path.name}#{entry.line_num}"
                    golden = case.exitcode, "".join(case.output or []).encode(), "".join(case.error or []).encode()
                    yield group, key, path, args, golden


# Reproduce the upstream sed filter in process. Require the salted labels
# to be present and keep all digits in amounts and dates intact.
MASK = ["|", "sed", "-E", "s/[0-9a-f]{8}/XXXXXXXX/g"]


def run_report(exe, argv, data, env):
    if "|" not in argv:
        return run(exe, argv, data, env)
    if argv[-4:] != MASK or argv[-7:-5] != ["print", "--anon"]:
        raise ValueError(("unknown pipeline", argv))
    status, out, err = run(exe, argv[:-4], data, env)
    if not status and out:
        lines = []
        for line in out.splitlines(keepends=True):
            if line.strip():
                # Headers contain one payee. Postings contain an account path.
                match = re.match(rb"^(?:[0-9/]+ (?:[*!] )?|    )([a-f0-9]{8}(?::[a-f0-9]{8})*)(?=\s|$)", line)
                if not match:
                    raise ValueError("invalid anonymous print label")
                names = re.sub(rb"[0-9a-f]{8}", b"XXXXXXXX", match[1])
                line = line[:match.start(1)] + names + line[match.end(1):]
            lines.append(line)
        out = b"".join(lines)
    return status, out, err


def fixed_cases():
    # A fixed trade creates a fixed lot only when the units do not name a
    # price. Its public quote still values other holdings, except for (@).
    for name, trade in (
        ("unit", "@ =$5"), ("joined", "@=$5"), ("spaced", "@ = $5"), ("gap", "@  =$5"),
        ("total", "@@=$10"), ("virtual", "(@) =$5"), ("virtual-total", "(@@) =$10"),
        ("dated-tag", "[2019/01/01] (tag) @ =$5"), ("assert", "@ =$5 = 2 ABC"),
        ("named", "{$5} @ =$6"), ("named-fixed", "{=$5} @ =$6"),
        ("named-total", "{{$10}} @@ =$12"), ("named-fixed-total", "{{=$10}} @@ =$12"),
    ):
        data = (f"P 2020/03/01 ABC $7\n\n2020/01/01 Buy\n    Assets:Stock    2 ABC {trade}\n"
                "    Assets:Cash\n").encode()
        for cmd in ("bal -V Stock", "reg -V Stock", "prices"):
            yield f"fixed-{name}-{cmd.split()[0]}", data, cmd.split()

    # A sale naming the floating lot must not cancel an equal fixed lot.
    for name, lot in (("short", "{$5}"), ("closed", "{=$5}")):
        data = ("P 2020/03/01 ABC $7\n\n2020/01/01 Buy\n    Assets:Stock    2 ABC @ =$5\n"
                "    Assets:Cash\n\n2020/02/01 Sale\n"
                f"    Assets:Stock    -2 ABC {lot} [2020/01/01] @ =$6\n"
                "    Assets:Cash    $12\n    Income:Gains\n").encode()
        for kind, cmd in (("bal", "bal -V --empty Stock"), ("reg", "reg -V Stock"),
                          ("lots", "bal --lots --empty Stock")):
            yield f"fixed-{name}-{kind}", data, cmd.split()


def settlement_cases():
    # The lot after @ travels with the settlement. The holding takes the
    # trade price and its own date, including when both prices are fixed.
    for name, trade in (
        ("fixed", "@ =$5 {=$2}"), ("floating", "@ $5 {=$2}"),
        ("other", "@=$5 {=2 EUR}"), ("total", "@@ =$10 {=$2}"),
        ("virtual", "(@) =$5 {$2}"), ("dated", "@ $5 {$2} [2019/01/01] (tag)"),
        ("assert", "@ =$5 {=$2} = 2 ABC"),
    ):
        data = (f"2020/01/01 Buy\n    Stock    2 ABC {trade}\n    Bank\n\n"
                "P 2020/02/01 ABC $9\n").encode()
        for cmd in ("bal --lots", "bal -B", "bal -V", "reg --lots", "reg -B", "reg -V", "prices"):
            yield f"settlement-{name}-{cmd.replace(' ', '')}", data, cmd.split()


def print_cases():
    # Hidden transactions still set precision. Only selected payees
    # determine the order of the anonymous commodity labels.
    opening = b"2024/01/01 Opening\n    Assets:Cash    $5.00\n    Equity\n\n"
    cases = {
        "shared-total": ("3 ABC {{$100}}", "6 ABC {{$200.00}}", "-3 ABC {{$100}}"),
        "unit-first": ("1 ABC {$0.5}", "2 ABC {{$1}}", "1 ABC {{$0.50}}"),
        "total-first": ("2 ABC {{$1}}", "1 ABC {$0.5}", "1 ABC {{$0.500}}"),
        "fixed-and-cost": ("3 ABC {{=$5}}", "3 XYZ {{$1}} @@ $1"),
        "scale": ("3 ABC {{$1.2300}}", "3 XYZ {{$10.001}}", "3 DEF {{$0.33333333}}"),
        "date": ("3 ABC {{$10}} [2020-02-01] (private)",),
        "suffix": ("3 XYZ {{=5 EUR}}", "2 XYZ {{10 EUR}}"),
    }
    for name, amounts in cases.items():
        data = opening + "".join(
            f"2024/01/{i:02} Trade\n    Assets:Broker    {amount}\n    Assets:Cash\n\n"
            for i, amount in enumerate(amounts, 2)
        ).encode()
        yield "print-" + name, data, ["print"], False
        yield "anon-" + name, data, ["print", "--anon", "@trade"], True


    reordered = opening + b"2024/02/05 Trade\n    Assets:Broker    3 ABC [2019-01-01] (tag) {{$10}}\n    Assets:Cash\n"
    yield "print-reordered", reordered, ["print"], False


def register_cases():
    # Each row reports its own price. The running balance must use
    # every remaining lot of the same commodity and its earliest date.
    for label, items in (
        ("mixed", ("10 ABC @ $10", "5 ABC @ $12")),
        ("fixed", ("10 ABC @ =$10", "5 ABC @ =$12")),
        ("floating", ("10 ABC @ =$10", "5 ABC @ $12")),
        ("fraction", ("1.50 ABC @ $10.00", "1.00 ABC @ $12.00")),
        ("unpriced", ("2 ABC @ EUR10", "1 ABC")),
        ("multi", ("10 ABC @ $10", "2 DEF @ $5", "5 ABC @ $12")),
        ("dated", ("10 ABC {$5.00} [2024/01/01] (tag1)",)),
        ("cash", ("10 USD", "2 USD")),
        ("close", ("10 ABC @ $10", "-10 ABC {$10} [2024/01/01] @ $10")),
        ("short", ("-10 ABC @ $10", "-5 ABC @ $12")),
    ):
        data = "".join(f"2024/01/{i:02d} Buy\n    Assets:Stock    {item}\n    Cash\n\n"
                       for i, item in enumerate(items, 1)).encode()
        for mode, opts in (("price", []), ("date", ["--lot-dates"]), ("exact", ["--no-rounding"])):
            yield f"register-{label}-{mode}", data, ["reg", "--average-lot-prices", "Stock", *opts]


def precision_cases():
    # A later posting may increase the quantity precision of an existing lot.
    # Premature rounding of the ten-million-unit example loses a dollar.
    for label, items in (
        ("large", ("1 ABC {$10}", "9999998.00 ABC {$10}", "1 ABC {$11}")),
        ("reopen", ("1.00 ABC {$10}", "-1.00 ABC {$10}", "9999999 ABC {$11}", "1 ABC {$10}")),
        ("scale", ("1.0 ABC {$10}", "1.00 ABC {$10}", "1 ABC {$11}")),
        ("reverse", ("1.00 ABC {$10}", "1.0 ABC {$10}", "1 ABC {$11}")),
        ("zero", ("1 ABC {$10}", "-1 ABC {$10}", "1 ABC {EUR2}")),
        ("replace", ("1 ABC @ $10", "-1 ABC {$10} [2024/01/01] @ $10", "2 ABC @ $5")),
    ):
        data = "".join(f"2024/01/{i:02d} Buy\n    Assets:Stock    {item}\n    Cash\n\n"
                       for i, item in enumerate(items, 1)).encode()
        for cmd in ("reg", "bal"):
            for mode, opts in (("price", []), ("date", ["--lot-dates"])):
                yield f"{label}-{cmd}-{mode}", data, [cmd, "--average-lot-prices", "Stock", *opts]
    # A single inferred offset keeps its extra digits. Combining it with
    # another payment uses the commodity's display precision.
    for label, prices in (("single", ("$11.50",)), ("euro", ("11.25 EUR",)),
                          ("two", ("$11.11", "$11.12")), ("whole", ("$11", "$11.25"))):
        data = "".join(f"2024/01/{i:02d} Buy\n    Assets:Stock    1 ABC @ {price}\n    Bank\n\n"
                       for i, price in enumerate(prices, 1)).encode()
        for mode, opts in (("balance", ["bal"]), ("market", ["bal", "-V"]), ("register", ["reg"])):
            yield f"payment-{label}-{mode}", data, [*opts, "--average-lot-prices"]


def payment_cases():
    # The fee and the payment lot settle separately, even in the same
    # currency. A memo never contributes to the real account balance.
    for name, trade, tail in (
        ("fee", "@ $5 {$5}", "    Fee    $1\n    Bank"),
        ("fee-first", "@ =$5 {=$2}", "    Bank\n    Fee    $1"),
        ("memo", "@ $5 {$5}", "    Bank\n    (Memo)    $3"),
        ("memo-first", "@ $5 {2 EUR}", "    (Memo)    $3\n    Bank"),
        ("bucket", "@ $5 {$5}", ""),
        ("named", "@ $5 {$2}", "    Bank    $-10 {$2}"),
        ("net", "@ $5 {$2}", "    Bank    $-6 {$2}\n    Rest"),
    ):
        prefix = "A Bank\n" if not tail else ""
        data = (prefix + f"2020/01/01 Buy\n    Stock    2 ABC {trade}\n{tail}\n").encode()
        for cmd in ("bal", "bal -B", "bal --lots", "reg --lots"):
            yield f"payment-{name}-{cmd.replace(' ', '')}", data, cmd.split()


def balance_cases():
    def journal(rows, market=''):
        return (''.join(f'2022/03/{i+1:02d} Trade {i}\n    Assets:{account}    {value}\n    Equity:Counter\n\n'
                        for i, (account, value) in enumerate(rows)) + market).encode()

    def commands(label, rows, options, market=''):
        for extra in options:
            yield label + ' ' + extra, journal(rows, market), ['bal', '--average-lot-prices', 'Assets', *extra.split()]

    def stock(rows):
        return [('Fund', row) for row in rows]

    quote = 'P 2023/01/01 ABC $14\n'
    for label, rows in (
        ('signed', ['4 ABC {$10.00}', '-1 ABC {$11.00}']),
        ('fraction', ['2.0 ABC {$10.00}', '1.00 ABC {$11.00}']),
        ('trade', ['2 ABC @ $10', '1 ABC @ $11']),
        ('trade-scale', ['2.0 ABC @ $10.00', '1.00 ABC @ $11.00']),
        ('total', ['3 ABC @@ $10.00', '4 ABC @@ $20.00']),
        ('plain', ['4 ABC', '5 ABC']),
        ('free', ['2 ABC {$0}', '1 ABC']),
        ('fixed', ['3 ABC @ =$8', '1 ABC @ =$11']),
        ('fixed-transfer', ['3 ABC @ =$8', '1 ABC', '-1 ABC']),
        ('fixed-sale', ['3 ABC @ =$8', '1 ABC @ $11', '-1 ABC {$11} [2022/03/02] @ $11']),
        ('dilution', ['3 ABC @ =$8', '1 ABC']),
        ('mixed', ['3 ABC @ =$8', '1 ABC @ $11']),
        ('unpriced', ['2 ABC {$10}', '1 ABC {$11}']),
        ('dated', ['2 ABC {$10} [2022/01/08] (old)', '1 ABC {$16} [2019/02/04] (other)']),
        ('multisymbol', ['2 ABC {$10}', '3 XYZ {$8}', '1 ABC {$11}']),
        ('cancelled', ['2 ABC {$10}', '-2 ABC {$11}']),
        ('negative', ['-2 ABC {$10}', '-1 ABC {$11}']),
        ('error', ['1 ABC {GBP1}', '3 ABC {USD3}', '2 ABC {AUD4}']),
    ):
        yield from commands(label, stock(rows), ('', '--lot-dates', '--lots'))
        if label in ('fixed', 'fixed-sale', 'fixed-transfer', 'dilution', 'mixed', 'plain', 'free'):
            yield from commands(label, stock(rows), ('-V',), quote)
        if label == 'unpriced':
            yield from commands(label, stock(rows), ('-V',))
    yield from commands('parents', [('Fund:A', '2 ABC @ =$10'), ('Fund:B', '1 ABC @ $11')],
                        ('', '--flat', '--flat --no-total', '--depth 1', '--lots', '-V'), quote)
    for label, rows in (
        ('fixed-cents', ['2 ABC @ =$10.50', '1 ABC @ =$11.50']),
        ('trade-cents', ['2 ABC @ $10.50', '1 ABC @ $11.50']),
        ('cancelled-scalar', ['1 ABC {$10}', '-1 ABC {$10}', '1 ABC {EUR2}']),
        ('cancelled-component', ['1 ABC {$10}', '1 ABC {EUR2}', '-1 ABC {$10}']),
        ('price-error', ['1 ABC {GBP7}', '2 ABC {JPY8}']),
    ):
        yield from commands(label, stock(rows), ('', '-V'))
        yield from commands(label + ' quoted', stock(rows), ('-V',), 'P 2023/01/01 ABC $15.00\n')


def rejected_payment_cases():
    # An equal value in the same denomination cannot substitute for the
    # purchased payment lot. Cover both directions of a fixation mismatch.
    for name, price, offset in (
        ("basis", "{$2}", "$-20"), ("plain", "{$2}", "$-10"), ("fixed", "{$2}", "$-10 {=$2}"),
        ("price", "{$2}", "$-10 {$3}"), ("date", "{$2}", "$-10 {$2} [2018/01/01]"),
        ("ordinary", "{=$2}", "$-10 {$2}"), ("foreign", "{$3}", "$-10 {=2 EUR}"),
        ("wrong-fixed", "{=$2}", "$-10 {=$3}"),
    ):
        data = f"2020/01/01 Buy\n    Stock    2 ABC @ $5 {price}\n    Bank    {offset}\n".encode()
        yield "payment-reject-" + name, data, ["bal"]


def swap_cases():
    # A total price is divided by the written quantity of its own side.
    # The derived precision survives a single posting, but not aggregation.
    def swap(left, right, quantity="0.12", payment="4", other="0.48 BBB {0.785 EUR}"):
        return (f"2024/02/01 Swap\n    Stock    -{quantity} AAA {left} @ {payment} BBB {right}\n"
                f"    Stock    {other}\n    Income:Offset\n\n").encode()

    basic = swap("{10 EUR}", "{{3.14 EUR}}")
    for label, data in (
        ("right", basic),
        ("left", swap("{{1.0 EUR}}", "{3 EUR}", "0.1250", "2", "0.2500 BBB {3 EUR}")),
        ("both", swap("{{1.20 EUR}}", "{{3.14 EUR}}")),
        ("payment", swap("{10 EUR}", "{{3.14 EUR}}", payment="4.0")),
        ("unit", swap("{10 EUR}", "{0.785 EUR}")),
        ("zeroes", swap("{10 EUR}", "{0.7850 EUR}")),
        ("repeat", basic + basic),
        ("siblings", basic + basic.replace(b"Income:Offset", b"Income:Second")),
        ("declared", b"D 1.00 EUR\n" + basic),
        ("quoted", b"P 2024/01/01 ABC EUR1.00\n" + basic),
    ):
        for cmd in ("bal", "bal --round", "bal --unround", "bal --lots", "bal -B", "bal -V", "bal -X USD",
                    "reg", "reg --round", "reg --lots", "reg -X USD"):
            yield f"swap-{label}-{cmd}", data, [*cmd.split(), "Income"]

    bare = (b"2024/01/01 Buy\n    Broker    2 ZZZ {{280 EUR}} @ 100 WWW {1.4 EUR}\n"
            b"    Broker    -200 WWW {1.4 EUR}\n\n")
    for label, prefix in (("absent", b""), ("quote", b"P 2019/01/01 EUR 1.5 WWW\n"),
                          ("declared", b"D 12.00 EUR\n")):
        for cmd in ("bal", "reg"):
            yield f"basis-{label}-{cmd}", prefix + bare, [cmd, "Broker", "--limit", "commodity == 'ZZZ'",
                                                          "--basis", "--exchange", "WWW"]

    # Neither a zero-gain exchange nor a computed offset can overwrite
    # the display scale of a separate payment in the same currency.
    for label, price, header in (("implied", "1 XXX @ EUR0.27", b""),
                                 ("declared", "1.234 EUR", b"commodity EUR\n    format 1.00 EUR\n\n")):
        other = f"2024/03/01 Other\n    Other    {price}\n    Cash\n\n".encode()
        for name, trade in (("offset", basic), ("bare", bare)):
            for order, data in enumerate((trade + other, other + trade)):
                for cmd in ("bal", "reg", "bal -X EUR"):
                    yield f"isolate-{label}-{name}-{order}-{cmd}", header + data, [*cmd.split(), "Cash"]

    # Costs are parsed without migrating their layout to the commodity.
    # The real quantity may be written after the implied payment.
    native = b"2024/04/01 Native\n    Bank    2.00 EUR\n    Offset\n\n"
    for label, tag, before, after in (
        ("unit", "@ 1.27 EUR", b"", b""),
        ("whole", "@ 4 EUR", basic, b""),
        ("total", "@@ 1.27 EUR", b"", basic),
        ("lot", "{1.27 EUR}", basic, b""),
        ("total-lot", "{{1.27 EUR}}", b"", bare),
        ("written", "@ EUR1.27", b"", native),
        ("declared", "@ EUR1.27", b"commodity EUR\n    format 1.00 EUR\n\n", native.replace(b"2.00 EUR", b"EUR2.00")),
    ):
        trade = f"2024/03/01 Other\n    Other    1 XXX {tag}\n    Cash\n\n".encode()
        for cmd in ("bal", "reg", "bal -X EUR"):
            yield f"counter-layout-{label}-{cmd}", before + trade + after, [*cmd.split(), "Cash"]

    # The first decimal price in journal order sets a provisional scale.
    # Actual decimal amounts replace it, even when the account is filtered.
    first = b"P 2024/02/01 ABC 1.00 EUR\n"
    earlier = b"P 2024/01/01 BBB 1.2300 EUR\n"
    whole = b"2024/03/01 Purchase\n    Goods    1 XXX @ 4 EUR\n    Cash\n\n"
    for label, data in (
        ("whole", first + whole),
        ("later", whole + first),
        ("order", first + earlier + whole),
        ("reverse", earlier + first + whole),
        ("first-decimal", b"P 2023/01/01 AAA 1 EUR\n" + first + whole),
        ("real", first + whole + native.replace(b"2.00 EUR", b"2.0 EUR")),
        ("fraction", first + whole.replace(b"4 EUR", b"1.234 EUR")),
        ("known", b"N EUR\n" + first + whole),
        ("later-known", first + b"N EUR\n" + whole),
        ("source", b"P 2024/01/01 EUR 1.5 USD\n" + first + whole),
        ("declared", b"commodity EUR\n    format 1 EUR\n" + first + whole),
    ):
        for cmd in ("bal", "bal --round", "bal --unround", "reg"):
            yield f"first-quote-{label}-{cmd}", data, [*cmd.split(), "Cash"]

    # C is a unit conversion. Its explicit quantity keeps its own style.
    units = b"C 1 DEF = 2.00 EUR\n" + first + whole.replace(b"4 EUR", b"EUR1.23")
    for cmd in ("bal", "reg"):
        yield "first-quote-conversion-" + cmd, units, [cmd, "--lots", "Cash"]


def cost_scale_cases():
    # A declared total already has its own scale. A per-unit price is
    # multiplied by the quantity before verifying the group's remainder.
    for label, quantity, high, low, op in (
        ("unit", "1", "1.02", "1.01", "@"), ("scaled", "1.00", "1.02", "1.01", "@"),
        ("whole", "1.0", "2", "1", "@"), ("zeroes", "1.000", "1.020", "1.010", "@"),
        ("wide", "1.00000000", "1.020", "1.010", "@"), ("total", "1.00", "1.02", "1.01", "@@"),
        ("adjust", "0.010", "1.015", "1.001", "@"),
    ):
        for group, a, b in (("real", "A", "B"), ("virtual", "[A]", "[B]")):
            data = (f"2020/01/01 Trade\n    {a}    {quantity} AAA {op} {high} EUR\n"
                    f"    {b}    -{quantity} AAA {op} {low} EUR\n").encode()
            yield f"cost-scale-{label}-{group}", data, ["bal"], 0 if label == "adjust" else "unbalanced"

    # Products can have nonzero digits below the journal's billionths.
    # Check both the remainder and the positive magnitude in diagnostics.
    for label, a, b in (("low", "1.00000001", "1.00000001"),
                        ("carry", "1.00000005", "1.01234567"),
                        ("opposite", "-1.00000001", "1.00000001")):
        offset = "$1" if a.startswith("-") else "$-1"
        data = f"2024/01/01 Trade\n    A    {a} BTC @ ${b}\n    B    {offset}\n".encode()
        yield f"cost-tail-{label}", data, ["print"], "unbalanced"


def print_trade_cases():
    """The traded commodity may carry a distinct lot from the posted commodity."""
    for label, held, trade, paid, offset in (
        ("unit", "{$100}", "@ 2 ETH", "{$50}", "-4 ETH {$50}"),
        ("total", "{{$200}}", "@@ 4 ETH", "{$50}", "-4 ETH {$50}"),
        ("paid-total", "{$100}", "@ 2 ETH", "{{$100}}", "-4 ETH {$50}"),
        ("both-totals", "{{$200}}", "@@ 4 ETH", "{{$200}}", "-4 ETH {{$200}}"),
        ("dated", "{$100} [2020-01-01] (held)", "@ 2 ETH", "{$50} [2019-07-03] (paid)", "-4 ETH {$50} [2019-07-03] (paid)"),
        ("dated-total", "{{$200}} [2020-01-01] (held)", "@@ 4 ETH", "{$50} [2019-07-03] (paid)", "-4 ETH {$50} [2019-07-03] (paid)"),
        ("date-only", "{$100}", "@ 2 ETH", "[2019-07-03] (paid)", "-4 ETH [2019-07-03] (paid)"),
        ("fixed", "{=$100}", "@= 2 ETH", "{=$50}", "-4 ETH {=$50}"),
        ("virtual", "{$100}", "(@@) 4 ETH", "{$50}", "-4 ETH {$50}"),
        ("extra", "{$100.006}", "@ 2.00 ETH", "{$50.003}", "-4 ETH {$50.003}"),
        ("scale", "{$100}", "@ 2 ETH", "{$50}", "-4.000 ETH {$50}"),
        ("cash", "{{$200}} [2020/01/01] (held)", "@@ $200", "", "$-200.00"),
    ):
        data = (f"D $1,000.00\n\n2021-01-01 Trade\n"
                f"    Assets:Stock    2 BTC {held} {trade} {paid}".rstrip() +
                f"\n    Assets:Cash    {offset}\n")
        args = ["print", "--date-format", "%Y-%m-%d"] if label == "dated-total" else ["print"]
        yield "print-trade-" + label, data.encode(), args


def elided_cases():
    # A blank suppresses conversion only in its own balancing group.
    for label, lines in (
        ("real", ("Cash    $-8.00", "[Budget:A]    8 NOK", "Open", "[Budget:B]    $-12.00")),
        ("virtual", ("[Budget:Cash]    2 PLN", "Bank    -4 NOK", "[Budget:Open]", "Cash    7 PLN")),
        ("zero-real", ("[Budget:A]    5 CHF", "Open", "[Budget:B]    -9 EUR")),
        ("zero-virtual", ("[Budget:Open]", "Cash    $-15", "Bank    10 CHF")),
        ("independent", ("A    10 EUR", "[C]    10 EUR", "B    $-12", "[D]    $-13")),
        ("memo", ("A    3 EUR", "(Memo)    100 EUR", "B    $-12", "[C]")),
        ("both-blank", ("A    2 CAD", "[C]    5 CAD", "B", "[D]")),
        ("same-blank", ("A    2 CAD", "B    $-6", "C", "[D]    3 CAD", "[E]    $-12")),
        ("split", ("[A]    2 CAD", "Open", "[B]    3 CAD", "[C]    $-6")),
        ("zero-fee", ("A    0 CHF", "B    2 EUR", "C    $-3", "[D]")),
        ("explicit", ("A    5 GBP @ $4", "B", "[C]    5 GBP", "[D]    $-15")),
        ("tiny-split", ("[Open]", "A    0.0001 CAD", "B    2.9999 CAD", "C    -1 USD")),
        ("decimal", ("[Open]", "A    3.00 CAD", "B    -1.00 USD")),
    ):
        data = ("2024/04/05 Exchange\n    " + "\n    ".join(lines) + "\n").encode()
        yield f"elided-{label}", data, ["reg", "--empty", "--format", "%(account):%(amount)\\n"]
        if label in ("real", "independent", "zero-fee", "split"):
            yield f"elided-{label}-fields", data, [
                "reg", "--empty", "--format", "%(amount)|%t|%(display_amount)|%(has_cost)\\n"
            ]
    # A filtered counterposting never needs a bounded numeric quote.
    # Raw seconds and the promoted time column use different prices.
    for label, source, counter in (
        ("wide", "1.00000000 BTC", "-25.00000000 ETH"),
        ("wide-ratio", "1.23456789 BTC", "-25.12345678 ETH"),
        ("time", "1h", "$-36"),
    ):
        data = f"2024/04/05 Exchange\n    A1    {source}\n    A2    {counter}\n".encode()
        for mode, opts in (("filtered", ["A2"]), ("plain", []), ("lots", ["--lots"])):
            yield f"elided-{label}-{mode}", data, ["reg", *opts, "--format", "%(amount)|%t\\n"]


def rate_cases():
    # A price is initially rounded in the written time unit. A raw expression
    # then reduces to seconds while the displayed column can promote again.
    for label, source, counter in (
        ("hour", "1h", "$-60"), ("minute", "1m", "$-1"),
        ("hour-scale", "1.00h", "$-60.00"), ("minute-scale", "1.00m", "$-7.00"),
        ("third", "3m", "$-1.00"), ("third-hour", "3h", "$-7.00"),
        ("promotion", "60m", "$-1"), ("seconds", "90s", "$-1"),
        ("fraction", "0.5h", "$-1"), ("tiny-time", "0.5m", "$-1"),
        ("wide", "0.00000001 BTC", "$-10000"), ("wide-third", "0.00000003 BTC", "-10000.00 USD"),
        ("limit", "0.00000001 BTC", "$-93"), ("near", "0.00000001 BTC", "$-90"),
        ("grouped", "0.00000001 BTC", "$-10,000.00"), ("negative", "-0.00000001 BTC", "$10000"),
    ):
        data = f"2024/04/05 Exchange\n    A1    {source}\n    A2    {counter}\n".encode()
        for mode, opts in (("plain", []), ("lots", ["--lots"]), ("base", ["--lots", "--base"])):
            yield f"rate-{label}-{mode}", data, ["reg", *opts, "--format", "%(amount)|%t|%(display_amount)\\n"]
        if label in ("wide", "third", "fraction", "grouped"):
            for option in ("--lot-dates", "--lot-prices"):
                yield f"rate-{label}-{option[2:]}", data, [
                    "reg", option, "--date-format", "%Y-%m-%d", "--format", "%(amount)|%t\\n"
                ]
    # Check the projected column on its own, an unrelated binding, and a
    # raw running balance. None may narrow a large price as a side effect.
    for name, src, dst in (("big", "0.00000001 BTC", "$-10000"), ("promoted", "60m", "$-1"),
                           ("part", "1.11m", "$-1"), ("subsecond", "0.01m", "$-1")):
        data = f"2024/04/05 Exchange\n    A1    {src}\n    A2    {dst}\n".encode()
        for fmt in ("%t", "%(amount)|%(beg_line)", "%(amount)|%(total_expr)"):
            yield f"rate-{name}-{fmt}", data, ["reg", "--lots", "A1", "--format", fmt+"\\n"]
    for price in (1000000000, 9000000000):
        data = "".join(
            f"2024/04/05 Exchange\n    A1    0.00000001 BTC{annotation}\n    A2    $-{price//10**8}\n\n"
            for annotation in ("", f" @ ${price}")
        ).encode()
        yield f"rate-identity-{price}", data, ["reg", "--lots", "A1", "--format", "%(amount)|%T\\n"]
    # Field selection alone must not change the underlying lot or time unit.
    for name, src, dst in (("big", "0.00000001 BTC", "$-10000"), ("promoted", "60m", "$-1"),
                           ("negative", "-0.5h", "$1"), ("seconds", "-0.01h", "$1")):
        data = f"2024/04/05 Exchange\n    A1    {src}\n    A2    {dst}\n".encode()
        for mode, opts in (("plain", []), ("lots", ["--lots"])):
            for fmt in ("%(total_expr)", "%(total)", "%(amount)|%(total)|%T|%t"):
                yield f"rate-total-{name}-{mode}-{fmt}", data, ["reg", *opts, "A1", "--format", fmt+"\\n"]
    # The input to lot_price predicates remains the raw price per second.
    for source in ("60m", "3600s"):
        data = f"2024/04/05 Exchange\n    A1    {source}\n    A2    $-1\n".encode()
        yield f"rate-predicate-{source}", data, ["reg", "--lots", "A1", "--limit", "lot_price <= $1", "--format", "%A\\n"]
    # The displayed price can have more places than an account balance.
    # Comparisons on either side of the operator retain that remainder.
    for name, src, dst, cond in (
        ("tiny", "2.0 BTC", "$-0.000000001", "lot_price > $0"),
        ("tail", "6.000000 BTC", "$-1.00", "$0.166666666 < lot_price"),
        ("hour", "1h", "$-60", "lot_price < $1"),
        ("minute", "60m", "$-1", "lot_price < $0.5"),
        ("large", "0.00000001 BTC", "$-10000", "lot_price > $10000"),
    ):
        data = f"2024/04/05 Exchange\n    A1    {src}\n    A2    {dst}\n".encode()
        yield f"rate-limit-{name}", data, [
            "reg", "--lots", "A1", "--limit", cond, "--format", "%A|%(lot_price)|%t\\n"
        ]
    yield from exact_price_cases()


def exact_price_cases():
    # A price wider than an account balance must never leak an internal
    # placeholder through an expression. Compare the raw signed values.
    for name, src, dst in (
        ("large", "0.00000001 BTC", "$-10000"),
        ("small", "2.0 BTC", "$-0.000000001"),
        ("time", "1h", "$-60"),
        ("third", "0.00000003 BTC", "-10000.00 USD"),
    ):
        data = f"2024/04/05 Exchange\n    A1    {src}\n    A2    {dst}\n".encode()
        for label, fmt in (
            ("sign", "%(-lot_price)|%(abs(-lot_price))|%(-lot_price < 0)"),
            ("clear", "%(quantity(lot_price))|%(commodity(lot_price))"),
            ("whole", "%(floor(lot_price))|%(ceiling(lot_price))"),
            ("scale", "%(abs(lot_price) * 1)|%(quantity(lot_price) < 0)"),
        ):
            yield f"pair-price-{name}-{label}", data, ["reg", "--lots", "A1", "--format", fmt+"\\n"]


def cost_derived():
    for name, data, args in fixed_cases():
        yield "fixed", name, data, args, 0
    for name, data, args in settlement_cases():
        yield "settlement", name, data, args, 0
    for name, data, args, anonymous in print_cases():
        yield "print-total", name, data, args + MASK if anonymous else args, 0
    for name, data, args in register_cases():
        yield "average-register", name, data, args, 0
    for name, data, args in balance_cases():
        if name.startswith(("error ", "cancelled-component ", "price-error ")):
            status = "currency"
        else:
            status = "empty" if name.startswith("cancelled ") else 0
        yield "average-balance", "average-" + name.strip(), data, args, status
    for name, data, args in precision_cases():
        yield "average-precision", "precision-" + name, data, args, 0
    for name, data, args in payment_cases():
        yield "payment", name, data, args, 0
    for name, data, args in rejected_payment_cases():
        yield "invalid-payment", name, data, args, "unbalanced"

    for name, data, args in swap_cases():
        yield "swap", name, data, args, 0
    for name, data, args, status in cost_scale_cases():
        yield "cost-scale", name, data, args, status
    for name, data, args in print_trade_cases():
        yield "print-trade", name, data, args, 0
    for name, data, args in elided_cases():
        yield "elided", name, data, args, 0
    for name, data, args in rate_cases():
        yield "rate", name, data, args, 0
