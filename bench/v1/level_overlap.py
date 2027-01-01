"""Check overlapping native L0/L1 tables, their compaction and manifest failures."""
import json
from pathlib import Path
import sys
import tempfile

from check import execute
from level_checks import comparator
from level_db_checks import snapshot
from level_directory import edit
from level_roundtrip import digest, expected, run, script


def check(ref, candidate, util, report):
    results = {}
    batches = [[(b"", b"old"), (b"a", b"first"), (b"b", b"kept"), (b"x", b"gone")],
               [(b"", None), (b"a", b"second"), (b"x", None)],
               [(b"", b"new"), (b"a", None)]]

    def compare(label, db, tables, want, mode="read"):
        files = sorted(db.glob("*.ldb"))
        if len(files) != tables:
            raise ValueError((label, "unexpected number of tables", files))
        before = snapshot(db)
        got = execute([candidate, db])
        if snapshot(db) != before:
            raise ValueError((label, "snapshot changed its inputs"))
        native = execute([ref, mode, db])
        if native != want:
            raise ValueError((label, "unexpected upstream result", native))
        inputs = {k: v[-1] for k, v in before.items()
                  if k.startswith("MANIFEST-") or k.endswith((".ldb", ".log"))}
        results[label] = dict(match=native == got, inputs=inputs,
                              expected=digest(native[1]), actual=digest(got[1]),
                              error=got[2].decode(errors="backslashreplace"),
                              reference_error=native[2].decode(errors="backslashreplace"),
                              code=got[0], reference_code=native[0])

    with tempfile.TemporaryDirectory(dir=ref.parent) as temp:
        db = Path(temp) / "overlap"
        # Each native open flushes the previous WAL into another L0 table.
        for i, batch in enumerate(batches):
            run(ref, "put", db, data=script([batch]))
            want = (0, expected(batches[:i+1]), b"")
            compare(f"wal-{i+1}", db, i, want)
            compare(f"tables-{i+1}", db, i+1, want)
        dumps = [run(util, "dump", p) for p in sorted(db.glob("*.ldb"))]
        if ([data.count(b" : del => ") for data in dumps] != [0, 2, 1]
                or b"'x' @ 4 : val" not in dumps[0] or b"'x' @ 7 : del" not in dumps[1]):
            raise ValueError("old value and tombstone must be in different tables")

        # A complete physical record may contain an unfinished varint. A
        # preceding valid deletion must not supply the failing field name.
        manifest = db / (db / "CURRENT").read_text().strip()
        base = manifest.read_bytes()
        for tag, field in [(2, "log number"), (3, "next file number"),
                           (4, "last sequence number"), (9, "previous log number")]:
            prefix = b"\x06\x00\x7f" if tag in (3, 9) else b""
            manifest.write_bytes(base + edit(prefix + bytes([tag, 128])))
            error = ("Corruption: VersionEdit: " + field + "\n").encode()
            compare(f"unfinished-{tag}", db, 3, (1, b"", error))
            manifest.write_bytes(base)
        # Restore x above its table tombstone and mask the surviving b
        # in the WAL. Both changes must survive a full native compaction.
        last = [(b"x", b""), (b"b", None)]
        run(ref, "put", db, data=script([last]))
        want = (0, expected(batches + [last]), b"")
        compare("compact", db, 3, want, "compact")
        compare("compacted", db, 1, want)

        # Overlap the compacted L1 table with a newer WAL, then a native
        # L0 table. Keep x visible in L1 while hiding its sibling in L0.
        upper = [(b"", None), (b"a", b"back")]
        run(ref, "put", db, data=script([upper]))
        want = (0, expected(batches + [last, upper]), b"")
        compare("l1-wal", db, 1, want)
        compare("l1-l0", db, 2, want)
        manifest = db / (db / "CURRENT").read_text().strip()
        layout = run(util, "dump", manifest)
        if layout.count(b"AddFile: 1 ") != 1 or layout.count(b"AddFile: 0 ") != 1:
            raise ValueError(("expected live L0 and L1", layout))
        base = manifest.read_bytes()
        default = comparator(b"leveldb.BytewiseComparator")
        # VersionSet checks the last comparator in each complete VersionEdit
        # before applying it. DB::Open must reject a different ordering.
        named = "记录.比较器.v1".encode()
        for label, name in [("custom", named), ("empty", b""), ("bytes", named + b"\xff\x80")]:
            manifest.write_bytes(base + edit(default + comparator(name)))
            error = b"Invalid argument: " + name + b" does not match existing comparator : leveldb.BytewiseComparator\n"
            compare("comparator-" + label, db, 2, (1, b"", error))
        custom = comparator(b"example.Reverse")
        manifest.write_bytes(base + edit(custom + b"\x03\x80"))
        compare("comparator-truncated", db, 2, (1, b"", b"Corruption: VersionEdit: next file number\n"))
        manifest.write_bytes(base + edit(custom + default))
        compare("comparator-restored", db, 2, want)
    with report.open("x") as stream:
        json.dump(results, stream, sort_keys=True, indent=2)
        stream.write("\n")
    failed = [k for k, v in results.items() if not v["match"]]
    print(f"LevelDB overlap checks {len(results)-len(failed)}/{len(results)}")
    if failed or len(results) != 19:
        raise SystemExit("failed or missing overlap checks: " + ", ".join(failed))


if __name__ == "__main__":
    check(*(Path(x).resolve() for x in sys.argv[1:]))
