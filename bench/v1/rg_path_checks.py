"""Compare explicit globs, types and ignore rules with the native ripgrep CLI."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile


def cases():
    # A type can select a dot file, but cannot by itself enter a hidden directory.
    # Explicit globs have higher priority than either the type or the ignore file.
    for flags in ([], ["-t", "py"], ["-T", "rust"], ["-T", "py"],
                  ["-t", "py", "-T", "py"], ["-T", "py", "-t", "py"],
                  ["-t", "py", "-g", "!d.py"], ["-t", "py", "-g", "*.rs"],
                  ["-T", "py", "-g", "*.py"], ["-t", "py", "-g", "!.dot.py"],
                  ["-g", "*.py", "-g", "!d.py"], ["-g", "!d.py", "-g", "*.py"],
                  ["-t", "py", "--hidden"], ["--max-depth", "1"],
                  ["--ignore-file", "skip"], ["--ignore-file", "skip", "--ignore-file", "more"]):
        for mode in (["--files"], ["-n", "-F", "-e", "hit", "-e", "end"]):
            yield ["--sort", "path", *flags, *mode, "tree"]


def file_boundaries():
    # A serial printer uses the record terminator between files. A
    # parallel writer joins buffers with LF. Repeat a path for -j2
    # so worker completion order cannot affect the expected bytes.
    for mode, paths in (("-j1", ["a", "miss", "b"]), ("-j2", ["a", "a"])):
        for flags in ("--crlf --heading", "--crlf -C1", "--crlf -C1 --heading -0",
                      "--crlf -A1 --context-separator=:", "--crlf -B1 --no-context-separator",
                      "--crlf -C1 -c", "--null-data -C1", "--crlf --heading -I",
                      "--crlf --sort path -C1", "--crlf --sort path --sortr none --heading",
                      "--crlf --sort-files --no-sort-files --heading"):
            yield [mode, *flags.split(), "x", *paths]
        yield [mode, "--crlf", "-C1", "x", "bin", "bin"]
        # --vimgrep disables headings in either order, including the gap.
        for flags in ("--heading -I --vimgrep", "--vimgrep --heading", "--vimgrep --heading -C1"):
            yield [mode, *flags.split(), "x", "a", "a"]
        yield [mode, "--heading", "--vimgrep", "x", "bin", "bin"]
    # Choosing a separator must not reorder explicit inputs for summaries.
    yield ["-j1", "--sortr", "path", "--sort", "path", "-c", "x", "b", "a"]


def check(exe, reference):
    env = dict(os.environ)
    env.pop("RIPGREP_CONFIG_PATH", None)
    passed = total = 0
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name in (".dot.py", ".dot.rs", "a.py", "b.rs", "d.py", "e.py",
                     "sub/.dot.py", "sub/b.rs", ".hidden/in.py", "x.md"):
            path = root / "tree" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"hit\nend\n")
        (root / "skip").write_bytes(b"*.rs\n")
        (root / "more").write_bytes(b"*.py\n")

        def run(app, args):
            p = subprocess.run([app, "--no-ignore-parent", "--no-ignore-global", *args],
                               cwd=root, env=env, input=b"", capture_output=True, timeout=10)
            return p.returncode, p.stdout, p.stderr

        for ignored in (False, True):
            if ignored:
                (root / "tree/.ignore").write_bytes(b"d.py\n.dot.py\n!.dot.rs\n")
            for args in cases():
                expected = run(reference, args)
                if expected[2] or expected[0] != (0 if expected[1] else 1):
                    raise ValueError(("unexpected reference", args, expected))
                if args == ["--sort", "path", "-t", "py", "--files", "tree"]:
                    names = b"a.py e.py" if ignored else b".dot.py a.py d.py e.py sub/.dot.py"
                    if expected[1] != b"".join(b"tree/" + name + b"\n" for name in names.split()):
                        raise ValueError(("unexpected type selection", ignored, expected))
                actual = run(exe, args)
                if actual != expected:
                    print(ignored, args, expected, actual)
                passed += actual == expected
                total += 1

        for name, data in (("a", b"x\n"), ("b", b"x\n"), ("miss", b"q\n"), ("bin", b"x\0")):
            (root / name).write_bytes(data)
        for args in file_boundaries():
            expected = run(reference, args)
            if expected[0] or expected[2] or not expected[1]:
                raise ValueError(("unexpected reference output", args, expected))
            actual = run(exe, args)
            if actual != expected:
                print(args, expected, actual)
            passed += actual == expected
            total += 1

        # A suffix on a followed link does not tell us whether it is a directory.
        (root / "links").mkdir()
        (root / "target").mkdir()
        (root / "target/in.py").write_bytes(b"hit\n")
        for name, target in ((".alias.py", "../target"), (".file.py", "../target/in.py"),
                             ("shown", "../target")):
            (root / "links" / name).symlink_to(target)
        for follow in ([], ["-L"]):
            for flags, hidden_dir in ((["-t", "py"], False), (["-t", "py", "--hidden"], True),
                                      (["-g", "*.py"], True), (["-t", "py", "--hidden", "-g", "!.alias.py"], False)):
                args = ["--sort", "path", "--files", *follow, *flags, "links"]
                visible = b"links/.file.py\nlinks/shown/in.py\n"
                names = (b"links/.alias.py/in.py\n" if hidden_dir else b"") + visible
                expected = (0, names, b"") if follow else (1, b"", b"")
                if run(reference, args) != expected:
                    raise ValueError(("unexpected reference link selection", args))
                actual = run(exe, args)
                if actual != expected:
                    print(args, expected, actual)
                passed += actual == expected
                total += 1
    print("rg path filters", passed, "/", total)
    return int(total != 105 or passed != total)


if __name__ == "__main__":
    sys.exit(check(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()))
