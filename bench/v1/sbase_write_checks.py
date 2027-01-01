"""Check sbase write errors without changing the host's own stdout."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from cat_large import short_limit


def close_stdout():
    os.close(1)


def compare(exe, name, folder, mode, data, args):
    reader, writer = os.pipe()
    try:
        if mode == "full":
            os.set_blocking(writer, False)
            try:
                while True:
                    os.write(writer, b"x" * 4096)
            except BlockingIOError:
                pass
            # A small write can still fit after an atomic block was declined.
            try:
                while True:
                    os.write(writer, b"x")
            except BlockingIOError:
                pass
        result = subprocess.run([name, *args], executable=exe, input=data, cwd=folder,
                                env=dict(os.environ, LC_ALL="C"),
                                stdout=writer if mode == "full" else reader,
                                preexec_fn=close_stdout if mode == "closed" else None,
                                stderr=subprocess.PIPE, timeout=5)
        return result.returncode, result.stderr
    finally:
        os.close(reader)
        os.close(writer)


def check(ref, app, name, folder):
    if name not in ("cat", "tsort") or ref.samefile(app):
        raise ValueError("need distinct programs and a known name")
    cases = [(b"", []), (b"a b\n", []), (b"a b\n" * 8192, []), (b"", ["input"])]
    if name == "cat":
        # A failed write must stop before opening the missing next operand.
        cases.extend([(b"", ["input", "missing"]), (b"", ["missing", "input"])])
    else:
        cases.extend([(b"a b b a\n", []), (b"a\n", []),
                      (b"a" * 65536 + b" b\nz y y z\n", [])])
    passed = total = 0
    for mode, reason in (("readonly", b"Bad file descriptor"),
                         ("closed", b"Bad file descriptor"),
                         ("full", b"Resource temporarily unavailable")):
        for idx, (data, args) in enumerate(cases):
            original, candidate = [compare(exe, name, folder, mode, data, args) for exe in (ref, app)]
            if idx == 1 and (b"<stdout>: " + reason not in original[1] or not original[0]):
                raise ValueError(("unexpected reference", mode, original))
            passed += original == candidate
            total += 1
            if original != candidate:
                print(name, mode, idx, original, candidate)
    # Compare the exact prefix on a partial write. With tsort the second
    # case also requires the loop warning before the deferred write failure.
    for data in (b"x" * 200 + b" y\n", b"a" * 65536 + b" b\ny z z y\n"):
        results = []
        target = Path(folder) / "partial"
        for exe in (ref, app):
            with target.open("wb") as output:
                run = subprocess.run([name], executable=exe, cwd=folder, input=data, stdout=output,
                                     stderr=subprocess.PIPE, env=dict(os.environ, LC_ALL="C"),
                                     preexec_fn=short_limit, timeout=5)
            results.append((run.returncode, run.stderr, target.read_bytes()))
        original, candidate = results
        if not original[0] or b"File too large" not in original[1] or len(original[2]) != 135:
            raise ValueError(("unexpected partial write", original))
        passed += original == candidate
        total += 1
        if original != candidate:
            print(name, "partial", len(data), original[:2], candidate[:2])
    print(name, "write diagnostics", passed, "/", total)
    return int(passed != total)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        (Path(root) / "input").write_bytes(b"a b\n")
        sys.exit(check(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), sys.argv[3], root))
