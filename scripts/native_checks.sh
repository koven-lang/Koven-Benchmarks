#!/usr/bin/env bash
# Run each slice in a fresh work directory. Keep build products out of receipts.
set -euo pipefail
: "${CLI:?}" "${WORK:?}" "${EVIDENCE:?}"
[[ "$CLI" == /* && "$WORK" == /* && "$EVIDENCE" == /* ]]
[[ "$(uname -sm)" == "Linux x86_64" ]]
p="$PWD/bench/v1"
d="$PWD/bench/drivers"
up="$WORK/upstream"
mkdir -p "$up/bin" "$EVIDENCE"
checkout() {
    local folder="$up/$1" url=$2 revision=$3
    mkdir "$folder"
    git init -q "$folder"
    git -C "$folder" fetch -q --depth=1 --no-tags "$url" "$revision"
    git -C "$folder" checkout -q --detach FETCH_HEAD
    [[ "$(git -C "$folder" rev-parse HEAD)" == "$revision" ]]
    printf '%s\t%s\n' "$url" "$revision" >> "$EVIDENCE/upstream.tsv"
}
case "$1" in
queue)
    bash scripts/build_references.sh queue
    for name in generations crash; do
        python3 -B "$d/wal/$name.py" "$CLI" "$WORK" "$WORK/$name"
        cp "$WORK/$name/receipt.json" "$EVIDENCE/$name.json"
    done
    ;;
terminal)
    checkout kilo https://github.com/antirez/kilo.git 323d93b29bd89a2cb446de90c4ed4fea1764176e
    clang -O2 -D_DEFAULT_SOURCE "$up/kilo/kilo.c" -o "$up/bin/kilo"
    "$CLI" build --project "$p/terminal/project.toml" --entry events.run -o "$WORK/events"
    sha256sum "$up/bin/kilo" "$WORK/events" > "$EVIDENCE/kilo.sha256"
    for name in kilo_escape kilo_render kilo_navigation kilo; do
        python3 -B "$p/${name}_checks.py" "$up/bin/kilo" "$WORK/events" "$EVIDENCE/$name.json"
    done
    ;;
cat)
    checkout sbase https://git.suckless.org/sbase 52f075d1fbaea818ae220cf90f800cde38d7fe44
    make -C "$up/sbase" CC=clang CFLAGS=-O2 cat
    "$CLI" build "$p/cat.ko" -o "$WORK/cat"
    sha256sum "$up/sbase/cat" "$WORK/cat" > "$EVIDENCE/cat.sha256"
    python3 -B "$p/cat_checks.py" "$WORK/cat" "$up/sbase/cat" | tee "$EVIDENCE/cat.txt"
    python3 -B "$p/cat_paths.py" "$up/sbase/cat" "$WORK/cat" "$EVIDENCE/paths.json"
    python3 -B "$p/cat_large.py" "$WORK/cat" "$up/sbase/cat" | tee "$EVIDENCE/large.txt"
    ;;
ledger)
    python3 -B "$p/ledger_ratio_checks.py" "$CLI" | tee "$EVIDENCE/arithmetic.txt"
    bash scripts/build_references.sh ledger
    "$CLI" build --project "$p/text/project.toml" --entry ledger.run -o "$WORK/ledger"
    sha256sum "$WORK/ledger" >> "$EVIDENCE/ledger.sha256"
    args=("$WORK/ledger" "$up/bin/ledger" "$up/ledger")
    python3 -B "$p/ledger_price_checks.py" --totals "${args[@]}" "$EVIDENCE/ledger_totals.json"
    for name in ledger_price_checks ledger_value_lot_checks ledger_lot_inventory; do
        python3 -B "$p/$name.py" "${args[@]}" "$EVIDENCE/$name.json"
    done
    ;;
csv)
    checkout xsv https://github.com/BurntSushi/xsv.git 2b4cbaa0eecf7b507a612632fe00289b1b358c15
    (cd "$up/xsv" && cargo test --locked --no-run --test tests --target-dir "$WORK/xsv-target" \
        --message-format=json > "$WORK/xsv-build.jsonl")
    "$CLI" build --project "$p/text/project.toml" --entry csvtool.run -o "$WORK/xsv"
    result=0
    python3 -B "$d/xsv/partition.py" "$WORK/xsv" "$up/xsv" "$WORK/xsv-build.jsonl" "$p/host_io.py" "$WORK/partition" || result=$?
    if [[ -f "$WORK/partition/receipt.json" ]]; then
        cp "$WORK/partition/receipt.json" "$EVIDENCE/partition.json"
    fi
    if ((result)); then
        for log in "$WORK/partition/"*.log; do
            if [[ -f "$log" ]]; then cp "$log" "$EVIDENCE/"; fi
        done
        exit "$result"
    fi
    test -s "$EVIDENCE/partition.json"
    for name in chunk_cases file_cases; do
        python3 -B "$d/xsv/$name.py" "$WORK/xsv" "$WORK/partition/reference" "$EVIDENCE/$name.json"
    done
    ;;
goawk|cron)
    # Reuse the existing Go archive digest and upstream pins. Only the
    # reference build runs here, without the historical hosted suites.
    export GOTELEMETRY=off GOTOOLCHAIN=local GOCACHE="$WORK/gocache" GOMODCACHE="$WORK/gomod"
    if [[ ! -x "$WORK/go/bin/go" ]]; then
        bash "$p/upstream.sh" go
    fi
    export PATH="$WORK/go/bin:$PATH"
    go version > "$EVIDENCE/go-version.txt"
    bash "$p/upstream.sh" "$1-cli"
    if [[ $1 == goawk ]]; then
        "$CLI" build --project "$p/text/project.toml" --entry goawk.run -o "$WORK/goawk"
        ref="$up/bin/goawk"
        sha256sum "$ref" "$WORK/goawk" > "$EVIDENCE/goawk.sha256"
        python3 -B "$p/awk_cli_upstream.py" "$up/goawk" "$ref" "$WORK/goawk" "$EVIDENCE/awk_cli.json"
        for name in output_checks output_guards input_checks file_guards abort_checks stream_checks; do
            python3 -B "$p/awk_$name.py" "$ref" "$WORK/goawk" "$EVIDENCE/awk_$name.json"
        done
    else
        "$CLI" build --project "$p/text/project.toml" --entry cron.run -o "$WORK/cron-koven"
        ref="$up/bin/cronexpr"
        sha256sum "$ref" "$WORK/cron-koven" > "$EVIDENCE/cron.sha256"
        for name in field layout; do
            python3 -B "$p/cron_${name}_checks.py" "$ref" "$WORK/cron-koven" "$EVIDENCE/cron_$name.json"
        done
        python3 -B "$p/cron_go_checks.py" "$up/supercronic" "$WORK/cron-koven" "$EVIDENCE/cron_go.json"
    fi
    ;;
fft)
    checkout kissfft https://github.com/mborgerding/kissfft.git de93ec32a1bed6360d6c37a71bea4d984394bb42
    (cd "$up/kissfft" && clang -O2 -I. tools/fftutil.c kiss_fft.c kiss_fftr.c kiss_fftnd.c kiss_fftndr.c -lm -o "$up/bin/fftutil")
    "$CLI" build "$p/fft.ko" -o "$WORK/fft"
    sha256sum "$up/bin/fftutil" "$WORK/fft" "$up/kissfft/test/testkiss.py" > "$EVIDENCE/fft.sha256"
    python3 -B "$p/fft_checks.py" "$WORK/fft" "$up/bin/fftutil" "$EVIDENCE/fft.json" | tee "$EVIDENCE/fft.txt"

    # The Ubuntu toolchain has CPython 3.14 and no pip. Extract the pinned wheel locally.
    [[ "$(python3 -c 'import sys; print(sys.implementation.cache_tag)')" == cpython-314 ]]
    wheel=numpy-2.5.5-cp314-cp314-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl
    curl -fsS --retry 3 --max-time 180 "https://files.pythonhosted.org/packages/a4/1f/fcdce1061fba2bfb2e9bfda01fbd8132d5f7522a4f7c8e2b2f629d54ee38/$wheel" -o "$WORK/$wheel"
    echo "c48960d420e90cf305cb1fde0d4e6082cc90512cda87a9acf0b6e04e91cf4abe  $wheel" > "$EVIDENCE/numpy.sha256"
    (cd "$WORK" && sha256sum --check --strict "$EVIDENCE/numpy.sha256")
    python3 -B -m zipfile -e "$WORK/$wheel" "$WORK/fft-deps"
    export PYTHONPATH="$WORK/fft-deps" PYTHONNOUSERSITE=1 OPENBLAS_NUM_THREADS=1
    python3 -B "$p/fft_upstream.py" "$up/kissfft/test/testkiss.py" "$up/bin/fftutil" "$WORK/fft" "$EVIDENCE/testkiss.json"
    python3 -B "$p/fft_precision.py" "$WORK/fft" "$up/bin/fftutil" "$EVIDENCE/fft_precision.json"
    ;;
matrix)
    checkout plb2 https://github.com/attractivechaos/plb2.git 1181b3b83fea52ee85a66548845f8bf92e33fb67
    clang -O2 "$up/plb2/src/c/matmul.c" -o "$up/bin/matmul"
    python3 -B "$d/matrix_costs.py" "$CLI" "$p" "$up" "$WORK/matrix"
    mkdir "$EVIDENCE/matrix"
    cp "$WORK/matrix/"{checks,batch-a,batch-b}.json "$EVIDENCE/matrix/"
    ;;
*) exit 2 ;;
esac
