"""Additional Ledger CLI cases for dates, metadata and automatic postings."""


def calendar_cases():
    # Primary and auxiliary dates may each belong to the parent or the posting.
    fields = ("date", "value_date", "actual_date", "primary_date", "aux_date", "effective_date")
    fmt = "|".join(f"%({prefix}{key})" for prefix in ("", "parent.") for key in fields) + r"\n"
    for i, header in enumerate(("", "=2024/01/25", "=2024/01/12")):
        journal = (f"2024/01/12{header} Split\n"
                   "    A:X  $3  ; [2024/01/15]\n"
                   "    A:Y  $1  ; [=2024/01/27]\n"
                   "    B:X  $2  ; [2024/01/16=2024/01/24]\n"
                   "    B:Y\n")
        for j, flags in enumerate(([], ["--effective"], ["--aux-date"], ["--actual-dates", "--aux-date"],
                                   ["--aux-date", "--primary-date"])):
            yield f"dates/{i}/{j}", journal, ["reg", *flags, "-F", fmt], None
    source = ("2024/02/02 Split\n"
              "    A:X  $5  ; [=2024/02/15]\n"
              "    B:Y  $-2  ; [=2024/02/06]\n"
              "    A:Y  $1  ; [=2024/02/06]\n"
              "    A:Z  $4  ; [=2024/02/15]\n"
              "    B:X  $-8  ; [=2024/02/15]\n\n"
              "2024/02/03 Next\n    B:X  $9\n    A:Y\n")
    for depth in ("1", "2"):
        for i, mode in enumerate(([], ["--effective"], ["--aux-date"], ["--effective", "--primary-date"])):
            for j, args in enumerate(([], ["A"], ["--sort", "date"], ["--sort", "amount"], ["--sort", "-amount"])):
                yield f"depth/{depth}/{i}/{j}", source, ["reg", "--depth", depth, *mode, *args], None


def tag_error_cases():
    journal = "2024/01/15 Grocery Store\n    Expenses:Food  $50\n    Assets:Checking\n"
    for fn in ("tag", "has_tag", "meta", "has_meta"):
        for i, raw in enumerate(("", "5", "'a', 'b'", "'a', 'b', 'c'", "/a/, 1", "true", "false", "2, 3", "5, 4, 3")):
            expr = f"{fn}({raw})"
            for j, args in enumerate((["--limit", expr], ["--limit", expr, "Expenses"],
                                       ["-F", "%(" + expr + r")\n"], ["-F", "%(true ? " + expr + r" : 0)\n"])):
                yield f"bad-tag/{fn}/{i}/{j}", journal, ["reg", *args], 1


def rule_cases():
    body = ("2024/01/15=2024/02/19 Deli $account_base\n    Expenses:Food:Dining  $30\n    Assets:Cash\n\n"
            "2024/01/16 Market\n    Expenses:Food:$Snacks  $2\n    Assets:Cash\n")
    for i, field in enumerate(("$account_base:$account", "%(payee):$account_base", "$account_base$account_base",
                               "$payee:$account", "$account_base:$accounts:$1:$Jar", "%(account_base):%(account)",
                               "$account:$total", "$account_base:$code", "%(payee)")):
        journal = f"= /^Expenses/\n    (Budget:{field})    1\n\n" + body
        yield f"variable/{i}", journal, ["reg", "Budget", "-F", r"%(account) %(amount)\n"], 2 if i == 3 else None
    for i, predicate in enumerate(("amount>= 30", "amount> 2", "amount<=   -30", "amount< -2", 'expr "amount > 20"')):
        journal = f"= {predicate}\n    (Budget)    -1\n\n" + body
        yield f"rule/{i}", journal, ["reg", "Budget", "--aux-date"], None
    for i, expr in enumerate(("assert amount < 0", "eval amount + 0", "expr 1 + 2", "assert aux_date != date")):
        journal = f"= /^Expenses/\n    {expr}\n    (Budget)    1\n\n" + body.split("\n\n")[0] + "\n"
        yield f"rule-check/{i}", journal, ["reg", "Budget", "--effective"], 1 if i == 0 else None


def tag_cases():
    source = """2024/02/10 Cafe
    ; Project: plain
    ; PROJECT: main
    ; :Local:Fresh:
    A  $4  ; project: leaf
    B  $3  ; :Project:
    C
"""
    for key, fmt in [
        ("alias", r"%(account)|%(meta('pRoJeCt'))|%(has_meta('fresh'))|%(has_tag('LOCAL'))\n"),
        ("overwrite", r"%(account)|%(tag('Project'))|%(has_tag('Proj'))|%(tag(/Project/))\n"),
        ("mask", r"%(account)|%(has_meta(/project/, /main/))|%(tag(/Proj/, /main/))\n"),
        ("parent", r"%(account)|%(parent.has_meta('Project'))|%(parent.tag('project'))\n"),
    ]:
        yield "tags/" + key, source, ["reg", "-F", fmt], None
    yield "tags/limit", source, ["reg", "-l", "has_meta(/project/, /leaf/)", "-F", r"%(account)\n"], None
    journal = """2024/02/01 Store
    ; Rate:: 2 * 4
    ; Valid:: 1 < 2
    ; Alpha: alpha
    ; Title:: 'example'
    A  $10  ; - Rate:: 4 + 1
    B  $20  ; x Rate:: 0
    C  $30  ; no Rate:: 5
    D
"""
    for key, fmt in [
        ("typed", r"%(account)|%(tag('Rate') + 3)|%(tag('Valid'))|%(tag('Title'))\n"),
        ("typed-mask", r"%(account)|%(tag(/Rate/, /5/))|%(tag(/Alpha|Rate/))\n"),
        ("typed-math", r"%(account)|%(amount * tag('Rate'))\n"),
        ("absent", r"%(amount - tag('Empty'))|%(tag('Empty') - amount)|%(1 + tag('Empty'))\n"),
    ]:
        yield "tags/" + key, journal, ["reg", "-F", fmt], None
    layered = """apply tag Place: outer
apply tag PLACE: inner

2024/01/01 Shop
    ; Place: local
    Debit  $5  ; Place: child
    Credit

2024/01/02 Shop
    Cash  $6
    Bank

end tag
end tag
"""
    yield "tags/layers", layered, ["reg", "-F", r"%(account)|%(tag('place'))\n"], None
    yield "tags/column", layered, ["reg", "--meta", "place"], None
    yield "tags/fixed", layered, ["reg", "--meta", "Place:7"], None
    yield "tags/narrow", layered, ["reg", "--meta", "place", "--meta-width", "+3"], None
    yield "tags/query", layered, ["reg", "%place=local", "-F", r"%(account)\n"], None
    yield "tags/group", journal, ["reg", "--group-by", "tag(/Rate/, /5/)", "-F", r"%(account)\n"], None
    auto = """= /Expenses/
    ; Category:: payee
    ; Source:: account
    ; Net:: amount
    (Budget)  0.25

2024/01/15 Store
    Expenses:Food  $40.00
    Assets:Cash
"""
    yield "tags/auto", auto, ["reg", "-F", r"%(tag('Source'))|%(tag('Net'))|%(tag('Category'))|%(has_tag('Category'))\n"], None
    earlier = """2024/01/15 Store
    ; Size:: 2
    ; Size:: tag('Size') + 3
    ; Earlier:: tag('Color')
    ; Color: green
    ; Later:: tag('Color')
    Food  $10  ; Size:: tag('Size') + 1
    Tax  $4  ; Color: red
    Cash
"""
    yield "tags/scope", earlier, ["reg", "-F", r"%(account)|%(tag('Size'))|%(tag('Earlier'))|%(tag('Later'))\n"], None
    accent = """2024/01/01 Cafe
    ; Crédit: café
    Food  $10
    Cash
"""
    yield "tags/fold", accent, [
        "reg", "--ignore-diacritics", "-F",
        r"%(tag('Credit'))|%(tag(/Credit/))|%(tag('Crédit'))|%(has_tag(/Credit/, /cafe/))\n",
    ], None
    for key, term in (("exact", "%place==local"), ("exact-case", "%place==LOCAL"), ("regex", "%place=LOC")):
        yield "tags/" + key, layered, ["reg", term, "-F", r"%(account)\n"], 0 if key == "exact-case" else None


def auto_cases():
    """Exercise Ledger's paired amount and cost projections of automated postings."""
    def entry(units, actions, payment=""):
        rows = "".join(f"    {account}    {amount}\n" for account, amount in actions)
        return (
            f"= /Power/\n{rows}\n2025/07/01 Cabin\n"
            f"    Expenses:Power    {units}\n    Assets:Bank{payment}\n"
        )

    for key, units, factor in (
        ("refund", "-12 kWh @@ 6.00 CAD", "(-amount)"),
        ("per-unit", "12 kWh @ 0.52 CAD", "(amount * 0.5)"),
        ("reverse", "12 kWh @@ 6 CAD", "-2"),
        ("fraction", "-24 kWh @@ 8.40 CAD", "0.25"),
        ("fixed", "12 kWh @@ 6 CAD", "3 kWh"),
    ):
        src = entry(units, [("(Memo)", factor)])
        yield f"auto-{key}-register", src, ["reg", "--generated"], None
        yield f"auto-{key}-basis", src, ["reg", "-B", "Memo"], None
        yield f"auto-{key}-cost", src, ["reg", "--format", "%(amount) %(cost)\\n", "Memo"], None

    for key, amount, payment in (("implicit", "(amount)", ""), ("written", "(a)", "    -6.00 CAD")):
        src = entry("12 kWh @@ 6.00 CAD", [("Copy", amount), ("Counter", "(-b)")], payment)
        yield f"auto-pair-{key}", src, ["reg"], None
        yield f"auto-pair-{key}-basis", src, ["reg", "-B"], None

    src = entry("-12 kWh @@ 6.00 CAD", [("Rebate", "(-amount)")])
    yield "auto-negative-remainder", src, ["bal"], 1
    src = entry("12 kWh @ 0.50 CAD", [("Rebate", "1")])
    yield "auto-unit-remainder", src, ["bal"], 1
    src = entry("10.00 CAD", [("Rebate", "0.0001")])
    yield "auto-subcent-balance", src, ["bal", "--flat"], None
    yield "auto-subcent-register", src, ["reg"], None
    yield "auto-subcent-unrounded", src, ["reg", "--unround"], None
    yield "auto-subcent-empty", src, ["reg", "--empty"], None

    # Generated cost expressions lose insignificant trailing zeros. The
    # inferred payment retains the scale of the original quote.
    src = entry("8 kWh @@ 7.50 CAD", [("Rebate", "-1"), ("Offset", "(b)")])
    yield "auto-calculated-cost", src, ["reg"], None
    yield "auto-calculated-basis", src, ["reg", "-B", "Rebate"], None
    yield "auto-calculated-balance", src, ["bal", "--flat"], None
    src = entry("6 kWh @ 0.5 CAD", [("(Memo)", "(a * -0.5)")])
    yield "auto-fractional-basis", src, ["bal", "-B", "--flat", "Memo"], None


def scope_cases():
    # A posting annotation must not change a transaction-level typed value.
    for i, tag in enumerate(("date", "cleared", "pending", "payee", "code")):
        for j, marker in enumerate(("", "* ", "! ")):
            src = (f"2024/01/01=2024/01/03 {marker}(CC) Shop  ; Flag:: {tag}\n"
                   "    * A  $4  ; [2024/01/02=2024/01/04]\n"
                   "    ! B  $2\n    C\n")
            for k, args in enumerate(([], ["--effective"])):
                yield f"scope/{i}/{j}/{k}", src, ["reg", *args, "-F", r"%(account)|%(tag('Flag'))|%(parent.tag('Flag'))\n"], None
    for i, (body, test) in enumerate((("Day:: date", 'tag("Day") != [2024/01/02]'),
                                       ("Paid:: cleared", "!has_tag(/Paid/, /true/)"))):
        src = f"2024/01/01 X  ; {body}\n    * A  $4  ; [2024/01/02]\n    B\n"
        yield f"scope/bal/{i}", src, ["bal", "-l", test], None
    for i, predicate in enumerate(("amount > 2", "amount> 2", "expr amount > 2", "amount <= -2", "amount<= -2")):
        src = (f"= {predicate}\n    Expenses:Fee  0.1\n    Assets:Cash  -0.1\n\n"
               "2024/01/01 Shop\n    Expenses:Food  $10\n    Assets:Cash\n")
        yield f"predicate/{i}", src, ["bal"], None
    for i, name in enumerate(("Budget:$payee", "Budget:$payee:Fee", "Budget:$account2")):
        src = (f"= /Food/\n    {name}  1\n    Assets:Cash  -1\n\n"
               "2024/01/01 Shop\n    Expenses:Food  $10\n    Assets:Cash\n")
        yield f"template/{i}", src, ["bal"], 1 if i == 1 else None


def field_cases():
    for i, note in enumerate(("  ;inline", "\n    ; One\n    ; Two", "  ;   spaced\n    ; next", "\n    ; UUID: 0a1b2c")):
        src = f"2024/01/01 Grocer{note}\n    A    $9\n    B\n"
        fmt = r"%(join(parent.note))|%(join(parent.comment))|%(parent.filebase)|%(parent.filepath)|%(parent.filename)\n"
        yield f"parent/{i}", src, ["reg", "-F", fmt], None
    for i, criterion in enumerate(("amount < $25", "amount < $35.0", "amount > $200.000", "amount < 1")):
        src = (f"account A\n    assert {criterion}\n\n"
               "2024/01/01 Grocer\n    A    $50.00\n    B\n")
        yield f"account/{i}", src, ["reg"], 1
    journal = ("2024/01/01 (ID) Secret Person  ; Shop: Grocery\n    ; :hidden:\n"
               "    Assets:Bank    $2  ; Task: bread\n    Equity\n\n"
               "2024/01/03 Friend\n    Assets:Bank    $3\n    Equity\n")
    for i, fmt in enumerate((r"%(tag('Shop'))|%(meta('Task'))|%(code)|%(note)\n",
                             r"%(has_meta('hidden'))|%(has_tag('Task'))\n")):
        yield f"anonymous/{i}", journal, ["reg", "--anon", "-F", fmt], None


def definition_cases():
    body = """2024/04/15 Corner Store
    Expenses:Food  $10.00
    Assets:Cash
"""
    show = ["reg", "-F", r"%(account)|%(amount)\n"]
    def source(lines):
        return lines + "\n\n" + body
    yield "define/directives", source("""def twice(v) = v * 2
define base = 3
eval adjusted = twice(base)
check adjusted == 6
assert twice(4) == 8"""), ["reg", "-F", r"%(base)|%(adjusted)|%(twice(amount))\n"], None
    yield "define/unused", source("""define spare(x) = missing(x)
define unused = 10 / 0"""), show, None
    yield "define/binding", source("""define factor = 4
define original = factor + 1
define current(x) = x + factor
define factor = 9"""), ["reg", "-F", r"%(original)|%(current(1))|%(factor)\n"], None
    yield "define/forward", source("""define early = later + 1
define forward(x) = x + later
define later = 19"""), ["reg", "-F", r"%(early)|%(forward(3))\n"], None
    yield "define/redefine", source("""define step = 5
define step = step + 3"""), ["reg", "-F", r"%(step)\n"], None
    yield "define/scope", source("""define factor = 99
define scale(factor) = amount * factor
define shop(p) = payee =~ p
define plus(v, delta) = v + delta"""), [
        "reg", "-l", "shop(/Store/)", "-F", r"%(factor)|%(scale(3))|%(plus(quantity(amount), 7))\n",
    ], None
    tags = source("""define rate = 2
define scale(x) = x * rate""").replace("    Expenses:", "    ; Result:: scale(7)\n    Expenses:")
    yield "define/tag", tags + "\ndefine rate = 5\n", ["reg", "-F", r"%(tag('Result'))|%(scale(7))\n"], None
    yield "define/account", source("""define allowed() = payee =~ /Store/
account Expenses:Food
    assert allowed()
    check amount > 0"""), show, None
    yield "define/warn", source("""define rate = 2
check rate == 3"""), show, "warning"
    yield "define/reject", source("""define rate = 2
assert rate == 3
assert rate == 4"""), show, 2
    yield "define/failed-account", source("""define allowed() = payee =~ /Hotel/
account Expenses:Food
    assert allowed()"""), show, 1
    yield "define/account-redefine", source("""define allowed() = payee =~ /Store/
account Expenses:Food
    assert allowed()""") + "\ndefine allowed() = payee =~ /Hotel/\n", ["reg", "-F", r"%(allowed())\n"], None
    yield "define/early-call", source("""define factor = 4
define times(x) = factor * x
assert times(3) == 12
define factor = 7
check times(2) == 14"""), ["reg", "-F", r"%(times(quantity(amount)))\n"], None


def string_cases():
    """String-valued register amounts concatenate before display filters."""
    trip = """2025/06/01 Taxi
    Costs:Fare    $1.00  ; Route: A
    Costs:Fees    $-2.50  ; Route: BC
    Assets:Bank

2025/06/02 Bus
    Costs:Fare    $0.00  ; Route: 0
    Assets:Bank

2025/06/03 Train
    Costs:Fare    $4.00
    Assets:Bank

2025/06/04 Walk
    Costs:Fare    $3.00  ; Route: D
    Assets:Bank
"""
    lots = """2025/06/01 Order
    Assets:Stock    3 ACME {$2.00} (first)
    Assets:Cash    $-6.00

2025/06/02 Transfer
    Assets:Stock    1 ACME
    Assets:Other

2025/06/03 Order
    Assets:Stock    2 ACME {$3.00} (second)
    Assets:Cash    $-6.00
"""
    fields = r"%t|%T|%(amount)|%(display_amount)|%(total)|%(display_total)|%(count)\n"
    for name, journal, mask, expr in (
        ("tag", trip, "Costs", 'tag("Route")'),
        ("lot", lots, "Stock", "lot_tag(amount)"),
        ("str", trip, "Costs", "str(amount)"),
        ("literal", trip, "Costs", '"0"'),
    ):
        for i, args in enumerate(([], ["-E"], ["-F", fields], ["-E", "-F", fields], ["--tail", "1"])):
            yield f"string-{name}-{i}", journal, ["reg", mask, "--amount", expr, *args], None

    route = ["reg", "Costs", "--amount", 'tag("Route")']
    for name, args in (
        ("display", ["--display", 'total == "ABC0"']),
        ("display-amount", ["--display", 'display_amount == "BC"']),
        ("limit", ["-l", "amount >= 0"]),
        ("sorted", ["--sort", "-date", "-F", fields]),
        ("heading", ["--head", "1", "-F", r"%A:%t:%T\n"]),
        ("width", ["--amount-width", "5", "--total-width", "8"]),
        ("total", ["--total", 'total + "!"', "-F", fields]),
        ("expressions", ["-F", r"%(amount_expr) %(total_expr) %(display_amount + '!') %(total + '!')\n"]),
        ("initial-null", ["-E", "-F", fields, "--sort", "-amount", "-l", "amount >= 3"]),
    ):
        yield f"string-{name}", trip, [*route, *args], None

    for name, expr, status in (
        ("empty", '""', 0),
        ("absent", 'tag("Missing")', 0),
        ("empty-zero", 'amount > 0 ? "" : "0"', None),
        ("string-then-number", 'amount > 0 ? "X" : amount', None),
        ("number-then-string", 'amount > 0 ? amount : "X"', 1),
        ("zero-then-string", 'amount > 0 ? 0 : "X"', 1),
    ):
        yield f"string-{name}", trip, ["reg", "Costs", "-t", expr], status
    yield "string-invert", trip, [*route, "--invert"], 1
    yield "string-short-display", trip, [*route, "--display", 't == "BC" and T == "ABC"'], None
    yield "string-short-format", trip, [*route, "-F", r"%(t + '!') %(T + '!')\n"], None
    yield "string-numeric-total", trip, [*route, "--total", "amount", "-F", fields], None
    yield "string-unicode", trip.replace("Route: BC", "Route: 北京"), [*route, "-F", fields], None


def late_cases():
    fields = ("date", "primary_date", "actual_date", "aux_date", "effective_date", "uncleared")
    for owner in ("parent", "post"):
        for i, key in enumerate(fields):
            for j, (first, second) in enumerate((("Day:: "+key, "[2024/01/02=2024/01/04]"),
                                                  ("[2024/01/02=2024/01/04]", "Day:: "+key))):
                notes = f"  ; {first}\n    ; {second}"
                parent = notes if owner == "parent" else ""
                posting = notes if owner == "post" else ""
                src = f"2024/01/01=2024/01/03 X{parent}\n    * A  $4{posting}\n    B\n"
                for k, args in enumerate(([], ["--effective"])):
                    yield f"late/{owner}/{i}/{j}/{k}", src, ["reg", *args, "-F", r"%(account)|%(date)|%(tag('Day'))\n"], None
        parent = "  ; Day:: date\n    ; [2024/01/02]" if owner == "parent" else ""
        posting = "" if parent else "  ; Day:: date\n    ; [2024/01/02]"
        src = f"2024/01/01 X{parent}\n    A  $4{posting}\n    B\n"
        yield f"late/{owner}/balance", src, ["bal", "-l", 'tag("Day") != [2024/01/02]'], None


def average_cases():
    entries = ("2024/01/01 Shop\n    A  $4\n    B\n\n2024/01/02 Train\n    A  $0\n    B\n\n"
               "2024/01/03 Meals\n    A  $8\n    B\n")
    for i, flags in enumerate(([], ["--average"], ["--deviation"], ["--percent"], ["--empty"], ["--unround"])):
        yield f"zero/{i}", entries, ["reg", "A", "-t", "amount", *flags, "-F", r"%t|%T\n"], None
    for i, variable in enumerate(("scale(2)", "fee", "due")):
        journal = "define scale(v) = amount * v\ndefine fee = scale(2)\ndefine due = fee\n\n" + entries
        yield f"function/{i}", journal, ["reg", "-t", variable, "-F", r"%t|%T\n"], None

    source = "2024/01/01 X\n    ; Other:: 1\n    A  $4\n    B\n"
    yield "anonymous/literal", source, ["bal", "--anon", "--sort", "total", "-F", r"tag(%(total)\n"], None


def print_cases():
    for size in (1, 35, 36, 37, 38, 48):
        for i, gap in enumerate(("", " ", "  ")):
            journal = f"= /^Food/\n    ;{gap}{'X'*size}\n    (Budget)    -1\n\n2024/01/01 Shop\n    Food    $10\n    Cash\n"
            yield f"comment/{size}/{i}", journal, ["print"], None


def anonymous_guards():
    """Koven intentionally rejects broader anonymous formats accepted upstream."""
    source = ("2024/01/01 (CODE) Hidden Payee  ; Shop: Coffee\n"
              "    A  $4  ; Secret: private\n    B\n")
    for i, fmt in enumerate((r"tag( %(note)|%(code)\n", r"%%(tag('Shop'))|%(note)\n",
                             r"\%(tag('Shop'))|%(code)\n", r"%(code)%(note)\n",
                             r"%(tagged('Shop'))\n", r"%(tag('Shop'))%N\n")):
        yield f"literal/{i}", source, ["-F", fmt]
    safe = r"%(tag('Shop'))|%(code)|%(note)\n"
    for i, expr in enumerate(("account", "parent.note", "payee", "note + 'x'", "tag(account)",
                              "tag('Shop' + 'x')", "tag(/Shop/)", "tag('Shop') + payee", "parent.tag('Shop')")):
        yield f"expression/{i}", source, ["-F", f"%({expr})" + safe]
    for i, flags in enumerate((["--sort", "amount"], ["--display", "amount"], ["--limit", "true"],
                               ["--by-payee"], ["--lots"])):
        yield f"flags/{i}", source, ["-F", safe, *flags]
    for i, extra in enumerate(("Computed:: amount", "UUID: private", "Payee: private")):
        yield f"source/{i}", source.replace("Secret: private", extra), ["-F", safe]


def export_cases():
    for i, note in enumerate(("  ; Ref: 9", "\n    ; Ref: 9", "  ;Ref: 9\n    ; Ref2: 4", "")):
        for j, action in enumerate(("", "    (Budget)    1\n", "    (Budget)    1  ; Plan: 4\n")):
            src = ("= /^Food/\n    ; Tax: 7\n" + action +
                   "\n2024/01/01 Shop\n    Food    $10" + note + "\n    Cash\n")
            for k, flags in enumerate(([], ["--generated"])):
                yield f"export/{i}/{j}/{k}", src, ["print", *flags], None
    journal = ("= /^Food/\n    ; Tax: 7\n\n= /^Food/\n    ; Total: 2\n\n"
               "2024/01/01 Shop\n    Food    $10  ; Ref: 9\n    Cash\n")
    yield "export/two", journal, ["print"], None
    yield "export/lookup", journal, ["reg", "-F", r"%(note)|%(tag('Tax'))|%(tag('Total'))\n"], None
    # A blank continuation belongs to the original note. Repeating
    # the increment would silently turn $3 into $5 on the next import.
    for i, blank in enumerate((";", ";\n    ;")):
        src = ("= /^Food/\n    ; Tax: 7\n\n2024/01/01 Shop\n    Food    $10  ; Count:: $1\n"
               f"    {blank}\n" + '    ; Count:: tag("Count") + $2\n    Cash\n')
        yield f"export/blank/{i}", src, ["print"], None
        yield f"export/blank-note/{i}", src, ["reg", "Food", "-F", r"%(note)\n"], None
