"""Compare sbase key bounds, including signed fields and diagnostic precedence."""
from pathlib import Path
import sys

from sort_numeric_checks import run

ROWS = b"b:10:1\na:20:3\nc:2:2\n"


def cases():
    # The C-locale integer parser consumes whitespace only on conversion.
    for prefix in ("+", " ", "\t+", "\r", "\n", "\v", "\f", " \t+00"):
        for pattern in ("{}2,2n", "2.{}1,2n", "2,{}2n", "2,2.{}1n"):
            yield pattern.format(prefix), pattern.format(""), None
    for key, canonical in [("2,-0", "2,0"), ("2, -00", "2,0"), ("2,2.-0n", "2,2.0n"),
                           ("2,2. -00n", "2,2.0n"), ("+2.+1n,+2.+2", "2.1n,2.2")]:
        yield key, canonical, None
    for position, pattern in (("start column", "{}"), ("start character", "1.{}"),
                              ("end column", "1,{}"), ("end character", "1,1.{}")):
        for val in ("-10000010", "-1", " -2", "\t-03", "+", " ", "-"):
            kind = position if position.startswith("start") or val[-1].isdigit() else ""
            yield pattern.format(val), None, kind
    # On the target LP64 hosts sbase assigns strtol results to int.
    # Huge field numbers can stall its column loop, so probe offsets only.
    for key, canonical in [("2.+2147483647", "2.100"), ("2,2.+2147483647", "2,2.100"),
                           ("2.+4294967297", "2.1"), ("2,2.-4294967296", "2,2.0"),
                           ("2,2.-999999999999999999999", "2,2.0")]:
        yield key, canonical, None
    for key, kind in (("2.+2147483648", "start character"), ("1,1.4294967295", "end character"),
                      ("1,1.999999999999999999999", "end character"),
                      ("0", "start column"), ("1.-0", "start character"), ("1z", "start flags"),
                      ("1,2Z", "end flags"), ("2n+", ""), ("1,2?", ""), ("1,2,3", ""),
                      ("0,1,2", "start column"), ("1,X,3", "end flags")):
        yield key, None, kind


def check(app, ref):
    seen, failures = set(), []
    for key, canonical, kind in cases():
        if key in seen:
            raise ValueError(("duplicate key", key))
        seen.add(key)
        flags = ["-t:", "-k", key]
        want = run(ref, flags, ROWS)
        if canonical is not None:
            if want[0] or want[2] or want != run(ref, ["-t:", "-k", canonical], ROWS):
                raise ValueError(("reference spelling", key, canonical, want))
        else:
            suffix = kind + " in " if kind else ""
            if want != (2, b"", f"sort: invalid {suffix}key definition\n".encode()):
                raise ValueError(("reference diagnosis", key, want))
        got = run(app, flags, ROWS)
        if got != want:
            failures.append((key, want, got))
    for key, short, data in [("2.+2,2", "2,2", b"b:11:a\na:20:z\n"),
                             ("2,+2", "2", b"b:1:a\na:1:z\n")]:
        want = run(ref, ["-t:", "-k", key], data)
        if want[0] or want[2] or want[1] == run(ref, ["-t:", "-k", short], data)[1]:
            raise ValueError(("ineffective boundary", key))
        got = run(app, ["-t:", "-k", key], data)
        if got != want:
            failures.append((key, want, got))
        seen.add(key)
    print("key definitions", len(seen)-len(failures), "/", len(seen))
    if failures or len(seen) != 84:
        raise ValueError(("key differences", len(failures), failures[:3]))


if __name__ == "__main__":
    check(*(Path(arg).resolve() for arg in sys.argv[1:]))
