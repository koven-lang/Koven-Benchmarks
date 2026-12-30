"""Check Kilo's escape decoder in a private PTY and across K/T frames.

Usage: python3 -B kilo_escape_checks.py REF CANDIDATE OUT.json
"""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from kilo_checks import session
from terminal_cases import ESC, HELP, RELAY, RIGHT, SAVE, terminal


def inputs():
    # Kilo 323d93b decodes these keys, but its edit switch falls through
    # to inserting the low byte of HOME_KEY (1005) or END_KEY (1006).
    for prefix, start in (("csi", ESC), ("ss3", b"\x1bO")):
        for name, end, byte in (("home", b"H", b"\xed"), ("end", b"F", b"\xee")):
            yield prefix+"-"+name, [RIGHT+start+end+b"!"+SAVE], b"a"+byte+b"!bc\n"
    yield "delete", [RIGHT+ESC+b"3~!"+SAVE], b"!bc\n"
    # On an unrecognized sequence the C reader stays inside the ESC loop.
    # It consumes another pair before recognizing [C as the right arrow.
    for name, key in (("ss3-arrow", b"\x1bOC"), ("ss3-digit", b"\x1bO3"),
                      ("tilde", ESC+b"1~"), ("digit", ESC+b"9x"),
                      ("other", b"\x1bxy"), ("csi-other", ESC+b"Z")):
        yield "retry-"+name, [key+b"xy[C!"+SAVE], b"a!bc\n"
    # No continuation: the timeout cancels search and restores its cursor.
    for name, key in (("esc", b"\x1b"), ("ss3", b"\x1bO"), ("csi", ESC),
                      ("digit", ESC+b"5"), ("other", b"\x1bx"),
                      ("tilde", ESC+b"4~"), ("ss3-arrow", b"\x1bOC")):
        yield "timeout-"+name, [RIGHT+b"\x06c", key, b"!"+SAVE], b"a!bc\n"


def fragmented(root, candidate, parts, data):
    # Control packet boundaries directly. PTYs may coalesce adjacent writes.
    doc = root/"edit.txt"
    doc.write_bytes(data)
    frames = bytearray(b"W 25 80\n")
    for i, part in enumerate(parts):
        if i == 2:
            frames.extend(b"T\n")
        for key in part:
            frames.extend(b"K %02x\n" % key)
    app = subprocess.run([candidate, "kilo", doc.name], cwd=root, input=frames,
                         capture_output=True, timeout=4)
    if app.returncode or app.stderr:
        raise ValueError((parts, app.returncode, app.stderr[:120]))
    return sha256(doc.read_bytes()).hexdigest() if b"bytes written on disk" in app.stdout else None


def check(reference, candidate, output):
    cases = {}
    data = b"abc\n"
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        root = Path(tmp)
        relay = [sys.executable, RELAY, candidate, "kilo"]
        for name, parts, expected in inputs():
            actions = list(zip((HELP, b"Search: c ", ESC+b"0K"+ESC+b"1;2H"+ESC+b"?25h"), parts))
            ref, original_tty = session(root, [reference], name, data, actions)
            digest = sha256(expected).hexdigest()
            if not original_tty or not ref["write"] or not ref["dirty"] or ref["saved"] != digest:
                raise ValueError(("unexpected reference result", name, ref))
            try:
                got, restored = session(root, relay, name, data, actions)
            except TimeoutError:
                got, restored = {"timeout": True}, False
            split = fragmented(root, candidate, parts, data)
            cases[name] = dict(keys=[part.hex() for part in parts], expected=expected.hex(),
                               reference=ref, candidate=got, split=split, original_tty=original_tty,
                               restored=restored, match=ref == got and restored and split == digest)
        # A directory causes a read error before the first redraw. No key
        # should be needed to wake the relay and restore the slave settings.
        err, _ = terminal([*relay, "."], root, [], deadline=4)
        if err["exit"] != 1 or not err["restored"]:
            raise ValueError(("child read failure", err))
    identity = {key: sha256(path.read_bytes()).hexdigest() for key, path in (
        ("reference", reference), ("candidate", candidate), ("relay", RELAY), ("driver", Path(__file__)),
        ("terminal", RELAY.with_name("terminal_cases.py")), ("session", RELAY.with_name("kilo_checks.py")))}
    output.write_text(json.dumps(dict(identity=identity, cases=cases, child_error=err), indent=2)+"\n")
    failed = [key for key, row in cases.items() if not row["match"]]
    print("Kilo PTY and split frames", len(cases)-len(failed), "/", len(cases), failed)
    return int(bool(failed) or len(cases) != 18)


if __name__ == "__main__":
    sys.exit(check(*(Path(arg).resolve() for arg in sys.argv[1:])))
