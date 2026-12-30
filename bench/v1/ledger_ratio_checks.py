"""Check the weighted lot price independently of Ledger's report formatting."""
from decimal import Decimal, ROUND_HALF_UP, localcontext
from pathlib import Path
from random import Random
import shutil
import subprocess
import sys
import tempfile


def cases():
    # Halfway, recurring, negative, carry, cancellation, zero divisors and an empty low limb.
    yield from ((1, 1, 0, 1, 2, 0), (1, 1, 0, 1, 3, 62), (-1, 1, 0, 1, 6, 2),
                (999, 1, 0, 1, 100, 1), (0, 1, -1, 1, 1, 0), (20, 1, 23, 0, 2, 3),
                (10**16, 1, 0, 1, 10**8, 3), (7, 2, 7, 2, 1, 9), (-1, 1, 0, 1, 2, 0),
                (-1, 1, 0, 1, 3, 0), (1, 1, 0, 1, 0, 6))
    for places in (-1, 4096, 4097):
        yield 1, 1, 0, 1, 3, places
    rng = Random(971)
    for _ in range(55):
        yield (*(rng.randrange(-2**63 + 1, 2**63 - 1) for _ in range(5)), rng.randrange(66))


def expected(a, b, c, d, e, places):
    if not d * e or not 0 <= places <= 4096:
        return "undefined"
    with localcontext() as ctx:
        ctx.prec = places + max(140, len(str(a*b-c*d))+len(str(d*e))+2)
        value = Decimal(a * b - c * d) / Decimal(d * e)
        rounded = value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
        if not rounded:
            return "0"
        text = format(rounded, "f")
        return text.rstrip("0").rstrip(".") if "." in text else text


def components():
    # Python integers give an independent oracle for the cross-products
    # and signed rounding used by compound lot_price expressions.
    rng = Random(1199)
    for size in (1, 8, 9, 16, 17, 33, 127, 300):
        limit = 10**size
        for a, b in ((limit-1, limit+1), (limit, -limit), (-limit, -limit+1),
                     (rng.randrange(-limit, limit), rng.randrange(1, limit))):
            for op, value in (("+", a+b), ("-", a-b), ("*", a*b)):
                yield str(a), op, str(b), 0, str(value)
            yield str(a), "/", str(b), 37, expected(a, 1, 0, 1, b, 37)
    for n in (-7, -5, -3, -1, 1, 3, 5, 7):
        yield str(n), "int", "2", 0, str(round(n / 2))
        yield str(n), "truncated", "2", 0, str(int(n / 2))
    for op, want in (("/", "-1.3"), ("int", "-1.2"), ("truncated", "-1.2")):
        yield "-00025", op, "0020", 1, want
        yield "1", op, "-000", 0, "undefined"
    yield "9"*4096, "+", "1", 0, "1"+"0"*4096
    yield "-000", "*", "123", 0, "0"
    yield "+1", "+", "2", 0, "undefined"
    for a, op, b, places in (("1", "/", "0", 9), ("-", "+", "1", 0), ("1x", "*", "2", 0),
                            ("1", "/", "3", 4097), ("1"*4097, "+", "2", 0)):
        yield a, op, b, places, "undefined"


def scales():
    # A time quote is rounded before conversion, then promoted from the original unit.
    yield "0001.5000", 1, 60, 2, "0.03"
    yield "0.012500", 3600, 60, 7, "0.75"
    yield "9.999", 1, 1, 2, "10"
    yield "1", 1, 3600, 4096, expected(1, 1, 0, 1, 3600, 4096)
    yield "9"*300, 10000000, 1, 0, "9"*300+"0"*7
    # Zero multiplication still requires valid, unsigned decimal syntax.
    yield "1"*100001, 0, 1, 0, "0"
    for raw in ("", "+1", "-0", "1.", ".5", "1.2.3", "1e2", "1"*100001+"x"):
        yield raw, 0, 1, 0, "undefined"
    for args in ((0, 0, 0), (1, -1, 0), (-1, 1, 0), (10000001, 1, 0), (1, 1, -1), (1, 1, 4097)):
        yield ("1", *args, "undefined")


def check(cli, root):
    source = Path(__file__).resolve().parent / "text"
    shutil.copyfile(source / "project.toml", root / "project.toml")
    shutil.copytree(source / "src/numbers", root / "src/numbers")
    tests = list(cases())
    prices = list(components())
    conversions = list(scales())
    lines = ["package check", "import numbers.weightedRatio", "import numbers.priceComponent",
             "import numbers.scaledDecimal", "public fun main(): Unit {"]
    for *args, places in tests:
        values = ", ".join(f"{v}L" for v in args)
        lines.append(f'    println(weightedRatio({values}, {places}) ?: "undefined")')
    for a, op, b, places, _ in prices:
        lines.append(f'    println(priceComponent("{a}", "{op}", "{b}", {places}) ?: "undefined")')
    for raw, factor, divisor, places, _ in conversions:
        lines.append(f'    println(scaledDecimal("{raw}", {factor}, {divisor}, {places}) ?: "undefined")')
    entry = root / "src/check/main.ko"
    entry.parent.mkdir()
    entry.write_text("\n".join([*lines, "}"]) + "\n")
    exe = root / "check-ratio"
    subprocess.run([cli, "build", "--project", root / "project.toml", "--entry", "check.main", "-o", exe], check=True)
    result = subprocess.run([exe], capture_output=True, text=True, check=True, timeout=30)
    if result.stderr:
        raise ValueError(result.stderr)
    rows = result.stdout.splitlines()
    for args, actual in zip(tests, rows[:len(tests)], strict=True):
        if actual != expected(*args):
            raise ValueError((args, expected(*args), actual))
    for (*args, want), actual in zip(prices + conversions, rows[len(tests):], strict=True):
        if actual != want:
            raise ValueError((args[0][:80], len(args[0]), *args[1:], want, actual))
    print("weightedRatio", len(tests), "priceComponent", len(prices), "scaledDecimal", len(conversions))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        check(Path(sys.argv[1]).resolve(), Path(work))
