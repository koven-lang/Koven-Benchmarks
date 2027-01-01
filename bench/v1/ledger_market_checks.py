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

    # A zero-priced posting changes the holding but leaves the last
    # displayed total intact, even when --empty prints that posting.
    # Only the next nonzero posting reconciles the intervening changes.
    rewind = back.replace("ABC $4", "ABC $0")
    cash = plain.replace("01/01", "01/02").replace("2 ABC", "$1")
    initial_zero = dated + plain.replace("01/01", "01/02") + "P 2024/01/02 ABC $2\nP 2024/01/03 ABC $0\n"
    for name, journal, flags, golden in (
        ("end", rewind, [], b"2024-01-03 4\n2030-06-15 8\n"),
        ("empty", rewind, ["--empty"], b"2024-01-03 4\n2024-01-02 0\n2030-06-15 8\n"),
        ("next", rewind + next_buy, [], b"2024-01-03 4\n2024-01-04 8\n2024-01-04 12\n"),
        ("cash", rewind + cash, [], b"2024-01-03 4\n2024-01-02 0\n2024-01-02 1\n2024-01-03 9\n"),
        ("initial", initial_zero, [], b"2024-01-02 8\n2024-01-03 0\n"),
    ):
        for mode in ([], ["-j"], ["-J"]):
            yield (f"rewind/{name}/{''.join(mode) or 'plain'}", journal,
                   ["-V", "--depth", "1", "--sort", "account", *flags, *mode, "Stock"],
                   golden if mode == ["-J"] else None)

    # With both valuation expressions, the deferred quote updates the
    # balance. Only the net adjustment belongs to the final transaction.
    journal = ("2024/01/03 Buy 0\n    Stock:A    1 ABC\n    Bank\n\n"
               "2024/01/02 Buy 1\n    Stock:B    1 ABC\n    Bank\n\n"
               "2024/01/04 Buy 2\n    Stock:C    1 ABC\n    Bank\n\n"
               "P 2024/01/02 ABC $0\nP 2024/01/03 ABC $2\n")
    for label, window in (("all", []), ("tail", ["--tail", "1"])):
        for mode in ([], ["-j"], ["-J"]):
            prefix = b"" if window else b"2024-01-03 2\n"
            expected = b"2024-01-04 4\n2024-01-04 6\n" if mode == ["-J"] else b"2024-01-04 2\n" * 2
            yield (f"rewind/exchange/{label}/{''.join(mode) or 'plain'}", journal,
                   ["-V", "--sort", "account", "--exchange", "$", *window, *mode, "Stock"],
                   prefix + expected if mode else None)

    # A sub-cent conversion can contribute to the exact balance without
    # providing a previous display total or triggering an adjustment.
    tiny_start = journal.replace("ABC $2", "ABC $0.001").replace("Stock:C    1 ABC", "Stock:C    $1.00")
    tiny_end = journal.replace("Stock:C    1 ABC", "Stock:C    0.001 ABC")
    for name, source, options, total in (
        ("start", tiny_start, [], b"2024-01-04 1.002\n"),
        ("end", tiny_end, ["--empty"], b"2024-01-04 4.002\n"),
    ):
        for label, window in (("all", []), ("tail", ["--tail", "1"])):
            prefix = b"2024-01-03 2\n2024-01-02 0\n" if options and not window else b""
            for mode in ([], ["-j"], ["-J"]):
                yield (f"rewind/tiny-{name}/{label}/{''.join(mode) or 'plain'}", source,
                       ["-V", "--sort", "account", *options, *window, *mode, "Stock"],
                       prefix + total if mode == ["-J"] else None)

    # The adjustment uses rounded(total) - rounded(posting), leaving
    # the unrounded balance available for the next posting and quote.
    tiny = journal.replace("Stock:B    1 ABC", "Stock:B    0.001 ABC").replace("ABC $2", "ABC $2.00")
    same_day = tiny.replace("01/04", "01/02").replace("$2.00", "$3.00").replace("$0", "$2.00")
    precise = b"2024-01-03 3\n2024-01-02 2\n2024-01-02 4.002\n2024-01-03 6.003\n"
    # A hidden zero still changes the valuation date. Crossing the
    # first quote again must restore a revaluation, not a purchase.
    zero_cash = ("2024/01/03 Buy 0\n    Stock:A    1 ABC\n    Bank\n\n"
                 "2024/01/02 Buy 1\n    Stock:B    $0.00\n    Bank\n\nP 2024/01/03 ABC $0.001\n")
    for name, source, flags, golden in (
        ("tiny", tiny, [], b"2024-01-03 2\n2024-01-04 4.002\n"),
        ("tail", tiny, ["--tail", "1"], b"2024-01-04 4.002\n"),
        ("same", same_day, [], precise),
        ("unround", same_day, ["--unround"], precise),
        ("cash", zero_cash, [], b"2024-01-03 0.001\n"),
        ("exchange", zero_cash, ["--exchange", "$"], b"2024-01-03 0.001\n"),
        ("zero", zero_cash.replace("$0.00\n", "0 ABC\n").replace("$0.001", "$2.00"), [],
         b"2024-01-03 2\n2024-01-03 2\n"),
    ):
        for mode in ([], ["-j"], ["-J"]):
            yield (f"rewind/precision/{name}/{''.join(mode) or 'plain'}", source,
                   ["-V", "--sort", "account", *flags, *mode, "Stock"], golden if mode == ["-J"] else None)

    # With --unround a native cash posting preserves the precision of
    # the repriced balance. A converted posting still uses its display scale.
    cash = ("commodity $\n    format $1.00\n\n"
            "2024/01/03 Buy 0\n    Stock:A    1 ABC\n    Bank\n\n"
            "2024/01/02 Buy 1\n    Stock:B    0 ABC\n    Bank\n\n"
            "2024/01/02 Buy 2\n    Stock:C    $1.00\n    Bank\n\n"
            "P 2024/01/01 ABC $2.00\nP 2024/01/02 ABC $0.001\nP 2024/01/03 ABC $2.00\n")
    for name, source, options, value in (
        ("cash", cash, ["--unround"], "0.001"),
        ("zero", cash.replace("0 ABC", "$0.00"), ["--unround"], "0.001"),
        ("rounded", cash, [], "0"),
    ):
        for mode in ([], ["-j"], ["-J"]):
            expected = f"2024-01-03 2\n2024-01-02 {value}\n2024-01-02 1.001\n2024-01-03 3\n"
            yield (f"rewind/native/{name}/{''.join(mode) or 'plain'}", source,
                   ["-V", "--sort", "account", *options, *mode, "Stock"],
                   expected.encode() if mode == ["-J"] else None)

    # Consecutive revaluations separated by a hidden zero still count as
    # distinct transactions when the next batch of quotes starts.
    hidden = journal.replace("Stock:B    1 ABC", "Stock:B    0 ABC")
    hidden = hidden.split("P 2024/")[0].replace("01/04", "01/03")
    batches = hidden.replace("Stock:C    1 ABC", "Stock:C    0 ABC") + "P 2024/01/03 ABC $2.00\nP 2024/01/04 ABC $1.00\n"
    end = hidden + "P 2024/01/02 ABC $2.00\nP 2024/01/03 ABC $0\nP 2024/01/04 ABC $3.00\n"
    small = ("2024/01/01 Buy 0\n    Stock:A    1 ABC\n    Bank\n\n"
             "2024/01/03 Buy 1\n    Stock:B    0 ABC\n    Bank\n\n"
             "2024/01/02 Buy 2\n    Stock:C    $1.00\n    Bank\n\n"
             "P 2024/01/02 ABC $0\nP 2024/01/03 ABC $0.001\nP 2024/01/04 ABC $2.00\n")
    delta = b"2024-01-01 1\n2024-01-02 0\n2024-01-02 1\n2024-01-04 3\n"
    for name, source, flags, golden in (
        ("head", batches, ["--head", "2"], b"2024-01-03 2\n2024-01-03 2\n"),
        ("tail", batches, ["--tail", "1"], b"2024-01-04 1\n"),
        ("end", end, ["--tail", "1"], b"2030-06-15 6\n"),
        ("delta", small, [], delta),
        ("exchange", small, ["--exchange", "$"], delta),
        ("cash", small, ["--unround"], b"2024-01-01 1\n2024-01-02 0\n2024-01-02 1\n2024-01-03 1.001\n2024-01-04 3\n"),
    ):
        for mode in ([], ["-j"], ["-J"]):
            yield (f"rewind/hidden/{name}/{''.join(mode) or 'plain'}", source,
                   ["-V", "--sort", "account", *flags, *mode, "Stock"], golden if mode == ["-J"] else None)

    # Cancelling the native cash leaves either a converted balance
    # (commodity precision) or zero (exact negated cash under --unround).
    stock = "2024/01/03 Buy 0\n    Stock:A    1 ABC\n    Bank\n\n"
    deposit = "2024/01/03 Buy 1\n    Stock:B    $1.00\n    Bank\n\n"
    debit = "2024/01/02 Buy 2\n    Stock:C    $-1.00\n    Bank\n\n"
    for name, low, high, golden in (
        ("zero", "0", "0.001", b"2024-01-03 1.001\n2024-01-02 1\n2024-01-02 0\n2030-06-15 2\n"),
        ("held", "2.00", "2.001", b"2024-01-03 2.001\n2024-01-03 3.001\n2024-01-02 2\n"),
    ):
        prices = f"P 2024/01/02 ABC ${low}\nP 2024/01/03 ABC ${high}\nP 2024/01/04 ABC $2.00\n"
        for label, flags in (("exact", ["--unround"]), ("rounded", [])):
            for mode in ([], ["-j"], ["-J"]):
                yield (f"rewind/cancel/{name}/{label}/{''.join(mode) or 'plain'}", stock + deposit + debit + prices,
                       ["-V", "--sort", "account", *flags, *mode, "Stock"],
                       golden if flags and mode == ["-J"] else None)
        for flag, mode in (("--tail", "-j"), ("--head", "-J")):
            yield (f"rewind/cancel/{name}/{flag}", stock + deposit + debit + prices,
                   ["-V", "--sort", "account", "--unround", flag, "2", mode, "Stock"], None)


    # Account order puts the final cash posting before the quote in time.
    # Keep both orders on the trade date. A visible cash balance changes
    # how sub-cent conversions and their later cancellation are displayed.
    for low, high in (("0", "0.001"), ("0.001", "0.002"), ("1", "1.001"), ("2", "2.001"),
                      ("0.001", "0"), ("0.004", "0.006"), ("0.01", "0.011")):
        for first, second in (("1 ABC", "$1.00"), ("$1.00", "1 ABC")):
            for cash in ("-1.00", "1.00", "-2.00", "-3.00", "0.00"):
                # The three views of this entry are already in rewind/cancel/zero.
                if low == "0" and first == "1 ABC" and cash == "-1.00":
                    continue
                journal = (f"2024/01/03 Buy 0\n    Stock:A    {first}\n    Bank\n\n"
                           f"2024/01/03 Buy 1\n    Stock:B    {second}\n    Bank\n\n"
                           f"2024/01/02 Buy 2\n    Stock:C    ${cash}\n    Bank\n\n"
                           f"P 2024/01/02 ABC ${low}\nP 2024/01/03 ABC ${high}\nP 2024/01/04 ABC $2.00\n")
                for mode in ([], ["-J"], ["-j"]):
                    label = "stock" if first == "1 ABC" else "cash"
                    key = f"settle/{low}/{high}/{label}/{cash}/{''.join(mode) or 'plain'}"
                    yield key, journal, ["-V", "--sort", "account", "--unround", *mode, "Stock"], None


    # Hiding revaluation rows does not freeze the previous quote. Keep the
    # posting-date total even when account order reverses the dates.
    for start, finish in ((2, 3), (3, 2)):
        for first in ("1 ABC", "1 ABC @ $3.00", "1 ABC {$3.00}", "2 ABC {=$3.00} @ $3.00"):
            source = (f"2024/01/{start:02} Buy 0\n    Stock:A    {first}\n    Bank\n\n"
                      f"2024/01/{finish:02} Buy 1\n    Stock:B    $1.00\n    Bank\n\n"
                      "P 2024/01/02 ABC $2.00\nP 2024/01/03 ABC $4.00\nP 2024/01/04 ABC $8.00\n")
            for kind, options in (("quote", ["-V"]), ("trade", ["-V", "--price"]),
                                  ("target", ["-X", "$", "--price"])):
                for view, flags in (("total", ["-J"]), ("tail", ["--tail", "1", "-J"]), ("plain", [])):
                    yield (f"silent/{start}/{first}/{kind}/{view}", source,
                           ["--no-revalued", *options, "--sort", "account", *flags, "Stock"], None)

    # The hidden conversions advance the exact balance without adding an
    # adjustment row. Stock and cash can also leave a second currency.
    for first, price in (("$1.00", "0.004"), ("3 EUR", "0.004"), ("$-1.00", "1.001")):
        journal = (f"2024/01/03 Buy 0\n    Stock:A    {first}\n    Bank\n\n"
                   "2024/01/03 Buy 1\n    Stock:B    1 ABC\n    Bank\n\n"
                   "2024/01/03 Buy 2\n    Stock:C    1 ABC\n    Bank\n\n"
                   "2024/01/03 Buy 3\n    Stock:D    $1.01\n    Bank\n\n"
                   f"P 2024/01/03 ABC ${price}\n")
        for mode, flags in (("plain", []), ("format", ["-F", r"%T\n"]), ("exact", ["--unround", "-J"])):
            yield (f"silent/scale/{first}/{mode}", journal, ["-V", "--no-revalued", *flags, "Stock"], None)

    for price in ("0.001", "0.005", "0.006", "1.001"):
        journal = ("commodity $\n    format $1.00\n\n"
                   "2024/01/02 Buy 0\n    Stock:A    1 ABC\n    Bank\n\n"
                   "2024/01/03 Buy 1\n    Stock:B    1 ABC\n    Bank\n\n"
                   f"P 2024/01/02 ABC $0\nP 2024/01/03 ABC ${price}\nP 2024/01/04 ABC $2.00\n")
        for mode in ("-j", "-J"):
            yield (f"silent/first/{price}/{mode}", journal,
                   ["-V", "--sort", "account", "--exchange", "$", mode, "Stock"], None)


    # --price tracks the payment currency. The price of ABC can stay
    # fixed while the value of the original EUR settlement changes.
    for start, end in ((1, 2), (2, 1)):
        for kind, amount in (("unit", "1 ABC @ 2 EUR"), ("locked", "1 ABC @= 2 EUR"),
                             ("fixed", "1 ABC {=2 EUR} @ 2 EUR"), ("cost", "1 ABC {2 EUR}"),
                             ("paid", "1 ABC {2 EUR} @ 3 EUR"), ("sale", "-1 ABC @@ 2 EUR")):
            source = (f"2024/01/{start:02} Buy 0\n    Stock:A    {amount}\n    Bank\n\n"
                      f"2024/01/{end:02} Buy 1\n    Stock:B    $1.00\n    Bank\n\n"
                      "P 2024/01/01 EUR $1.00\nP 2024/01/02 EUR $2.00\n")
            for flag, price in (("target", ["-X", "$", "--price"]), ("market", ["-V", "--price"]),
                                ("exchange", ["-X", "$"]), ("regular", ["-V"])):
                for name, view in (("plain", []), ("tail", ["--tail", "1"]), ("amount", ["-j"]),
                                   ("total", ["-J"]), ("last", ["--tail", "1", "-J"])):
                    golden = None
                    if start == 1 and kind in ("unit", "locked", "fixed") and flag == "target" and name == "last":
                        golden = b"2024-01-02 5\n"
                    yield (f"fx/{start}/{kind}/{flag}/{name}", source,
                           ["--no-revalued", *price, *view, "Stock"], golden)


    # Changing the reporting currency must not replace the source amount
    # that --limit, quantity(amount) and commodity inspect.
    for kind, amount in (("local", "1 ABC @ $2.00"), ("unit", "1 ABC @ 2 EUR"),
                         ("locked", "1 ABC @= 2 EUR"), ("fixed", "1 ABC {=2 EUR} @ 2 EUR"),
                         ("paid", "1 ABC {2 EUR} @ 3 EUR"), ("cost", "1 ABC {2 EUR}"),
                         ("sale", "-1 ABC @@ 2 EUR")):
        source = (f"2024/01/01 Buy 0\n    Stock:A    {amount}\n    Bank\n\n"
                  "P 2024/01/01 EUR $1.00\nP 2024/01/02 EUR $2.00\n")
        for name, view in (("unit", ["-F", r"%(quantity(amount))|%(commodity)\n"]),
                           ("amount", ["-F", r"%(amount)\n"]),
                           ("post", ["-F", r"%a|%t|%T\n"]),
                           ("buy", ["--limit", "quantity(amount) == 1", "-J"]),
                           ("sell", ["--limit", "quantity(amount) == -1", "-j"])):
            empty = (name == "buy" and kind == "sale") or (name == "sell" and kind != "sale")
            yield (f"fx/field/{kind}/{name}", source, ["--no-revalued", "-X", "$", "--price", *view, "Stock"],
                   b"" if empty else None)

    # A converted amount can cancel native cash while a second currency
    # remains. Reversing the date can reveal a hidden fraction.
    for name, first, last, day, price in (
        ("net", "3 EUR", "$-1.00", 2, "$0"),
        ("visible", "3 EUR", "$-1.00", 2, "$0.006"),
        ("subcent", "$-1.00", "3 EUR", 3, "$0.001"),
        ("negative", "$-1.00", "3 EUR", 3, "$-0.005"),
        ("half", "$1.00", "$-1.00", 3, "$0.005"),
        ("offset", "$-1.00", "$1.00", 2, "$1.005"),
        ("opposite", "$-1.00", "$1.00", 2, "$1.001"),
        ("mixed", "3 EUR", "$-1.00", 3, "$1.001"),
        ("mixed-reverse", "3 EUR", "$-1.00", 2, "$1.001"),
        ("double", "1 ABC", "2 ABC", 2, "$0.0051"),
        ("sale", "1 ABC", "$1.00", 2, "$-1.001"),
    ):
        source = (f"2024/01/03 Buy 0\n    Stock:A    {first}\n    Bank\n\n"
                  "2024/01/03 Buy 1\n    Stock:B    1 ABC\n    Bank\n\n"
                  f"2024/01/{day:02} Buy 2\n    Stock:C    {last}\n    Bank\n\n"
                  f"P 2024/01/02 ABC $1\nP 2024/01/03 ABC {price}\nP 2024/01/04 ABC $2.00\n")
        for mode, opts in (("exact", ["--unround"]), ("display", [])):
            for view in ([], ["-j"], ["-J"]):
                yield (f"net/{name}/{mode}/{''.join(view) or 'plain'}", source,
                       ["-V", "--sort", "account", *opts, *view, "Stock"], None)

    # An open position has two currencies without an explicit cost. A
    # first quote switches units, including when revaluations are hidden.
    for start, finish in ((1, 2), (2, 1)):
        for leg in ("$1.00", "1 ABC"):
            source = (f"2024/01/{start:02} Buy 0\n    Stock:A    1 ABC\n    Bank\n\n"
                      f"2024/01/{finish:02} Buy 1\n    Stock:B    {leg}\n    Bank\n\n"
                      "P 2024/01/02 ABC $3.00\n")
            for option, flags in (("market", ["-V"]), ("target", ["-X", "$"])):
                for key, view in (("amount", ["--plopen", "-j"]), ("total", ["-J"]), ("exact", ["--unround", "-J"])):
                    golden = b"2024-01-01 0\n" if key == "amount" and start == 1 and leg == "$1.00" else None
                    yield (f"switch/{start}/{leg}/{option}/{key}", source,
                           ["--no-revalued", *flags, *view, "Stock"], golden)

    # Reverse across the first quote, then close the unpriced position.
    # A fraction hidden before the first visible row is already in that
    # row's total. Hiding the same fraction later creates an adjustment.
    for name, first, second, day, end, prices in (
        ("close", "1 ABC", "-1 ABC", 1, 3, "P 2024/01/02 ABC $3.00\n"),
        ("early", "1 ABC", "1 EUR", 2, 2, "P 2024/01/01 ABC $1.00\nP 2024/01/02 ABC $0.005\n"),
        ("late", "1 EUR", "1 ABC", 2, 2, "P 2024/01/01 ABC $1.00\nP 2024/01/02 ABC $0.005\n"),
    ):
        source = (f"2024/01/02 Buy 0\n    Stock:A    {first}\n    Bank\n\n"
                  f"2024/01/{day:02} Buy 1\n    Stock:B    {second}\n    Bank\n\n"
                  f"2024/01/{end:02} Buy 2\n    Stock:C    2 EUR\n    Bank\n\n" + prices)
        for view in (["-J"], ["-j"], ["--unround", "-J"], ["--unround", "-j"],
                     ["--no-revalued", "-J"], ["--no-revalued", "--unround", "-J"]):
            yield (f"first/{name}/{'/'.join(view)}", source, ["-V", "--sort", "account", *view, "Stock"], None)

    # Cross the first quote twice. Undoing the conversion must restore
    # the original units and reverse the price in the same adjustment.
    for amount in ("$-3.00", "1 EUR"):
        source = ("2024/01/01 Buy 0\n    Stock:A    1 ABC\n    Bank\n\n"
                  f"2024/01/02 Buy 1\n    Stock:B    {amount}\n    Bank\n\n"
                  "2024/01/01 Buy 2\n    Stock:C    2 EUR\n    Bank\n\nP 2024/01/02 ABC $3.00\n")
        for mode, opts in (("exact", ["--unround"]), ("display", [])):
            for view in ([], ["-j"], ["-J"]):
                yield (f"return/{amount}/{mode}/{''.join(view) or 'plain'}", source,
                       ["-V", "--sort", "account", *opts, *view, "Stock"], None)

    # A sale before the first quote leaves a zero component in a
    # mixed balance. Moving back to the quote rebuilds the balance.
    for amount in ("$-3.00", "1 EUR"):
        closed = ("2024/01/01 Buy 0\n    Stock:A    1 ABC\n    Bank\n\n"
                  f"2024/01/02 Buy 1\n    Stock:B    {amount}\n    Bank\n\n"
                  "2024/01/01 Buy 2\n    Stock:C    -1 ABC\n    Bank\n\nP 2024/01/02 ABC $3.00\n")
        later = closed + "\n2024/01/02 Buy 3\n    Stock:D    $1.00\n    Bank\n"
        for name, journal, opts in (("sale", closed, []), ("silent", closed, ["--no-revalued"]),
                                    ("later", later, ["--unround"])):
            golden = b"2024-01-01 1\n2024-01-02 3\n2024-01-02 0\n2024-01-01 0\n2024-01-01 0\n"
            yield (f"closed/{amount}/{name}", journal, ["-V", "--sort", "account", *opts, "-J", "Stock"],
                   golden if amount == "$-3.00" and name == "sale" else None)

    # The adjustment subtracts the current posting from the new balance.
    # Reopening the closed currency removes its zero component on that row.
    for leg in ("1 ABC", "1 EUR"):
        source = ("2024/01/01 Buy 0\n    Stock:A    1 ABC\n    Bank\n\n"
                  "2024/01/02 Buy 1\n    Stock:B    1 EUR\n    Bank\n\n"
                  "2024/01/02 Buy 2\n    Stock:C    -1 EUR\n    Bank\n\n"
                  f"2024/01/01 Buy 3\n    Stock:D    {leg}\n    Bank\n\nP 2024/01/02 ABC $3.00\n")
        for mode, opts in (("exact", ["--unround"]), ("display", [])):
            yield (f"closed/adjustment/{leg}/{mode}", source,
                   ["-V", "--sort", "account", *opts, "-J", "Stock"], None)

    # Only distinct lots that cancel after stripping keep a zero component.
    for name, first, middle, last in (
        ("tag", "1 ABC", "1 EUR (foo)", "-1 ABC"),
        ("same", "1 ABC (foo)", "1 EUR", "-1 ABC (foo)"),
        ("distinct", "1 ABC (foo)", "1 EUR", "-1 ABC"),
        ("price", "1 ABC", "1 EUR @ $3.00", "-1 ABC"),
        ("fixed", "1 ABC {=$3.00}", "$2.00", "-1 ABC"),
    ):
        source = (f"2024/01/01 Buy 0\n    Stock:A    {first}\n    Bank\n\n"
                  f"2024/01/02 Buy 1\n    Stock:B    {middle}\n    Bank\n\n"
                  f"2024/01/01 Buy 2\n    Stock:C    {last}\n    Bank\n\n")
        yield (f"closed/lot/{name}", source, ["-V", "--sort", "account", "-J", "Stock"], None)

    # A single currency closed before mixing is absent from the adjustment.
    source = ("2024/01/01 Buy 0\n    Stock:A    1 DEF\n    Bank\n\n"
              "2024/01/01 Buy 1\n    Stock:B    -1 DEF\n    Bank\n\n"
              "2024/01/01 Buy 2\n    Stock:C    1 ABC\n    Bank\n\n"
              "2024/01/02 Buy 3\n    Stock:D    1 EUR\n    Bank\n\n"
              "2024/01/02 Buy 4\n    Stock:E    -1 EUR\n    Bank\n\n"
              "2024/01/01 Buy 5\n    Stock:F    1 EUR\n    Bank\n\nP 2024/01/02 ABC $3.00\n")
    yield ("closed/previous", source, ["-V", "--sort", "account", "-J", "Stock"], None)
    symbol = ('2024/01/01 Buy 0\n    Stock:A    1 "closed-component"\n    Bank\n\n'
              '2024/01/01 Buy 1\n    Stock:B    2 "closed-component"\n    Bank\n\n')
    yield ("closed/symbol", symbol, ["-J", "Stock"], b"2024-01-01 1\n2024-01-01 3\n")

    # Fixed lots merge at valuation. A remaining tag then strips the
    # resulting zero, while an unannotated amount keeps both currencies.
    for name, sale, tail in (("plain", "-2 DEF {=3 EUR}", "7 XYZ"),
                             ("tag", "-2 DEF {=3 EUR}", "7 XYZ (two)"),
                             ("date", "-3 ABC {=2 EUR}", "7 XYZ [2024/01/02]"),
                             ("price", "-2 DEF {=3 EUR}", "7 XYZ {$2.00}"),
                             ("same", "-2 ABC {=3 EUR}", "7 XYZ (two)")):
        source = ("2024/01/01 Buy 0\n    Stock:A    2 ABC {=3 EUR}\n    Bank\n\n"
                  f"2024/01/01 Buy 1\n    Stock:B    {sale}\n    Bank\n\n"
                  f"2024/01/01 Buy 2\n    Stock:C    {tail}\n    Bank\n\n")
        for mode in (["--sort", "account"], ["--no-revalued"]):
            yield (f"closed/merge/{name}/{mode[0]}", source, ["-V", "-J", *mode, "Stock"], None)

    # Brackets in a quoted name are not a lot date. An escaped quote
    # does not terminate that name or hide a following real annotation.
    for name, leg in (("suffix", '2 "Fund [USD]"'), ("prefix", '"Fund [USD]" 2'),
                      ("tag", '2 "Fund [USD]" (foo)'), ("escape", r'2 "Fund \"A\" [USD]"')):
        source = f"2024/01/01 Buy 0\n    Stock:A    {leg}\n    Bank\n\n"
        for mode in (["--sort", "account"], ["--no-revalued"]):
            yield (f"closed/quote/{name}/{mode[0]}", source, ["-V", "-J", *mode, "Stock"], b"2024-01-01 2\n")

    # A user tag can have the same spelling as a fixation marker.
    source = ("2024/01/01 Buy 0\n    Stock:A    1 ABC (fixed)\n    Bank\n\n"
              "2024/01/01 Buy 1\n    Stock:B    -1 ABC\n    Bank\n\n"
              "2024/01/01 Buy 2\n    Stock:C    7 DEF (x)\n    Bank\n\n")
    yield ("closed/lot/literal-tag", source, ["-V", "-J", "--sort", "account", "Stock"], None)

    # The reported quantity fits even when an implied unit price or an
    # individual lot subtotal is larger than a signed billionths amount.
    tiny = "2024/01/01 Buy 0\n    Stock:A    0.000000001 ABC {{=12 EUR}}\n    Bank\n\n"
    large = ("2024/01/01 Buy 0\n    Stock:A    6000000000 ABC (foo)\n    Bank\n\n"
             "2024/01/01 Buy 1\n    Stock:B    -6000000000 ABC (bar)\n    Bank\n\n"
             "2024/01/01 Buy 2\n    Stock:C    6000000000 ABC (foo)\n    Bank\n\n")
    for mode in (["--sort", "account"], ["--no-revalued"]):
        yield (f"closed/range/price/{mode[0]}", tiny, ["-V", "-J", *mode, "Stock"], b"2024-01-01 12\n")
        for label, amount, value in (
            ("negative-fixed", "ABC {{=-12 EUR}}", "-12"),
            ("negative", "ABC {{-12 EUR}}", "0.000000001"),
            ("unitless", "{{12}}", "0.000000001"),
        ):
            source = tiny.replace("ABC {{=12 EUR}}", amount)
            yield (f"closed/range/{label}/{mode[0]}", source, ["-V", "-J", *mode, "Stock"],
                   f"2024-01-01 {value}\n".encode())
        # A quotient can fit after truncation and overflow after rounding.
        for label, qty, cost in (
            ("carry", "0.999999999", "9223372027.631403771"),
            ("below-half", "0.999999996", "9223371999.961287660"),
        ):
            for sign in ("", "-"):
                source = tiny.replace("0.000000001", qty).replace("=12", sign + cost)
                yield (f"closed/range/{label}/{sign or '+'}/{mode[0]}", source, ["-V", "-J", *mode, "Stock"],
                       f"2024-01-01 {qty}\n".encode())
        yield (f"closed/range/lot/{mode[0]}", large, ["-V", "-J", *mode, "Stock"],
               b"2024-01-01 6000000000\n2024-01-01 0\n2024-01-01 6000000000\n")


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
    if identity != "afc41ff17448bac73d5f2c663b2134e0a5232a1f27c42630cc89044c9bde415d":
        raise ValueError(("market cases or reference changed", len(rows), identity))
    output.write_text(json.dumps(dict(binaries=binaries, inventory=identity, cases=rows), indent=2) + "\n")
    passed = sum(row["match"] for row in rows.values())
    print("market", passed, "/", len(rows))
    return int(passed != len(rows))


if __name__ == "__main__":
    sys.exit(check(*(Path(arg).resolve() for arg in sys.argv[1:])))
