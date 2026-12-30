"""Time xsv partition only after verifying each output, in fresh directories."""
from pathlib import Path
import platform
import sys
import tempfile

from record_costs import digest, invoke, linux_launcher, run_metrics, save, sha256_file, three_way


def measure(root, apps):
    root.mkdir()
    launcher = linux_launcher(root) if sys.platform == "linux" else None
    files = {**apps, "driver": Path(__file__)}
    if launcher:
        files["launcher"] = launcher
    hashes = {key: sha256_file(value) for key, value in files.items()}
    cases = ("empty", "existing")
    header = b"key,n\n"
    lines = [b"k%03d,%d\n" % (i % 64, i) for i in range(1024)]
    data = header + b"".join(lines)
    expected = {f"k{i:03d}.csv": digest(header + b"".join(lines[i::64])) for i in range(64)}
    save(root/"checks.json", dict(hashes=hashes, input=digest(data), outputs=expected, host=platform.platform()))
    for label in "ab":
        rows = []
        for turn, key, side in three_way(cases, list(apps)):
            with tempfile.TemporaryDirectory(dir=root) as folder:
                work = Path(folder)
                source, out = work/"input.csv", work/"out"
                source.write_bytes(data)
                out.mkdir()
                if key == "existing":
                    for name in expected:
                        (out/name).write_bytes(b"previous contents\n"*20)
                row = invoke([apps[side], "partition", "1", "out", "input.csv"], work, 15, b"", launcher=launcher)
                if (not row["ok"] or source.read_bytes() != data or set(work.iterdir()) != {source, out}
                        or any(p.is_symlink() for p in out.iterdir())
                        or {p.name: sha256_file(p) for p in out.iterdir()} != expected):
                    raise ValueError((key, side, turn, row))
                rows.append(dict(case=key, side=side, turn=turn, **row))
        if hashes != {key: sha256_file(value) for key, value in files.items()}:
            raise ValueError("timing inputs changed")
        summary = {}
        for key in cases:
            for side in apps:
                stat = run_metrics([r for r in rows if r["case"] == key and r["side"] == side])
                summary[key+"/"+side] = stat
                print(label, key, side, *(round(m["median"], 3) for m in stat.values()), stat["wall_ms"]["noise"])
        save(root/("batch-"+label+".json"), dict(samples=rows, summary=summary))


if __name__ == "__main__":
    reference, previous, current, root = (Path(x).resolve() for x in sys.argv[1:])
    measure(root, dict(reference=reference, previous=previous, current=current))
