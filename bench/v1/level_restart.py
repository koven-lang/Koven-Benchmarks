"""Recover two real WALs across VersionEdit varint32 boundaries."""
import json
from pathlib import Path
import sys
import tempfile

from check import execute
from level_checks import length
from level_db_checks import snapshot
from level_directory import edit
from level_roundtrip import digest, expected, install, run, script


def edits():
    # The tag and level use GetVarint32. The deleted file number still
    # uses GetVarint64, so a six-byte file number is a positive control.
    for label, tail in (("five", b"\x00"), ("upper", b"\x10"), ("six", b"\x80\x00")):
        suffix = b"\x80\x80\x80" + tail
        yield "tag-" + label, b"\x84" + suffix + b"\x04", "invalid tag" if label == "six" else ""
        yield "level-" + label, b"\x06\x80" + suffix + length(1 << 35), "deleted file" if label == "six" else ""
    yield "tag-unknown", length(0xffffffff), "unknown tag"


def check(ref, writer, reader, candidate, util, report):
    # Capture the second native WAL before another open can flush it to a
    # table. Pair it with the Koven first WAL in an independent database.
    first = [[(b"", b"old"), (b"\xff", b"tail")], [(b"\0", b"prefix"), (b"\0\xff", b"keep")]]
    second = [[(b"", None), (b"\0", None), (b"\xff", None)], [(b"", b""), (b"\xff", b"new")]]
    want = expected(first + second)
    results = {}
    with tempfile.TemporaryDirectory(dir=ref.parent) as folder:
        root = Path(folder)
        db, source, dest = root/"native", root/"script", root/"first.log"
        source.write_bytes(script(first))
        run(writer, source, dest)
        raw = dest.read_bytes()
        run(ref, "put", db, data=script(first))
        old, = db.glob("*.log")
        if old.read_bytes() != raw:
            raise ValueError("first WAL differs from the native writer")
        run(ref, "put", db, data=script(second))
        log, = db.glob("*.log")
        later = log.read_bytes()
        if int(log.stem) <= int(old.stem) or not later or run(ref, "read", db) != want:
            raise ValueError("native restart did not rotate the log or preserve the batches")
        for label, payload, error in edits():
            target = root/label
            install(ref, target, raw)
            if (target/log.name).exists():
                raise ValueError("second WAL would overwrite an existing file")
            (target/log.name).write_bytes(later)
            manifest = target/(target/"CURRENT").read_text().strip()
            data = manifest.read_bytes() + edit(payload)
            manifest.write_bytes(data)
            before = snapshot(target)
            dump = run(util, "dump", manifest)
            got_dump = run(reader, "dump", manifest)
            got = execute([candidate, target])
            if snapshot(target) != before:
                raise ValueError((label, "snapshot changed its inputs"))
            native = execute([ref, "read", target])
            reason = ("Corruption: VersionEdit: " + error + "\n").encode()
            if error:
                if native != (1, b"", reason) or not dump.endswith(reason):
                    raise ValueError((label, "unexpected native rejection", native, dump))
            elif native != (0, want, b"") or run(ref, "read", target) != want or b"Corruption:" in dump:
                raise ValueError((label, "native restart mismatch", native, dump))
            results[label] = dict(manifest=digest(data), logs=[digest(raw), digest(later)],
                                  dump_match=dump == got_dump, snapshot_match=native == got,
                                  reference_dump=digest(dump), actual_dump=digest(got_dump),
                                  native=native[0], actual=got[0], rows=native[1].count(b"\n"),
                                  expected=digest(native[1]), recovered=digest(got[1]))
    with report.open("x") as stream:
        json.dump(results, stream, sort_keys=True, indent=2)
        stream.write("\n")
    failed = [k for k, v in results.items() if not v["dump_match"] or not v["snapshot_match"]]
    print(f"LevelDB restart checks {len(results)-len(failed)}/{len(results)}")
    if failed or len(results) != 7:
        raise SystemExit("failed or missing restart checks: " + ", ".join(failed))


if __name__ == "__main__":
    check(*(Path(x).resolve() for x in sys.argv[1:]))
