"""Compare wc with GNU 9.12 using the inherited environment and optional hints."""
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
            actual = run(app, [option], data, env, cwd, offset)
            hinted = run(app, [f"--regular-stdin={size}", option], data, env, cwd, offset)
            if actual != hinted:
                raise ValueError((size, option, actual, hinted))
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
            if actual != expected or adapted != expected:
                print(group, args, data, posix, offset, expected, actual, adapted)
        page_offsets(ref, app, cwd)
    for group, count in totals.items():
        print(group, "direct", direct[group], "hinted", hinted[group], "/", count)
    if totals != direct or totals != hinted or sum(totals.values()) != 52:
        raise ValueError("wc host parity")


def inherited_widths(app):
    # Replay GNU 9.12 on macOS for both locale names without --utf8.
    # Neighboring printable characters catch overly broad zero-width ranges.
    zero = (0x20DD, 0xAD, 0x202A, 0x20E3, 0x1AB0, 0x1DFF, 0x202E, 0x2061,
            0x206F, 0x20D0, 0x20F0, 0xFE20, 0xFE2F)
    one = (0xAC, 0xAE, 0x1AAD, 0x1E00, 0x2027, 0x202F, 0x205F, 0x2070, 0x20C0, 0x2100)
    for locale in ("en_US.UTF-8", "C.UTF-8"):
        for point in zero + one:
            expected = b"2\n" if point in zero else b"3\n"
            data = ("a" + chr(point) + "z").encode()
            result = subprocess.run([app, "-L"], input=data, env={"LC_ALL": locale},
                                    capture_output=True, timeout=5)
            if (result.returncode, result.stdout, result.stderr) != (0, expected, b""):
                raise ValueError((locale, f"U+{point:04X}", expected, result))
    print("inherited UTF-8 widths", 2*(len(zero)+len(one)))


def block_counts(app):
    # Every possible split inside a 2-, 3- or 4-byte scalar, plus invalid
    # and truncated tails. The preceding word and its column span the read.
    with TemporaryDirectory() as tmp:
        cwd = Path(tmp)
        path = cwd / "input"
        total = 0
        for token, cells in (("é", 1), ("中", 2), ("🙂", 2), ("\u0301", 0)):
            raw = token.encode()
            for split in range(1, len(raw)):
                prefix = 65536 - split
                data = b"x"*prefix + raw + b" X\n"
                path.write_bytes(data)
                counts = [1, 2, prefix+4, len(data), prefix+cells+2]
                expected = (" ".join(f"{n:5}" for n in counts) + " input\n").encode()
                result = subprocess.run([app, "-lmwcL", "input"], cwd=cwd,
                                        env={"LC_ALL": "en_US.UTF-8"}, capture_output=True, timeout=10)
                if (result.returncode, result.stdout, result.stderr) != (0, expected, b""):
                    raise ValueError((token, split, expected, result))
                total += 1
        for suffix, chars, width in ((b"\xe2\x82", 0, 0), (b"\xff", 0, 0),
                                    (b"\xf0\x80", 0, 0), (b"\xe2Z", 1, 1)):
            data = b"x"*65535 + suffix
            expected = f"      1   {65535+chars}   {len(data)}   {65535+width}\n".encode()
            result = subprocess.run([app, "-mwcL"], input=data, env={"LC_ALL": "en_US.UTF-8"},
                                    capture_output=True, timeout=10)
            if (result.returncode, result.stdout, result.stderr) != (0, expected, b""):
                raise ValueError((suffix, expected, result))
            total += 1
        # A tab in a later block advances from the previous display column.
        for locale in ("C", "en_US.UTF-8"):
            data = b"x"*65537 + b"\tX\rY\n"
            result = subprocess.run([app, "-lwL"], input=data, env={"LC_ALL": locale},
                                    capture_output=True, timeout=10)
            expected = b"      1       3   65545\n"
            if (result.returncode, result.stdout, result.stderr) != (0, expected, b""):
                raise ValueError((locale, expected, result))
            total += 1
        # Use the regular-file result for separators at a block boundary.
        # GNU wc on Darwin can give different counts across identical pipes.
        for separator in ("\u2060", "\u3000"):
            for prefix in (65534, 65535):
                data = b"x"*prefix + separator.encode() + b"X\n"
                path.write_bytes(data)
                for pipe in (False, True):
                    cmd = [app, "-w"] if pipe else [app, "-w", "input"]
                    result = subprocess.run(cmd, cwd=cwd, input=data if pipe else b"",
                                            env={"LC_ALL": "en_US.UTF-8"}, capture_output=True, timeout=10)
                    expected = b"2\n" if pipe else b"2 input\n"
                    if (result.returncode, result.stdout, result.stderr) != (0, expected, b""):
                        raise ValueError((separator, prefix, pipe, result))
                    total += 1
        # An unbroken word longer than the former whole-file limit.
        with path.open("w+b") as stream:
            stream.truncate(67108873)
            result = subprocess.run([app, "-lwc"], stdin=stream, env={"LC_ALL": "C"},
                                    capture_output=True, timeout=60)
            expected = b"       0        1 67108873\n"
            if (result.returncode, result.stdout, result.stderr, stream.tell()) != (0, expected, b"", 67108873):
                raise ValueError(("large word", expected, result, stream.tell()))
    print("block boundaries", total, "large word", 1)


def large_counts(app):
    # A length-only request needs no complete byte array. Exercise both
    # a symlink and repeated reads of a pre-positioned descriptor.
    with TemporaryDirectory() as tmp:
        cwd = Path(tmp)
        with (cwd / "large").open("w+b") as src:
            size = 67108873
            src.truncate(size)
            (cwd / "alias").symlink_to("large")
            for args, expected in (
                (["-c"], b"67108872\n"),
                (["-m"], b"67108872\n"),
                (["-cm"], b"67108872 67108872\n"),
                (["-c", "-", "-"], b" 67108872 -\n        0 -\n 67108872 total\n"),
                (["-c", "large"], b"67108873 large\n"),
                (["-cm", "alias"], b"67108873 67108873 alias\n"),
            ):
                src.seek(1)
                result = subprocess.run([app, *args], cwd=cwd, stdin=src, env={"LC_ALL": "C"},
                                        capture_output=True, timeout=15)
                end = 1 if args[-1] in ("alias", "large") else size
                if (result.returncode, result.stdout, result.stderr, src.tell()) != (0, expected, b"", end):
                    raise ValueError((args, result, src.tell()))
    print("large byte counts", 6)


def inherited_inputs(app):
    # Keep the fixed checks independent of installed locales and GNU wc.
    locale = "en_US.UTF-8"
    rows = [({}, b"3\n"),
            ({"LANG": locale}, b"1\n"),
            ({"LC_CTYPE": "C", "LANG": locale}, b"3\n"),
            ({"LC_ALL": "", "LC_CTYPE": locale, "LANG": "C"}, b"1\n"),
            ({"LC_ALL": "C", "LC_CTYPE": locale}, b"3\n"),
            ({"LC_ALL": "C.UTF-8", "LC_CTYPE": "C"}, b"1\n")]
    if sys.platform == "darwin":
        # macOS rejects these aliases and falls back to byte counting.
        rows.extend(({"LC_ALL": name}, b"3\n") for name in ("en_US.UTF8", "C.utf8", "zh_CN.utf8"))
    with TemporaryDirectory() as tmp:
        cwd = Path(tmp)
        for env, count in rows:
            actual = run(app, ["-m"], "中".encode(), env, cwd, None)
            if actual != (0, count, b"", None):
                raise ValueError((env, count, actual))
        for value in ("", "0", b"\xff"):
            actual = run(app, ["-w"], b"x\xa0y", {"LC_ALL": "C", "POSIXLY_CORRECT": value}, cwd, None)
            if actual != (0, b"1\n", b"", None):
                raise ValueError((value, actual))
        # The inherited offset controls the bytes counted, the full size controls padding.
        actual = run(app, ["-lwc"], b"x"*93 + b"y z\n  a", {"LC_ALL": "C"}, cwd, 93)
        if actual != (0, b"  1   3   7\n", b"", 100):
            raise ValueError(("regular stdin", actual))
        # File names can also come from an inherited, pre-positioned descriptor.
        (cwd / "a").write_bytes(b"a\n")
        (cwd / "wide").write_bytes(b"a\n"*80)
        actual = run(app, ["--files0-from=-"], b"ignore\0a\0wide\0", {"LC_ALL": "C"}, cwd, 7)
        if actual != (0, b"  1   1   2 a\n 80  80 160 wide\n 81  81 162 total\n", b"", 14):
            raise ValueError(("regular names", actual))
        # Identical visible paths can fail for different reasons inside a link.
        for target, why in (("a/child", "Not a directory"), ("missing/child", "No such file or directory")):
            link = cwd / "alias"
            link.symlink_to(target)
            actual = run(app, ["alias"], b"", {"LC_ALL": "C"}, cwd, None)
            if actual != (1, b"", f"wc: alias: {why}\n".encode(), None):
                raise ValueError(("symlink error", target, actual))
            link.unlink()
        # A character crossing the read boundary still counts as one.
        data = b"x"*65535 + "中".encode()
        actual = run(app, ["-m"], data, {"LANG": locale}, cwd, 0)
        if actual != (0, b"65536\n", b"", len(data)):
            raise ValueError(("split scalar", actual))
    print("locale priority", len(rows), "POSIX presence 3 regular stdin 3")


def fixed_inputs(app):
    # Preserve the GNU 9.12 expectations independently of the host locale.
    # Send only the unread suffix through a pipe to isolate column width.
    rows = [(["--posixly-correct", "-w"], b"x\xa0y", b"1\n"),
            (["--regular-stdin=100", "-lwc"], b"y z\n  a", b"  1   3   7\n"),
            (["--utf8", "-L"], "x\u2028\u2029\ufeffy".encode(), b"2\n"),
            (["--utf8", "--posixly-correct", "-w"], "x\u2060y".encode(), b"1\n")]
    for flags, data, expected in rows:
        result = subprocess.run([app, *flags], input=data, env={"LC_ALL": "C"}, capture_output=True, timeout=5)
        if (result.returncode, result.stdout, result.stderr) != (0, expected, b""):
            raise ValueError((flags, data, result))
    invalid = ("", "-1", "no", "2147483648")
    for size in invalid:
        result = subprocess.run([app, "--regular-stdin=" + size], input=b"", env={"LC_ALL": "C"}, capture_output=True, timeout=5)
        if result.returncode != 1 or result.stdout or b"invalid regular stdin size" not in result.stderr:
            raise ValueError((size, result))
    print("fixed hints", len(rows), "invalid sizes", len(invalid))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--fixed"]:
        fixed_inputs(Path(sys.argv[2]).absolute())
        inherited_inputs(Path(sys.argv[2]).absolute())
        inherited_widths(Path(sys.argv[2]).absolute())
        large_counts(Path(sys.argv[2]).absolute())
        block_counts(Path(sys.argv[2]).absolute())
    else:
        check(*(Path(p).absolute() for p in sys.argv[1:]))
