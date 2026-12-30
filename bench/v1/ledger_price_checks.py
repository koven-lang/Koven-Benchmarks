"""Compare Ledger's lot_price arithmetic, including the precision of intermediate results."""
from collections import Counter
import json
from pathlib import Path
import sys

from ledger_lot_checks import digest, evidence, run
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


def check(candidate, upstream, repo, output, *, totals=False):
    if digest(candidate.read_bytes()) == digest(upstream.read_bytes()):
        raise ValueError("expected distinct Ledger executables")
    verify(repo, [Path("test/RegressTests.py"), Path("test/LedgerHarness.py")], READER)
    sys.path.insert(0, str(repo / "test"))
    from LedgerHarness import sanitized_env
    env = sanitized_env()
    rows, counts, seen = {}, Counter(), set()
    for key, data, args in (total_cases() if totals else cases()):
        argv = ["--args-only", "--columns=80", "--now=2030/06/15", "-f", "-", *args]
        identity = digest(data), tuple(argv)
        if identity in seen:
            raise ValueError(("duplicate invocation", key))
        seen.add(identity)
        ref, actual = (run(app, argv, data, env) for app in (upstream, candidate))
        if key.startswith(("balance/times-", "balance/div-")):
            valid = ref[0] == 1 and not ref[1] and b"Error: Cannot " in ref[2] and b"balance" in ref[2]
        elif key.endswith(("/divide-zero", "/cancel-zero")):
            valid = ref[0] == 1 and not ref[1] and ref[2].endswith(b"Error: Divide by zero\n")
        else:
            valid = not ref[0] and not ref[2] and (ref[1].strip() or key.startswith("filter/") or key == "mixed/hidden")
        if not valid or actual[0] < 0 or key in rows:
            raise ValueError((key, ref, actual))
        rows[key] = dict(source=digest(data), args=args, reference=evidence(ref), candidate=evidence(actual),
                         match=ref == actual)
        if ref != actual:
            counts[key.split("/")[0 if totals else 1]] += 1
            print(key, ref[1].strip(), actual[1].strip() or actual[2].strip())
    if len(rows) != (277 if totals else 1054):
        raise ValueError("incomplete price inventory")
    output.write_text(json.dumps(rows, indent=2)+"\n")
    print("lot totals" if totals else "price expressions", len(rows)-sum(counts.values()), "/", len(rows), counts)
    return int(bool(counts))


if __name__ == "__main__":
    totals = sys.argv[1:2] == ["--totals"]
    args = sys.argv[2:] if totals else sys.argv[1:]
    sys.exit(check(*(Path(arg).resolve() for arg in args), totals=totals))
