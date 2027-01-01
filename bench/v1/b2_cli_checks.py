"""Replay the b2sum subset of hash_cases and compare file and option handling."""
from collections import Counter
import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from check import sha256_file, write_json_atomic
from cli_matrix import digest, run

REV = "ed1974ea83433eba7b2d95c5dcd9ac33cb847913"
KAT = "5031ac14800798ae15cee79c04d65e326a575f2c968c7e2846a79bd07a1c0e61"
INPUTS = "d13482e0d5d5d71b6e47c987a259b4aa78f0b783b2c30039cc470fba005933b9"
GOLDEN = "cd85dc01250dacd3ad56512fd5013a643e09657bea930687088d135affe7f16e"
MODES = ("blake2b", "blake2s", "blake2bp", "blake2sp")
FILES = {"one": b"xyz", "data": bytes(range(256)) * 33, "empty": b"",
         "-name": b"one", "--tag": b"tag", "é": b"\0\xff"}


def commands():
    for mode in MODES:
        for extra in ([], ["--tag"], ["-l", "128"]):
            for args in (
                ["-a" + mode, "data"], ["-a", mode, "one", "empty", "data"],
                ["-a", mode, "-", "data", "-"], ["-a", mode, "--", "-name"],
                ["one", "-a" + mode, "data"], ["-a", mode, "missing", "data"],
                ["-a", mode, "folder", "one"], ["-a", mode, "é"],
            ):
                yield "paths", extra + args, b"\0abc\xff", None
    for value in ("", "0", "-0", " +8", "+8", "-8", "16", "7", "-1", "128", "256", "0x10",
                  "8 ", "  ", "-", "+", "999", "-16", "512", "520", "18446744073709551616",
                  "18446744073709551608", "18446744073709551615", "000000000000000000008"):
        yield "length", ["-l", value], b"abc", None
        yield "length", ["-l" + value] if value else ["-l", "", "one"], b"abc", None
    for args in (
        ["-a", ""], ["-ablake2B"], ["-a", "sha256"], ["-a", "blake2s", "-l512"],
        ["-l512", "-ablake2s", "-ablake2b"], ["-l520", "-l8"], ["-l7", "-l8"],
        ["-", "-"], ["-", "--tag", "-"], ["--", "-"], ["--", "--tag"],
        ["--h"], ["--hel"], ["--help"], ["--t"], ["--ta"], ["--tag", "--tag"],
        ["--tag", "--help"], ["--help", "-a", "bogus"],
    ):
        yield "command", args, b"abc", None
    for option in ("-a", "-l", "-h", "-z", "--none", "--tag=yes", "--help=1"):
        yield "getopt", [option], b"abc", None


def vectors(rows):
    # hash_cases.main also builds b3sum and requires the frozen compiler.
    for mode in MODES:
        selected = [v for v in rows if v["hash"] == mode and not v["key"]]
        if len(selected) != 256:
            raise ValueError("unexpected unkeyed vectors for " + mode)
        for v in selected:
            yield "official", ["-a", mode], bytes.fromhex(v["in"]), (v["out"] + "  -\n").encode()
        for length in (8, 128, 248):
            for size in (0, 511, 512, 513, 1024, 8193):
                args = ["-a", mode, "-l", str(length), "--tag"]
                yield "tag", args, bytes(i % 251 for i in range(size)), None


def fingerprint(value):
    return digest(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())


def read_case(exe, args, root, start):
    with (root / "input").open("rb") as stream:
        stream.seek(start)
        p = subprocess.run(["b2sum", *args], executable=exe, cwd=root, stdin=stream,
                           capture_output=True, timeout=120)
        return p.returncode, repr(p.stdout), repr(p.stderr), stream.tell()


def pipe_case(exe, mode, root):
    # Write across block boundaries. The OS is free to coalesce writes.
    with subprocess.Popen(["b2sum", "-a", mode, "-", "-"], executable=exe, cwd=root,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p:
        try:
            for n in (1, 62, 66, 383):
                p.stdin.write(bytes([n % 251]) * n)
                p.stdin.flush()
                time.sleep(0.01)
            out, err = p.communicate(b"x", timeout=20)
        finally:
            if p.poll() is None:
                p.kill()
        return p.returncode, repr(out), repr(err)


def streams(ref, app, native, candidate):
    rows = []
    for size in [n + i for n in (64, 128, 512, 65536) for i in (-1, 0, 1)] + [67108865]:
        for root in (native, candidate):
            with (root / "input").open("wb") as f:
                if size == 67108865:
                    f.seek(size - 1)
                    f.write(b"x")
                else:
                    f.write(bytes(i % 251 for i in range(size)))
        commands = [(["input"], 0)] if size == 67108865 else [
            (["-a", mode, *args], start) for mode in MODES
            for args, start in ((["input"], 0), (["-"], 3), (["-", "-"], 0))]
        for args, start in commands:
            want = read_case(ref, args, native, start)
            got = read_case(app, args, candidate, start)
            if want[0] or want[1] == "b''" or want[2] != "b''" or want[3] != (size if "-" in args else 0):
                raise ValueError(("bad reference read", size, args, want))
            rows.append(dict(size=size, args=args, start=start, reference=want, candidate=got, match=want == got))
    for mode in MODES:
        want = pipe_case(ref, mode, native)
        got = pipe_case(app, mode, candidate)
        if want[0] or want[1] == "b''" or want[2] != "b''":
            raise ValueError(("bad reference pipe", mode, want))
        rows.append(dict(pipe=mode, reference=want, candidate=got, match=want == got))
    if len(rows) != 149:
        raise ValueError("missing stream checks")
    return rows


def output_errors(ref, app, native, candidate):
    # C b2sum ignores printf failures and still processes later operands.
    def probe(exe, root, channel, args):
        options = dict(stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        with (root / "one").open("rb") as readonly:
            options[channel] = readonly
            p = subprocess.run(["b2sum", *args], executable=exe, cwd=root, timeout=10, **options)
        return p.returncode, repr(p.stdout), repr(p.stderr)

    rows = []
    for channel, args in (("stderr", ["missing", "one"]), ("stderr", ["folder", "one"]),
                          ("stdout", ["-l7"]), ("stdout", ["-l520"]), ("stdout", ["one"])):
        want = probe(ref, native, channel, args)
        got = probe(app, candidate, channel, args)
        if want[0] != (111 if args[0].startswith("-l") else 0) or (channel == "stderr" and want[1] == "b''"):
            raise ValueError(("bad reference output failure", channel, args, want))
        rows.append(dict(channel=channel, args=args, reference=want, candidate=got, match=want == got))
    return rows


def cli_result(app, args, data, root, group, name="b2sum"):
    direct = run(app, name, args, data, root)
    if group != "getopt" or sys.platform != "linux":
        return direct, None
    os.environ["KOVEN_B2SUM_GETOPT"] = "glibc"
    try:
        return direct, run(app, name, args, data, root)
    finally:
        del os.environ["KOVEN_B2SUM_GETOPT"]


def invocation_checks(ref, app, native, candidate):
    # Usage uses the full argv[0]. Only the getopt prefix differs by libc.
    rows = []
    for name in ("./b2sum", "/tmp/工具 name", "alias", "", "dir/", "-cmd"):
        for arg in ("--help", "-l7", "-aunknown", "-z", "--none", "--tag=yes", "-l"):
            group = "usage" if arg in ("--help", "-l7", "-aunknown") else "getopt"
            want = run(ref, name, [arg], b"", native)
            code = 1 if group == "getopt" else 0 if arg == "--help" else 111
            stream = "stderr" if code else "stdout"
            if (want.get("status") != code or
                    b"Usage: " + name.encode() + b" [OPTION]" not in ast.literal_eval(want[stream])):
                raise ValueError(("unexpected invocation result", name, arg, want))
            direct, hinted = cli_result(app, [arg], b"", candidate, group, name)
            match = (hinted if hinted is not None else direct) == want
            rows.append(dict(name=name, option=arg, reference=want, candidate=direct,
                             glibc=hinted, direct_match=direct == want, match=match))
    return rows


def check(app, up, receipt):
    src = up / "blake2"
    ref = up / "bin/b2sum"
    kat = (src / "testvectors/blake2-kat.json").read_bytes()
    if subprocess.check_output(["git", "-C", src, "rev-parse", "HEAD"]).decode().strip() != REV or digest(kat) != KAT:
        raise ValueError("unexpected BLAKE2 revision or test vectors")
    subprocess.run(["git", "-C", src, "diff", "--exit-code", "HEAD", "--"], check=True)
    cases = [*commands(), *vectors(json.loads(kat))]
    cases += [("getopt", [arg], b"", None) for arg in ("--ta=", "--h=yes", "--=x", "--x=5", "-é")]
    cases += [("prefix", [arg, "one"], b"", None) for arg in ("one/two", "one/")]
    cases += [("posix", ["one", "--tag"], b"", None), ("getopt", ["-z"], b"", None)]
    files = {name: digest(data) for name, data in FILES.items()}
    inputs = [(group, args, digest(data)) for group, args, data, _ in cases]
    if len({(tuple(args), stdin) for _, args, stdin in inputs}) != 1275 or fingerprint([files, inputs]) != INPUTS:
        raise ValueError("duplicate, missing or changed b2sum inputs")
    rows = []
    golden = []
    passed = Counter()
    with tempfile.TemporaryDirectory() as tmp:
        native, candidate = Path(tmp) / "reference", Path(tmp) / "candidate"
        for root in (native, candidate):
            (root / "folder").mkdir(parents=True)
            for name, data in FILES.items():
                (root / name).write_bytes(data)
        names = invocation_checks(ref, app, native, candidate)
        io_rows = streams(ref, app, native, candidate)
        failures = output_errors(ref, app, native, candidate)
        for index, (group, args, data, expected) in enumerate(cases):
            if index == len(cases) - 2:
                os.environ["POSIXLY_CORRECT"] = ""
            want = run(ref, "b2sum", args, data, native)
            if expected is not None:
                if want != dict(status=0, stdout=repr(expected), stderr=repr(b""), file=None):
                    raise ValueError(("upstream disagrees with vector", args, len(data)))
            elif group == "getopt":
                # libc wording differs. Require a diagnostic and compare every byte on this host.
                if want.get("status") != 1 or want["stdout"] != repr(b"") or want["stderr"] == repr(b""):
                    raise ValueError(("unexpected getopt result", args, want))
            else:
                golden.append(want)
            direct, hinted = cli_result(app, args, data, candidate, group)
            if hinted is not None:
                # Only the getopt message may differ without the host hint.
                error = ast.literal_eval(direct["stderr"]) if "stderr" in direct else b""
                usage = ast.literal_eval(want["stderr"]).partition(b"Usage: b2sum")[2]
                if (direct.get("status") != 1 or direct.get("stdout") != repr(b"") or
                        not error.startswith(b"b2sum: ") or not usage or
                        error.partition(b"Usage: b2sum")[2] != usage):
                    raise ValueError(("unexpected direct result", args, direct))
            got = direct if hinted is None else hinted
            passed[group] += got == want
            rows.append(dict(group=group, args=args, stdin=digest(data), match=got == want,
                             reference=want, candidate=direct, glibc=hinted, direct_match=direct == want,
                             posix="POSIXLY_CORRECT" in os.environ))
    if fingerprint(golden) != GOLDEN:
        raise ValueError("unexpected reference output for files, options or tags")
    write_json_atomic(receipt, dict(revision=REV, vectors=KAT, inputs=INPUTS, golden=GOLDEN,
                                   reference=sha256_file(ref), candidate=sha256_file(app),
                                   driver=sha256_file(Path(__file__)), fixtures=files, invocations=names, cases=rows, streams=io_rows, output_errors=failures))
    for group, count in Counter(row["group"] for row in rows).items():
        print("b2sum", group, f"{passed[group]}/{count}")
    count = sum(row["match"] for row in io_rows)
    print("b2sum streams", f"{count}/{len(io_rows)}")
    print("b2sum direct CLI and vectors", sum(row["direct_match"] for row in rows), "/", len(rows))
    valid = sum(row["match"] for row in failures)
    print("b2sum output errors", f"{valid}/{len(failures)}")
    print("b2sum invocation names", sum(row["direct_match"] for row in names), "direct,",
          sum(row["match"] for row in names), "host /", len(names))
    return int(not all(row["match"] for row in names) or sum(passed.values()) != len(cases) or count != len(io_rows) or valid != len(failures))


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit("usage: b2_cli_checks.py candidate upstream receipt")
    os.environ.update(LC_ALL="C", LANG="C")
    os.environ.pop("POSIXLY_CORRECT", None)
    os.environ.pop("KOVEN_B2SUM_GETOPT", None)
    sys.exit(check(*(Path(p).resolve() for p in sys.argv[1:])))
