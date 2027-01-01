"""Audit and time the current WAL without a historical checkout or a socket."""
import argparse
import json
import os
from pathlib import Path
import platform
import sys

import latency
import probe
import timing

# v7, 64 default-tube puts (125 B), then 64 deletes (84 B). Start each
# segment with LE32(7), never split a record, zero-pad to capacity. Only
# birth times are cleared, after probe.inspect checks each put/delete pair.
EXPECTED_WAL = {
    4096: (4, "59180bd7636d45fdf566f5905eceec8f413da0acb879ece34585fdb08998d7ee"),
    65536: (1, "1f00b266ed3575d34b73468c8365c4df57f69a62dec122bbb8e6d8d453773fbc"),
}


def audit(row):
    size = row["segment"]
    segments, digest = EXPECTED_WAL[size]
    allocated = size * segments
    records = probe.COUNT * 2
    useful = probe.COUNT * (125 + 84)
    expected = dict(payload=32, segments=segments, allocation_bytes=allocated,
                    record_bytes=useful, publication_bytes=records,
                    all_write_bytes=allocated + useful + records,
                    file_syncs=segments + records, directory_syncs=segments,
                    normalized_wal_sha256=digest)
    for key, value in expected.items():
        if row[key] != value:
            raise ValueError((size, key, row[key], value))


def summary(samples, row):
    # Profile counters are totals per process. A per-call value is the mean
    # within that process, never an individual operation's tail latency.
    records = probe.COUNT * 2
    segments = row["segments"]
    calls = dict(allocate=segments, allocationSync=segments, directorySync=segments,
                 recordSync=records, positioned=records, publish=records)
    groups = {"clean": [], "profile": []}
    for sample in samples:
        if sample["segment"] == row["segment"] and sample["iteration"]:
            groups[sample["kind"]].append(sample)
    result = {}
    for kind, runs in groups.items():
        result[kind] = {key: latency.describe([s[key] for s in runs])
                        for key in runs[0] if key.endswith("_ms")}
    result["calls_per_run"] = calls
    result["run_mean_us_per_call"] = {
        key: timing.statistics([s[key + "_ms"] * 1000 / count for s in groups["profile"]])
        for key, count in calls.items()}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("compiler", "v1", "out"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    compiler, source, out = args.compiler.resolve(), args.v1.resolve() / "network", args.out.resolve()
    root = out / "candidate"
    out.mkdir(parents=True)
    root.mkdir()
    os.environ["TMPDIR"] = str(out)

    def inputs():
        scripts = [Path(__file__), Path(probe.__file__), Path(latency.__file__), Path(timing.__file__)]
        helpers = Path(timing.__file__).resolve().parents[3] / "scripts"
        scripts.extend(helpers / name for name in ("bench_run.py", "bench_compare.py", "bench_linux.c"))
        return dict(compiler_sha256=probe.sha(compiler), network=probe.sources(source),
                    scripts={p.name: probe.sha(p) for p in scripts})

    before = inputs()
    binaries = {name: probe.build(root, name, os.environ, source, compiler, "candidate")
                for name in ("clean", "counted")}
    hashes = {k: probe.sha(v) for k, v in binaries.items()}
    rows = {}
    for size in EXPECTED_WAL:
        rows[size] = probe.sample(root, binaries.values(), os.environ, size, 32, 0, "candidate")
        audit(rows[size])
    binaries["profile"], fields = latency.build_profile(out, out / "profile", compiler, "candidate")
    launcher = timing.linux_launcher(out) if sys.platform == "linux" else None
    hashes["profile"] = probe.sha(binaries["profile"])
    samples = []
    for batch in range(latency.BATCHES):
        for i, size, kind in timing.schedule(list(rows), ["clean", "profile"], timing.MIN_ROUNDS):
            folder = out / f"{kind}-{size}-{batch}-{i}"
            metrics = latency.run(folder, binaries[kind], launcher, kind, size,
                                  rows[size]["normalized_wal_sha256"], fields)
            samples.append(dict(batch=batch, iteration=i, segment=size, kind=kind, **metrics))
    if before != inputs() or hashes != {k: probe.sha(v) for k, v in binaries.items()}:
        raise ValueError("WAL inputs or binaries changed")
    stats = {size: summary(samples, row) for size, row in rows.items()}
    report = dict(host=platform.platform(), inputs=before, binaries=hashes, audit=rows,
                  batches=latency.BATCHES, rounds=timing.MIN_ROUNDS, warmup_iteration=0,
                  samples=samples, summary=stats)
    (out / "costs.json").write_text(json.dumps(report, indent=2) + "\n")
    for size, data in stats.items():
        print(size, "median run means (us/call)", {k: round(v["median"], 3)
              for k, v in data["run_mean_us_per_call"].items()})


if __name__ == "__main__":
    main()
