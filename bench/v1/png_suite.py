"""Compare png.run and upstream pngtest on PNGSuite, testpngs and small Adam7 images."""
import argparse
import itertools
import json
import os
from pathlib import Path
import random
import struct
import tempfile
import zlib

from png_filter_checks import REVISION, SIGNATURE, digest, expected, run, stream


MANIFESTS = {
    "pngsuite": "29ece54b487d946a791e1c08f4c7774146e17241e18e046a756b9b40b76b86e7",
    "testpngs": "a5b845a315efa8a8db8c26d03b4d3c1c9cfe609d79310761d2565681663ba928",
}
SIZES = ((1, 1), (1, 9), (9, 1), (3, 5), (13, 11))


def upstream(repo):
    if run(repo, "git", "rev-parse", "HEAD").decode().strip() != REVISION:
        raise ValueError("libpng revision")
    images = {}
    for folder, manifest in MANIFESTS.items():
        # Only the immediate children belong to this set, not badpal, crashers or png-3.
        group = {p.name: p.read_bytes() for p in sorted((repo / "contrib" / folder).glob("*.png"))}
        entries = (name.encode()+b"\0"+digest(data).encode() for name, data in group.items())
        if digest(b"".join(entries)) != manifest or images.keys() & group.keys():
            raise ValueError(("libpng filenames or contents", folder))
        images.update(group)
    return images


def chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind+body))


def small_images():
    """Feed unfiltered random pass bytes, including nonzero unused low bits, to both decoders."""
    rng = random.Random(1548)
    for color, channels in ((0, 1), (2, 3), (3, 1), (4, 2), (6, 4)):
        for depth in (1, 2, 4, 8, 16):
            if (depth < 8 and channels > 1) or (depth == 16 and color == 3):
                continue
            palette = chunk(b"PLTE", rng.randbytes(3 << depth)) if color == 3 else b""
            for width, height in SIZES:
                header = struct.pack(">IIBBBBB", width, height, depth, color, 0, 0, 1)
                rows = bytearray()
                for x, y, dx, dy in ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
                                     (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2)):
                    count = len(range(x, width, dx))
                    if count:
                        for _ in range(y, height, dy):
                            rows.append(0)
                            rows.extend(rng.randbytes((count*channels*depth+7)//8))
                yield f"adam7-{color}-{depth}-{width}x{height}.png", (
                    SIGNATURE + chunk(b"IHDR", header) + palette
                    + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def color_images():
    """Vary pre-palette metadata order without changing any image samples."""
    images = {name: data for name, data in small_images() if name.endswith("-8-3x5.png")}
    gamma = chunk(b"gAMA", struct.pack(">I", 45455))
    chroma = chunk(b"cHRM", struct.pack(">8I", 31270, 32900, 64000, 33000, 30000, 60000, 15000, 6000))
    for color, bits in ((0, [7]), (2, [8, 7, 5]), (3, [4, 5, 6]), (6, [8, 7, 5, 8])):
        raw = images[f"adam7-{color}-8-3x5.png"]
        for i, order in enumerate(itertools.permutations((chunk(b"sBIT", bytes(bits)), gamma, chroma))):
            yield f"color-{color}-{i}.png", raw[:33] + b"".join(order) + raw[33:]

    raw = images["adam7-2-8-3x5.png"]
    hdr = (chunk(b"sBIT", bytes([8, 7, 6])), chunk(b"cLLI", struct.pack(">II", 10000000, 4000000)),
           chunk(b"mDCV", struct.pack(">8HII", 32000, 16500, 15000, 30000, 7500, 3000, 15635, 16450, 10000000, 10)),
           chunk(b"cICP", bytes([1, 13, 0, 1])), chunk(b"sRGB", bytes([0])), gamma)
    for i, order in enumerate((hdr, hdr[::-1], hdr[1:4][::-1])):
        yield f"color-hdr-{i}.png", raw[:33] + b"".join(order) + raw[33:]


def check(args, work, name, data):
    src, dest, raw = work / "input.png", work / "candidate.png", work / "samples.raw"
    src.write_bytes(data)
    width, height, depth, color, _, _, mode = struct.unpack_from(">IIBBBBB", data, 16)
    dimensions = f"{width} {height}\n".encode()
    metadata, scanlines = stream(data)
    samples = run(work, args.samples, src)
    before = src.stat()
    if (run(work, args.candidate, src) != dimensions or list(work.iterdir()) != [src]
            or src.stat().st_ino != before.st_ino or src.stat().st_mtime_ns != before.st_mtime_ns
            or src.read_bytes() != data):
        raise ValueError((name, "read-only probe"))
    if run(work, args.candidate, src, dest, raw) != dimensions or src.read_bytes() != data:
        raise ValueError((name, "explicit output"))
    reference = work / "pngout.png"
    if reference.exists() or b"PASS" not in run(work, args.pngtest, "-m", src):
        raise ValueError((name, "pngtest"))
    ref = reference.read_bytes()
    ref_meta, _ = stream(ref)
    # Only leading color chunks may change order. Compare the candidate
    # against pngtest as written, regardless of the input filename.
    end = 1
    while metadata[end][0] in ("sBIT", "cLLI", "mDCV", "cICP", "iCCP", "sRGB", "gAMA", "cHRM"):
        end += 1
    if (ref[16:29] != data[16:29] or sorted(ref_meta[1:end]) != sorted(metadata[1:end])
            or ref_meta[end:] != metadata[end:]
            or run(work, args.samples, reference) != samples
            or src.read_bytes() != data):
        raise ValueError((name, "pngtest roundtrip"))

    encoded = dest.read_bytes()
    meta, filtered = stream(encoded)
    # Score filters in the emitted layout, so a lost Adam7 flag is a separate failure.
    checks = dict(interlace=encoded[28] == mode,
                  metadata=encoded[16:28] == data[16:28] and meta[1:] == ref_meta[1:],
                  decoded=raw.read_bytes() == samples, roundtrip=run(work, args.samples, dest) == samples,
                  adaptive=filtered == expected(encoded, samples))
    return dict(width=width, height=height, depth=depth, color=color, interlace=mode, output_interlace=encoded[28],
                input=digest(data), input_order=[k for k, _ in metadata], upstream_order=[k for k, _ in ref_meta],
                output_order=[k for k, _ in meta], encoded_identical=encoded == ref,
                samples=digest(samples), scanlines=digest(scanlines), filtered=digest(filtered),
                failed=[key for key, ok in checks.items() if not ok])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("candidate", "libpng_repo", "pngtest", "samples", "report"):
        parser.add_argument(key, type=lambda p: Path(p).resolve())
    parser.add_argument("--color-order", action="store_true",
                        help="only upstream sBIT inputs and generated color ordering cases")
    args = parser.parse_args()
    if args.report.exists() or args.report.is_relative_to(args.libpng_repo):
        parser.error("use a new report path outside the libpng checkout")
    os.environ.update(LC_ALL="C", TZ="UTC")
    images = upstream(args.libpng_repo)
    if args.color_order:
        images = {name: raw for name, raw in images.items()
                  if any(k == "sBIT" for k, _ in stream(raw)[0])}
    pinned = len(images)
    images.update(color_images() if args.color_order else small_images())
    if (pinned, len(images)) != ((3, 30) if args.color_order else (157, 232)):
        raise ValueError("unexpected PNG inventory")
    cases = {}
    for name, data in images.items():
        with tempfile.TemporaryDirectory(dir=args.report.parent) as tmp:
            cases[name] = check(args, Path(tmp), name, data)
    report = dict(revision=REVISION, manifests=MANIFESTS, upstream=pinned, generated=len(images)-pinned, cases=cases)
    receipt = json.dumps(report, indent=2, sort_keys=True).encode()+b"\n"
    with args.report.open("xb") as out:
        out.write(receipt)
    failures = [name for name, case in cases.items() if case["failed"]]
    print(f"PNG {pinned} upstream + {len(images)-pinned} generated, {len(failures)} failed", digest(receipt))
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
