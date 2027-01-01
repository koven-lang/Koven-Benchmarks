"""Compare Ledger transaction notes and separators across consecutive entries.

python3 -B ledger_parent_note_checks.py CANDIDATE UPSTREAM_BIN REPORT.json
"""
import json
from pathlib import Path
import sys
import tempfile

from ledger_lot_checks import digest, evidence, run


def parent_cases():
    # Keep each probe between annotated and unannotated entries to detect
    # stale parent fields. Test note and comment directly without join().
    for name, suffix in (
        ("missing", ""), ("empty", "  ;"), ("spaces", "  ;   "), ("tab", "\t;"),
        ("trim", "  ;\t text \t"), ("next", "\n    ;"), ("blank", "  ;\n    ;\n    ;"),
        ("leading", "\n    ;\n    ; first"), ("trailing", "  ; first\n    ;"),
        ("middle", "  ; first\n    ;  \n    ; second"), ("tabs", "\t ;x\n\t;\ty"),
        ("literal", ";name"), ("single", " ;name"), ("both", " ;name  ;x;y"),
        ("short", "  ;123456789012345"), ("long", "  ;1234567890123456"),
        ("newline", "  ;123456789012345\n    ;"), ("utf8", "  ;测试字符串"),
        ("mixed", "  ;123456789012中"), ("multiline", "\n    ; abc\n    ; 中文备注"),
    ):
        yield name, ("2024/01/01 First  ; first\n    A  $1\n    B\n\n"
                     f"2024/01/02 Second{suffix}\n    A  $2\n    B\n\n"
                     "2024/01/03 Last\n    A  $1  ; posting\n    B\n").encode()
    yield "code", b"2024/01/01 * (A  ;B) Shop  ; test\n    A  $1\n    B\n"
    # Ledger ignores the duplicate UUID. The next accepted entry reuses its id.
    yield "duplicate", (b"2024/01/01 Shop  ; UUID: abc\n    A  $1\n    B\n\n" * 2 +
                        b"2024/01/02 Last\n    A  $2\n    B\n")


TAG_QUERY = ["reg", "A", "-F", r'[%(tag("color"))]|[%(has_tag("color"))]|[%(has_tag("foo"))]|[%(tag("size"))]\n']


def cases():
    fields = ["-F", r"[%(payee)]|[%(parent.note)]|[%(parent.comment)]\n"]
    for name, data in parent_cases():
        yield name, data, ["reg", *fields]

    # A literal semicolon must never set the note's position or spacing.
    for label, title in (("code", "(A  ;B) Shop"), ("payee", "Shop;Ltd")):
        for style, suffix in (
            ("none", ""), ("inline", "  ; note"), ("empty", "  ;"),
            ("indent", "\n    ; note"), ("empty-indent", "\n    ;"),
            ("leading", "  ;\n    ; note"), ("trailing", "  ; note\n    ;"),
            ("spaces", "  ;  note"), ("tabs", "\t;\tnote"),
        ):
            data = f"2024/01/02 {title}{suffix}\n    A  $2\n    B\n".encode()
            for command in (["print"], ["xact", "Shop"]):
                yield f"{command[0]}/{label}/{style}", data, command
            if style in ("inline", "empty", "indent", "empty-indent", "leading"):
                yield f"script/{label}/{style}", data, ["--script"]

    # A tab terminates the date. A semicolon at the start of the payee
    # still belongs to its name, just as it does after a single space.
    for label, suffix in (
        ("tab-literal", "\t;"), ("tab-text", "\t; note"), ("tab-payee", "\tShop  ; note"),
        ("tab-code", "\t(A  ;B) Shop;Ltd  ;"), ("date-only", ""), ("blank", "\t  "),
    ):
        data = f"2024/01/02{suffix}\n    A  $2\n    B\n".encode()
        for kind, command in (
            ("balance", ["bal"]), ("date", ["reg", "A", "-F", r"[%(date)] [%(amount)]\n"]),
            ("parent", ["reg", "A", *fields]), ("print", ["print"]),
        ):
            yield f"date/{label}/{kind}", data, command

    # Applied metadata is separate from the note and must survive printing
    # and copying, including the second command in the same draft session.
    for label, tags, suffix in (
        ("inline", ["color: red"], "  ; hi"), ("blank", ["color: red"], "  ;"),
        ("indent", ["color: red"], "\n    ; hi"), ("plain", ["foo"], "  ; hi"),
        ("override", ["color: red"], "  ; color: blue"), ("uuid", ["color: red"], "  ; UUID: abc"),
        ("nested", ["size: large", "color: red"], "  ; hi"),
    ):
        scope = "".join(f"apply tag {tag}\n" for tag in tags)
        data = (scope + f"2024/01/02 Shop{suffix}\n    A  $2\n    B\n" + "end apply tag\n" * len(tags)).encode()
        for command in (["print"], ["xact", "Shop"], ["--script"], ["reg", "A", *fields]):
            yield f"tags/{label}/{command[0]}", data, command

    # A packed list contributes one default per key. Check both positions
    # of the overridden key and preserve the remaining defaults in sorted order.
    for label, tags, suffix in (
        ("last", [":foo:color:"], "  ; color: blue"),
        ("first", [":color:foo:"], "  ; color: blue"),
        ("mixed", [":Foo:Color:"], "  ; Color: blue"),
        ("continued", [":foo:color:"], "  ; hi\n    ; color: blue"),
        ("flag", [":foo:color:"], "  ; :foo:"),
        ("sorted", [":z:foo:color:alpha:"], "  ; hi"),
        ("absent", [":foo:color:"], ""),
        ("empty", [":foo:color:"], "  ;"),
        ("nested", ["size: medium", ":foo:color:"], "  ; color: blue"),
        ("shadow", [":foo:color:", "color: blue"], "  ; hi"),
    ):
        scope = "".join(f"apply tag {tag}\n" for tag in tags)
        data = (scope + f"2024/01/02 Shop{suffix}\n    A  $2\n    B\n" + "end apply tag\n" * len(tags)).encode()
        for command in (["print"], ["xact", "Shop"], ["--script"], TAG_QUERY, ["reg", "A", *fields]):
            kind = "query" if command == TAG_QUERY else command[0]
            yield f"packed/{label}/{kind}", data, command

    # The clock entry takes the rejected transaction's id without parsing
    # another header. No empty note or UUID may carry over to Work.
    prior = "2024/01/01 Shop  ; UUID: abc\n    A  $1\n    B\n\n"
    clock = "i 2024/01/02 08:00:00 A  Work\no 2024/01/02 09:00:00\n"
    for label, ignored in (
        ("inline", "2024/01/01 Empty  ;\n\n"),
        ("indent", "2024/01/01 Empty\n    ;\n\n"),
        ("missing", "2024/01/01 Empty  ;\n    A\n\n"),
        ("duplicate", prior * 2),
        ("duplicate-empty", prior + prior.replace("; UUID", ";\n    ; UUID")),
    ):
        yield f"timelog/{label}", (ignored + clock).encode(), ["reg", "A", *fields]


def record(rows, name, command, data, expected, actual):
    if expected[0] or not expected[1] or expected[2] or name in rows:
        raise ValueError((name, expected))
    if actual != expected:
        print(name, expected, actual)
    rows[name] = dict(command=command, input=digest(data), reference=evidence(expected),
                      candidate=evidence(actual), match=actual == expected)


def main(candidate, reference, output):
    env = {"LC_ALL": "C", "TZ": "America/Chicago", "PATH": "/usr/bin:/bin"}
    binaries = [digest(exe.read_bytes()) for exe in (candidate, reference)]
    if binaries[0] == binaries[1]:
        raise ValueError("expected distinct executables")
    args = ["--args-only", "--columns=80", "--now=2024/06/15", "-f", "-"]
    rows = {}
    # A second draft copies the first draft, not the original header.
    commands = b"xact Shop\nxact Shop\n"
    with tempfile.NamedTemporaryFile() as script:
        script.write(commands)
        script.flush()
        for name, data, command in cases():
            argv = args + command
            if command == ["--script"]:
                argv.append(script.name)
            expected = run(reference, argv, data, env)
            actual = run(candidate, argv, data, env)
            record(rows, name, command, data, expected, actual)
            if name.startswith("packed/") and command[0] != "reg":
                # Read both rendered journals with upstream so the candidate's
                # own parser cannot mask a lost tag or overwritten value.
                readback = args + TAG_QUERY
                record(rows, name + "/readback", TAG_QUERY, expected[1],
                       run(reference, readback, expected[1], env),
                       run(reference, readback, actual[1], env))
    with output.open("x") as out:
        json.dump(dict(binaries=binaries, args=args, script=digest(commands), rows=rows), out, indent=2)
        out.write("\n")
    matched = sum(row["match"] for row in rows.values())
    print("parent notes", matched, "/", len(rows))
    return int(matched != len(rows) or len(rows) != 205)


if __name__ == "__main__":
    sys.exit(main(*(Path(s).resolve() for s in sys.argv[1:])))
