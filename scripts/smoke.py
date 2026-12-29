"""Build two standalone Koven programs and verify raw byte streams in a temporary directory."""
import argparse
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

V1 = Path(__file__).resolve().parents[1] / "bench/v1"
sys.path.insert(0, str(V1))
from baseline import build
from portable import TARGETS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path, help="path to a native kovenc")
    cli = parser.parse_args().compiler.resolve(strict=True)
    with TemporaryDirectory() as folder:
        cat = Path(folder) / "cat"
        build(cli, TARGETS["cat"], cat)
        data = bytes(range(256)) + b"\0\xffno final newline"
        run = subprocess.run([cat], input=data, capture_output=True, timeout=10, check=True)
        if run.stdout != data or run.stderr:
            raise ValueError("cat changed binary stdin or produced unexpected diagnostics")
        print("cat: binary stdin OK", flush=True)
        tsort = Path(folder) / "tsort"
        build(cli, TARGETS["tsort"], tsort)
        subprocess.run([sys.executable, "-B", V1 / "tsort_checks.py", tsort], check=True)


if __name__ == "__main__":
    main()
