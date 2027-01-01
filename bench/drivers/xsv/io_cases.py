"""Open errors and local input protection. All destinations are disposable."""
import os
from pathlib import Path
import subprocess
import tempfile


ROWS = b"k,v\nA,1\nX,2\nA,3\nB,4\n"


def snapshot(root):
    return {str(p.relative_to(root)): ("link", str(p.readlink())) if p.is_symlink()
            else "dir" if p.is_dir() else p.read_bytes() for p in root.rglob("*")}


def invoke(app, root, args, write_only=False):
    # An unreadable index can still be overwritten by a fallback writer.
    if write_only:
        (root/"a.csv.idx").chmod(0o200)
    try:
        proc = subprocess.run([app, *args, "a.csv"], cwd=root, capture_output=True, timeout=5)
    finally:
        if write_only:
            (root/"a.csv.idx").chmod(0o600)
    return proc.returncode, proc.stdout, proc.stderr, snapshot(root)


def failure(app, cmd, path, target, indexed):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root/"out").mkdir()
        (root/"out/B.csv").write_bytes(b"KEEP")
        (root/"plain").write_bytes(b"KEEP")
        if indexed:
            (root/"a.csv.idx").write_bytes(bytes(8))
        if path != "a.csv":
            (root/"a.csv").write_bytes(ROWS)
        if target:
            (root/path).symlink_to(("../" if "/" in path else "") + target + "/leaf")
        else:
            (root/path).mkdir()
        return invoke(app, root, cmd)


def open_errors(candidate, reference):
    # Only the target of the link differs. Looking at its visible parents
    # cannot distinguish a non-directory from a missing component.
    for cmd, path, indexed in (
        (["index"], "a.csv", False), (["index"], "a.csv.idx", False),
        (["partition", "1", "out"], "a.csv", False),
        (["partition", "1", "out"], "out/X.csv", False),
        (["split", "out"], "a.csv", False), (["split", "out"], "a.csv", True),
        (["split", "out"], "out/0.csv", False), (["stats", "-j1"], "a.csv", True),
    ):
        for target, why in (("plain", b"Not a directory"), ("missing", b"No such file")):
            want, got = [failure(app, cmd, path, target, indexed) for app in (reference, candidate)]
            if want[0] != 1 or want[1] or why not in want[2] or want != got:
                raise ValueError(("link target", cmd, path, target, indexed, want, got))
    for path in ("blocked", "blocked/new"):
        cmd = ["split", path]
        want, got = [failure(app, cmd, "blocked", "plain", False) for app in (reference, candidate)]
        if want[0] != 1 or want[1] or want != got:
            raise ValueError(("output directory", path, want, got))
    # A directory opens but is not a readable index. In particular, slice
    # must not report success or overwrite the destination via a fallback.
    for cmd in (["slice", "-o", "out/B.csv"], ["count"], ["split", "out"],
                ["stats", "-j1"], ["frequency", "-j1"], ["sample", "2"]):
        want, got = [failure(app, cmd, "a.csv.idx", None, False) for app in (reference, candidate)]
        if want[:3] != (1, b"", b"Is a directory (os error 21)\n") or want != got:
            raise ValueError(("index directory", cmd, want, got))


def sequential_errors(candidate, reference):
    # Sequential split flushes earlier chunks before a failed open. Check
    # ELOOP and ENAMETOOLONG independently of the host errno numbers.
    def split(app, target, size, link=None):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/"a.csv").write_bytes(ROWS)
            (root/"out").mkdir()
            (root/"out/0.csv").write_bytes(b"KEEP")
            (root/"out/2.csv").symlink_to(target)
            if link:
                link(root/"a.csv", root/"out/3.csv")
            private = root/"out/private"
            private.mkdir()
            before = snapshot(root)
            private.chmod(0)
            try:
                result = invoke(app, root, ["split", "-s" + str(size), "out"])
            finally:
                private.chmod(0o700)
            if link and (result[:2] != (1, b"") or b"aliases" not in result[2] or before != result[3]):
                raise ValueError(("alias after inaccessible chunk", target, link.__name__, result))
            return result

    for target, reason in (("0.csv/leaf", b"Not a directory"), ("2.csv", b"Too many levels of symbolic links"),
                           ("private/new", b"Permission denied"), ("x"*300, b"File name too long")):
        for size in (1, 2):
            want, got = [split(app, target, size) for app in (reference, candidate)]
            first = b"k,v\nA,1\n" + (b"X,2\n" if size == 2 else b"")
            if (want[:2] != (1, b"") or not want[2].startswith(reason) or not got[2].startswith(reason)
                    or (target in ("0.csv/leaf", "private/new") and want[2] != got[2])
                    or want[3]["out/0.csv"] != first or (size == 1 and want[3]["out/1.csv"] != b"k,v\nX,2\n")
                    or want[:2] != got[:2] or want[3] != got[3]):
                raise ValueError(("sequential split", target, size, want, got))
        # An inaccessible third file must not hide an alias in the fourth.
        for link in (os.link, os.symlink):
            split(candidate, target, 1, link)


def output_aliases(candidate, reference):
    # Indexed split must catch an impossible later path before the first
    # truncation. Upstream unwraps failed parallel opens, so use local policy.
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root/"a.csv").write_bytes(ROWS)
        subprocess.run([reference, "index", "a.csv"], cwd=root, check=True, timeout=5)
        (root/"out").mkdir()
        (root/"out/0.csv").write_bytes(b"KEEP")
        (root/"out/1.csv").symlink_to("0.csv/leaf")
        expected = snapshot(root)
        code, stdout, stderr, actual = invoke(candidate, root, ["split", "-s1", "out"])
        if code != 1 or stdout or stderr != b"Not a directory (os error 20)\n" or actual != expected:
            raise ValueError(("invalid later chunk", code, stderr, actual))
    # Local policy. Never ask the reference to truncate its own input.
    for cmd, dest in ((["index"], "a.csv.idx"), (["split", "-s1", "out"], "out/1.csv"),
                      (["partition", "1", "out"], "out/X.csv"),
                      (["frequency", "-j1", "-o", "dest"], "dest"),
                      (["slice", "-s1", "-o", "dest"], "dest"),
                      (["stats", "-j1", "-o", "dest"], "dest"), (["sample", "2", "-o", "dest"], "dest")):
        for source in (["a.csv"] if cmd[0] in ("index", "split") else ["a.csv", "a.csv.idx"]):
            for link in (os.link, os.symlink):
                with tempfile.TemporaryDirectory() as folder:
                    root = Path(folder)
                    (root/"out").mkdir()
                    (root/"out/0.csv").write_bytes(b"KEEP")
                    (root/"a.csv").write_bytes(ROWS)
                    if source.endswith(".idx"):
                        subprocess.run([reference, "index", "a.csv"], cwd=root, check=True, timeout=5)
                    link(root/source, root/dest)
                    expected = snapshot(root)
                    if cmd[0] == "partition":
                        # Existing writers must still flush on a later failure.
                        expected["out/A.csv"] = b"k,v\nA,1\n"
                    modes = (False, True) if cmd[0] == "slice" and source.endswith(".idx") else (False,)
                    for write_only in modes:
                        code, stdout, stderr, actual = invoke(candidate, root, cmd, write_only)
                        if code != 1 or stdout or b"aliases" not in stderr or actual != expected:
                            raise ValueError(("output alias", cmd, source, link.__name__, write_only, code, stderr, actual))
