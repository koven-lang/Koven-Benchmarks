"""Compare scalar parameter passing and indexing in the same 8x8 loop."""
from pathlib import Path
import platform
import re
import subprocess
import sys

from matrix_costs import batch, distances, product, run
from record_costs import digest, linux_launcher, save, sha256_file

BASE = "a3ed3b0f89caf6b2b96d9c5c3a61c6aa58a5f477e67b9fb9b0004cf01485f46e"
SIZES = (128, 256)
GROUPS = {
    "arguments": ("previous", "owned", "current"),
    "access": ("previous", "indexed", "current"),
    "compiler": ("c0", "c3", "current"),
}


def controls(source):
    # Only change scalar parameters. Both matrices stay borrowed.
    helpers = source[source.index("fun cell("):source.index("class Row(")]
    args, count = re.subn(r"\b([knj]: Int|base: Int|delta: Int)", r"own \1", helpers)
    if count != 5:
        raise ValueError("unexpected index helpers")
    body, count = re.subn(r"\b([ab]\d?: Double)", r"own \1", source[source.index("class Row("):])
    if count != 9:
        raise ValueError("unexpected factors")
    yield "owned", source[:source.index("fun cell(")] + args + body

    # Remove helper calls, retaining overflow and subscript checks.
    indexed = source.replace(helpers, "")
    indexed, count = re.subn(r"readAt\((\w+), (\w+), (\w+)\)", r"\1[\2+\3]", indexed)
    if count != 15 or indexed.count("cell(k, n, j)") != 1:
        raise ValueError("unexpected matrix reads")
    yield "indexed", indexed.replace("cell(k, n, j)", "k*n+j")


def main(cli, previous, root):
    if sha256_file(previous) != BASE:
        raise ValueError("expected matmul.ko from c5f6d7fea")
    root.mkdir()
    current = Path(__file__).resolve().parents[1]/"v1/matmul.ko"
    sources = {"previous": previous, "current": current}
    for name, program in controls(previous.read_text()):
        path = root/(name+".ko")
        path.write_text(program)
        sources[name] = path
    control = Path(__file__).with_name("matmul_tile.c")
    inputs = {**sources, "control": control, "cli": cli, "driver": Path(__file__)}
    hashes = {k: sha256_file(v) for k, v in inputs.items()}
    for name, path in sources.items():
        subprocess.run([cli, "build", path, "-o", root/name], check=True)
    flags = {name: ["-O"+name[1], "-fwrapv", "-ffp-contract=off"] for name in ("c0", "c3")}
    for name, options in flags.items():
        subprocess.run(["clang", *options, control, "-o", root/name], check=True)
    programs = {name: root/name for name in (*sources, *flags)}
    launcher = linux_launcher(root) if sys.platform == "linux" else None
    binaries = {name: sha256_file(exe) for name, exe in programs.items()}
    checks = {}
    for n in SIZES:
        center = run(root/"previous", str(n))
        ideal = list(product(n))
        baseline = run(root/"previous", str(n), "--dump")
        values = list(map(float, baseline.splitlines()))
        row = checks[n] = dict(center=center.decode(), checks={})
        for name, exe in programs.items():
            raw = baseline if name == "previous" else run(exe, str(n), "--dump")
            if not center or run(exe, str(n)) != center or (name in sources and raw != baseline):
                raise ValueError(("matrix changed", n, name))
            cells = values if name == "previous" else list(map(float, raw.splitlines()))
            stats = distances(ideal, cells)
            if name != "previous":
                distances(values, cells)
            row["checks"][name] = dict(output=digest(raw), oracle=stats)
    save(root/"checks.json", dict(checks=checks, hashes=hashes, binaries=binaries, flags=flags,
                                  host=platform.platform(), clang=run("clang", "--version").decode()))
    for label in ("a", "b"):
        for name, sides in GROUPS.items():
            report = batch(root, checks, launcher, SIZES, sides)
            if (any(sha256_file(v) != hashes[k] for k, v in inputs.items())
                    or any(sha256_file(v) != binaries[k] for k, v in programs.items())):
                raise ValueError("input changed during timing")
            save(root/f"{name}-{label}.json", report)
            print(name, label, {k:round(s["cpu_ms"]["median"],3) for k,s in report["summary"].items()}, flush=True)


if __name__ == "__main__":
    main(*(Path(s).resolve() for s in sys.argv[1:]))
