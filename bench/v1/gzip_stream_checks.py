"""Native gzip stdout under short reads, member boundaries and large inputs."""
from hashlib import sha256
import gzip
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import time
import zlib

from gzip_checks import ENV


def invoke(app, args, cwd, **kw):
    result = subprocess.run([app, *args], cwd=cwd, env=ENV, timeout=90, stderr=subprocess.PIPE, **kw)
    if result.returncode or result.stderr:
        raise ValueError((app, args, result.returncode, result.stderr[:128]))
    return result.stdout


def one_member(data, expected):
    # gzip.decompress accepts concatenated members. Block boundaries within
    # one input must not introduce a second header or trailing bytes.
    decoder = zlib.decompressobj(31)
    if decoder.decompress(data) != expected or not decoder.eof or decoder.unused_data:
        raise ValueError(("member framing", len(data), len(expected)))


def stream_before_eof(app, args, payload, width):
    # Pump both pipes until the first block decodes, keeping stdin open.
    # Merely seeing the gzip header would also pass a buffering encoder.
    with subprocess.Popen([app, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=ENV) as child:
        try:
            deadline = time.monotonic()+8
            sent = 0
            first = bytearray()
            decoded = bytearray()
            decoder = zlib.decompressobj(31) if width else None
            while sent < len(payload) or len(decoded) < (width or len(payload)):
                writes = [child.stdin] if sent < len(payload) else []
                read, write, _ = select.select([child.stdout], writes, [], max(0, deadline-time.monotonic()))
                if not read and not write:
                    raise TimeoutError((app, args, "bytes decoded before EOF", len(decoded)))
                if write:
                    sent += os.write(child.stdin.fileno(), payload[sent:sent+select.PIPE_BUF])
                if read:
                    part = os.read(child.stdout.fileno(), 65536)
                    if not part:
                        raise ValueError("closed output before input ended")
                    first.extend(part)
                    decoded.extend(decoder.decompress(part) if decoder else part)
            if decoded != payload[:len(decoded)]:
                raise ValueError("incorrect bytes before EOF")
            rest, error = child.communicate(timeout=8)
            if child.returncode or error:
                raise ValueError((args, child.returncode, error[:120]))
            return bytes(first)+rest
        finally:
            if child.poll() is None:
                child.kill()


def append_alias(app, root, copy, compress, width):
    # Opening /dev/fd/N duplicates the file offset on macOS. Linux may
    # instead reopen at zero. Check both outcomes according to the host.
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        folder = Path(tmp)
        (folder/"fds").symlink_to("/dev/fd")
        (folder/"alias").symlink_to("/dev/fd/0")
        f = folder/"data"
        for name in ("-", "/dev/stdin", "/dev/fd/0", "fds/0", "alias", "data"):
            for args, tail in ((copy, b"abcd"), (compress, b"A"*width)):
                original = b"skip"+tail
                f.write_bytes(original)
                with f.open("rb") as src, f.open("ab") as dest:
                    src.seek(4)
                    invoke(app, [*args, name], folder, stdin=src, stdout=dest)
                    end = src.tell()
                shared = name == "-" or (sys.platform == "darwin" and name != "data")
                if end != (len(original) if shared else 4):
                    raise ValueError(("unexpected final position", name, end))
                result = f.read_bytes()
                if not result.startswith(original):
                    raise ValueError("input was overwritten")
                appended = result[len(original):]
                expected = tail if shared else original
                if args == compress:
                    one_member(appended, expected)
                elif appended != expected:
                    raise ValueError(("appended wrong bytes", name, appended[:16]))


def shared_cursor(app, root, copy, compress, width):
    # The very same open file is both stdin and stdout. Even the first
    # byte written to stdout changes the next stdin read position.
    f = root/"shared"
    for mode in ("r+b", "a+b"):
        for args, tail in ((copy, b"abcdefgh"), (compress, b"X"*(width+31))):
            original = b"skip"+tail
            f.write_bytes(original)
            with f.open(mode) as shared:
                shared.seek(4)
                invoke(app, args, root, stdin=shared, stdout=shared)
                if shared.tell() != f.stat().st_size:
                    raise ValueError("shared cursor did not reach the end")
            result = f.read_bytes()
            if not result.startswith(original):
                raise ValueError(("overwrote shared input", mode, args))
            appended = result[len(original):]
            if args == compress:
                one_member(appended, tail)
            elif appended != tail:
                raise ValueError(("incomplete shared copy", mode, appended[:16]))


def overlapping_writes(app, root, copy, compress, width):
    # Independent cursors are insufficient. A write can land on unread
    # input, including via a hard link, before the next read.
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        folder = Path(tmp)
        f = folder/"both"
        f.touch()
        os.link(f, folder/"alias")
        for source in ("-", "both", "alias"):
            for args, original in ((copy, b"abcdefgh"), (compress, b"A"*(width+31))):
                f.write_bytes(original)
                with f.open("rb") as src, f.open("r+b") as dest:
                    offset = 4 if args == copy else width
                    dest.seek(offset)
                    invoke(app, [*args, source], folder, stdin=src, stdout=dest)
                    end = dest.tell()
                result = f.read_bytes()
                if result[:offset] != original[:offset]:
                    raise ValueError("overwrote bytes before cursor")
                if args == compress:
                    one_member(result[offset:end], original)
                elif result != original[:offset]+original:
                    raise ValueError(("overlapping copy", source, result))


def boundaries(app, mini, root):
    base = 131072 if mini else 32768
    data = (bytes(range(251))*1400)[:2*base+3]
    options = [["-c"], ["-c", "-h"], ["-c", "-r"]] if mini else [
        ["-c", "-p", "1", "-b", "32"], ["-c", "-p", "3", "-b", "32"],
        ["-c", "-i", "-p", "3", "-b", "32"], ["-0c", "-p", "3", "-b", "32"]]
    for args in options:
        for length in (base-1, base, base+1, 2*base, 2*base+3):
            chunk = data[:length]
            encoded = invoke(app, args, root, input=chunk, stdout=subprocess.PIPE)
            one_member(encoded, chunk)
    one_member(stream_before_eof(app, options[0], data[:base], base), data[:base])
    if not mini:
        blocks = data[:base]*3
        one_member(stream_before_eof(app, options[1], blocks, base), blocks)
    copy = ["-d", "-c"] if mini else ["-dfc"]
    append_alias(app, root, copy, options[0], base)
    shared_cursor(app, root, copy, options[0], base)
    overlapping_writes(app, root, copy, options[0], base)
    if stream_before_eof(app, copy, b"\x1fX\0", 0) != b"\x1fX\0":
        raise ValueError("plain prefix")
    # A redirected descriptor starts at the caller's current offset.
    f = root/"input"
    f.write_bytes(b"skip" + data)
    for args in (options[0], copy):
        with f.open("rb") as source:
            source.seek(4)
            out = invoke(app, args, root, stdin=source, stdout=subprocess.PIPE)
            if source.tell() != len(data)+4:
                raise ValueError("incorrect inherited offset")
        if args == copy:
            if out != data:
                raise ValueError("plain bytes")
        else:
            one_member(out, data)
    print(app.name, "block boundaries", len(options)*5, "live writer and offsets passed", flush=True)

def members(app, mini, root):
    args = ["-d", "-c"] if mini else ["-dfc"]
    first, second = b"A\x00\xff"*80000, bytes(range(256))*1024
    archive = gzip.compress(first, mtime=0)+gzip.compress(second, mtime=0)
    expected = first + second + (b"" if mini else b"tail")
    # Split the first gzip signature across actual writes. A valid first
    # member must not leak to stdout if the next member has a bad CRC.
    with subprocess.Popen([app, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=ENV, cwd=root) as child:
        try:
            child.stdin.write(archive[:1])
            child.stdin.flush()
            time.sleep(.04)
            out, error = child.communicate(archive[1:]+b"tail", timeout=8)
            if child.returncode or error or out != expected:
                raise ValueError(("signature across writes", child.returncode, error[:120]))
        finally:
            if child.poll() is None:
                child.kill()
    damaged = bytearray(archive)
    damaged[-8] ^= 1
    proc = subprocess.run([app, *args], cwd=root, env=ENV, input=damaged, capture_output=True, timeout=8)
    if (proc.returncode, proc.stdout, proc.stderr) != (2, b"", b"gzip CRC mismatch\n"):
        raise ValueError(("corrupt member", proc.returncode, len(proc.stdout), proc.stderr))
    print(app.name, "split signature, trailing data and CRC rejection passed", flush=True)


def large(app, upstream, mini, root):
    src = root/"large"
    dest = root/"result"
    block = bytes(range(256))*4096
    expected = sha256()
    with src.open("wb") as stream:
        for _ in range(64):
            stream.write(block)
            expected.update(block)
        stream.write(b"end")
        expected.update(b"end")
    copy = ["-d", "-c"] if mini else ["-dfc"]
    compress = ["-c"] if mini else ["-p", "2", "-c"]
    for exe in (upstream, app):
        for args in (copy, compress):
            with dest.open("wb") as output:
                invoke(exe, [*args, src.name], root, stdin=subprocess.DEVNULL, stdout=output)
            with (gzip.open(dest, "rb") if args == compress else dest.open("rb")) as output:
                if sha256_stream(output) != expected.digest():
                    raise ValueError(("large stream", exe, args))
        if sha256_stream_path(src) != expected.digest():
            raise ValueError("input changed")
    # Recognized archives must still honor the old bounded read contract.
    with src.open("r+b") as stream:
        stream.write(b"\x1f\x8b")
    rejected = subprocess.run([app, *copy, src.name], cwd=root, env=ENV,
                              capture_output=True, timeout=90)
    if (rejected.returncode, rejected.stdout, rejected.stderr) != (
            1, b"", b"error: File.readBytes: file is larger than maxBytes\n"):
        raise ValueError(("oversized archive", rejected.returncode, rejected.stderr[:120]))
    with src.open("rb") as stream, src.open("ab") as output:
        rejected = subprocess.run([app, *copy, "-"], cwd=root, env=ENV, stdin=stream,
                                  stdout=output, stderr=subprocess.PIPE, timeout=90)
        if (rejected.returncode != 1 or stream.tell() != (64 << 20)+1 or
                src.stat().st_size != (64 << 20)+3 or
                rejected.stderr != b"error: File.readBytes: file is larger than maxBytes\n"):
            raise ValueError(("oversized alias", stream.tell(), rejected.stderr[:120]))
    print(app.name, "large input", src.stat().st_size, "plain and compressed payloads passed", flush=True)


def sha256_stream(stream):
    digest = sha256()
    while chunk := stream.read(1 << 20):
        digest.update(chunk)
    return digest.digest()


def sha256_stream_path(path):
    with path.open("rb") as stream:
        return sha256_stream(stream)


if __name__ == "__main__":
    pigz, minigzip, upstream = (Path(arg).resolve() for arg in sys.argv[1:])
    with tempfile.TemporaryDirectory() as tmp:
        for app, ref, mini in [(pigz, upstream/"pigz/pigz", False), (minigzip, upstream/"bin/minigzip", True)]:
            boundaries(app, mini, Path(tmp))
            members(app, mini, Path(tmp))
            large(app, ref, mini, Path(tmp))
