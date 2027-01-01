"""Replay #524, shape and fixated-cost assertions plus focused price matching cases.

python3 -B ledger_fuzzy_checks.py CANDIDATE UPSTREAM_BIN REPO REPORT.json
"""
from collections import Counter
import json
from pathlib import Path
import shlex
import sys

from ledger_lot_checks import digest, evidence, journal, run
from ledger_matching import READER, verify


FILES = ("524", "lot-fuzzy-match-shape", "lot-fixated-cost-fuzzy")
IDENTITY = "1df6a7e55293be1fa0594fbca942c050cfd1a7cbb6a425444d156e774b19cbdc"


def originals(repo, reader):
    for name in FILES:
        path = repo / "test/regress" / (name + ".test")
        with reader.RegressFile(path) as entry:
            while case := entry.read_test():
                expected = case.exitcode, "".join(case.output).encode(), "".join(case.error or []).encode()
                yield "original", f"{path.name}#{entry.line_num}", path, shlex.split(case.command), expected


def derived():
    computed = "23 ABC @@ $23.60"
    typed = "10 ABC {$1.03} [2024/01/01]"
    fixed = "23 ABC @@ =$23.60"
    named = "10 ABC {=$1.03} [2024/01/01]"
    # The first annotation can be outside the report. Check which price and
    # calculated flags survive, including the exact lookup when fixing a cost.
    for label, a, b in (("computed", computed, typed), ("typed", typed, computed),
                        ("fixed", fixed, named), ("named", named, fixed)):
        data = journal((1, "One", a), (1, "Two", b))
        for command in ("bal Assets --lots", "bal Two --lots-actual", "reg Two --lots", "print"):
            yield "order", label + "-" + command, data, command.split(), None

    # Precision is carried on the two quantities, independent of display.
    for label, a, b in (
        ("half-up", "1 ABC @ $1.025", typed),
        ("below-half", "1 ABC @ $1.024999", typed),
        ("integer", "1 ABC @ $1.5", "10 ABC {$2} [2024/01/01]"),
        ("trailing-zero", computed, "10 ABC {$1.030} [2024/01/01]"),
        ("six-places", computed, "10 ABC {$1.026087} [2024/01/01]"),
        ("truncated", computed, "10 ABC {$1.026086} [2024/01/01]"),
        ("finer-typed", "1 ABC @ $1.03", "10 ABC {$1.030000001} [2024/01/01]"),
        ("finer-distinct", "1 ABC @ $1.03", "10 ABC {$1.026} [2024/01/01]"),
    ):
        yield "precision", label, journal((1, "One", a), (1, "Two", b)), ["bal", "Two", "--lots"], None

    # Two rounded matches are ambiguous. Repeated sightings of the same
    # annotation are one candidate. An exact match wins before rounding.
    near = "1 ABC @ $1.026"
    other = "1 ABC @ $1.027"
    exact = "1 ABC @ $1.03"
    fine = "1 ABC {$1.026} [2024/01/01]"
    for label, amounts in (
        ("both-typed", (fine, typed)),
        ("both-computed", (near, exact)),
        ("ambiguous", (near, other, typed)),
        ("ambiguous-reversed", (other, near, typed)),
        ("repeated", (near, near, typed)),
        ("exact-wins", (near, exact, typed)),
        ("unique", (near, "1 ABC @ $1.038", typed)),
        ("repeated-reference", (computed, typed, typed)),
        ("typed-ambiguity", (typed, "1 ABC {$1.0} [2024/01/01]", computed)),
    ):
        data = journal(*[(1, account, amount) for account, amount in zip(("One", "Two", "Three"), amounts)])
        yield "identity", label, data, ["bal", "Assets", "--lots", "--flat", "--no-total"], None

    # A fixed cost is looked up first as an ordinary cost. A tagged purchase
    # can similarly leave a calculated price in the pool without the tag.
    for label, a, b in (
        ("symbol", computed, "10 DEF {$1.03} [2024/01/01]"),
        ("currency", computed, "10 ABC {1.03 EUR} [2024/01/01]"),
        ("other-date", computed, "10 ABC {$1.03} [2024/01/02]"),
        ("no-date", computed, "10 ABC {$1.03}"),
        ("tag", computed, typed + " (L1)"),
        ("same-tag", "23 ABC (L1) @@ $23.60", typed + " (L1)"),
        ("tagged-cost", "23 ABC (L1) @@ $23.60", typed),
        ("fixed-reference", computed, named),
        ("fixed-cost", fixed, typed),
        ("fix-after-typed", typed, fixed),
    ):
        yield "shape", label, journal((1, "One", a), (1, "Two", b)), ["bal", "Assets", "--lots", "--flat"], None

    # The same sale must consume the named lot and book its actual basis
    # under each implicit matching policy, even when the typed price differs.
    sale = "-15 ABC {$1.03} [2024/01/01] @@ $24.00"
    data = b"D $1.00\n\n" + journal((1, "One", computed), (2, "One", sale)).replace(b"Equity", b"Opening", 1)
    for policy in ("none", "fifo", "lifo"):
        for command in ("bal One --lots", "bal Equity", "reg One --lots"):
            yield "policy", policy + "-" + command, data, ["--lot-matching", policy, *command.split()], None

    # The identity used to display a lot and its settlement amount can differ.
    named = "10 ABC {$1.03} [2024/01/01]"
    total = "23 ABC @@ $23.60"
    exact = "10 ABC {$1.026087} [2024/01/01]"
    for label, amounts in (
        ("typed-equal", (exact, total)),
        ("calculated-equal", (total, exact)),
        ("written-before", (named, total)),
        ("written-before-fixed", (named, "23 ABC @@ =$23.60")),
        ("fixed-equal", ("10 ABC {=$1.03} [2024/01/01]", "1 ABC @ =$1.03")),
        ("same-rate-tagged", (named, "23 ABC (x) @@ $23.60")),
        ("padded-units", ("23.00 ABC @@ $23.60", named)),
        ("below-midpoint", ("3 ABC @@ $3.000001499", "1 ABC {$1.000001} [2024/01/01]")),
        ("at-midpoint", ("3 ABC @@ $3.000001500", "1 ABC {$1.000001} [2024/01/01]")),
        ("round-to-zero", ("1 ABC @ $0.004", "1 ABC {$0.00} [2024/01/01]")),
        ("same-typed-first", (exact, total, named)),
        ("same-computed-first", (total, exact, named)),
    ):
        data = journal(*[(1, account, amount) for account, amount in zip(("One", "Two", "Three"), amounts)])
        for command in ("print", "bal Assets --lots --flat --no-total", "bal Assets --lots-actual --flat --no-total",
                        "bal Assets --basis --flat --no-total"):
            if label == "written-before" and command == "print":
                continue  # Already covered by the typed-first order case.
            yield "origin", label+"-"+command, data, command.split(), None

    # An intermediate ordinary lot can originate from a fixed or tagged
    # purchase. Reports without tags must still remember its calculated origin.
    for label, first, second in (
        ("from-fixed", fixed, typed),
        ("from-tag", "23 ABC (x) @@ $23.60", typed),
        ("from-calculated", computed, exact),
        ("from-rounded", computed, typed),
        ("from-named", typed, computed),
        ("from-exact", exact, computed),
    ):
        data = journal((1, "One", first), (1, "One", second))
        for command in ("bal One --lots-actual", "bal One --basis"):
            yield "aggregate", label+"-"+command, data, command.split(), None

    # Settling a fixed holding must not insert an ordinary price. Conversely,
    # merely reading an unrelated trade must not force its unit rate into range.
    for label, trade in (("per-unit", "@"), ("total", "@@")):
        for marker in ("", "="):
            data = journal((1, "One", f"1 ABC {{=$1}} {trade} $1.026"),
                           (1, "Two", f"10 ABC {{{marker}$1.03}} [2024/01/01]"))
            for command in ("bal Assets:Two --basis", "print"):
                yield "fixed", label+marker+"-"+command, data, command.split(), None
    for label, trade in (("dated-settlement", "1 ABC @ $2 [2023/12/30]"),
                         ("large-rate", "0.000000001 ABC @@ $100")):
        for suffix in (False, True):
            data = journal((1, "One", trade))
            if suffix:
                data += journal((2, "Two", "2 XYZ {$4} [2024/01/01]"))
            yield "ordinary", f"{label}-{suffix}", data, ["bal"], None
    for digits in (3, 4):
        data = journal((1, "One", "3."+"0"*digits+" ABC @@ $3.014999999"),
                       (1, "Two", "10 ABC {$1.01} [2024/01/01]"))
        yield "ordinary", f"digits-{digits}", data, ["bal", "Assets:Two", "--basis"], None

    # A date typed on a cost survives even when the implicit price is hidden.
    for label, source in (("tag", "(x) @ $1.026"), ("fixed", "@ =$1.026")):
        for day in ("", "[2024/01/01] "):
            data = journal((1, "One", "1 ABC "+day+source), (1, "Two", typed))
            yield "dated", label+("-explicit" if day else "-implicit"), data, ["bal", "Assets:Two", "--lots-actual"], None

    for label, first, second in (
        ("comma", "10 ABC @@ $10,26", "10 ABC {$1,03} [2024/01/01]"),
        ("quoted", '10 ABC @@ "Lot-USD"10.26', '10 ABC {"Lot-USD"1.03} [2024/01/01]'),
    ):
        data = journal((1, "One", first), (1, "Two", second))
        yield "syntax", label, data, ["bal", "Assets:Two", "--basis"], None
    # A partly representable candidate still makes a rounded lookup ambiguous.
    data = journal((1, "One", "3.0000 ABC @@ $3.08"), (1, "Two", "1 ABC @ $1.027"), (1, "Three", typed))
    yield "syntax", "wide-tie", data, ["bal", "Assets:Three", "--basis"], None

    data = journal((1, "One", "0.333 ABC @ $1.25"), (1, "One", "0.333 ABC @ $1.25"), (1, "One", "1 XYZ"))
    yield "aggregate", "separate-symbol", data, ["bal", "Assets", "--basis"], None


def check(candidate, upstream, repo, output):
    verify(repo, [Path("test/RegressTests.py"), Path("test/LedgerHarness.py")], READER)
    sys.path.insert(0, str(repo / "test"))
    import RegressTests
    from LedgerHarness import LedgerHarness, sanitized_env
    RegressTests.harness = LedgerHarness(upstream, repo)
    options = ["--args-only", "--columns=80", "--now=" + RegressTests.NOW]
    env = sanitized_env()
    cases = [*originals(repo, RegressTests), *derived()]
    inventory = [(group, key, digest(source.read_bytes() if golden else source), args)
                 for group, key, source, args, golden in cases]
    identity = digest(json.dumps([options, inventory], separators=(",", ":")).encode())
    if len({(source, tuple(args)) for _, _, source, args in inventory}) != len(cases):
        raise ValueError("duplicate journal and command")
    if len(cases) != 140 or identity != IDENTITY:
        raise ValueError(("changed fuzzy inputs", len(cases), identity))
    rows, passed, total = {}, Counter(), Counter()
    for (group, key, source, args, golden), (_, _, fingerprint, _) in zip(cases, inventory):
        argv = [*options, "-f", source if golden else "-", *args]
        stdin = b"" if golden else source
        ref = run(upstream, argv, stdin, env)
        if key in rows or ref[0] or not ref[1] or ref[2] or (golden and ref != golden):
            raise ValueError(("invalid reference", key, args, ref, golden))
        actual = run(candidate, argv, stdin, env)
        row = rows[key] = dict(group=group, source=fingerprint, args=args, reference=evidence(ref),
                               candidate=evidence(actual), match=actual == ref)
        if actual != ref:
            row["diff"] = {stream: [a.decode(errors="replace"), b.decode(errors="replace")]
                           for stream, a, b in zip(("stdout", "stderr"), ref[1:], actual[1:]) if a != b}
        passed[group] += int(row["match"])
        total[group] += 1
    summary = {group: [passed[group], count] for group, count in total.items()}
    print(summary)
    with output.open("x") as out:
        json.dump(dict(identity=identity, summary=summary, cases=rows), out, indent=2, sort_keys=True)
        out.write("\n")
    return int(sum(passed.values()) != len(rows))


if __name__ == "__main__":
    sys.exit(check(*(Path(arg).resolve() for arg in sys.argv[1:])))
