"""Compare inferred counterposting displays and exact balances against Ledger.

python3 -B ledger_cash_checks.py CANDIDATE UPSTREAM_BIN REPO REPORT.json
"""
from collections import Counter
import json
from pathlib import Path
import sys

from ledger_cash_cases import additional, trade
from ledger_lot_checks import digest, evidence, run
from ledger_matching import READER, verify


INVENTORY = "f30c7ebd400caa3943b476c278e5b7588e9786f8f67e52c83c4d4346e6c86aee"
REFERENCE = "a3d79f8dbbbd50effa61f7ee11f2d8e8debee9d9053e842458d14092c787289f"
OPTIONS = ["--args-only", "--columns=80", "--now=2030/06/15", "-f", "-"]
# No currency literals here. They can raise the display scale before the first field.
FORMAT = r"%a|%t|%T|%(amount)|%(display_amount)|%(total)|%(unround(amount))|%(unround(total))|%(quantity(amount))\n"


def cases():
    basic = trade()
    maximum = trade(cost="@@ $9223372036.854775807")
    remainder = maximum + trade("-0.5", "@@ $9223372036.854775806", 2)
    hidden = trade(cost="@@ $0.34")
    later = "2024/01/03 Other\n    Test    $1.0\n    Equity\n"
    cancel = basic + trade("-0.5", day=2)
    # Written quantity precision changes the inferred display even for equal quantities.
    for name, source in (
        ("basic", basic), ("boundary", trade("0.500", "@@ $4611686018.427387904")),
        ("max", maximum), ("equal", trade("0.50")), ("smaller", trade("0.500")),
        ("trailing", trade(cost="@@ $12.3400")), ("max-equal", trade("0.000000001", "@@ $9223372036.854775807")),
        ("ordinary-at", trade(cost="@ $12.35")), ("two", basic + trade(day=2)),
        ("rev", remainder), ("small", hidden), ("later", basic + later),
        ("tinydecl", trade("0.500", "@@ $0.004") + later),
        ("sale", trade("-0.5")), ("at-exact", trade(cost="@ $12.34")),
        ("suffix", trade(cost="@@ 12.34 EUR")), ("sale-at", trade("-0.5", "@ 12.35 EUR")),
        ("declared", "commodity $\n    format $1.00\n\n" + trade(cost="@@ $12.349")),
        ("cancel", cancel), ("single-then-sum", trade("0.50") + trade("0.50", day=2)),
        ("resume", cancel + trade("0.50", "@@ $4.56", 3)),
    ):
        for label, flags in (("default", []), ("round", ["--round"]), ("unround", ["--unround"])):
            yield f"{name}/{label}/reg", source, ["reg", "--lots", "Cash", *flags, "--format", FORMAT]
            yield f"{name}/{label}/bal", source, ["bal", "--lots", "Cash", *flags]

    # A declared precision has a half-unit threshold. Under --round it
    # applies after rounding the input, while unround(amount) remains exact.
    for label, op in (("unit", "@"), ("total", "@@")):
        for qty in ("1", "-1"):
            for value in ("0.004", "0.005", "0.006"):
                source = "commodity $\n    format $1.00\n\n" + trade(qty, op + " $" + value)
                for mode, flags in (("plain", []), ("round", ["--round"]), ("empty", ["--empty"])):
                    key = f"threshold-{label}-{qty}-{value}/{mode}"
                    yield key, source, ["reg", "Cash", *flags, "--format", FORMAT]

    # A normal cash receipt after a fractional offset compares against
    # the preceding account total, never against its own incoming amount.
    header = "commodity $\n    format $1.00\n\n"
    for price in ("1.234", "1.236", "0.003"):
        initial = header + trade("1", "@ $" + price)
        for label, tail in (
            ("receipt", "2024/01/02 Receipt\n    Cash    $1000\n    Equity\n"),
            ("repeat", trade("1", "@ $" + price, 2)),
        ):
            for mode, flags in (("default", []), ("round", ["--round"])):
                key = f"running-{label}-{price}/{mode}"
                yield key+"/cash", initial + tail, ["reg", "Cash", *flags, "--format", r"%a|%t|%T\n"]
                yield key+"/lots", initial + tail, ["reg", "--lots", *flags, "--format", r"%a|%t|%T|%(total)\n"]
    # Half a cent may disappear from the register but must still
    # affect the balance, without inventing an adjustment on receipt.
    for quantity in ("1", "-1"):
        for count in (1, 2):
            source = header + "".join(trade(quantity, "@ $0.005", i + 1) for i in range(count))
            for value in ("1000", "-1000"):
                book = source + f"2024/01/03 Receipt\n    Cash    ${value}\n    Equity\n"
                for mode, flags in (("default", []), ("empty", ["--empty"])):
                    key = f"hidden-{quantity}-{count}-{value}/{mode}"
                    yield key+"/terminal", book, ["reg", "Cash", *flags]
                    yield key+"/cash", book, ["reg", "Cash", *flags, "--format", r"%a|%t|%T\n"]
    # A hidden offset can change the adjustment between two visible trades.
    # An explicitly integral currency can also have an invisible payment.
    for quantity in ("1", "-1"):
        for first in ("1.234", "1.236"):
            for last in ("1.234", "2.345"):
                book = header + trade("1", "@ $" + first) + trade(quantity, "@ $0.005", 2) + trade("1", "@ $" + last, 3)
                for mode, flags in (("default", []), ("empty", ["--empty"])):
                    key = f"middle-{first}-{quantity}-{last}/{mode}"
                    yield key, book, ["reg", "Cash", *flags, "--format", r"%a|%t|%T\n"]
    for quantity, price in (("0.2", "0.1"), ("-0.2", "0.1"), ("0.5", "2.3"), ("-0.5", "2.3")):
        book = "commodity $\n    format $1\n\n" + trade(quantity, "@ $" + price)
        book += "2024/01/02 Receipt\n    Cash    $1000\n    Equity\n"
        for mode, flags in (("default", []), ("empty", ["--empty"])):
            key = f"integral-{quantity}/{mode}"
            yield key, book, ["reg", "Cash", *flags, "--format", r"%a|%t|%T\n"]
    yield "empty-small", hidden, ["reg", "--empty", "Cash", "--format", FORMAT]
    yield "plain", basic, ["reg", "Cash", "--format", FORMAT]
    # The exact account survives display rounding, including a one-billionth remainder.
    check = basic + "2024/01/03 Check\n    Cash    $12.34 = $0\n    Equity\n"
    yield "real-zero", check, ["bal", "--empty", "--unround", "Cash"]
    yield "real-remainder", remainder, ["bal", "Cash", "--unround"]
    yield "empty-zero", cancel, ["bal", "--empty", "Cash"]
    yield "empty-reg", cancel, ["reg", "--empty", "Cash", "--format", FORMAT]
    yield "dated", basic + trade(day=3), ["reg", "Cash", "--format", "%D|" + FORMAT]
    yield "explicit", basic.replace("    Cash\n", "    Cash    $-12.34\n"), ["reg", "Cash", "--format", FORMAT]
    yield from additional()


def check(candidate, upstream, repo, output):
    binaries = dict(candidate=digest(candidate.read_bytes()), upstream=digest(upstream.read_bytes()))
    if binaries["candidate"] == binaries["upstream"]:
        raise ValueError("expected distinct Ledger executables")
    verify(repo, [Path("test/RegressTests.py"), Path("test/LedgerHarness.py")], READER)
    sys.path.insert(0, str(repo / "test"))
    from LedgerHarness import sanitized_env
    env = sanitized_env()
    rows, seen, counts = {}, set(), Counter()
    for key, source, args in cases():
        data = source.encode()
        argv = OPTIONS + args
        identity = digest(data), tuple(argv)
        if key in rows or identity in seen:
            raise ValueError(("duplicate cash case", key))
        seen.add(identity)
        ref = run(upstream, argv, data, env)
        if ref[0] or ref[2]:
            raise ValueError(("invalid reference", key, ref))
        actual = run(candidate, argv, data, env)
        status = "match" if ref == actual else "error" if actual[0] or actual[2] else "different"
        if key.startswith("reject/"):
            # Only a register that already emitted the first valid payment
            # may leave a prefix when adding the next payment overflows.
            prefix = ref[1].splitlines(keepends=True)[0] if key.endswith("/reg/sum") else b""
            if actual != (64, prefix, b"unsupported: amount range\n"):
                raise ValueError(("expected fixed amount limit", key, actual))
            status = "rejected"
        counts[status] += 1
        rows[key] = dict(source=identity[0], args=argv, reference=evidence(ref), candidate=evidence(actual),
                         match=ref == actual, status=status)
        if status not in ("match", "rejected"):
            print(status, key, ref, actual)
    # Pin both the ordered invocations and all upstream bytes, including intentional empty outputs.
    inventory = digest(json.dumps([(k, r["source"], r["args"]) for k, r in rows.items()]).encode())
    reference = digest(json.dumps([(k, r["reference"]) for k, r in rows.items()]).encode())
    if inventory != INVENTORY or reference != REFERENCE:
        raise ValueError(("cash inventory or reference changed", len(rows), inventory, reference))
    output.write_text(json.dumps(dict(binaries=binaries, inventory=inventory, reference=reference,
                                      summary=counts, cases=rows), indent=2) + "\n")
    print("cash", counts["match"], "/", len(rows) - counts["rejected"], "rejected", counts["rejected"],
          "different", counts["different"], "errors", counts["error"])
    return int(counts["match"] + counts["rejected"] != len(rows) or counts["rejected"] != 8)


if __name__ == "__main__":
    sys.exit(check(*(Path(arg).resolve() for arg in sys.argv[1:])))
