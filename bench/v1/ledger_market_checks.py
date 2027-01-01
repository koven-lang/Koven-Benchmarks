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
        if ref[0] or ref[2] or not ref[1] or (golden is not None and ref[1] != golden):
            raise ValueError(("invalid reference", key, ref))
        actual = run(candidate, args, data, env)
        rows[key] = dict(source=identity[0], args=args, reference=evidence(ref), candidate=evidence(actual),
                         match=ref == actual)
        if ref != actual:
            print(key, ref, actual)
    # Bind replay to the ordered sources, invocations and upstream output.
    inventory = [(k, r["source"], r["args"], r["reference"]) for k, r in rows.items()]
    identity = digest(json.dumps(inventory).encode())
    if identity != "6b13615eea97b577bacd6fe04d951469fd1e91b342ba7c9099c248796407d5bc":
        raise ValueError(("market cases or reference changed", len(rows), identity))
    output.write_text(json.dumps(dict(binaries=binaries, inventory=identity, cases=rows), indent=2) + "\n")
    passed = sum(row["match"] for row in rows.values())
    print("market", passed, "/", len(rows))
    return int(passed != len(rows))


if __name__ == "__main__":
    sys.exit(check(*(Path(arg).resolve() for arg in sys.argv[1:])))
