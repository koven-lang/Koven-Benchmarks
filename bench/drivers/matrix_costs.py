"""Compare unmodified PLB2 C, a matched 8x8 C control, and Koven."""
import argparse
import math
import os
from pathlib import Path
import platform
import subprocess
import sys

from record_costs import HERE, digest, invoke, linux_launcher, run_metrics, save, sha256_file, three_way

PLB2 = "1181b3b83fea52ee85a66548845f8bf92e33fb67"
FLAGS = ["-O3", "-fwrapv", "-flto"]  # PLB2 src/c/Makefile
SIZES = (1, 128, 512, 768)
# Check every fringe width after one and many tiles, including the dump limit.
CHECK_SIZES = (*SIZES, *range(2, 19), 31, 32, 33, 63, 64, 65, 96, 127, 129, *range(248, 257))
SIDES = ("upstream", "tile-c", "tile-ko")


def run(*argv):
    p = subprocess.run(argv, capture_output=True, stdin=subprocess.DEVNULL, timeout=180)
    if p.returncode or p.stderr:
        raise ValueError((argv, p.returncode, p.stderr[:1000]))
    return p.stdout


def build(cli, replay, upstream, root):
    repo = upstream/"plb2"
    source = repo/"src/c/matmul.c"
    tile = Path(__file__).with_name("matmul_tile.c").resolve()
    ko = replay/"matmul.ko"
    wrapper = HERE/"matmul_samples.c"
    if (subprocess.check_output(["git", "-C", repo, "rev-parse", "HEAD"]).strip().decode() != PLB2
            or subprocess.check_output(["git", "-C", repo, "show", PLB2+":src/c/matmul.c"]) != source.read_bytes()):
        raise ValueError("unexpected PLB2 source")
    paths = dict(cli=cli, original=source, matched=tile, koven=ko, wrapper=wrapper,
                 installed=upstream/"bin/matmul")
    inputs = {name: sha256_file(path) for name, path in paths.items()}
    # Extend only the check-only dump guards. Neither copy is timed.
    for src, dst, guard in ((ko, "probe.ko", "full && n > 256"), (wrapper, "probe.c", "n > 256")):
        text = src.read_text()
        if text.count(guard) != 1:
            raise ValueError(("unexpected dump guard", src))
        (root/dst).write_text(text.replace(guard, guard.replace("256", str(max(SIZES)))))
    for src, dst in ((source, "upstream"), (tile, "tile-c"), (root/"probe.c", "probe-c")):
        subprocess.run(["clang", *FLAGS, "-I", source.parent, src, "-o", root/dst], check=True)
    for src, dst in ((ko, "tile-ko"), (root/"probe.ko", "probe-ko")):
        subprocess.run([cli, "build", src, "-o", root/dst], check=True)
    if any(sha256_file(paths[k]) != v for k, v in inputs.items()):
        raise ValueError("build inputs changed")
    return paths | {k: root/k for k in (*SIDES, "probe-c", "probe-ko", "probe.c", "probe.ko")}


def product(n):
    # PLB2 generates (i²-j²)/n². Sum over k symbolically using integers
    # so the oracle is independent of both loop order and compiler flags.
    squares = n*(n-1)*(2*n-1)//6
    fourths = squares*(3*n*n-3*n-1)//5
    denominator = n**4
    for i in range(n):
        a = i*i
        for j in range(n):
            b = j*j
            yield ((a+b)*squares - n*a*b - fourths) / denominator


def distances(wanted, actual):
    residuals = []
    for index, (ref, x) in enumerate(zip(wanted, actual, strict=True)):
        if not math.isfinite(x) or not math.isclose(ref, x, abs_tol=1e-12, rel_tol=1e-12):
            raise ValueError(("full product", index, ref, x))
        residuals.append(abs(ref-x))
    n = len(residuals)
    worst = max(residuals)
    index = residuals.index(worst)
    rms = math.sqrt(math.fsum(x*x for x in residuals)/n)
    residuals.sort()
    return dict(exact=n-sum(x > 0 for x in residuals), elements=n, max_abs=worst,
                worst_index=index, rms=rms, p99_abs=residuals[(99*n-1)//100])


def check(root, n, installed, scalar=False):
    size = str(n)
    center = run(root/"upstream", size)
    if not center or center != run(installed, size):
        raise ValueError(("upstream center", n))
    scalar_sides = ("scalar-ko",) if scalar and n <= 256 else ()
    for side in ("tile-c", "tile-ko", "probe-ko", *scalar_sides):
        if run(root/side, size) != center:
            raise ValueError(("center", side, n))
    raw = run(root/"probe-c", size)
    reference = list(map(float, raw.splitlines()))
    if len(reference) != n*n or not all(map(math.isfinite, reference)):
        raise ValueError(("invalid reference", n))
    checked = dict(center=center.decode(), elements=n*n, reference=digest(raw))
    ideal = list(product(n))
    checked["oracle"] = {"upstream": distances(ideal, reference)}
    for side in ("tile-c", "tile-ko" if n <= 256 else "probe-ko", *scalar_sides):
        data = run(root/side, size, "--dump")
        lines = data.splitlines()
        if len(lines) != n*n:
            raise ValueError(("shape", n, side))
        error = 0.0
        for k, (want, line) in enumerate(zip(reference, lines)):
            got = float(line)
            if not math.isclose(want, got, rel_tol=1e-12, abs_tol=1e-12):
                raise ValueError(("matrix mismatch", n, side, divmod(k, n), want, got))
            error = max(error, abs(want-got))
        checked["oracle"][side] = distances(ideal, map(float, lines))
        checked[side] = dict(output=digest(data), max_abs_error=error)
    return checked


def batch(root, checks, launcher, sizes, sides):
    samples, summary = [], {}
    for turn, n, side in three_way(sizes, sides):
        row = invoke([str(root/side), str(n)], root, 60, checks[n]["center"].encode(),
                     launcher=launcher)
        if not row["ok"]:
            raise ValueError((turn, n, side, row))
        samples.append(dict(turn=turn, size=n, side=side, **row))
    for n in sizes:
        for side in sides:
            rows = [r for r in samples if r["size"] == n and r["side"] == side]
            stats = summary[f"{n}/{side}"] = run_metrics(rows)
            # End-to-end useful throughput. One multiplication and one addition
            # per k, including the first addition to zero. No startup subtraction.
            if n != 1:
                stats["flop"] = 2*n**3
                stats["effective_gflops"] = stats["flop"] / (1e6 * stats["wall_ms"]["median"])
    return dict(samples=samples, summary=summary)


def main(cli, replay, upstream, root, scalar=None):
    root.mkdir(mode=0o700)
    os.environ.update(LC_ALL="C", TZ="UTC", TMPDIR=str(root))
    paths = build(cli, replay, upstream, root)
    sizes, sides = SIZES, SIDES
    if scalar:
        # The frozen V1 implementation follows PLB2 i-k-j directly.
        expected = "5868e759a62b04f4f728ca15ad8a415fa2d00028064e4caf17903658b1535e31"
        if sha256_file(scalar) != expected:
            raise ValueError("expected frozen V1 scalar source")
        paths["scalar"] = scalar
        paths["scalar-ko"] = root/"scalar-ko"
        subprocess.run([cli, "build", scalar, "-o", paths["scalar-ko"]], check=True)
        if sha256_file(scalar) != expected:
            raise ValueError("scalar input changed")
        # Use the actual CLI's --dump range. Do not time a modified probe.
        sizes = (1, 31, 128, 256)
        sides = ("upstream", "scalar-ko", "tile-ko")
    launcher = linux_launcher(root) if sys.platform == "linux" else None
    if launcher:
        paths["launcher"] = launcher
    hashes = {k: sha256_file(path) for k, path in paths.items()}
    checks = {n: check(root, n, paths["installed"], bool(scalar)) for n in CHECK_SIZES}
    save(root/"checks.json", dict(hashes=hashes, plb2=PLB2, flags=FLAGS, checks=checks, sizes=sizes, sides=sides,
                                  os=platform.system(), release=platform.release(),
                                  arch=platform.machine(), clang=subprocess.check_output(["clang", "--version"], text=True)))
    print("full products checked", list(checks), flush=True)
    for label in ("a", "b"):
        report = batch(root, checks, launcher, sizes, sides)
        if any(sha256_file(paths[k]) != v for k, v in hashes.items()):
            raise ValueError("input changed")
        save(root/f"batch-{label}.json", report)
        for key, stats in report["summary"].items():
            medians = [round(stats[m]["median"], 4) for m in ("wall_ms", "cpu_ms", "peak_rss_kib")]
            noise = {k: v["noise"] for k, v in stats.items() if isinstance(v, dict) and v["noise"]}
            print(label, key, *medians, stats.get("effective_gflops", "-"), noise, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("cli", "replay", "upstream", "root"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--scalar", type=Path, help="time frozen V1 scalar Koven instead of tiled C")
    args = parser.parse_args()
    main(*(p.resolve() for p in (args.cli, args.replay, args.upstream, args.root)), scalar=args.scalar.resolve() if args.scalar else None)
