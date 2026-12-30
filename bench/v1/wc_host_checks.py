"""Compare wc with GNU 9.12 before and after supplying host metadata."""
from collections import Counter
from pathlib import Path
import os
import subprocess
import sys
from tempfile import TemporaryDirectory


HINT_NAMES = ("--posixly-correct", "--regular-stdin=100", "--utf8")


def utf8_locale(ref):
    # A missing locale can silently fall back to the byte-counting C locale.
    for name in ("en_US.UTF-8", "C.UTF-8"):
        count = subprocess.check_output([ref, "-m"], input="中".encode(), env={"LC_ALL": name}, timeout=5)
        if count == b"1\n":
            return name
    raise ValueError("GNU wc requires an installed en_US.UTF-8 or C.UTF-8 locale")


def cases():
    # UTF-8 separators can delimit words without increasing the display width.
    for point in (0x85, 0xA0, 0x2007, 0x2028, 0x2029, 0x202F, 0x2060, 0x3000, 0xFEFF):
        data = ("x" + chr(point) + "y").encode()
        yield "utf8", ["-lwmcL"], data, True, None, None
        yield "utf8-posix", ["-lwmcL"], data, True, "1", None
    # Presence, including an empty value, affects both scan loops and getopt.
    for value in (None, "", "0"):
        for flags in ("-w", "-lwmcL"):
            yield "byte", [flags], b"x\xa0y", False, value, None
        for args in (["a", "-l"], ["-", "-l"], ["--", "a", "-l"]):
            yield "operands", args, b"x y\n", False, value, None
    for name in HINT_NAMES:
        yield "literal", ["--", name], b"", False, None, None
    # GNU sizes columns from the whole file, counts only the suffix and
    # leaves a descriptor already beyond EOF at its original position.
    data = b"x"*93 + b"y z\n  a"
    for offset in (0, 93, 100, 107):
        for args in (["-lwc"], ["-c"], ["-c", "-", "-"], ["-w", "a", "-"]):
            yield "regular", args, data, False, None, offset


def run(exe, args, data, env, cwd, offset):
    command = ["wc", *args]
    options = dict(executable=exe, cwd=cwd, env=env, capture_output=True, timeout=5)
    if offset is None:
        p = subprocess.run(command, input=data, **options)
        end = None
    else:
        with (cwd / "input").open("w+b") as stream:
            stream.write(data)
            stream.seek(offset)
            p = subprocess.run(command, stdin=stream, **options)
            end = stream.tell()
    return p.returncode, p.stdout, p.stderr, end


def page_offsets(ref, app, cwd):
    # GNU 9.12 uses a separate seek shortcut when the file spans a
    # whole number of pages. Keep this observation out of strict counts.
    page = os.sysconf("SC_PAGESIZE")
    offset = page // 2
    env = {"LC_ALL": "C", "PATH": "/usr/bin:/bin"}
    for size in (page, page+1):
        data = b"x"*size
        for option in ("-c", "-m", "-lwc"):
            expected = run(ref, [option], data, env, cwd, offset)
            actual = run(app, [f"--regular-stdin={size}", option], data, env, cwd, offset)
            if expected[0] or expected[2] or actual[0] or actual[2]:
                raise ValueError((size, option, expected, actual))
            if expected != actual:
                print("page offset difference", size, offset, option, expected, actual)
                if sys.platform == "darwin":
                    suffix = (0, f"{size-offset}\n".encode(), b"", size)
                    if size != page or option == "-lwc" or actual != suffix:
                        raise ValueError("unexpected regular-file offset behavior")


def check(ref, app):
    if not subprocess.check_output([ref, "--version"]).startswith(b"wc (GNU coreutils) 9.12\n"):
        raise ValueError("GNU coreutils wc 9.12 required")
    locale = utf8_locale(ref)
    print(sys.platform, locale)
    totals, direct, hinted = Counter(), Counter(), Counter()
    with TemporaryDirectory() as tmp:
        cwd = Path(tmp)
        (cwd / "a").write_bytes(b"a b\n")
        (cwd / "-l").write_bytes(b"c\n")
        for name in HINT_NAMES:
            (cwd / name).write_bytes(b"x y")
        for group, args, data, utf8, posix, offset in cases():
            env = {"LC_ALL": locale if utf8 else "C", "PATH": "/usr/bin:/bin"}
            hints = ["--utf8"] if utf8 else []
            if posix is not None:
                env["POSIXLY_CORRECT"] = posix
                hints.append("--posixly-correct")
            if offset is not None:
                hints.append("--regular-stdin=" + str(len(data)))
            expected = run(ref, args, data, env, cwd, offset)
            actual = run(app, args, data, env, cwd, offset)
            adapted = run(app, hints + args, data, env, cwd, offset) if hints else actual
            totals[group] += 1
            direct[group] += actual == expected
            hinted[group] += adapted == expected
            if expected[0] or expected[2] or actual[0] or actual[2]:
                raise ValueError((group, args, expected, actual))
            if adapted != expected:
                # Linux may reopen /dev/stdin at zero without advancing fd 0.
                # Keep these differences visible and out of the match count.
                if offset is not None and adapted[3] == offset:
                    print("inherited offset unchanged", sys.platform, offset)
                print(group, args, data, posix, offset, expected, adapted)
        page_offsets(ref, app, cwd)
    for group, count in totals.items():
        print(group, "direct", direct[group], "hinted", hinted[group], "/", count)
    if totals != hinted or sum(totals.values()) != 52:
        raise ValueError("wc host parity")


def fixed_inputs(app):
    # Preserve the GNU 9.12 expectations independently of the host locale.
    # Send only the unread suffix through a pipe to isolate column width.
    rows = [(["--posixly-correct", "-w"], b"x\xa0y", b"1\n"),
            (["--regular-stdin=100", "-lwc"], b"y z\n  a", b"  1   3   7\n"),
            (["--utf8", "-L"], "x\u2028\u2029\ufeffy".encode(), b"2\n"),
            (["--utf8", "--posixly-correct", "-w"], "x\u2060y".encode(), b"1\n")]
    for flags, data, expected in rows:
        result = subprocess.run([app, *flags], input=data, capture_output=True, timeout=5)
        if (result.returncode, result.stdout, result.stderr) != (0, expected, b""):
            raise ValueError((flags, data, result))
    invalid = ("", "-1", "no", "2147483648")
    for size in invalid:
        result = subprocess.run([app, "--regular-stdin=" + size], input=b"", capture_output=True, timeout=5)
        if result.returncode != 1 or result.stdout or b"invalid regular stdin size" not in result.stderr:
            raise ValueError((size, result))
    print("fixed hints", len(rows), "invalid sizes", len(invalid))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--fixed"]:
        fixed_inputs(Path(sys.argv[2]).absolute())
    else:
        check(*(Path(p).absolute() for p in sys.argv[1:]))
