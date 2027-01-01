"""Compare Ledger's amount and lot_price arithmetic, including the precision of intermediate results."""
from collections import Counter
import json
from pathlib import Path
import sys

from ledger_lot_checks import digest, evidence, journal, run
from ledger_matching import verify, READER


def cases():
    for name, unit, cost in (
        ("minute", "1m", "$-1"), ("hour", "1h", "$-60"), ("seconds", "3s", "$-1.00"),
        ("minute-rounded", "60m", "$-1"), ("minute-fraction", "3.0m", "$-2.00"),
        ("hour-exact", "2h", "$-3600"), ("hour-cents", "1h", "$-60.00"),
        ("large", "0.00000001 BTC", "$-10000"), ("tiny", "2.0 BTC", "$-0.000000001"),
        ("large-suffix", "0.00000003 BTC", "-10000.00 USD"),
        ("fixed", "1 DEF {=$0.123456789123}", ""), ("regular", "1 DEF {$0.123456789123}", ""),
        ("fixed-trade", "2 DEF {=$0.123456789123} @ $1", ""),
        ("fixed-tail", "1 DEF {=$0.123456789100}", ""), ("fixed-short", "1 DEF {$12.34}", ""),
        ("promote-minute", "60s", "$-1"), ("promote-hour", "3600s", "$-200"),
        ("fixed-whole", "1 DEF {=$1234.123456789123}", ""),
    ):
        data = f"2024/01/01 Trade\n    A1  {unit}\n    A2  {cost}\n".encode()
        one = "1 USD" if "USD" in cost else "$1"
        yield name+"/column", data, ["reg", "--lots", "A1", "--format", "%(amount)|%t\\n"]
        shared = "%($1 - lot_price)|%($1.00 + lot_price)|%($0 + lot_price)\n"
        yield name+"/shared", data, ["reg", "--lots", "A1", "--format", shared]
        if name == "fixed-short":
            for label, tail in (("suffix", "lot_price+1.00$"), ("spaced", "lot_price+1.00 $"),
                                ("skip", "true ? 1 : $-1.00"), ("signed-prefix", "$-1.00")):
                yield name+"/"+label, data, ["reg", "--lots", "A1", "--format", "%(lot_price)|%("+tail+")\\n"]
            for label, expr in (("times-money", "(P + 1) * $2"), ("div-money", "(P + 1) / $2"),
                                ("times-price", "(P + 1) * P"), ("div-price", "(P + 1) / P"),
                                ("times-left", "$2 * (P + 1)"), ("scalar-control", "(P + 1) * 3")):
                fmt = "%(" + expr.replace("P", "lot_price") + ")\\n"
                yield "balance/"+label, data, ["reg", "--lots", "A1", "--format", fmt]
        for key, expr in (
            ("divide-zero", "P / 0"), ("cancel-zero", "P / (P - P)"),
            ("percent", "percent(P, 2)"), ("percent-same", "percent(P, P)"),
            ("percent-inverse", "percent(1, P)"), ("percent-negative", "percent(P, -2)"),
            ("multi-divide", "(P + 1) / 3 * 3"), ("cut", "truncated(P / 7)"),
            ("nearest", "int(P * 5)"), ("nearest-neg", "int(-P * 3)"),
            ("negative-left", "-0.1 * P"), ("truncated", "truncated(P)"),
            ("literal", "P / 3 * 3"), ("precise", "quantity(round(P))"),
            ("currency-order", "P + $1.20"), ("multiline", "1 - P"),
            ("round-commodity", "round(P)"), ("restore", "unround(round(P))"),
            ("roundto", "roundto(P, 2)"), ("integer", "int(P)"),
            ("quantity-left", "quantity(P) * P"), ("scaled-quantity", "quantity(3 * P)"),
            ("precision", "$1.20 + P"), ("sum", "P + (-P)"), ("resume", "P - P + P"),
            ("zero-unit", "P + 0"), ("zero-left", "0 - P"), ("other", "P + 1 EUR"),
            ("multi", "P + 1 + P"), ("strip", "(P + 1) - 1"), ("multi-scale", "(P + 1) * 2"),
            ("currency", "P == quantity(P)"), ("negative-divisor", "P / (-7) * 7 == -P"),
            ("lower", "floor(-P)"), ("upper", "ceiling(-P)"),
            ("display", "P"), ("minute", "P * 60"), ("hour", "3600 * P"), ("negative", "P * -3"),
            ("half", "P * 0.5"), ("scale", "P * 2.00"), ("divide", "P / 7"),
            ("chain", "P * 60 / 7"), ("cancel", "P / 3 * 3 == P"), ("sub", "P * 60 - P"),
            ("double", "P + P"), ("opposite", "P - P"), ("plus", f"P + {one}"),
            ("reverse", f"{one} - P"), ("unitless", "quantity(P) + 1"), ("zero", "P * 0"),
            ("square", "P * P"), ("unit", "P / P"), ("abs", "abs(-P) * 60"),
            ("cross", "(P / 7 + P) * 7 == P * 8"), ("round", "ceiling(P) - floor(P)"),
        ):
            fmt = "%(" + expr.replace("P", "lot_price") + ")\\n"
            yield name+"/"+key, data, ["reg", "--lots", "A1", "--format", fmt]


def total_cases():
    for unit in ("3 DEF", "-7.0000 DEF", "7.0000 DEF", "3.0 DEF", "1h", "3.0h", "0.5h",
                 "-2h", "30m", "0.5m", "120m", "90s", "3600s"):
        for notation in ("{{$2.0000}}", "@@ $2.0000", "{$2.0000}", "@ $2.0000"):
            data = f"2024/03/15 Buy\n    Asset  {unit} {notation}\n    Cash\n".encode()
            for key, fmt, options in (
                ("price", "%(lot_price)|%(lot_price / 7)|%(lot_price / 7 * 7 == lot_price)", []),
                ("scale", "%(lot_price * 60)|%(lot_price * 3600)|%(lot_price + $1)", []),
                ("native", "%(amount)|%t|%T", []),
                ("base", "%(amount)|%t|%T", ["--base"]),
                ("filter", "%(lot_price)|%t", ["--limit", "lot_price < $0.5"]),
            ):
                yield f"{key}/{unit}/{notation}", data, ["reg", "--lots", "Asset", *options, "--format", fmt+"\\n"]
    for unit in ("30m", "0.5h", "45s"):
        data = "".join(f"2024/03/15 {payee}\n    Asset  {unit} {{$2}}\n    Cash\n\n"
                       for payee in ("First", "Second")).encode()
        yield "running/"+unit, data, ["reg", "--lots", "Asset", "--format", "%t|%T\\n"]
    for key, prefix, rows, fmt in (
        ("precision", "", ["1m {$60}", "60s {$1}"], "%(lot_price / 7)|%t|%T"),
        ("reversed", "", ["60s {$1}", "1m {$60}"], "%(lot_price / 7)|%t|%T"),
        ("hour", "", ["1h {$60}", "-30m {$1}"], "%(lot_price / 7)|%t|%T"),
        ("fractional", "", ["0.5h {$60}", "30m {$1}"], "%(lot_price / 7)|%t|%T"),
        ("spelling", "", ["1m {$60.0}", "60s {$1.00}"], "%(lot_price / 7)|%t|%T"),
        ("cancel", "", ["1m {$60}", "-60s {$1}"], "%t|%T"),
        ("combine", "", ["1m {$60}", "60s {$1}"], "%t|%T"),
        ("promote", "", ["1h {$60}", "-30m {$1}"], "%(amount)|%t|%T"),
        ("seconds", "commodity s\n    format 1.00s\n", ["1s {$2}"], "%(amount)|%t|%T"),
        ("later", "", ["1s {$2}", "2.00s {$1}"], "%(amount)|%t|%T"),
        ("short", "", ["0.001h {$1.00}"], "%(amount)|%t|%T"),
        ("hidden", "", ["0.0001h {$1.00}"], "%(amount)|%t|%T"),
        ("unitless", "", ["3 DEF @@ 6"], "%(lot_price)|%(lot_price * 2.00)|%(lot_price + 1.00)"),
        ("unitless-at", "", ["3 DEF @ 2"], "%(lot_price)|%(lot_price * 2.00)|%(lot_price + 1.00)"),
    ):
        data = prefix + "".join(f"2024/03/15 Item{i}\n    Asset  {row}\n    Cash\n\n"
                                for i, row in enumerate(rows))
        yield "mixed/"+key, data.encode(), ["reg", "--lots", "Asset", "--format", fmt+"\\n"]


def amount_cases():
    for number in ("1", "1.2", "1.23", "1.234", "1.234567", "1.2345678", "1.23456789",
                   "1.234567891", "-0.000000001", "-1.000000005", "-1.23", "10.0", "9000000000.000000009"):
        for form, money in (("suffix", number+" XYZ"), ("prefix", "$"+number)):
            data = f"2024/01/01 Trade\n    A1    {money}\n    A2\n".encode()
            for label, expr in (
                ("identity", "P / 1"), ("third", "P / 3"), ("cancel", "P / 3 * 3"),
                ("exact", "P / 3 * 3 == P"), ("half", "P / 2"), ("inverse", "P / -1"),
                ("times", "P * 1.5"), ("reverse", "1.5 * P"), ("negative", "P / -7 * 7 == -P"),
                ("fraction", "quantity(P / 3)"), ("restore", "unround(P / 3)"),
                ("sign", "P / 3 > 0"), ("opposite", "P / 3 - P / 3"),
                ("half-boolean", "to_boolean(P / 2)"), ("condition", "P / 3 ? 1 : 2"),
                ("roundto", "roundto(P / 3, 1)"), ("zero-compare", "P / 3 == 0"),
                ("abs", "abs(P / 3)"), ("divide-zero", "P / 0"), ("zero", "P * 0"),
            ):
                fmt = "%(" + expr.replace("P", "amount") + ")\\n"
                yield f"{form}-{number}/{label}", data, ["reg", "A1", "--format", fmt]
    for index, money in enumerate(("$1.01", "1 XYZ", "0.000000001 XYZ", "-0.000000001 XYZ")):
        data = f"2024/01/01 Trade\n    A1    {money}\n    A2\n".encode()
        for label, expr in (
            ("scrub", "scrub(P / 2) * 2"), ("strip", "strip(P / 2) * 2"), ("amount", "to_amount(P / 2) * 2"),
            ("quantity", "quantity(scrub(P / 2))"), ("or", "P / 2 || false"), ("and", "true && P / 2"),
            ("truncated", "truncated(P / 2)"), ("quote", "quoted(P / 3)"), ("rfc", "quoted_rfc(P / 3)"),
            ("balance", "to_balance(P / 2)"), ("balance-scale", "to_balance(P / 2) * 2"),
            ("cut-third", "truncated(P / 2) / 3"), ("trim", "trim(P / 3)"),
            ("divide-half", "P / 2 / (P / 2)"),
        ):
            fmt = "%(" + expr.replace("P", "amount") + ")\\n"
            yield f"wrapper-{index}/{label}", data, ["reg", "A1", "--format", fmt]

    # Conversion to a balance changes its display near zero. Consumers
    # must still see the exact component, never its index in the environment.
    for index, money in enumerate(("$2.00", "$1.01", "1 XYZ", "0.000000001 XYZ")):
        data = f"2024/01/01 Trade\n    A1    {money}\n    A2\n".encode()
        for label, expr in (("equal", "B == amount / 2"), ("quantity", "quantity(B)"),
                            ("commodity", "commodity(B)"), ("boolean", "to_boolean(B)"),
                            ("conditional", "B ? 1 : 0"), ("convert", "to_amount(B)")):
            fmt = "%(" + expr.replace("B", "to_balance(amount / 2)") + ")\\n"
            yield f"component-{index}/{label}", data, ["reg", "A1", "--format", fmt]


def range_cases():
    for sign in ("", "-"):
        for n in ("9000000000.000000010", "9200000000", "9223372036.854775806", "9223372036.854775807",
                  "9223372036.854775808", "9223372037"):
            data = f"2024/01/01 Trade\n    Stock    {sign}{n} XYZ\n    Cash\n".encode()
            kind = "reject" if n in ("9223372036.854775808", "9223372037") else "amount"
            yield f"{kind}/{sign}{n}", data, ["reg", "Stock", "--format", "%(amount)|%T\\n"]
    for n in ("4611686018.427387903", "4611686018.427387904"):
        data = f"2024/01/01 Trade\n    Stock    0.500 XYZ @@ ${n}\n    Cash\n".encode()
        yield f"total/quotient-{n}", data, ["reg", "--lots", "Stock", "--format", "%(lot_price)|%t\\n"]
    # A total that fits the book can yield a much larger unit price.
    for qty, cost in (("0.50", "4611686018.427387904"), ("0.5", "4611686018.427387904"),
                      ("0.000000003", "92.24"),
                      ("0.000000001", "9223372036.854775807"), ("0.000000003", "9223372036.854775807"),
                      ("-0.000000003", "9223372036.854775807")):
        data = f"2024/01/01 Trade\n    Stock    {qty} XYZ @@ ${cost}\n    Cash\n".encode()
        for key, args in (
            ("price", ["reg", "--lots", "Stock", "--format", "%(lot_price)|%t\\n"]),
            ("balance", ["bal", "--lots", "Stock"]),
            ("ratio", ["reg", "--lots", "Stock", "--format",
                       "%(lot_price * amount)|%(lot_price / 2)|%(lot_price > $9223372036.854775807)\\n"]),
        ):
            yield f"total-{qty}-{cost}/{key}", data, args
    for n in ("90", "91.00", "92.23", "92.24"):
        data = f"2024/01/01 Trade\n    Stock    0.00000001 BTC\n    Cash    $-{n}\n".encode()
        yield f"pair/{n}", data, ["reg", "--lots", "--limit", "account =~ /Stock/ and lot_price * 3 > 0",
                                  "--format", "%(lot_price)|%t\\n"]


def lot_limit_cases():
    # The source fits in signed nanounits. Rounding the calculated lot at
    # quantity precision + 6 can cross that boundary even for one unit.
    for qty in ("1", "1.0", "1.00", "1.000"):
        for notation in ("@ ${}", "@@ ${}", "{{=${}}}"):
            for tail in ("499", "500", "749", "750", "804", "805", "807"):
                price = notation.format("9223372036.854775" + tail)
                data = f"2024/01/01 Trade\n    A1    {qty} XYZ {price}\n    A2\n".encode()
                for key, args in (("reg", ["reg", "A1"]), ("bal", ["bal", "A1"]),
                                  ("lots", ["reg", "A1", "--lots", "--format", "%(lot_price)|%t\\n"]),
                                  ("bal-lots", ["bal", "A1", "--lots"])):
                    yield f"{qty} {price}/{key}", data, args

    high = "1 XYZ @ $9223372036.854775807"
    tie = "1 XYZ @@ $9223372036.854775500"
    exact = "1.000 XYZ @@ $9223372036.854775807"
    small = "1 XYZ @ $2"
    reg = ["reg", "Assets", "--lots", "--format", "%(lot_price)|%t|%T\\n"]
    # Equal rounded prices merge and cancel, but different precisions can
    # also separate two prices even when both exceed the nanounit bound.
    for name, rows in (("mixed", (high, small)), ("tie", (high, tie)),
                       ("distinct", (high, "1.00 XYZ @@ $9223372036.854775807")),
                       ("cancel", (high, "-" + tie, small))):
        data = journal(*((1, "One", row) for row in rows))
        yield name+"/running", data, reg
        yield name+"/balance", data, ["bal", "Assets", "--lots"]
    data = journal((1, "One", exact), (1, "One", high))
    for op in (">", "=="):
        yield f"{op}/filter", data, [*reg, "--limit", f"lot_price {op} $9223372036.854775807"]
    for row in (high, "1.00 XYZ @@ $9223372036.854775807"):
        data = journal((1, "One", "-" + row))
        fmt = "%t|%(-lot_price)|%(lot_price - lot_price)|%(lot_price / 2)\\n"
        yield row+"/negative", data, ["reg", "Assets", "--lots", "--format", fmt]

    # The first spelling fixes displayed precision for every later holder,
    # even if the second posting removes the entire position.
    for name, qty, first, second in (
        ("short", "0.000000003", "92", "92.00"),
        ("long", "0.000000003", "92.00", "92"),
        ("cancel", "0.3", "3000000001", "3000000001.00"),
        ("reverse", "0.3", "3000000001.00", "3000000001"),
    ):
        later = "-" + qty if qty == "0.3" else qty
        data = b"commodity $\n    format $1.00\n\n" + journal(
            (1, "Stock", f"{qty} XYZ @@ ${first}"), (1, "Stock", f"{later} XYZ @@ ${second}"))
        yield f"precision-{name}/balance", data, ["bal", "--lots", "Stock"]
        yield f"precision-{name}/running", data, [
            "reg", "--lots", "Stock", "--format", "%(lot_price)|%(lot_price / 7)|%t|%T\\n"]

    for reverse in (False, True):
        for sell in (False, True):
            trade = "0.3 XYZ @@ $3000000001\n    Cash"
            exchange = "-0.3 XYZ\n    Cash    $3000000001.00" if sell else "0.3 XYZ\n    Cash    $-3000000001.00"
            rows = (exchange, trade) if reverse else (trade, exchange)
            data = "commodity $\n    format $1.00\n\n" + "".join(
                f"2024/01/01 Trade\n    Stock    {row}\n\n" for row in rows)
            name = ("implicit" if reverse else "explicit") + ("-sell" if sell else "-buy")
            yield name+"/balance", data.encode(), ["bal", "--lots", "Stock"]
            yield name+"/running", data.encode(), [
                "reg", "--lots", "Stock", "--format", "%(lot_price)|%(lot_price / 7)|%t|%T\\n"]


def check(candidate, upstream, repo, output, *, group="price"):
    if digest(candidate.read_bytes()) == digest(upstream.read_bytes()):
        raise ValueError("expected distinct Ledger executables")
    verify(repo, [Path("test/RegressTests.py"), Path("test/LedgerHarness.py")], READER)
    sys.path.insert(0, str(repo / "test"))
    from LedgerHarness import sanitized_env
    env = sanitized_env()
    rows, counts, seen = {}, Counter(), set()
    samples, expected, label = {
        "price": (cases, 1054, "price expressions"), "--totals": (total_cases, 277, "lot totals"),
        "--amounts": (amount_cases, 600, "amount expressions"), "--range": (range_cases, 36, "range comparisons"),
        "--lot-limits": (lot_limit_cases, 364, "lot price limits"),
    }[group]
    rejected = 0
    for key, data, args in samples():
        argv = ["--args-only", "--columns=80", "--now=2030/06/15", "-f", "-", *args]
        identity = digest(data), tuple(argv)
        if identity in seen:
            raise ValueError(("duplicate invocation", key))
        seen.add(identity)
        ref, actual = (run(app, argv, data, env) for app in (upstream, candidate))
        if key in ("precision-cancel/balance", "precision-reverse/balance",
                   "implicit-sell/balance", "explicit-sell/balance"):
            valid = ref == (0, b"", b"")
        elif key.startswith(("balance/times-", "balance/div-")):
            valid = ref[0] == 1 and not ref[1] and b"Error: Cannot " in ref[2] and b"balance" in ref[2]
        elif key.endswith(("/divide-zero", "/cancel-zero")):
            valid = ref[0] == 1 and not ref[1] and ref[2].endswith(b"Error: Divide by zero\n")
        else:
            valid = not ref[0] and not ref[2] and (ref[1].strip() or key.startswith("filter/") or key == "mixed/hidden")
        if not valid or actual[0] < 0 or key in rows:
            raise ValueError((key, ref, actual))
        rows[key] = dict(source=digest(data), args=args, reference=evidence(ref), candidate=evidence(actual),
                         match=ref == actual)
        if key.startswith("reject/"):
            if actual != (64, b"", b"unsupported: amount range\n"):
                raise ValueError(("expected range guard", key, actual))
            rejected += 1
        elif ref != actual:
            counts[key.split("/")[0 if group in ("--totals", "--range") else 1]] += 1
            print(key, ref[1].strip(), actual[1].strip() or actual[2].strip())
    if len(rows) != expected or rejected != (4 if group == "--range" else 0):
        raise ValueError("incomplete price inventory")
    output.write_text(json.dumps(rows, indent=2)+"\n")
    print(label, len(rows)-rejected-sum(counts.values()), "/", len(rows)-rejected, counts)
    if rejected:
        print("range rejection controls", rejected)
    return int(bool(counts))


if __name__ == "__main__":
    group = sys.argv[1] if sys.argv[1].startswith("--") else "price"
    args = sys.argv[1:] if group == "price" else sys.argv[2:]
    sys.exit(check(*(Path(arg).resolve() for arg in args), group=group))
