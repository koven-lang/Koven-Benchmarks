"""Date-sensitive Ledger automation and projection cases."""


def date_cases():
    rule = "= /^Expenses/\n    (Budget)    -1\n\n"
    # A future-dated generated posting counts in file order only when the
    # assertion lacks an auxiliary date or file order is explicitly selected.
    for aux, flags in (("", []), ("=2024/02/02", []), ("=2024/02/02", ["--check-in-file-order"])):
        source = (rule + "2024/01/01 T\n    (Budget)  $100\n    Assets  $1\n    Equity\n\n"
                  "2024/01/05 U\n    Expenses  $10 ; [2024/03/01]\n    Cash\n\n"
                  f"2024/02/01{aux} Reset\n    (Budget)  = $0\n")
        yield f"assignment/{aux}/{len(flags)}", source, ["reg", "Budget", "--effective", "-S", "date", *flags]

    # An explicit auxiliary date can equal the header date. Preserve it
    # through a grouped report and through a per-posting transfer.
    for aux in ("2024/01/01", "2024/02/01"):
        source = rule + f"2024/01/01={aux} T\n    Expenses  $10 ; [2024/03/01]\n    Cash\n"
        for option in ("--group-by", "--payee"):
            for flags in ([], ["--effective"]):
                yield f"projection/{aux}/{option}/{len(flags)}", source, [
                    "reg", "Budget", "-F", r"%(date)|%(aux_date)\n", option, "payee", *flags,
                ]

    # Only the predicate and checks use the primary date. The amount
    # expression must see the effective date again after the rule matches.
    for name, condition in (
        ("predicate", "/^Expenses/ and expr aux_date != date"),
        ("assert", "/^Expenses/\n    assert aux_date != date"),
        ("check", "/^Expenses/\n    check aux_date != date"),
    ):
        amount = "(aux_date == date ? -1 : -2)" if name == "predicate" else "-1"
        source = (f"= {condition}\n    (Budget)    {amount}\n\n"
                  "2024/01/01 T\n    Expenses  $10 ; [2024/03/01=2024/04/01]\n    Cash\n")
        yield "automation/" + name, source, ["bal", "--effective"]


def register_cases():
    source = """2024/01/05 Test
    Z:Food  $10.00
    B:Bus  $3.00
    A:Cash

2024/01/20 Other
    Z:Rent  $5.00
    Z:Food  $1.00
    A:Cash

2024/02/03 Third
    Z:Food  $2.00
    A:Cash
"""
    # The second sort can reorder ties within a transaction, but must
    # not join disjoint runs produced by the first sort.
    for flags in ([], ["--monthly"], ["--depth", "1"]):
        for key in ("amount", "-amount", "account", "-account", "date", "date, account"):
            for i, args in enumerate((
                ["--sort-xacts", key], ["--sort-all", key], ["--period-sort", key], ["-S", key],
                ["-S", key, "--sort-xacts", "account"], ["--sort-xacts", key, "--sort-all", "amount"],
            )):
                yield f"sort/{len(flags)}/{key}/{i}", source, ["reg", *flags, *args], None
    for key in ("-S", "--sort", "--sort-xacts", "--period-sort", "--sort-all"):
        for tail in ([], [""]):
            yield f"missing/{key}/{len(tail)}", source, ["reg", key, *tail], 1

    # A negated operand differs from a descending Boolean key. Equality
    # tests keep the commodity unless quantity() explicitly removed it.
    for unit in ("$", ""):
        data = "".join(f"2024/01/0{i} T\n    A:{i}  {unit}{n}\n    B\n\n" for i, n in enumerate([10, 70], 1))
        for term in ("amount > 50", "-(amount > 50)", "-amount > 50", "-amount < 50", "-amount < -50",
                     "amount == 70", "70 == amount", "amount == 70 EUR", "amount == $70",
                     "amount != 10", "quantity(amount) == 70", "payee, amount > 50"):
            # Mixed true/false values are not a valid sortable pair in Ledger.
            mixed = term in ("amount > 50", "-(amount > 50)", "-amount < -50",
                             "quantity(amount) == 70", "payee, amount > 50")
            if unit:
                mixed |= term == "amount == $70"
            else:
                mixed |= term in ("amount == 70", "70 == amount", "amount != 10")
            for column in ("amount", "total"):
                key = term.replace("amount", column)
                yield f"expr/{unit}/{key}", data, ["reg", "^A", "-S", key], 1 if mixed else None
    for name, journal, args in date_cases():
        yield name, journal, args, None
    # Depth must not bypass zero collapse or render the original entries.
    for flags in ([], ["-S", "amount"]):
        yield f"zero/{len(flags)}", "2024/01/01 Foo\n    A  $1\n    B\n", [
            "reg", "--depth", "1", "--collapse-if-zero", *flags,
        ], 0
    # The zero display of the first revaluation survives parentheses and
    # abs, unlike a literal zero or a unit removed via quantity().
    for quote in ("$2", "$0"):
        journal = (f"P 2024/02/01 ABC {quote}\n\n2024/01/01 Buy\n    Stock    1 ABC\n    Equity\n")
        for i, expr in enumerate(("display_amount", "(display_amount)", "abs(display_amount)",
                                  "-display_amount", "1 ? display_amount : 0", "quantity(display_amount)",
                                  "display_amount * 1", "display_amount / 2", "0")):
            fmt = f"%(({expr}) == $0)|%($0 != ({expr}))|%(({expr}) == 0 ABC)|%(({expr}) == 0)\\n"
            yield f"quote/{quote}/{i}", journal, ["--now=2024/03/01", "reg", "Stock", "-V", "-F", fmt], None
