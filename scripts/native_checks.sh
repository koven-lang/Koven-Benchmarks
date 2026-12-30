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
*) exit 2 ;;
esac
