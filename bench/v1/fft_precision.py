"""Compare raw fftutil and Koven frames against the same binary64 NumPy oracle."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import struct
import sys

import numpy as np

from fft_checks import invoke


def samples():
    # At n=50 computing pi as 25*(2*pi/50) introduces a residual. Even when
    # global SNR is high, the Nyquist bin of a real signal must be real.
    for exponent in (0, 124):
        impulse = np.zeros(50, dtype="<f4")
        impulse[1] = 2.0**exponent
        yield "nyquist", (50,), True, False, impulse.tobytes()
    rng = np.random.RandomState(1449)
    for dims in ((50,), (1024,), (3, 4), (2, 3, 6)):
        for real in (False, True):
            x = rng.uniform(-1, 1, dims)
            if not real:
                x = x + 1j*rng.uniform(-1, 1, dims)
            for inverse in (False, True):
                # Feed a valid packed spectrum to the real inverse transform.
                a = np.fft.rfftn(x)/x.size if real and inverse else x
                for exponent in (-120, 0, 100, 116):
                    raw = (a*2.0**exponent).astype("<f4" if real and not inverse else "<c8")
                    yield f"scale-2^{exponent}", dims, real, inverse, raw.tobytes()

    for sign in (0, 0x80000000):
        top = sign | 0x7f7fffff
        # The real butterfly can overflow before its final multiplication by 0.5.
        yield "intermediate", (4,), True, False, struct.pack("<4I", top, 0, 0, 0)
        yield "real-overflow", (4,), True, False, struct.pack("<4I", *([top]*4))
        for step in (0x72ffffff, 0x73000000, 0x73800000, 0x7f7fffff):
            label = "below" if step < 0x73000000 else "overflow"
            yield label, (2,), False, False, struct.pack("<4I", top, 0, sign | step, 0)
        for bits in (0x7f800000, 0x7fc00001, 0x7f800001):
            special = sign | bits
            yield "nonfinite", (2,), False, False, struct.pack("<4I", 0, special, 0, 0)
            yield "ignored-dc", (4,), True, True, struct.pack("<6I", 0, special, 0, 0, 0, 0)
            # A bad second frame must not leave a valid-looking prefix in stdout.
            yield "late", (4,), True, False, struct.pack("<8I", 0, 0, 0, 0, 0, 0, 0, special)


def oracle(raw, dims, real, inverse):
    if real and inverse:
        shape = (*dims[:-1], dims[-1]//2+1)
        a = np.frombuffer(raw, "<c8").reshape(shape).astype(np.complex128)
        out = np.fft.irfftn(a, s=dims, axes=tuple(range(len(dims))), norm="forward")
    elif real:
        a = np.frombuffer(raw, "<f4").reshape(dims).astype(np.float64)
        out = np.fft.rfftn(a)
    else:
        a = np.frombuffer(raw, "<c8").reshape(dims).astype(np.complex128)
        out = np.fft.ifftn(a, norm="forward") if inverse else np.fft.fftn(a)
    return np.ascontiguousarray(out).view(np.float64).ravel()


def measure(actual, expected):
    relative = np.linalg.norm(actual - expected)/np.linalg.norm(expected)
    return dict(relative=float(relative), peak=float(np.max(np.abs(actual - expected))))


def replay(app, ref, directory):
    rows = []
    for label, dims, real, inverse, raw in samples():
        flags = ["-n", ",".join(map(str, dims))] + ["-R"]*real + ["-i"]*inverse
        row = dict(case=label, args=flags, input_sha256=sha256(raw).hexdigest())
        rows.append(row)
        reject = label in ("nonfinite", "ignored-dc", "late", "overflow", "real-overflow")
        expected = None if reject else oracle(raw, dims, real, inverse)
        for name, exe in (("reference", ref), ("candidate", app)):
            code, data, err = invoke(exe, flags, raw, directory)
            values = np.frombuffer(data, "<f4").astype(np.float64)
            bad = int(np.count_nonzero(~np.isfinite(values)))
            result = row[name] = dict(code=code, bytes=len(data), nonfinite=bad,
                                      nan=int(np.isnan(values).sum()), inf=int(np.isinf(values).sum()),
                                      sha256=sha256(data).hexdigest())
            if name == "candidate" and reject:
                result["ok"] = (code, data, err) == (2, b"", b"")
            elif reject or (name == "reference" and label == "intermediate"):
                count = {"late": 12, "intermediate": 6, "real-overflow": 6}.get(label, 4)
                expected_output = np.all(values == 0) if label == "ignored-dc" else bad > 0
                if label == "late":
                    expected_output = expected_output and np.all(values[:6] == 0)
                result["ok"] = bool(not code and not err and values.size == count and expected_output)
            else:
                ok = not code and not err and not bad and values.size == expected.size
                if ok:
                    result.update(measure(values, expected))
                    ok = result["relative"]**2 <= 1e-9
                    if real and not inverse and len(dims) == 1:
                        result["nyquist_imag"] = float(values[-1])
                        ok = ok and values[-1] == 0
                    if label in ("below", "intermediate"):
                        ok = ok and np.array_equal(values, expected.astype("<f4"))
                result["ok"] = bool(ok)
        row["ok"] = row["reference"]["ok"] and row["candidate"]["ok"]
        if not row["ok"]:
            row["classification"] = "unexpected"
        elif reject:
            row["classification"] = "rejected"
        elif label == "intermediate":
            row["classification"] = "upstream-overflow"
        elif row["reference"]["sha256"] == row["candidate"]["sha256"]:
            row["classification"] = "identical"
        else:
            row["classification"] = "within-tolerance"
    return rows


def distribution(rows, name):
    errors = [r[name]["relative"] for r in rows if r["case"].startswith("scale-")
              and "relative" in r[name]]
    if not errors:
        return {}
    return dict(count=len(errors), p50=float(np.median(errors)),
                p95=float(np.percentile(errors, 95)), maximum=max(errors))


if __name__ == "__main__":
    app, ref, output = (Path(s).resolve() for s in sys.argv[1:])
    rows = replay(app, ref, output.parent)
    summary = dict(cases=Counter(r["case"] for r in rows),
                   classifications=Counter(r["classification"] for r in rows),
                   failed=[i for i, r in enumerate(rows) if not r["ok"]],
                   reference=distribution(rows, "reference"), candidate=distribution(rows, "candidate"))
    output.write_text(json.dumps(dict(numpy=np.__version__, summary=summary, rows=rows),
                                 allow_nan=False, indent=2) + "\n")
    print(summary)
    sys.exit(bool(summary["failed"]))
