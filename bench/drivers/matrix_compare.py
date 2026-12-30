"""Compare complete matrix output digests from two matrix_costs receipts."""
import json
from pathlib import Path
import sys

from matrix_costs import PLB2, CHECK_SIZES


def compare(left, right):
    # The C optimization flags and compiler binaries can differ by host.
    # Generated probe sources and input kernels must remain identical.
    for report in (left, right):
        if report["plb2"] != PLB2 or set(report["checks"]) != set(map(str, CHECK_SIZES)):
            raise ValueError("unexpected matrix inventory")
    for key in ("koven", "original", "matched", "wrapper", "probe.c", "probe.ko"):
        if left["hashes"][key] != right["hashes"][key]:
            raise ValueError(("different sources", key))
    counts = dict(koven=0, upstream=0, tile_c=0)
    elements = 0
    for n in CHECK_SIZES:
        a, b = (report["checks"][str(n)] for report in (left, right))
        if a["elements"] != n*n or b["elements"] != n*n or a["center"] != b["center"]:
            raise ValueError(("center or shape changed", n))
        key = "tile-ko" if n <= 256 else "probe-ko"
        for name, x, y in (("koven", a[key]["output"], b[key]["output"]),
                           ("upstream", a["reference"], b["reference"]),
                           ("tile_c", a["tile-c"]["output"], b["tile-c"]["output"])):
            if any(len(d) != 64 or len(bytes.fromhex(d)) != 32 for d in (x, y)):
                raise ValueError(("bad digest", name, n))
            if x == y:
                counts[name] += 1
                if name == "koven":
                    elements += n*n
    return counts, elements


if __name__ == "__main__":
    a, b = (json.loads(Path(arg).read_bytes()) for arg in sys.argv[1:])
    counts, elements = compare(a, b)
    print("identical dumps", counts, "of", len(CHECK_SIZES), "Koven elements", elements)
    # Different C contraction policies can legitimately change last bits.
    # A differing Koven dump requires the actual values to be compared.
    if counts["koven"] != len(CHECK_SIZES):
        raise SystemExit(1)
