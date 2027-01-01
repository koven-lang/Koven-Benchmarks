"""Compare Rust By Example, the original string builder, and Koven byte slicing."""
import base64
from pathlib import Path
import platform
import re
import subprocess
import sys

from record_costs import digest, invoke, linux_launcher, run_metrics, save, sha256_file, three_way

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"v1"))
from mapreduce_oracle import MARKDOWN, pressure_workloads, reduction


def rust_reference(up, work):
    doc = (up/"mapreduce.md").read_bytes()
    source = (up/"mapreduce.rs").read_bytes()
    if digest(doc) != MARKDOWN or re.findall(rb"^```rust,editable\n(.*?)^```$", doc, re.M | re.S) != [source]:
        raise ValueError("expected the pinned Rust By Example source")
    # Replace only the literal input. Like that literal the input must live
    # for the entire program, since spawned workers borrow its segments.
    adapted, n = re.subn(rb'let data = "[0-9\n]+";', b"""static INPUT: std::sync::OnceLock<String> = std::sync::OnceLock::new();
    let data = INPUT.get_or_init(|| std::io::read_to_string(std::io::stdin()).unwrap());""", source)
    if n != 1:
        raise ValueError("unexpected reference input")
    path = work/"example.rs"
    path.write_bytes(adapted)
    subprocess.run(["rustc", "-O", path, "-o", work/"reference"], check=True)
    return path


def measure(up, previous, current, work):
    work.mkdir()
    source = rust_reference(up, work)
    apps = {"rust": [work/"reference"], "builder": [previous, "--stdin"], "slice": [current, "--stdin"]}
    launcher = linux_launcher(work) if sys.platform == "linux" else None
    inputs = {side: cmd[0] for side, cmd in apps.items()}
    inputs.update(source=source, driver=Path(__file__))
    if launcher:
        inputs["launcher"] = launcher
    expected = {}
    for key, data in pressure_workloads():
        inputs[key] = work/key
        inputs[key].write_bytes(data)
        # Derive the expected normalized output from the actual segments.
        events, results = [], []
        total = 0
        for i, word in enumerate(data.split()):
            value = sum(b-48 for b in word)
            total += value
            events.append(b'data segment %d is "%s"\n' % (i, word))
            results.append(b'processed segment %d, result=%d\n' % (i, value))
        expected[key] = b"".join(events+results+[b"Final sum result: %d\n" % total])
    hashes = {k: sha256_file(p) for k, p in inputs.items()}
    save(work/"checks.json", dict(hashes=hashes, expected={k:digest(v) for k,v in expected.items()},
                                  os=platform.platform(), rustc=subprocess.check_output(["rustc", "-V"], text=True).strip()))
    for label in ("a", "b"):
        rows = []
        for turn, key, side in three_way(expected, list(apps)):
            want = expected[key]
            row = invoke(apps[side], work, 15, want, launcher=launcher, stdin_path=inputs[key])
            # Scheduling may reorder complete lines. Keep the stricter byte
            # result separately, and never accept missing or interleaved events.
            output = base64.b64decode(row.pop("stdout_b64"))
            if (row["timed_out"] or row["exit_code"] != 0 or row["stderr_len"]
                    or row["stdout_len"] != len(output) or reduction(output) != want):
                raise ValueError((key, side, turn, row))
            rows.append(dict(side=side, key=key, turn=turn, identical=row.pop("ok"), **row))
        if any(sha256_file(inputs[k]) != v for k, v in hashes.items()):
            raise ValueError("input changed")
        summary = {}
        for key in expected:
            for side in apps:
                stats = run_metrics([r for r in rows if r["side"] == side and r["key"] == key])
                summary[key+"/"+side] = stats
                print(label, key, side, round(stats["wall_ms"]["median"], 3), stats["peak_rss_kib"]["median"])
        save(work/f"batch-{label}.json", dict(samples=rows, summary=summary))


if __name__ == "__main__":
    measure(*(Path(s).resolve() for s in sys.argv[1:]))
