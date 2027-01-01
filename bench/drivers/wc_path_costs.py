"""Measure wc path-error handling only, including process startup.

python3 -B wc_path_costs.py GNU_WC PREVIOUS CANDIDATE RESULTS.json
"""
import base64
import os
from pathlib import Path
import platform
import subprocess
import sys
from tempfile import TemporaryDirectory

from record_costs import invoke, linux_launcher, run_metrics, save, sha256_file, three_way


def check(reference, previous, candidate, report):
    programs = dict(reference=reference, previous=previous, candidate=candidate)
    hashes = {k: sha256_file(v) for k, v in programs.items()}
    if len(set(hashes.values())) != 3 or report.exists():
        raise ValueError("need distinct wc binaries and a new report")
    os.environ["LC_ALL"] = "C"
    os.environ.pop("POSIXLY_CORRECT", None)
    rows = {depth: {k: [] for k in programs} for depth in (1, 48)}
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        # Align the executable basename, including GNU wc installed as gwc.
        link = root/"wc"
        link.symlink_to(reference)
        commands = dict(programs, reference=link)
        if not subprocess.check_output([link, "--version"], timeout=5).startswith(b"wc (GNU coreutils) 9.12\n"):
            raise ValueError("expected GNU wc 9.12")
        launcher = linux_launcher(root) if sys.platform == "linux" else None
        for turn, depth, side in three_way(rows, list(programs)):
            name = "x/"*depth + "missing"
            cmd = [str(commands[side]), "-c", "--total=never", *([name]*160)]
            expected = f"wc: {name}: No such file or directory\n".encode()*160
            result = invoke(cmd, root, 8, b"", expected, launcher=launcher)
            # invoke normally requires exit 0. These operands must fail with
            # status 1 and exactly the same bytes on both streams.
            if (result["timed_out"] or result["exit_code"] != 1 or result["stdout_len"] or
                    result["stderr_len"] != len(expected) or
                    base64.b64decode(result["stderr_b64"]) != expected or os.path.lexists(root/"x")):
                raise ValueError((turn, depth, side, "unexpected wc behaviour"))
            rows[depth][side].append(dict(turn=turn, wall_ms=result["wall_ms"], cpu_ms=result["cpu_ms"],
                                          peak_rss_kib=result["peak_rss_kib"]))
    if hashes != {k: sha256_file(v) for k, v in programs.items()}:
        raise ValueError("binary changed during measurement")
    metrics = {depth: {k: run_metrics(v) for k, v in group.items()} for depth, group in rows.items()}
    for depth, group in metrics.items():
        for side, stats in group.items():
            print(depth, side, stats["wall_ms"]["n"], round(stats["wall_ms"]["median"], 3), "ms")
    save(report, dict(host=platform.system(), arch=platform.machine(), binaries=hashes,
                      driver=sha256_file(Path(__file__)), samples=rows, stats=metrics))


if __name__ == "__main__":
    check(*(Path(arg).resolve() for arg in sys.argv[1:]))
