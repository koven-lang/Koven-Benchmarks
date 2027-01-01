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


def history_cases():
    # The input mark at the original posting matters when a later
    # report re-reads a unit price that now looks like a decimal.
    for i, price in enumerate(("CHF 2,000", "CHF 2.00", "CHF 1000000,000")):
        for j, value in enumerate((f"1 XYZ {{{price}}}", f"1 XYZ @ {price}")):
            for k, second in enumerate(("CHF 3,50", "CHF 3.50")):
                journal = (f"2024/01/01 Buy\n    A  {value}\n    B\n\n"
                           f"2024/01/02 Trade\n    A  {second}\n    B\n")
                for m, args in enumerate((["bal", "-B", "^A"], ["reg", "^A", "--sort=amount", "-F", r"%(amount)\n"])):
                    yield f"history/{i}/{j}/{k}/{m}", journal, args, None
    for i, first in enumerate(("D CHF 1,50", "commodity CHF\n    format CHF 1,50", "2024/01/01 Old\n    A  CHF 3,50\n    B")):
        journal = first + "\n\n2024/01/02 New\n    A  1 XYZ {CHF 2,000}\n    B\n"
        yield f"earlier/{i}", journal, ["bal", "-B", "^A"], None
    # A generated counterposting copies the price, not the source's
    # position. Exercise both sides of the decimal-mark transition.
    for i, (first, second) in enumerate((("1 XYZ {CHF 2,000}", "CHF 3,50"),
                                         ("CHF 3,50", "1 XYZ {CHF 2,000}"),
                                         ("CHF 3,50", "1 XYZ {CHF 1000000000,125}"))):
        for pos in range(3):
            rows = ["A  " + first, "A  " + second]
            rows.insert(pos, "B")
            journal = "2024/01/01 T\n" + "".join(f"    {row}\n" for row in rows)
            for m, args in enumerate((["bal", "-B", "^A"], ["reg", "^A", "--sort=amount", "-F", r"%(amount)\n"])):
                yield f"transfer/{i}/{pos}/{m}", journal, args, None


def context_cases():
    # A local sorter flushes when the next matching transaction starts.
    # Its first matching posting can differ from its first sorted posting.
    first = "2024/01/01 A\n    Cash  40\n    Cash  10\n    Asset\n"
    second = "\n2024/01/02 B\n    Asset  17\n    Cash\n"
    third = "\n2024/01/03 C\n    Food  20\n    Cash\n"
    for label, journal, extra in (
        ("last", first, []),
        ("cash", first + second, ["Cash"]),
        ("limit", first + second, ["-l", "amount>0"]),
        ("display", first + second, ["--display", "should_bold"]),
        ("early", first + second, ["-l", "should_bold"]),
        ("amount", first + second, ["-t", "t"]),
        ("format", first + second, ["-F", r"%(should_bold)\n"]),
        ("skip", first + second + third, ["-l", "payee != 'B'"]),
        ("filtered-end", first + second, ["-l", "payee == 'A'"]),
    ):
        yield "context/" + label, journal, [
            "reg", "--sort-xacts", "amount", "--bold-if", "should_bold", *extra,
        ], 1
    for label, journal in (("last-key", first), ("filtered-key", first + second)):
        yield "context/" + label, journal, [
            "reg", "Cash", "--sort-xacts", "should_bold", "--bold-if", "should_bold",
        ], 1
    for label, extra in (("amount", ["-t", "t"]), ("format", ["-F", r"%(should_bold)\n"]),
                         ("early", ["-l", "should_bold"])):
        yield "context/global-" + label, first + second, [
            "reg", "--sort", "amount", "--bold-if", "should_bold", *extra,
        ], 1


def input_mark_cases():
    # A display style from an implied or priced leg is not an input rule.
    # Only named postings and declarations can set a commodity's mark.
    for i, first in enumerate(("3,50", "CHF 3,50", "3,50 CHF", "1 XYZ @ CHF 1,50",
                               "1 XYZ {CHF 1,50}", "D 1,50", "D CHF 1,50",
                               "P 2023/12/01 EUR CHF 1,50", "CHF 3.50", "CHF 3,500",
                               "CHF 0,075", "0,075", "CHF 00,012", "-0,075 CHF")):
        head = first + "\n" if first.startswith(("D ", "P ")) else f"2024/01/01 Trade\n    A  {first}\n    B\n\n"
        for j, second in enumerate(("CHF 2,000", "2,000")):
            journal = head + f"2024/01/02 Trade\n    A  {second}\n    B\n\n2024/01/03 Trade\n    A  CHF 3\n    B\n"
            yield f"mark-source/{i}/{j}", journal, [
                "reg", "^A", "-S", "amount", "-F", r"%(date)|%(quantity(amount))\n",
            ], None
    for i, head in enumerate(("D CHF 1.00", "commodity CHF\n    format CHF 1.00")):
        journal = (head + "\n2024/01/01 Trade\n    A  CHF 3,50\n    B\n\n"
                   "2024/01/02 Trade\n    A  CHF 2,000\n    B\n")
        yield f"mark-locked/{i}", journal, ["reg", "^A", "-S", "amount", "-F", r"%(quantity(amount))\n"], None
    source = ("= /Food/\n    ; Category: Travel\n    Tax    (amount * 0.10)\n    Fees   (-amount * 0.10)\n\n"
              "2024/03/01 Buy\n    Food    $100.00\n    Cash\n")
    yield "notes/deferred", source, ["reg", "-F", r"%(note)|%N\n"], None


def related_mark_cases():
    # A transaction's unit, trade, historical cost and balance target use
    # their own written commodity. Keep the exact value before display rounding.
    quantity = r"%(quantity(amount))\n"
    basis = r"%(display_amount)|%T\n"
    for kind, decl in (("commodity", "commodity CHF\n    format CHF 1'234,00\n"),
                       ("default", "D CHF 1'234,00\n"), ("ordinary", "")):
        for i, price in enumerate(("CHF 1'234,567", "1'234,008 CHF", "EUR 1'234,567", "CHF 1.234")):
            for role, entry, args in (
                ("unit", f"2 XYZ @ {price}", ["B", "-F", quantity]),
                ("total", f"2 XYZ @@ {price}", ["B", "-F", quantity]),
                ("assign", f"= {price}", ["A", "-F", quantity]),
                ("assert", f"{price} = {price}", ["A", "-F", quantity]),
                ("basis", f"2 XYZ {{{price}}}", ["-B", "-F", basis]),
                ("basis-total", f"2 XYZ {{{{{price}}}}}", ["-B", "-F", basis]),
            ):
                source = decl + f"2024/01/01 Trade\n    A  {entry}\n    B\n"
                yield f"related-mark/{kind}/{i}/{role}", source, ["reg", *args], None
    # A balance target must not widen the declared display precision.
    prefix = "commodity CHF\n    format CHF 1'234,00\n2024/01/01 Start\n    A  CHF 12,34\n    B\n\n"
    for i, amount in enumerate(("= CHF 1'234,567", "CHF 1'222,227 = CHF 1'234,567")):
        source = prefix + f"2024/01/02 Target\n    A  {amount}\n    B\n"
        yield f"related-mark/target/{i}", source, ["reg", "A", "-F", r"%(quantity(amount))|%t|%T\n"], None
    # A report can re-read the written lot after balancing the transaction.
    # Check both the original lot and its settlement, with and without a trade.
    for i, entry in enumerate(("2 XYZ @ CHF 1'234,567", "2 XYZ @@ CHF 1'234,567",
                               "2 XYZ {CHF 1'234,567} @ CHF 1'234,567", "2 XYZ {CHF 1'000'000'000,125}")):
        source = prefix + f"2024/01/02 Buy\n    Stock  {entry}\n    Cash\n"
        yield f"related-mark/lot/{i}", source, ["reg", "Stock", "-F", r"%(amount)\n"], None


def price_mark_cases():
    for kind, decl in (("commodity", "commodity CHF\n    format CHF 1'000,00\n"),
                       ("default", "D CHF 1'000,00\n"), ("ordinary", "")):
        for i, value in enumerate(("CHF 1'234,567", "1'234,567 CHF", "CHF 1.234", "EUR 1'234,567", "CHF 3,50")):
            text = (decl + f"P 2024/01/01 XYZ {value}\n"
                    "2024/01/02 Buy\n    A  2 XYZ\n    B\n")
            yield f"price-mark/{kind}/{i}", text, [
                "reg", "^A", "-V", "-F", r"%(account)|%(display_amount)|%(quantity(display_amount))\n",
            ], None
    # A default commodity can select a direct quote or a two-hop path.
    for i, quotes in enumerate(("", "P 2024/01/01 EUR CHF 2.00\n", "P 2024/01/01 XYZ CHF 4.00\n")):
        journal = ("D CHF 1.00\n" + quotes + "P 2024/01/02 XYZ EUR 7.00\n"
                   "2024/01/03 Buy\n    A  2 XYZ\n    B\n")
        yield f"price-mark/default-route/{i}", journal, [
            "reg", "^A", "-V", "-F", r"%(amount)|%(display_amount)|%(quantity(display_amount))\n",
        ], None


def position_cases():
    source = "2024/01/01 A\n    Cash  40\n    Cash  10\n    Asset\n\n2024/01/02 B\n    Asset  17\n    Cash\n"
    # Posting positions survive sorting. Running counts exclude --limit
    # failures but include earlier rows hidden by --display.
    fmt = r"%(count)|%(index)|%(n)|%(N)|%(xact_id)|%(account_id)|%(amount)\n"
    for i, flags in enumerate((
        [], ["Cash"], ["-S", "amount"], ["-S", "count"], ["-S", "-xact_id"],
        ["-S", "account_id"], ["-S", "xact_id,-account_id"],
        ["--display", "amount > 0"], ["--limit", "amount > 0"], ["--tail", "1"],
        ["--limit", "count==1"], ["--display", "count==2"], ["-l", "xact_id==2"],
        ["--group-by", "payee"], ["--sort-xacts", "amount"],
    )):
        yield f"positions/{i}", source, ["reg", *flags, "-F", fmt], None
    yield "positions/note", source.replace("Cash  40", "Cash  40 ; one"), [
        "reg", "-F", r"%N|%(N)|%(count+1)\n",
    ], None
    # Several generated postings can share both account and source line.
    rule = "= /Cash/\n    (Offset)  -1\n\n"
    yield "positions/generated", rule+source, ["reg", "-S", "xact_id", "-F", fmt], None
    for i, flags in enumerate((
        [], ["--sort", "should_bold"], ["--sort", "amount"],
        ["--sort-xacts", "amount"], ["--sort-xacts", "should_bold"],
        ["--limit", "should_bold"], ["--display", "should_bold"], ["-F", r"%(should_bold)\n"],
    )):
        yield f"recursive/bold/{i}", source, ["reg", *flags, "--bold-if", "should_bold"], 1
    for i, condition in enumerate(("false and should_bold", "true or should_bold")):
        yield f"recursive/short/{i}", source, ["reg", "--bold-if", condition], None
    yield "recursive/unread", source, ["reg", "--bold-if", "should_bold", "-F", r"%(amount)\n"], None
    yield "recursive/amount", source, ["reg", "-t", "t"], 1


def valuation_positions():
    source = """P 2024/02/01 LOT $6

2024/01/01 Buy
    Stock  4 LOT @ $5
    Other

2024/02/04 More
    Stock  1 LOT @ $6
    Other
"""
    fmt = r"%(date)|%(account)|%(count)|%(xact_id)|%(account_id)|%(display_amount)\n"
    more = source.replace("LOT $6\n", "LOT $6\nP 2024/02/02 LOT $7\nP 2024/02/03 LOT $8\n").replace("@ $6", "@ $8")
    for label, journal in (("one", source), ("three", more)):
        for i, flags in enumerate(([], ["-S", "date"], ["--sort-xacts", "date"])):
            for j, display in enumerate(([], ["-d", "count == 2"], ["-d", "count == 0"])):
                yield f"revaluation/{label}/{i}/{j}", journal, [
                    "reg", "^Stock", "-V", *flags, *display, "-F", fmt,
                ], None
    for symbol in ("", "$"):
        journal = f"2024/01/01 Buy\n    Stock  {symbol}10\n    Other\n\n2024/01/02 New\n    Other  {symbol}15\n    Stock\n"
        for key in ("count", "xact_id", "account_id", "amount * 2"):
            yield f"amount/{symbol}/{key}", journal, [
                "reg", "--amount", key, "-F", r"%(amount)|%(display_amount)|%t|%T|%(count)\n",
            ], None
    for head in ("", " ; head"):
        for i, inline in enumerate((" ; one", " ;two", " ;   text", "\n        ; body", " ; one\n        ; two", "")):
            journal = f"2024/01/01 A{head}\n    Cash  40{inline}\n    Asset\n"
            yield f"notes/{len(head)}/{i}", journal, ["reg", "-F", r"%N|%(note)|%(N)\n"], None
    yield "positions/invalid", journal, ["reg", "-F", r"%n|%N\n"], 1


def tag_cases():
    # Sorting precedes revaluation. Generated rows inherit only the last
    # selected posting's tags, including at the final price change.
    source = """2024-01-01 Buy
    Stock  3 XYZ @ $4
    ; Due:: [2024-02-03]
    ; Owner: Alice
    Equity
    ; Owner: Other

2024-01-03 Sell
    Stock  -3 XYZ @ $5
    Equity
    ; Due:: [2024/02/10]
    ; Owner: Bob
"""
    fmt = r"%(format_date(tag('Due'), '%d.%m.%Y'))|%(tag('Owner'))|%(account)|%(date)\n"
    for key in ("", "tag('Due')", "-tag('Due')"):
        sort = ["--sort", key] if key else []
        yield "metadata/market/" + key, source, [
            "reg", "-V", "-l", "has_tag('Due')", *sort, "-F", fmt,
        ], None
    journal = """2024/03/20 Test
    A  $10  ; Due:: [2024-02-28]
    B  $20  ; Due:: [2024/01/22]
    C  $10  ; Due: [2024/02/03]
    D  $30  ; [=2024/02/04] :paid:
    E
"""
    yield "metadata/typed", journal, [
        "reg", "^A|^B", "-S", "tag('Due')", "--effective", "-F", r"%(account)|%(date)|%(tag('Due'))\n",
    ], None
    yield "metadata/text", journal, ["reg", "^C", "--effective", "-F", r"%(date)|%(tag('Due'))\n"], None
    yield "metadata/aux", journal, ["reg", "--effective", "-l", "has_tag('paid')", "-F", r"%(date)\n"], None
    # Detect accidental note inheritance and leakage of transaction metadata.
    prices = """P 2024/02/01 LOT $6
P 2024/02/02 LOT $7

2024/01/01 Buy
    ; Category: header
    Account  4 LOT @ $5
    ; Due:: [2024/03/11]
    Other
"""
    yield "metadata/quotes", prices, [
        "reg", "^Account", "-V", "--revalued-only", "-d", "has_tag('Due')",
        "-F", r"%(date)|%(note)|%(tag('Category'))|%(tag('Due'))\n",
    ], None
    tokens = """2024/03/01 Test
    A  $10  ; - Due:: [2024-02-03]
    B  $20  ; DueNext:: [2024-02-04]
    C  $30  ; ;;Due:: [2024-02-05]
    D  $40  ; not Due:: [2024-02-06]
    E
"""
    yield "metadata/name", tokens, [
        "reg", "-l", "has_tag('due')", "-F", r"%(account)|%(tag('Due'))\n",
    ], None


def grouping_cases():
    # Grouping is learned per commodity. A later amount without separators
    # still uses the same grouping, while quantity() stays numeric.
    for i, (large, small) in enumerate((("CHF 1'234'567.80", "CHF 8000.05"),
                                        ("-1'234,65 EUR", "2000,15 EUR"))):
        journal = (f"2024/01/01 Large\n    Assets  {large}\n    Equity\n\n"
                   f"2024/01/02 Small\n    Assets  {small}\n    Equity\n")
        yield f"apostrophe/{i}", journal, [
            "reg", "Assets", "-S", "amount", "-F", r"%(display_amount)|%(quantity(amount))|%T\n",
        ], None

    # Anonymous payees differ across transactions, even for the same name
    # and date. Within a transaction repeated accounts still form one subtotal.
    journal = ("2024/02/01 Same\n    Food  $5.00\n    Food  $4.00\n    Cash\n\n"
               "2024/02/01 Same\n    Food  $2.00\n    Cash\n")
    for key in ("amount", "-amount"):
        yield "anonymous/" + key, journal, [
            "reg", "--anon", "--by-payee", "--sort", key, "-F", r"%(display_amount)\n",
        ], None
    yield "payee/global", journal.replace("Same", "Other", 1), [
        "reg", "--by-payee", "--sort", "amount", "-F", r"%(payee)|%(display_amount)\n",
    ], None
    # An explicit format also supplies grouping for otherwise plain numbers.
    source = ("commodity CHF\n    format CHF 1'000.00\n\n"
              "2024/02/01 Payment\n    Assets  CHF 1234.56\n    Equity\n")
    yield "apostrophe/format", source, ["reg", "-S", "amount"], None
    # The same three digits after a comma are decimals only when this
    # commodity uses a decimal comma. Check the unrounded quantity.
    for name, declaration in (
        ("commodity", "commodity CHF\n    format CHF 1'234,00\n"),
        ("default", "D CHF 1'234,00\n"),
        ("plain", ""),
    ):
        for i, amount in enumerate(("CHF 1'234,567", "-1'234,008 CHF", "CHF 1'234,56",
                                    "CHF 1'234,5678", "CHF 1.234", "EUR 1'234,567")):
            journal = declaration + f"2024/01/01 T\n    A  {amount}\n    B\n"
            yield f"comma/{name}/{i}", journal, ["reg", "A", "-F", r"%(quantity(amount))\n"], None
    # Resolve the mark before fitting the fixed-scale amount in a Long.
    # Treating these decimals as thousands would overflow before rounding.
    journal = ("commodity CHF\n    format CHF 1'000,00\n"
               "2024/01/01 T\n    A  CHF 1'000'000'000,125\n    B\n")
    yield "comma/range", journal, ["reg", "-S", "amount", "-F", r"%(quantity(amount))\n"], None
    # A named default unit does not set the numeric style of bare amounts.
    journal = "D CHF 1'000,00\n2024/01/01 T\n    A  1'234,567\n    B\n"
    yield "comma/bare", journal, ["reg", "A", "-F", r"%(quantity(amount))\n"], None


def register_cases():
    yield from history_cases()
    yield from context_cases()
    yield from input_mark_cases()
    yield from related_mark_cases()
    yield from price_mark_cases()
    yield from position_cases()
    yield from valuation_positions()
    yield from tag_cases()
    yield from grouping_cases()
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
