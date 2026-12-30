"""Compare Koven's embedded and --stdin modes with Rust by Example's map-reduce example.

Set PYTHONPATH to the staged bench/v1 containing check.py.
"""
import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path
import re
import select
import subprocess
import sys
import tempfile
import time

import check
from check import execute, reduction, sha256_file, write_json_atomic

# bench/v1/prepare.sh pins rust-lang/rust-by-example dcc14f912bf8790792a2df082eddc82ab2539229.
MARKDOWN = "e01fde1be67af1483bf16e2af512b9904b778c8058067408da111aae11a6c400"
MODES = {"worker": [], "channel": ["--channel"], "after-join": ["--after-join"]}


def workloads():
    # Preserve the five initial pipe probes, including the short-line control.
    yield "pipe-32k", b" ".join([b"8"*32768]*8)
    yield "pipe-mixed", b"7"*131072 + b" " + b"9"*65536 + b" " + b"12"*65000
    yield "pipe-skew", b"0"*256 + b" " + b"1"*700000
    yield "pipe-large", b"1"*70000 + b" " + b"2"*512000
    yield "pipe-short", b" ".join([b"12345"]*32)
    yield "empty", b""
    yield "one", b"0123456789"
    yield "mixed", b" \r\n0  11\t22\n33\v0044\f55555  "
    # All 25 Unicode White_Space characters, both alone and between digits.
    spaces = "\t\n\v\f\r \u0085\u00a0\u1680" + "".join(map(chr, range(0x2000, 0x200b)))
    spaces += "\u2028\u2029\u202f\u205f\u3000"
    yield "spaces", spaces.encode()
    yield "separators", ("0" + "".join(c + str(i) for i,c in enumerate(spaces, 1))).encode()


def pressure_workloads():
    # Keep both inputs within 1 MiB. Distinct prefixes expose swapped segments.
    yield "wide-64", b" ".join(f"{i:03}".encode() + b"7"*16380 for i in range(64))
    yield "skew-256", b"8"*786432 + b"".join(
        f" {i:03}".encode() + b"9"*1024 for i in range(1, 256))


def paused_reader(cmd, data):
    # Use a file for stdin so feeding input cannot deadlock the paused reader.
    with tempfile.TemporaryFile() as source:
        source.write(data)
        source.seek(0)
        with subprocess.Popen(cmd, stdin=source, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                if not select.select([proc.stdout], [], [], 10)[0]:
                    raise ValueError("timeout before first output")
                time.sleep(0.05)
                if proc.poll() is not None:
                    raise ValueError("process exited before reader resumed")
                out, err = proc.communicate(timeout=10)
                return proc.returncode, out, err
            finally:
                if proc.poll() is None:
                    proc.kill()


def reference(exe):
    code, out, err = execute([exe])
    if code or err:
        raise ValueError(("Rust reference failed", code, err[:120]))
    return reduction(out)


def mode_order(cmd, output, normalized):
    # reduction permits a valid result immediately after its own launch.
    # The two explicit modes make stronger promises than the Rust example.
    if "--channel" not in cmd and "--after-join" not in cmd:
        return True
    ordered = normalized.splitlines()
    count = (len(ordered)-1)//2
    lines = output.splitlines()
    if lines[:count] != ordered[:count]:
        return False
    return "--after-join" not in cmd or lines[count:-1] == ordered[count:-1][::-1]


def compare(cmd, data, want, trials, reader=execute):
    failures = Counter()
    orders = set()
    for _ in range(trials):
        try:
            code, out, err = reader(cmd, data)
            if code or err:
                failures[f"exit={code} stderr={err[:96]!r}"] += 1
            elif reduction(out) != want:
                failures["different normalized output"] += 1
            elif not mode_order(cmd, out, want):
                failures["mode order changed"] += 1
            else:
                orders.add(sha256(out).digest())
        except subprocess.TimeoutExpired:
            failures["timeout"] += 1
        except ValueError as exc:
            failures[str(exc)] += 1
    return dict(trials=trials, failed=sum(failures.values()), failures=failures, orders=len(orders))


def case(name, data, exe, want, app, trials, reader=execute):
    embedded = name == "embedded"
    cmd, stdin = ([app], b"") if embedded else ([app, "--stdin"], data)
    modes = {key: compare([*cmd, *flags], stdin, want, trials, reader) for key, flags in MODES.items()}
    print(name, {k: row["failed"] for k, row in modes.items()}, "failed of", trials, flush=True)
    return dict(bytes=len(data), sha256=sha256(data).hexdigest(), stdin=not embedded,
                reference=sha256_file(exe), expected=sha256(want).hexdigest(), modes=modes)


def run(up, app, work, trials, pressure=False):
    md, src, ref = up/"mapreduce.md", up/"mapreduce.rs", up/"bin/mapreduce"
    markdown, template = md.read_bytes(), src.read_bytes()
    if (sha256(markdown).hexdigest() != MARKDOWN or
            re.findall(rb"^```rust,editable\n(.*?)^```$", markdown, re.M | re.S) != [template]):
        raise ValueError("Rust example differs from pinned editable block")
    literal = re.compile(rb'let data = "([0-9\n]+)";')
    original, = literal.findall(template)
    report = dict(driver=sha256_file(Path(__file__)), check=sha256_file(Path(check.__file__)),
                  candidate=sha256_file(app),
                  markdown=MARKDOWN, source=sha256(template).hexdigest(), cases={})
    # Rust excludes ASCII information separators from split_whitespace.
    # Unlike Rust panic output, Koven rejects these before launching workers.
    if not pressure:
        report["non_digits"] = []
        for cp in (28, 29, 30, 31, 0x200b, 0x10000):
            if execute([app, "--stdin"], ("3"+chr(cp)+"5").encode()) != (1, b"", b""):
                raise ValueError(("non-digit accepted or emitted a partial result", cp))
            report["non_digits"].append(cp)
    # Rebuild the original too, to check the prepared binary against the pinned source.
    prepared = reference(ref)
    source, exe = work/"case.rs", work/"reference"
    edited = literal.sub(b'let data = include_str!("input.txt");', template)
    for name, data in [("original", original), *(pressure_workloads() if pressure else workloads())]:
        (work/"input.txt").write_bytes(data)
        source.write_bytes(template if name == "original" else edited)
        subprocess.run(["rustc", "-O", source, "-o", exe], check=True, timeout=60)
        want = reference(exe)
        if name == "original" and want != prepared:
            raise ValueError("prepared Rust binary differs from compiled example")
        if name == "original":
            report["cases"]["embedded"] = case("embedded", data, ref, prepared, app, trials)
        report["cases"][name] = case(name, data, exe, want, app, trials)
        if pressure and name != "original":
            key = name + "-paused"
            report["cases"][key] = case(key, data, exe, want, app, trials, paused_reader)
    if sha256_file(app) != report["candidate"]:
        raise ValueError("candidate changed during run")
    report["failed"] = sum(mode["failed"] for case in report["cases"].values() for mode in case["modes"].values())
    report["trials"] = len(report["cases"])*len(MODES)*trials
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("upstream", "app", "report"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--trials", type=int, default=8, help="repetitions per case and mode")
    parser.add_argument("--pressure", action="store_true", help="run original controls and large normal/paused pipes")
    args = parser.parse_args()
    if args.trials < 1:
        parser.error("--trials must be positive")
    try:
        with tempfile.TemporaryDirectory(dir=args.report.parent) as tmp:
            report = run(args.upstream.resolve(), args.app.resolve(), Path(tmp), args.trials, args.pressure)
        write_json_atomic(args.report, report)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))
    print(report["failed"], "failed of", report["trials"])
    return int(report["failed"] != 0)


if __name__ == "__main__":
    sys.exit(main())
