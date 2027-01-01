"""Check balance sort keys, filtered accounts and hidden lots against Ledger."""
from itertools import chain
from pathlib import Path
import json
import shlex
import sys

from ledger_cash_cases import MAXIMUM, trade
from ledger_lot_checks import digest, evidence, run
from ledger_matching import READER, verify


SORT_INPUTS = "55ccd8f0a4df0f6865cf98713342e8c4be0e72472df3d1266f9b2f45405fe55b"


def cases():
    # Family dates include hidden descendants and unselected postings, even
    # for flat output. Put the newest posting first to catch last-seen order.
    source = ("2024/01/05 Change\n    Alpha:Zebra  $90\n    Equity\n\n"
              "2024/01/03 Change\n    Beta  $25\n    Equity\n\n"
              "2024/01/01 * Change\n    Alpha  $30\n    Equity\n\n"
              "2024/01/02 * Change\n    Alpha:Aardvark  $50\n    Equity\n")
    for key in ("date", "d", "-date", "date,-account"):
        for mode in ("", "--flat", "--depth=1", "--end=2024/01/04"):
            yield f"family/{key}/{mode}", source, ["bal", "--sort", key, *mode.split()]

    # A later posting from another group changes A's date in the first
    # group. Only the amounts come from the selected group.
    source = ("2024/01/01 T\n    A    $10\n    Equity\n\n"
              "2024/01/02 T\n    B    $1\n    Equity\n\n"
              "2024/01/03 U\n    A    $5\n    Equity\n")
    yield "family/group", source, ["bal", "--sort", "date", "--group-by", "payee", "not", "Equity"]

    # Pivoted accounts have report names that do not exist in the journal.
    yield "family/pivot", source.replace("    A ", "    Z "), [
        "bal", "--sort", "date", "--pivot", "payee", "not", "Equity",
    ]

    # Vary the location of the mixed account in the sibling list.
    header = "commodity $\n    format $1.0\n\ncommodity EUR\n    format EUR1.00\n\n"
    for index, (stock, cash, bank) in enumerate((
        ("Stock", "Cash", "Bank"), ("Assets", "Cash", "Bank"), ("Capital", "Debit", "Account"),
    )):
        for total in ("1.789", MAXIMUM):
            for x in ("0.5", "-0.5"):
                for y in ("1", "-1"):
                    a = trade(x, "@@ $" + total).replace("Stock", stock).replace("Cash", cash)
                    b = trade(y, "@@ EUR0.506", 2).replace("Stock", stock).replace("Cash", bank)
                    for key in ("total", "-total", "quantity(total)", "abs(total)", "amount",
                                "display_total", "abs(quantity(total))"):
                        name = f"mixed/{index}/{total}/{x}/{y}/{key}"
                        yield name, header + a + b, ["bal", "--sort", key, "--round"]

    for index, names in enumerate((
        ("Account", "ZZZ", "Third"), ("Assets:Bank", "Assets:Cash", "Debt"), ("Left", "Right", "Middle"),
    )):
        for tag, values in (
            ("plain", ["1 ZZZ", "2 AAA", "5 EUR"]), ("negative", ["-1 ZZZ", "-2 AAA", "-5 EUR"]),
            ("empty", ["-1 ZZZ", "-2 AAA", "0 EUR"]), ("same", ["-1 ZZZ", "-2 ZZZ", "0 ZZZ"]),
            ("two", ["1 A @ $2", "2 A @ $1", "5 EUR"]), ("close", ["1 A @ $2", "-1 A @ $2", "5 EUR"]),
        ):
            source = "".join(f"2024/01/0{i} Ex\n    {name}  {price}\n    Equity\n\n"
                             for i, (name, price) in enumerate(zip(names, values, strict=True), 1))
            for key in ("amount", "total", "-total", "quantity(total)", "abs(total)", "total,-account", "account"):
                yield f"filtered/{index}/{tag}/{key}", source, ["bal", "--sort", key, "not", "Equity"]

    # The order in which the components cancel matters. Absolute values
    # remove zero entries, but retain any annotation on the remaining lot.
    for unit in ("EUR", "USD {2 EUR}"):
        zero = f"    B    1 {unit}\n    B    -1 {unit}\n"
        money = "    B    1 USD\n"
        for label, postings in (("before", zero + money), ("after", money + zero)):
            source = "2024/01/01 T\n    A    10 USD\n" + postings + "    C    -11 USD\n"
            for key in ("total", "-total", "abs(total)", "quantity(total)", "abs(total),account", "abs(amount),account"):
                yield f"zero/{unit}/{label}/{key}", source, ["bal", "--sort", key]
    source = ("2024/01/01 T\n    A    10 USD\n    B    1 USD\n    C    -31 USD\n"
              "    D    20 USD\n    D    1 EUR\n    D    -1 EUR\n")
    for key in ("total", "total,account", "total,-account", "total,amount"):
        yield "secondary/" + key, source, ["bal", "--sort", key]
    source = "2024/01/01 T\n    A    1 X @ $1\n    B    10 X @ $2\n    B    1 EUR\n    B    -1 EUR\n    Equity\n"
    for key in ("abs(total)", "abs(total),account", "abs(amount)"):
        yield "last-lot/" + key, source, ["bal", "--sort", key, "not", "Equity"]

    yield from depth_cases()
    yield from market_cases()
    yield from display_cases()


def depth_cases():
    # A folded row displays its family total. Flat amount sorts still
    # distinguish direct postings (including net zero) from no postings.
    for depth, prefix in ((1, ""), (2, "Root:")):
        source = (f"2024/01/01 Change\n    {prefix}Bank  $4\n    {prefix}Bank:Cash  $90\n"
                  f"    {prefix}Card  $40\n    {prefix}Fees:Rent  $75\n"
                  f"    {prefix}Tax  $2\n    {prefix}Tax  $-2\n    {prefix}Tax:Due  $55\n    Equity\n")
        for key in ("a", "-amount", "t", "display_amount", "abs(amount)", "total", "abs(total)"):
            args = ["bal", "--flat", "--depth", str(depth), "-S", key, "not", "Equity"]
            yield f"depth/{depth}/{key}", source, args
        yield f"depth/{depth}/format", source, [
            "bal", "--flat", "--depth", str(depth), "-S", "amount", "not", "Equity",
            "--format", r"%(account) %(amount)|%(total)|%(n)\n",
        ]
    # With -T amount, an unposted parent contributes its family total
    # while a posted parent contributes only its own amount.
    source = ("2024/01/01 Change\n    A:Below  $70\n    B  $25\n"
              "    C  $10\n    C:Below  $80\n    Equity\n")
    for key in ("a", "amount", "-amount", "total", "abs(total)"):
        yield f"custom-total/{key}", source, ["bal", "-T", "amount", "-S", key, "not", "Equity"]
    # Mixed family balances can have a scalar direct amount and vice
    # versa. Distinct lots must stay distinct when depth hides children.
    for tag, postings in (
        ("scalar", "    A  30 X\n"),
        ("mixed", "    A  10 X @ $1\n    A  20 X @ $2\n"),
    ):
        source = ("2024/01/01 Change\n" + postings + "    A:Sub  1 EUR\n"
                  "    B  5 X\n    C:Low  10 X\n    D  20 X\n    Equity\n")
        for key in ("a", "amount", "abs(amount)", "amount,account", "total"):
            yield f"folded/{tag}/{key}", source, [
                "bal", "--flat", "--depth", "1", "-S", key, "not", "Equity",
            ]


def market_cases():
    # -V leaves sort keys in their original units. A mixed balance
    # separates scalar runs even when the display has a single currency.
    quotes = "P 2024/01/01 EUR $1.10\nP 2024/01/01 GBP $1.30\n\n"
    source = (quotes + "2024/01/02 T\n    A:Food  $50.00\n    A:Drink  10 EUR\n    A:Misc  5 GBP\n"
              "    Bank  $-50.00\n    Bank  -10 EUR\n    Bank  -5 GBP\n")
    for flat in ([], ["--flat"]):
        for key in ("total", "-total", "amount", "abs(total)", "quantity(total)", "display_total",
                    "total,-account", "total,display_total"):
            yield f"market/{len(flat)}/{key}", source, ["bal", "--market", "--sort", key, *flat]
    # Here every account has a scalar key. -X converts the key itself,
    # and immediate or rounded valuation converts each posting.
    source = (quotes + "2024/01/03 T\n    Z  7 EUR\n    B  $60.00\n    A  10 GBP\n"
              "    Y  -7 EUR\n    D  $-60.00\n    C  -10 GBP\n")
    for mode in (["--exchange=$"], ["--market", "--round"], ["--market", "--immediate"]):
        yield "valued/" + mode[-1], source, ["bal", *mode, "--sort", "total", "--flat"]
    source = ("commodity $\n    format $1.00\n\n2024/01/05 T\n    A  1 Z @ $4.00\n    Bank\n\n"
              "2024/01/06 T\n    C  3 Z @ $2.00\n    Bank\n")
    for key in ("total", "abs(total)", "display_total"):
        yield f"market/lots/{key}", source, ["bal", "--market", "--sort", key, "--flat"]


def display_cases():
    # A display override must not overwrite the original format bindings.
    base = ("2024/02/01 Buy\n    Home  $1\n    Home:A  $3\n    Home:B  $2\n"
            "    Other:Cash  $5\n    Equity\n")
    for tag, source in (
        ("posted", base), ("postless", base.replace("    Home  $1\n", "")),
        ("cancel", base.replace("    Home  $1", "    Home  $1\n    Home  $-1")),
        ("mixed", base.replace("    Home:A  $3", "    Home:A  $3\n    Home:A  4 EUR\n    Home  5 EUR\n    Equity  -9 EUR")),
    ):
        for mode, flags in (
            ("tree", []), ("flat", ["--flat"]), ("depth", ["--flat", "--depth", "1"]),
            ("match", ["Home"]), ("order", ["Home", "--flat", "--sort", "amount"]),
            ("empty", ["--flat", "--empty"]), ("one", ["--no-total"]),
            ("show", ["--display", "amount>0"]),
        ):
            if tag == "mixed" and mode == "show":
                continue  # Do not compare a compound balance to scalar zero.
            for option in ("--display-total", "-T"):
                args = ["bal", option, "amount", *flags]
                key = f"display/{tag}/{mode}/{option}"
                yield key, source, args
                yield key + "/format", source, args + ["--format", r"%a|%t|%T|%(amount)|%(total)|%(display_total)\n"]

    source = "2024/01/01 T\n    A  $5\n    A:Sub  $90\n    Equity\n"
    for option in ("-T", "--display-total"):
        for key in ("amount", "total", "total_expr", "display_total", "T", "t", "abs(total)",
                    "abs(display_total)", "abs(total_expr)", "-total_expr"):
            yield f"binding/{option}/{key}", source, ["bal", "--flat", option, "amount", "-S", key]

    # A compound key remains compound through aliases and abs().
    source = "2024/01/01 T\n    A  $25\n    A  1 EUR\n    B  $20\n    Equity\n"
    for option in ("-T", "--display-total"):
        for name in ("amount", "total", "total_expr", "display_total", "T", "t", "amount_expr", "display_amount", "a"):
            for key in (name, f"abs({name})"):
                yield f"compound/{option}/{key}", source, ["bal", "not", "Equity", "--flat", option, "amount", "-S", key]


def diagnostics():
    # A checkout needs an account name only when several clocks are open.
    clock = "i 2024/01/02 16:00:00 Office  Work\no 2024/01/02 17:12:00 completed report\n"
    second = "i 2024/01/02 16:03:00 Site\n"
    yield "clock/single", clock, ["bal"], 0
    yield "clock/multiple", clock.replace("\no ", "\n" + second + "o "), ["bal"], 1
    yield "clock/no-start", clock.split("\n", 1)[1], ["bal"], 1
    source = "2024/01/01 T\n    A  $2\n    B  $-2\n"
    for tag, data in (("posting", source), ("clock", clock)):
        for expr in ("t", "(t)", "display_amount", "t * 2", "amount_expr", "true ? amount : t"):
            status = 0 if expr in ("amount_expr", "true ? amount : t") else 1
            yield f"recursive/{tag}/{expr}", data, ["bal", "-t", expr], status
        yield "recursive/hidden/" + tag, data, ["bal", "Absent", "-t", "t"], 0
    # A single selected posting needs no comparison. Balance instead
    # orders the complete account tree before suppressing hidden rows.
    for report in ("bal", "reg"):
        for term in ("missing_column", "-missing_column", "date,missing_column", "(missing_column)", "missing_column()"):
            yield f"unknown/{report}/{term}", source, [report, "-S", term], 1
        for name in ("A", "Absent"):
            yield f"selected/{report}/{name}", source, [report, name, "-S", "missing_column"], int(report == "bal")
    chain = source.replace("    B ", "    A:B ")
    yield "siblings/tree", chain, ["bal", "-S", "missing_column"], 0
    yield "siblings/flat", chain, ["bal", "--flat", "-S", "missing_column"], 1


def originals(reader, repo, ref, app, env, transactions=False):
    """Check against both Ledger and the assertions in the pinned tests."""
    paths = []
    for section in ("baseline", "manual", "regress"):
        for path in sorted((repo / "test" / section).glob("*.test")):
            content = path.read_bytes()
            if b"--sort" in content or b" -S" in content or (transactions and b"--period-sort" in content):
                paths.append(path.relative_to(repo))
    transaction_inputs = "05e26082d2fd4465f000cb1f4e161ae754930684c1ade3ef72c593191d60cb73"
    verify(repo, paths, transaction_inputs if transactions else SORT_INPUTS)
    rows = {}
    for relative in paths:
        path = repo / relative
        content = path.read_bytes()
        with reader.RegressFile(path) as tests:
            while case := tests.read_test():
                if not transactions and not case.command.startswith(("bal ", "balance ")):
                    continue
                args = shlex.split(case.command)
                if transactions:
                    # The three overlaps are one assertion each. Include the
                    # sibling file-context diagnostics and posting counters.
                    within = any(x.split("=")[0] in ("--sort-all", "--sort-xacts", "--period-sort") for x in args)
                    global_sort = args[:1] in (["reg"], ["register"]) and any(
                        x.split("=")[0] == "--sort" or x.startswith("-S") for x in args)
                    siblings = path.name == "1103.test" or (path.name == "lookup-function-names.test" and tests.line_num == 329)
                    if not (within or global_sort or siblings):
                        continue
                elif "--sort" not in args and "-S" not in args:
                    continue
                key = f"{relative.parent.name}/{path.name}#{tests.line_num}"
                if key in rows or any(x in args for x in ("|", "-f", "--script", "--init-file", "--import")):
                    raise ValueError(("unexpected upstream command", key, args))
                expected = (case.exitcode, "".join(case.output or []).encode(), "".join(case.error or []).encode())
                command = ["--args-only", "--columns=80", "--now=" + reader.NOW, "-f", path, *args]
                a, b = [run(exe, command, b"", env) for exe in (ref, app)]
                if a != expected or b[0] < 0:
                    raise ValueError((key, a, expected, b[0]))
                if b != a:
                    print("different", key, args)
                rows[key] = dict(data=digest(content), args=args, reference=evidence(a),
                                 candidate=evidence(b), match=a == b)
    if len(rows) != (142 if transactions else 65):
        raise ValueError("upstream sort inventory changed")
    return rows


def check(app, ref, repo, output, upstream=False, register=False):
    verify(repo, [Path("test/RegressTests.py"), Path("test/LedgerHarness.py")], READER)
    sys.path.insert(0, str(repo / "test"))
    from LedgerHarness import sanitized_env
    env = sanitized_env()
    binaries = [digest(exe.read_bytes()) for exe in (ref, app)]
    if binaries[0] == binaries[1]:
        raise ValueError("expected distinct executables")
    if upstream or register:
        import RegressTests
        from LedgerHarness import LedgerHarness
        RegressTests.harness = LedgerHarness(ref, repo)
        rows = originals(RegressTests, repo, ref, app, env, register)
    else:
        rows = {}
    if not upstream:
        seen = set()
        if register:
            from ledger_register_cases import register_cases
            inputs = register_cases()
        else:
            normal = ((key, data, command, None) for key, data, command in cases())
            inputs = chain(normal, diagnostics())
        for key, source, command, status in inputs:
            args = ["--args-only", "--columns=80", "--now=2030/06/15", "-f", "-", *command]
            data = source.encode()
            identity = digest(data), tuple(args)
            if identity in seen or key in rows:
                raise ValueError(("duplicate", key))
            seen.add(identity)
            a, b = [run(exe, args, data, env) for exe in (ref, app)]
            if register and status == 0 and a[1]:
                raise ValueError(("expected empty report", key, a))
            if a[0] != (status or 0) or bool(a[2]) != bool(status) or (status is None and not a[1]):
                raise ValueError((key, a))
            rows[key] = dict(data=identity[0], args=args, reference=evidence(a), candidate=evidence(b), match=a == b)
        if len(rows) != (630 if register else 609):
            raise ValueError("missing sort coverage")
    if binaries != [digest(exe.read_bytes()) for exe in (ref, app)]:
        raise ValueError("executable changed during replay")
    output.write_text(json.dumps(dict(binaries=binaries, cases=rows), indent=2) + "\n")
    matched = sum(row["match"] for row in rows.values())
    print("transaction order" if register else "account order", matched, "/", len(rows))
    return int(matched != len(rows))


if __name__ == "__main__":
    upstream = sys.argv[1:2] == ["--upstream"]
    register = sys.argv[1:2] == ["--register"]
    paths = sys.argv[2:] if upstream or register else sys.argv[1:]
    sys.exit(check(*(Path(arg).resolve() for arg in paths), upstream=upstream, register=register))
