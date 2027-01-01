"""Compare Ledger's inferred register prices, including filtered split transactions.

python3 -B ledger_market_checks.py CANDIDATE UPSTREAM_BIN REPO REPORT.json
"""
import json
from pathlib import Path
import sys

from ledger_cash_cases import MAXIMUM
from ledger_cash_checks import OPTIONS
from ledger_lot_checks import digest, evidence, run
from ledger_matching import READER, verify


def cases(repo):
    original = (repo / "test/regress/9EB10714.test").read_bytes()
    source, golden = original.split(b"test reg -J -V ^Actif\n")
    yield "9EB10714", source.decode(), ["-J", "-V", "^Actif"], golden.removesuffix(b"end test\n")

    # Later quotes in the opposite direction can make both commodities
    # primary. Check each side and a selection containing both postings.
    for qty, cost in (("2", "120000"), ("3", "7.5"), ("10", "1.00"), ("3", "1"),
                      ("0.000000001", "10"), ("0.5", MAXIMUM)):
        stock, bank = f"    Stock   {qty} ABC", f"    Bank    $-{cost}"
        for side, pair in (("stock", [stock, bank]), ("bank", [bank, stock])):
            source = ("2024/01/01 Open\n" + "\n".join(pair) + "\n    Bank    $1\n    Equity  $-1\n\n"
                      "P 2024/01/02 ABC $4.00\nP 2024/01/03 ABC $5.60\n")
            for mode in (["-J"], ["-j"], ["-F", r"%a|%t|%T\n"]):
                for query in ("Stock", "Stock|Bank", "Equity"):
                    yield f"split/{qty}/{cost}/{side}/{mode[0]}/{query}", source, ["-V", *mode, query], None

    # A net purchase of one ABC fits. Its individual 10-ABC posting
    # would overflow if converted while selecting only the bank.
    large = "2024/01/01 Buy\n    Stock   10 ABC\n    Other   -9 ABC\n    Bank    $-1000000000\n"
    for account in ("Bank", "Other"):
        yield "range/" + account, large, ["-V", account], None

    stock = "2024/01/01 Start\n    Stock1    4 ABC\n    Bank1     $-8\n\n"
    bank = "2024/01/01 Start\n    Bank1     $-8\n    Stock1    4 ABC\n\n"
    reverse = "2024/01/02 Buy\n    Bank2     $-12\n    Stock2    3 ABC\n    Fee       1 ABC\n\n"
    forward = "2024/01/02 Buy\n    Stock2    4 ABC\n    Bank2     $-11\n    Fee       $-1\n\n"
    for key, journal in (
        ("default-reverse", "D $1.00\n" + reverse),
        ("default-forward", "D 1.00 ABC\n" + forward),
        ("default-precision", "D 1.00 ABC\n" + reverse),
        ("default-revalue", "D $1.00\n" + reverse + "P 2024/01/03 $ 0.25 ABC\n"),
        ("default-third", "D 1.00 CNY\n" + forward + "P 2024/01/03 ABC $7\n"),
        ("pair-forward", stock + reverse),
        ("pair-reverse", bank + forward),
        ("same-before", "P 2024/01/02 ABC $7\n" + reverse),
        ("same-after", forward + "P 2024/01/02 ABC $7\n"),
        ("earlier-scale", "P 2024/01/01 $ 0.25 ABC\n" + reverse),
        ("later", forward + "P 2024/01/03 ABC $4\nP 2024/01/04 ABC $5\n"),
        ("mixed-precision", "D $1.00\n2024/01/02 Buy\n    Stock2    2.0 ABC\n    Fee       1 ABC\n    Bank2     $-1\n"),
    ):
        for account in ("Bank2", "Stock2"):
            for mode in ([], ["-j"], ["-J"]):
                yield f"{key}/{account}/{''.join(mode) or 'plain'}", journal, ["-V", account, *mode], None

    # A quote belongs to its priced leg. Moving the cash posting alone
    # must not make the quote visible at the earlier holding's date.
    old = "2024/01/01 Open\n    Old       1 ABC\n    Equity\n\n"
    for day in ("01", "03"):
        for account, text in (("Stock", "4 ABC"), ("Bank", "$-11")):
            for kind, marker, flags in (("primary", "", []), ("aux", "=", ["--effective"])):
                dated = forward.replace(text, text + "  ; [" + marker + "2024/01/" + day + "]")
                for query in ("Old", "Stock"):
                    yield f"{kind}/{day}/{account}/{query}", old + dated, ["-V", "-J", query, *flags], None

    # A posting date on the cash leg must not divert a grouped register
    # away from chronological revaluations of the stock held on day one.
    for kind, marker, flags in (("primary", "", []), ("aux", "=", ["--effective"])):
        journal = ("2024/01/01 Buy\n    Assets:Stock    2 ABC\n"
                   f"    Bank     $-3  ; [{marker}2024/01/03]\n\nP 2024/01/02 ABC $4\n")
        for group, options in (("one", ["--depth", "1"]), ("two", ["--depth", "2"]),
                               ("sorted", ["--depth", "1", "--sort", "date"]), ("plain", [])):
            for mode in ([], ["-j"], ["-J"]):
                golden = b"2024-01-01 3\n2024-01-02 8\n" if mode == ["-J"] else None
                yield (f"cash/{kind}/{group}/{''.join(mode) or 'plain'}", journal,
                       ["-V", *options, *mode, "Stock", *flags], golden)

    # The subtotal displays its earliest selected date. The holding
    # enters the market on its own day and misses the intervening quote.
    for kind, marker, flags in (("primary", "", []), ("aux", "=", ["--effective"])):
        date = f"  ; [{marker}2024/01/03]"
        buy = f"2024/01/01 Buy\n    Assets:Stock    2 ABC{date}\n    Bank     $-3\n\nP 2024/01/02 ABC $4\n"
        for group, options in (("one", []), ("date", ["--sort", "date"]), ("daily", ["--daily"]),
                               ("collapse", ["--collapse"])):
            for mode in ([], ["-j"], ["-J"]):
                yield (f"stock/{kind}/{group}/{''.join(mode) or 'plain'}", buy,
                       ["-V", "--depth", "1", *options, *mode, "Stock", *flags], b"2024-01-03 3\n" if mode else None)
        depth = ["-V", "--depth", "1", *flags]
        yield (f"stock/{kind}/next", buy + "P 2024/01/05 ABC $7\n",
               [*depth, "-J", "Stock"], b"2024-01-03 3\n2024-01-05 14\n")
        yield (f"stock/{kind}/earlier", buy.replace("01/01", "01/04"),
               [*depth, "-J", "Stock"], b"2024-01-03 3\n")
        # Automatic balancing gives no pair of written quantities.
        # Only a non-fixed @ or @@ publishes its own quote on day three.
        for label, cost, value in (("auto", "", 8), ("unit", " @ $2", 4), ("total", " @@ $6", 6),
                                   ("fixed", " @ = $2", 4), ("lot", " {$2}", 8)):
            journal = (f"2024/01/01 Buy\n    Assets:Stock    2 ABC{cost}{date}\n    Bank\n\n"
                       "P 2023/12/31 ABC $1\nP 2024/01/02 ABC $4\n")
            for report, opts in (("depth", depth), ("daily", [*depth, "--daily"]), ("plain", ["-V", *flags])):
                yield (f"dated/{kind}/{label}/{report}", journal, [*opts, "-J", "Stock"],
                       f"2024-01-03 {value}\n".encode())
        split = buy.replace("    Bank", "    Assets:Other    1 ABC\n    Bank")
        for query in ("Stock", "Assets"):
            yield f"dated/{kind}/split/{query}", split, [*depth, "-J", query], None
        old = "2023/12/28 Open\n    Assets:Old    1 ABC\n    Equity\n\n" + buy
        yield (f"dated/{kind}/first", old, [*depth, "-J", "Assets"],
               b"2023-12-28 1\n2024-01-02 4\n2024-01-03 1.5\n2024-01-03 4.5\n")
        cash = f"2024/01/01 Buy\n    Assets:Stock    2 ABC\n    Bank     $-3{date}\n\nP 2024/01/02 ABC $4\n"
        yield (f"dated/{kind}/account", cash, [*depth, "--sort", "account", "-J", "Stock"],
               b"2024-01-01 3\n2024-01-02 8\n")
        if marker:
            yield ("dated/both", cash, [*depth, "-J"], b"2024-01-01 3\n2024-01-02 8\n2024-01-03 5\n")
            yield ("dated/period", cash, [*depth, "--monthly", "-J", "Stock"], b"2024-01-01 3\n2030-06-15 8\n")

    # A first quote switches units once. A simultaneous price change
    # still contributes the change in an already priced position.
    opening = "2024/01/01 Open\n    Assets:Stock    2 ABC  ; [2024/01/03]\n    Bank\n\n"
    prices = "P 2024/01/15 ABC $4\nP 2024/01/15 DEF $5\n"
    for variant, cost, delta in (("unpriced", "", 0), ("priced", " @ $3", 2)):
        both = opening + f"2024/01/04 Next\n    Assets:Stock    1 DEF{cost}\n    Bank\n\n" + prices
        for group, options, day in (("depth", [], "2024-01-15"), ("daily", ["--daily"], "2030-06-15")):
            for mode, expected in (("-j", delta), ("-J", 13)):
                second = (3 if cost else 1) if mode == "-j" else 0
                yield (f"first/{variant}/{group}/{mode}", both, ["-V", "--depth", "1", *options, mode, "Stock"],
                       f"2024-01-03 2\n2024-01-04 {second}\n{day} {expected}\n".encode())
    yield ("first/inverted", opening + prices, ["-V", "--daily", "--invert", "-J", "Stock"],
           b"2024-01-03 -2\n2030-06-15 8\n")

    # A computed total does not expose the final market value as a
    # second point. Test both periodic and effective-depth subtotals.
    plain = "2024/01/01 Buy\n    Assets:Stock    2 ABC\n    Bank\n\n"
    for group, options in (("daily", ["--daily"]), ("depth", ["--depth", "1", "--daily"]),
                           ("effective", ["--depth", "1", "--monthly", "--effective"])):
        for total in ("--percent", "--deviation"):
            yield (f"computed/{group}/{total}", plain + "P 2024/01/04 ABC $7\n",
                   ["-V", *options, total, "-J", "Stock"], b"2024-01-01 0\n")

    # A later journal entry can precede the previous holding's value
    # date. The source order needs a rollback, the date sort does not.
    back = (plain.replace("2 ABC", "2 ABC @ $2  ; [2024/01/03]") +
            plain.replace("01/01", "01/02") + "P 2024/01/02 ABC $4\n")
    for group, options, golden in (
        ("source", [], b"2024-01-03 4\n2024-01-02 8\n2024-01-02 16\n2024-01-03 8\n"),
        ("date", ["--sort", "date"], b"2024-01-02 8\n2024-01-03 4\n2024-01-03 8\n"),
    ):
        for mode in ([], ["-j"], ["-J"]):
            yield (f"back/{group}/{''.join(mode) or 'plain'}", back,
                   ["-V", "--depth", "1", *options, *mode, "Stock"], golden if mode == ["-J"] else None)

    # Zero is also a quote. A zero last switch cannot swallow the
    # converted balance of the other commodity entering the same total.
    pair = opening + "2024/01/04 Next\n    Assets:Stock    1 DEF\n    Bank\n\n"
    for abc, other, total in ((4, 0, 8), (0, 5, 5), (0, 0, 0)):
        journal = pair + f"P 2024/01/15 ABC ${abc}\nP 2024/01/15 DEF ${other}\n"
        yield (f"first/zero/{abc}/{other}", journal, ["-V", "--depth", "1", "--daily", "-J", "Stock"],
               f"2024-01-03 2\n2024-01-04 0\n2030-06-15 {total}\n".encode())

    # Keep the actual posting date and its price even when a single
    # subtotal's percentage or deviation remains zero.
    dated = plain.replace("2 ABC", "2 ABC  ; [2024/01/03]")
    rates = "P 2023/12/31 ABC $1\nP 2024/01/02 ABC $4\nP 2024/01/04 ABC $7\n"
    for total in ("--percent", "--deviation"):
        for mode, value in (("-j", 8), ("-J", 0)):
            yield (f"computed/dated/{total}/{mode}", dated + rates, ["-V", "--daily", total, mode, "Stock"],
                   f"2024-01-03 {value}\n".encode())
    yield ("back/tied", dated + plain.replace("01/01", "01/02") + rates,
           ["-V", "--depth", "1", "--sort", "amount", "-J", "Stock"],
           b"2024-01-03 8\n2024-01-02 16\n2024-01-04 28\n")
    yield ("back/adjustment-date", plain.replace("01/01", "01/05") + dated.replace("01/01", "01/06") + rates,
           ["-V", "--depth", "1", "-J", "Stock"],
           b"2024-01-05 14\n2024-01-03 8\n2024-01-03 16\n2024-01-04 28\n")

    # An empty source row must not consume the first position in a
    # sorted report. A holding priced at zero still owns its units.
    zero = dated.replace("2 ABC", "0 ABC")
    next_buy = plain.replace("01/01", "01/04")
    recovery = dated + "P 2024/01/02 ABC $0\nP 2024/01/05 ABC $4\n"
    for order in ("date", "account"):
        flags = ["-V", "--depth", "1", "--sort", order]
        for label, journal, options, golden in (
            ("omit", zero, [], b""),
            ("empty", zero, ["--empty"], b"2024-01-03 0\n"),
            ("head", zero + next_buy, ["--head", "1"], b"2024-01-04 2\n"),
            ("empty-head", zero + next_buy, ["--empty", "--head", "1"], b"2024-01-03 0\n"),
            ("recovery", recovery, [], b"2030-06-15 8\n"),
        ):
            yield f"zero/{order}/{label}", journal, [*flags, *options, "-J", "Stock"], golden


def check(candidate, upstream, repo, output):
    verify(repo, [Path("test/RegressTests.py"), Path("test/LedgerHarness.py")], READER)
    sys.path.insert(0, str(repo / "test"))
    from LedgerHarness import sanitized_env
    env = sanitized_env()
    binaries = [digest(exe.read_bytes()) for exe in (candidate, upstream)]
    if binaries[0] == binaries[1]:
        raise ValueError("expected distinct Ledger executables")
    rows, seen = {}, set()
    for key, source, flags, golden in cases(repo):
        args = [*OPTIONS, "reg", *flags]
        data = source.encode()
        identity = digest(data), tuple(args)
        if key in rows or identity in seen:
            raise ValueError(("duplicate market case", key))
        seen.add(identity)
        ref = run(upstream, args, data, env)
        if ref[0] or ref[2] or (not ref[1] if golden is None else ref[1] != golden):
            raise ValueError(("invalid reference", key, ref))
        actual = run(candidate, args, data, env)
        rows[key] = dict(source=identity[0], args=args, reference=evidence(ref), candidate=evidence(actual),
                         match=ref == actual)
        if ref != actual:
            print(key, ref, actual)
    # Bind replay to the ordered sources, invocations and upstream output.
    inventory = [(k, r["source"], r["args"], r["reference"]) for k, r in rows.items()]
    identity = digest(json.dumps(inventory).encode())
    if identity != "b3d4dcf0307853e4b71fb974db03fc25643ef6834b775833321261d084d91bde":
        raise ValueError(("market cases or reference changed", len(rows), identity))
    output.write_text(json.dumps(dict(binaries=binaries, inventory=identity, cases=rows), indent=2) + "\n")
    passed = sum(row["match"] for row in rows.values())
    print("market", passed, "/", len(rows))
    return int(passed != len(rows))


if __name__ == "__main__":
    sys.exit(check(*(Path(arg).resolve() for arg in sys.argv[1:])))
