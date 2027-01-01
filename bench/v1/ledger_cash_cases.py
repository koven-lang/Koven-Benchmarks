"""Register expressions and extreme rounded payments for ledger_cash_checks."""

HEADER = "commodity $\n    format $1.00\n\n"
DETAIL = r"%a|%t|%T|%(total)|%(T)|%(display_total)|%(total_expr)|%(quantity(total))|%(unround(total))\n"
MODES = (("plain", []), ("round", ["--round"]), ("unround", ["--unround"]))


def trade(units="0.5", cost="@@ $12.34", day=1):
    return f"2024/01/{day:02d} Trade\n    Stock    {units} XYZ {cost}\n    Cash\n\n"


def receipt(day, amount):
    return f"2024/01/0{day} Other\n    Cash  {amount}\n    Equity\n\n"


def purchase(day, price):
    return f"2024/01/0{day} Tr\n    Stock  1 A @ ${price}\n    Cash\n\n"


def scalar_cases():
    # A cancelled amount retains its symbol until the first change of currency.
    first = receipt(1, "$1")
    for name, source in (
        ("cancel", first), ("again", first + receipt(2, "$2")),
        ("suffix", receipt(1, "1.00 USD")), ("two", first + receipt(2, "1.00 USD")),
        ("prefix", receipt(1, "EUR 1.23")), ("unicode", receipt(1, "1.23€")),
    ):
        for mode, flags in MODES:
            yield f"scalar-{name}/{mode}", source, ["reg", *flags, "-F", DETAIL]

    for price in ("1.234", "1.236", "0.003"):
        trade = purchase(1, price)
        for amount in ("1.00", "1.23", "1.24", "-2.00"):
            source = trade + receipt(2, "$" + amount)
            for mode, flags in MODES:
                for label, header in (("plain", ""), ("declared", HEADER)):
                    key = f"scalar-{price}/{amount}/{mode}/{label}"
                    yield key, header + source, ["reg", "Cash", *flags, "-F", DETAIL]

        other = receipt(3, "$2")
        for name, source in (
            ("repeat", trade + purchase(2, price)), ("receive", trade + receipt(2, "$1000")),
            ("after-zero", first + purchase(2, price) + other),
            ("repeated", trade + purchase(2, price) + other),
            ("integral", trade + purchase(2, "1.23") + other),
        ):
            for mode, flags in MODES[:2]:
                key = f"mixed-{name}/{price}/{mode}"
                yield key + "/cash", HEADER + source, ["reg", "Cash", *flags, "-F", r"%a|%t|%T\n"]
                for label, options in (("default", []), ("lots", ["--lots"])):
                    yield key + "/" + label, HEADER + source, ["reg", *options, *flags, "-F", r"%a|%t|%T|%(total)\n"]

    # A balance retains its entries after cancellation. A zero amount
    # discarded at the initial change of commodity behaves differently.
    eur = receipt(2, "5.00 EUR") + receipt(3, "-5.00 EUR")
    for name, start in (("native", receipt(1, "$1.00")), ("payment", purchase(1, "1.236")),
                        ("zero", receipt(1, "$0.00"))):
        for mode, flags in MODES:
            source = HEADER + start + eur + receipt(4, "$3.00")
            yield f"retained-{name}/{mode}", source, ["reg", "Cash", "--empty", *flags, "-F", r"%T|%(quantity(total))\n"]


MAXIMUM = '9223372036.854775807'
ROUND_FIELDS = r'%a|%t|%T|%(amount)|%(total)|%(unround(amount))|%(unround(total))|%(quantity(amount))|%(quantity(total))\n'


def rounded_cases():
    for precision in (1, 3, 6, 8):
        header = 'commodity $\n    format $1.' + '0' * precision + '\n\n'
        for units, back in [('0.5', '-0.5'), ('-0.5', '0.5')]:
            first = trade(units, '@@ $' + MAXIMUM)
            cancel = trade(back, '@@ $' + MAXIMUM, day=2)
            tie = '0.' + '0' * (precision - 1) + '15'
            for label, data in (
                ('single', first),
                ('return', first + trade(back, '@@ $' + tie, day=2)),
                ('cancel', first + cancel),
                ('resume', first + cancel + trade(back, '@@ $' + tie, day=3)),
            ):
                key = f'{precision}/{units}/{label}'
                yield key + '/reg', header + data, ['reg', 'Cash', '--round', '-F', ROUND_FIELDS]
                yield key + '/bal', header + data, ['bal', 'Cash', '--round']

    header = 'commodity $\n    format $1.0\n\n'
    for units in ['0.5', '-0.5']:
        # Each rounded posting fits separately, but their rounded sum does not.
        split = trade(units, '@@ $4611686018.35') + trade(units, '@@ $4611686018.5', day=2)
        sign = '' if units == '0.5' else '-'
        receipt = trade(units, '@@ $' + MAXIMUM) + f'2024/01/02 Return\n    Cash    ${sign}1\n    Equity\n'
        for label, source in [('split', split), ('receipt', receipt)]:
            key = f'{label}/{units}'
            yield key + '/lots', header + source, ['reg', '--round', '--lots', '-F', r'%a|%t|%T|%(total)\n']
            yield key + '/reg', header + source, ['reg', 'Cash', '--round', '-F', ROUND_FIELDS]
            yield key + '/bal', header + source, ['bal', 'Cash', '--round', '-F', r'%t|%T|%(amount)|%(total)|%(unround(total))\n']

    # Cross-commodity sorting still compares a common unit.
    order = header + trade('0.5', '@@ $1.789') + '2024/01/02 Bill\n    Bank    EUR-0.50\n    Equity\n'
    yield 'sorted/normal', order, ['bal', '--sort', 'total', '--round']

    for units in ('0.5', '-0.5'):
        for value in (MAXIMUM, '1.789'):
            source = header + 'commodity EUR\n    format EUR1.00\n\n' + trade(units, '@@ $' + value)
            source += trade('1', '@@ $0.506', day=2).replace('$', 'EUR').replace('Cash', 'Bank')
            yield f'sorted/{units}/{value}', source, ['bal', '--sort', 'quantity(total)', '--round']


def guard_cases():
    header = 'commodity $\n    format $1.0\n\n'
    for units in ['0.5', '-0.5']:
        for command in ['reg', 'bal']:
            for label, data in [
                ('literal', trade(units, '@@ $9223372036.854775808')),
                ('sum', trade(units, '@@ $' + MAXIMUM) + trade(units, '@@ $0.11', day=2))
            ]:
                yield f'{units}/{command}/{label}', header + data, [command, 'Cash', '--round']


def additional():
    yield from scalar_cases()
    for name, source, args in rounded_cases():
        yield "rounded/" + name, source, args
    for name, source, args in guard_cases():
        yield "reject/" + name, source, args
