"""Replay fixed GoAWK output fixtures with host file descriptors, in scratch only."""
from collections import Counter
from contextlib import ExitStack
from hashlib import sha256
import errno
import itertools
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import awk_abort_checks as aborts
import awk_output_checks as outputs
from awk_input_checks import invoke
from awk_output_guards import SOURCE, trial
from host_awk import serve


def adapted(command, *, cwd, input, capture_output, timeout):
    """Keep actual buffered descriptors alive until close or interpreter exit."""
    if not capture_output or timeout <= 0:
        raise ValueError("expected a captured test invocation")
    streams = {}
    pending = {}
    stdout = bytearray()

    def drain(name, keep=0):
        data = pending[name]
        if not 0 <= keep <= min(len(data), 65536):
            raise ValueError("invalid buffered byte count")
        count = len(data) - keep
        if count:
            if streams[name].write(data[:count]) != count:
                raise OSError(errno.EIO, "short fixture write")
            del data[:count]

    def handle(directory, work, operation):
        name = os.fsdecode((directory/"command").read_bytes())
        data = (directory/"payload").read_bytes()
        if operation == b"OUTPUT\n":
            stdout.extend(data)
            return 0, b""
        verb, sep, count = operation.rstrip(b"\n").partition(b" ")
        if verb in (b"CREATE", b"APPEND", b"WRITE"):
            if not count.isdigit():
                raise ValueError("missing buffered byte count")
        elif verb not in (b"FLUSH", b"CLOSE") or sep or data:
            raise ValueError("unexpected file operation")
        # Only generated fixtures in a fresh temporary working directory.
        # Keep the original spelling for the kernel and for the stream key.
        path = os.path.join(work, name) if name else ""
        if name and (os.path.isabs(name) or not Path(os.path.realpath(path)).is_relative_to(work.resolve())):
            raise ValueError("output outside fixture")
        action = "open"
        try:
            if verb in (b"CREATE", b"APPEND"):
                if name in streams:
                    raise ValueError("duplicate stream open")
                flags = os.O_TRUNC if verb == b"CREATE" else os.O_APPEND
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | flags, 0o644)
                streams[name] = stack.enter_context(os.fdopen(fd, "wb", buffering=0))
                pending[name] = bytearray()
            action = "write"
            if verb in (b"FLUSH", b"CLOSE"):
                drain(name)
                if verb == b"CLOSE":
                    streams.pop(name).close()
                    del pending[name]
            else:
                pending[name].extend(data)
                drain(name, int(count))
            return 0, b""
        except OSError as exc:
            return -1, f"{action} {name}: {os.strerror(exc.errno).lower()}".encode()

    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryFile() as err:
        directory = Path(tmp)
        (directory/"input").write_bytes(input)
        cmd = [command[0], "--file-relay-dir", directory, *command[1:]]
        with ExitStack() as stack:
            status = serve(cmd, directory, cwd, handle, stderr=err, timeout=timeout)
            if status == 0 and streams:
                raise ValueError("normal exit left unclosed files")
            # A runtime error terminates Koven before finish(). GoAWK closes
            # its outstanding writers on this path as well.
            for name in pending:
                drain(name)
        err.seek(0)
        return subprocess.CompletedProcess(command, status, bytes(stdout), err.read())


def permissions():
    if os.geteuid() == 0:
        raise ValueError("permission checks require a non-root user")
    for kind, test in (("no-write", "< 0"), ("link", "> 0")):
        for op in (">", ">>"):
            source = SOURCE.replace("{test}", test).replace("> ARGV", op+" ARGV")
            for action in ('close("out")', 'fflush("out")'):
                yield kind, source.replace('close("out")', action)
            yield kind, 'BEGIN { print "bad" '+op+' ARGV[1]; print "corrupt" > "out"; close("out") }'
            yield kind, ('BEGIN { print "before" > "prior"; print "bad" '+op+' ARGV[1]; '
                         'print "corrupt" > "prior"; close("prior") }')


def stream_cases():
    for path, source, files, *_ in outputs.cases():
        yield "visibility", ["-Escript", path], source, files
    for source, files, *_ in outputs.writers():
        yield "writers", ["-Escript"], source, files
    for source, *_ in outputs.interrupted():
        yield "interrupted", ["-Escript"], source, {"f": b"old\n"}
    for cases in (aborts.parents, aborts.aborts, aborts.occupied, aborts.interrupted):
        for args, source, files, *_ in cases():
            yield "abort", args, source, files
    for size in (65535, 65536, 65537):
        source = ('BEGIN { printf "%'+str(size)+'s", "x" > "f"; '
                  'print (getline a < "./f"), length(a); close("f") }')
        yield "buffer", ["-Escript"], source, {}
    for expression in ('printf "%65533s中", "x"', 'printf "%65534s中", "x"',
                       'printf "%65535s", "x" > "f"; printf "中"',
                       'print sprintf("%65535s", "x"), "y"',
                       'print sprintf("%65536s", "x"), "y"',
                       'print sprintf("%65537s", "x"), "y"'):
        yield "buffer", ["-Escript"], ('BEGIN { '+expression+' > "f"; '
              'print (getline a < "./f"), length(a); close("f") }'), {}
    for first, second in ((1, 65535), (2, 65535), (65536, 1), (1, 131072)):
        source = ('BEGIN { printf "%'+str(first)+'s", "a" > "f"; '
                  'printf "%'+str(second)+'s", "b" > "f"; '
                  'print (getline a < "./f"), length(a); close("f") }')
        yield "buffer", ["-Escript"], source, {}


def aliases():
    for a, b in itertools.product((">", ">>"), repeat=2):
        for word in ("x", "longer"):
            start = f'print "{word}" {a} "f"; print "two" {b} "link"; '
            for left, right in (("f", "link"), ("link", "f")):
                for third in (left, right):
                    for mid in ("fflush", "close"):
                        prefix = start+f'fflush("{left}"); {mid}("{right}"); '
                        yield 'BEGIN { '+prefix+f'print "Z" > "{third}"; close("{right}"); close("{left}") }}'
                        yield 'BEGIN { '+prefix+f'print "Z" >> "{third}"; close("{left}"); close("{right}") }}'


def alias_run(exe, source, root, run):
    with tempfile.TemporaryDirectory(dir=root) as temp:
        work = Path(temp)
        (work/"f").write_bytes(b"old\n")
        (work/"link").symlink_to("f")
        p = run([exe, source], cwd=work, input=b"", capture_output=True, timeout=5)
        if os.readlink(work/"link") != "f" or set(work.iterdir()) != {work/"link", work/"f"}:
            raise ValueError("unexpected alias side effects")
        return dict(exit=p.returncode, stdout=p.stdout.hex(), stderr=p.stderr.hex(),
                    file=(work/"f").read_bytes().hex())


def check(ref, app, report):
    if ref.samefile(app):
        raise ValueError("expected distinct programs")
    work = report.parent
    rows = []
    sides = ((ref, subprocess.run), (app, subprocess.run), (app, adapted))

    def record(group, source, results, **inputs):
        reference, direct, relay = results
        if any(item["exit"] < 0 for item in results):
            raise ValueError((source, results))
        rows.append(dict(group=group, source=source, **inputs, reference=reference, direct=direct, relay=relay,
                         native_match=reference == direct, relay_match=reference == relay))

    for kind, source in permissions():
        results = [trial(exe, kind, source, work, run) for exe, run in sides]
        ref_row = results[0]
        if (ref_row["exit"] != 1 or ref_row["stdout"] or not ref_row["stderr"]
                or ref_row["out"] != b"old\n".hex()):
            raise ValueError((kind, source, ref_row))
        record("permission", source, results, kind=kind)
    for source in aliases():
        results = [alias_run(exe, source, work, run) for exe, run in sides]
        if results[0]["exit"] or results[0]["stderr"]:
            raise ValueError((source, results[0]))
        record("alias", source, results)
    for group, args, source, files in stream_cases():
        results = [invoke(exe, args, source, files, b"", work, run) for exe, run in sides]
        if group == "buffer":
            if (results[0]["exit"] or results[0]["stderr"] or not results[0]["stdout"]
                    or set(results[0]["files"]) != {"f"}):
                raise ValueError((source, results[0]))
            for item in results:
                item["files"] = {k: sha256(bytes.fromhex(v)).hexdigest() for k, v in item["files"].items()}
        record(group, source, results, args=args, initial={k:v.hex() for k,v in files.items()})
    counts = Counter(row["group"] for row in rows)
    if counts != dict(permission=16, alias=128, visibility=20, writers=104, interrupted=5, abort=89, buffer=13):
        raise ValueError(counts)
    for group, count in counts.items():
        selected = [r for r in rows if r["group"] == group]
        print(group, count, "native", sum(r["native_match"] for r in selected),
              "relay", sum(r["relay_match"] for r in selected))
    report.write_text(json.dumps(rows, indent=2)+"\n")
    # The direct program intentionally differs on abort. Its local invariants
    # are checked separately by awk_output_checks and awk_abort_checks.
    floors = dict(alias=104, writers=104, visibility=14, abort=42)
    regression = any(sum(r["native_match"] for r in rows if r["group"] == group) < minimum
                     for group, minimum in floors.items())
    return int(regression or any(not r["relay_match"] for r in rows))


if __name__ == "__main__":
    sys.exit(check(*(Path(s).resolve() for s in sys.argv[1:])))
