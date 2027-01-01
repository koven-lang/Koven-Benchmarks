#!/usr/bin/env bash
# Run each slice in a fresh work directory. Keep build products out of receipts.
set -euo pipefail
: "${CLI:?}" "${WORK:?}" "${EVIDENCE:?}"
[[ "$CLI" == /* && "$WORK" == /* && "$EVIDENCE" == /* ]]
[[ "$(uname -sm)" == "Linux x86_64" ]]
p="$PWD/bench/v1"
d="$PWD/bench/drivers"
up="$WORK/upstream"
previous="$PWD/previous/bench/v1"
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
prepare_go() {
    export GOTELEMETRY=off GOTOOLCHAIN=local GOCACHE="$WORK/gocache" GOMODCACHE="$WORK/gomod"
    if [[ ! -x "$WORK/go/bin/go" ]]; then
        bash "$p/upstream.sh" go
    fi
    export PATH="$WORK/go/bin:$PATH"
    go version > "$EVIDENCE/go-version.txt"
}
prepare_sbase() {
    local rev=52f075d1fbaea818ae220cf90f800cde38d7fe44
    if [[ ! -d "$up/sbase" ]]; then
        checkout sbase https://git.suckless.org/sbase "$rev"
    fi
    [[ "$(git -C "$up/sbase" rev-parse HEAD)" == "$rev" ]]
    git -C "$up/sbase" diff --quiet HEAD --
}
# PNG and gzip share one static build. Either slice can run first.
prepare_zlib() {
    local rev=51b7f2abdade71cd9bb0e7a373ef2610ec6f9daf
    if [[ ! -d "$up/zlib" ]]; then
        checkout zlib https://github.com/madler/zlib.git "$rev"
        (cd "$up/zlib" && CC=clang ./configure --static && make -j2 libz.a)
        sha256sum "$up/zlib/"{Makefile,zconf.h,libz.a} > "$EVIDENCE/zlib.sha256"
    fi
    [[ "$(git -C "$up/zlib" rev-parse HEAD)" == "$rev" ]]
    # configure regenerates these two tracked files.
    git -C "$up/zlib" diff --quiet HEAD -- . ':!Makefile' ':!zconf.h'
    sha256sum -c "$EVIDENCE/zlib.sha256"
}
case "$1" in
queue)
    bash scripts/build_references.sh queue
    for name in generations crash; do
        python3 -B "$d/wal/$name.py" "$CLI" "$WORK" "$WORK/$name"
        cp "$WORK/$name/receipt.json" "$EVIDENCE/$name.json"
    done
    "$CLI" build --project "$p/network/project.toml" --entry server.deadlineBatch -o "$WORK/deadlines"
    {
        "$WORK/deadlines"
        for mode in small ready equal spread; do
            "$WORK/deadlines" "$mode"
        done
    } | tee "$EVIDENCE/deadlines.txt"
    diff -u <(printf '%s\n' 'deadlines ok' '64 0 64' '8192 0 0' '8192 0 8192' '8192 8192 8192') "$EVIDENCE/deadlines.txt"
    python3 -B "$p/queue_deadline_checks.py" "$up/beanstalkd/beanstalkd" "$WORK/crash/server" | tee "$EVIDENCE/queue-clients.txt"
    pattern='^(delayed_to_ready|peek_delayed|kickjob_delayed|reserve_job_delayed|touch_not_found|reserve_ttr_deadline_soon|reserve_job_ttr_deadline_soon|reserve_with_timeout_2conns|reserve_job_ready|quit_releases_job|close_releases_job|binlog_bury|binlog_read|peek_buried_kick|ttr_small|delete_reserved_by_other)$'
    mkdir "$WORK/queue-tests"
    CC=clang USE_SYSTEMD=no CFLAGS=-std=gnu17 python3 -B "$p/queue_cases.py" "$WORK" "$pattern" \
        --compiler "$CLI" --out "$WORK/queue-tests" | tee "$EVIDENCE/queue-tests.txt"
    cp "$WORK"/queue-tests/queue-suite-*/comparison.json "$EVIDENCE/queue-tests.json"
    ;;
terminal)
    checkout kilo https://github.com/antirez/kilo.git 323d93b29bd89a2cb446de90c4ed4fea1764176e
    clang -O2 -D_DEFAULT_SOURCE "$up/kilo/kilo.c" -o "$up/bin/kilo"
    "$CLI" build --project "$p/terminal/project.toml" --entry events.run -o "$WORK/events"
    sha256sum "$up/bin/kilo" "$WORK/events" > "$EVIDENCE/kilo.sha256"
    for name in kilo_escape kilo_render kilo_navigation kilo; do
        python3 -B "$p/${name}_checks.py" "$up/bin/kilo" "$WORK/events" "$EVIDENCE/$name.json"
    done
    prepare_go
    checkout bubbletea https://github.com/charmbracelet/bubbletea.git 5fa601554ac54b88b389c6a313866229d1f07bac
    (cd "$up/bubbletea/examples" && go build -mod=readonly -o "$up/bin/timer" ./timer)
    python3 -B "$p/timer_key_checks.py" "$up" "$WORK/events" "$EVIDENCE/timer.json"
    ;;
static)
    checkout mongoose https://github.com/cesanta/mongoose.git 96cb3f81d145c30883f141fd2fc7b0963b01a422
    make -C "$up/mongoose/tutorials/http/http-server" CC=clang example
    cp "$up/mongoose/tutorials/http/http-server/example" "$up/bin/mongoose"
    # Reuse the clean server from the WAL checks when present.
    app="$WORK/crash/server"
    if [[ ! -x "$app" ]]; then
        app="$WORK/static-server"
        "$CLI" build --project "$p/network/project.toml" --entry server.run -o "$app"
    fi
    sha256sum "$up/bin/mongoose" "$app" > "$EVIDENCE/http.sha256"
    python3 -B "$p/http_file_checks.py" "$app" "$up" | tee "$EVIDENCE/http.txt"
    python3 -B "$p/http_checks.py" "$app" "$up/bin/mongoose" | tee -a "$EVIDENCE/http.txt"
    python3 -B "$p/http_mime_checks.py" "$app" "$up" | tee -a "$EVIDENCE/http.txt"
    python3 -B "$p/http_schedule.py" "$app" "$up/bin/mongoose" | tee -a "$EVIDENCE/http.txt"
    ;;
cat)
    prepare_sbase
    make -C "$up/sbase" CC=clang CFLAGS=-O2 cat
    "$CLI" build "$p/cat.ko" -o "$WORK/cat"
    sha256sum "$up/sbase/cat" "$WORK/cat" > "$EVIDENCE/cat.sha256"
    python3 -B "$p/sbase_write_checks.py" "$up/sbase/cat" "$WORK/cat" cat | tee "$EVIDENCE/cat-write.txt"
    python3 -B "$p/cat_checks.py" "$WORK/cat" "$up/sbase/cat" | tee "$EVIDENCE/cat.txt"
    python3 -B "$p/cat_paths.py" "$up/sbase/cat" "$WORK/cat" "$EVIDENCE/paths.json"
    python3 -B "$p/cat_large.py" "$WORK/cat" "$up/sbase/cat" | tee "$EVIDENCE/large.txt"
    ;;
sort)
    prepare_sbase
    make -C "$up/sbase" CC=clang CFLAGS=-O2 sort tsort
    "$CLI" build "$p/tsort.ko" -o "$WORK/tsort"
    sha256sum "$up/sbase/tsort" "$WORK/tsort" > "$EVIDENCE/tsort.sha256"
    python3 -B "$p/sbase_write_checks.py" "$up/sbase/tsort" "$WORK/tsort" tsort | tee "$EVIDENCE/tsort-write.txt"
    python3 -B "$p/tsort_graph_checks.py" "$WORK/tsort" "$up/sbase/tsort" | tee "$EVIDENCE/tsort-graph.txt"
    python3 -B "$p/tsort_stream_checks.py" "$WORK/tsort" "$up/sbase/tsort" | tee "$EVIDENCE/tsort.txt"
    python3 -B "$p/tsort_paths.py" "$up/sbase/tsort" "$WORK/tsort" "$EVIDENCE/tsort-paths.json"
    for check in tsort_input_checks tsort_read_checks; do
        python3 -B "$p/$check.py" "$WORK/tsort" "$up/sbase/tsort" | tee "$EVIDENCE/$check.txt"
    done
    clang -std=c11 -Wall -Wextra -Werror -I "$up/sbase" "$d/sort_representative.c" -o "$WORK/host-sort"
    "$CLI" build --project "$p/text/project.toml" --entry linesort.run -o "$WORK/sort"
    sha256sum "$up/sbase/sort" "$WORK/host-sort" "$WORK/sort" > "$EVIDENCE/sort.sha256"
    python3 -B "$p/sort_key_checks.py" "$WORK/sort" "$up/sbase/sort" | tee "$EVIDENCE/sort-keys.txt"
    python3 -B "$p/sort_numeric_checks.py" "$WORK/sort" "$up/sbase/sort" | tee "$EVIDENCE/sort-numeric.txt"
    python3 -B "$p/sort_representative_checks.py" "$up/sbase/sort" "$WORK/sort" "$WORK/host-sort" "$EVIDENCE/sort.json"
    ;;
ledger)
    python3 -B "$p/ledger_ratio_checks.py" "$CLI" | tee "$EVIDENCE/arithmetic.txt"
    bash scripts/build_references.sh ledger
    "$CLI" build --project "$p/text/project.toml" --entry ledger.runLinux -o "$WORK/ledger"
    sha256sum "$WORK/ledger" >> "$EVIDENCE/ledger.sha256"
    args=("$WORK/ledger" "$up/bin/ledger" "$up/ledger")
    python3 -B "$p/ledger_price_checks.py" --totals "${args[@]}" "$EVIDENCE/ledger_totals.json"
    python3 -B "$p/ledger_price_checks.py" --amounts "${args[@]}" "$EVIDENCE/ledger_amounts.json"
    python3 -B "$p/ledger_price_checks.py" --range "${args[@]}" "$EVIDENCE/ledger_range.json"
    python3 -B "$p/ledger_price_checks.py" --lot-limits "${args[@]}" "$EVIDENCE/ledger_lot_limits.json"
    for name in ledger_price_checks ledger_value_lot_checks ledger_lot_inventory ledger_cash_checks ledger_balance_sort \
                ledger_market_checks ledger_plot_checks ledger_virtual_checks ledger_account_checks; do
        python3 -B "$p/$name.py" "${args[@]}" "$EVIDENCE/$name.json"
    done
    python3 -B "$p/ledger_balance_sort.py" --upstream "${args[@]}" "$EVIDENCE/ledger_balance_original.json"
    python3 -B "$p/ledger_balance_sort.py" --register "${args[@]}" "$EVIDENCE/ledger_register.json"
    python3 -B "$p/ledger_context_checks.py" --prices "$up/bin/ledger" "$WORK/ledger" "$EVIDENCE/ledger_quotes.json"
    python3 -B "$p/ledger_item_checks.py" "${args[@]}" "$EVIDENCE/ledger_items.json"
    python3 -B "$p/ledger_parent_note_checks.py" "$WORK/ledger" "$up/bin/ledger" "$EVIDENCE/ledger_parent_notes.json"
    mkdir -p "$WORK/previous"
    "$CLI" build --project "$previous/text/project.toml" --entry ledger.run -o "$WORK/previous/ledger"
    python3 -B "$d/record_costs.py" "$p" "$up" "$WORK/previous" "$WORK" "$WORK/ledger-costs" --ledger-prices
    mkdir "$EVIDENCE/ledger-costs"
    cp "$WORK/ledger-costs/"{checks,batch-a,batch-b}.json "$EVIDENCE/ledger-costs/"
    ;;
csv)
    checkout xsv https://github.com/BurntSushi/xsv.git 2b4cbaa0eecf7b507a612632fe00289b1b358c15
    (cd "$up/xsv" && cargo test --locked --release --no-run --test tests --target-dir "$WORK/xsv-target" \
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
    "$CLI" build --project "$p/text/project.toml" --entry csvtool.timedFrequency -o "$WORK/xsv-timed"
    python3 -B "$d/xsv/frequency_errors.py" "$WORK/xsv" "$WORK/partition/reference" "$WORK/xsv-timed" "$EVIDENCE/frequency_errors.json"
    "$CLI" build --project "$previous/text/project.toml" --entry csvtool.run -o "$WORK/previous-xsv"
    python3 -B "$d/partition_costs.py" "$WORK/partition/reference" "$WORK/previous-xsv" "$WORK/xsv" "$WORK/xsv-costs"
    mkdir "$EVIDENCE/xsv-costs"
    cp "$WORK/xsv-costs/"{checks,batch-a,batch-b}.json "$EVIDENCE/xsv-costs/"
    ;;
clox)
    checkout craftinginterpreters https://github.com/munificent/craftinginterpreters.git 71981404a0e283ef6a9981fbc9c71c1e57c8f23b
    K="$CLI" P="$p" SRC="$up/craftinginterpreters" OUT="$WORK/clox" bash "$d/clox/run.sh"
    cp -R "$WORK/clox/receipts" "$EVIDENCE/clox"
    ;;
goawk|cron|countwords|bbolt)
    # Reuse the existing Go archive digest and upstream pins. Only the
    # reference build runs here, without the historical hosted suites.
    prepare_go
    if [[ $1 == countwords ]]; then
        checkout countwords https://github.com/benhoyt/countwords.git d8c5cf3af2f58f4ca8b4f6d59cfd3329f815c453
        go build -o "$up/bin/countwords" "$up/countwords/simple.go"
        "$CLI" build --project "$p/text/project.toml" --entry countwords.run -o "$WORK/countwords"
        sha256sum "$up/bin/countwords" "$WORK/countwords" > "$EVIDENCE/countwords.sha256"
        python3 -B "$p/countwords_checks.py" "$WORK/countwords" "$up" --limits --corpus --memory --nonblocking | tee "$EVIDENCE/countwords.txt"
        exit 0
    fi
    bash "$p/upstream.sh" "$1-cli"
    if [[ $1 == bbolt ]]; then
        ref="$up/bin/bbolt"
        go -C "$up/bbolt" build -mod=readonly -buildvcs=false -o "$WORK/create-tx" "$p/fixtures/bbolt/transactions.go"
        "$CLI" build --project "$p/storage/project.toml" --entry bolt.info -o "$WORK/bolt-info"
        sha256sum "$ref" "$WORK/create-tx" "$WORK/bolt-info" > "$EVIDENCE/bbolt.sha256"
        python3 -B "$p/bolt_info_checks.py" "$WORK/bolt-info" "$ref" "$WORK/create-tx" > "$EVIDENCE/bolt-info.json"
        python3 -B "$p/bolt_page_checks.py" "$WORK/bolt-info" "$ref" "$WORK/create-tx" > "$EVIDENCE/bolt-pages.json"
        python3 -B "$p/bolt_transactions.py" "$WORK/bolt-info" "$ref" "$WORK/create-tx" > "$EVIDENCE/bolt-transactions.json"
        python3 -B "$p/bolt_transactions.py" "$WORK/bolt-info" "$ref" "$WORK/create-tx" --generations > "$EVIDENCE/bolt-generations.json"
        python3 -B "$p/bolt_upstream.py" "$up/bbolt" "$WORK/bolt-info" "$EVIDENCE/bolt-bridge.json"
    elif [[ $1 == goawk ]]; then
        "$CLI" build --project "$p/text/project.toml" --entry goawk.run -o "$WORK/goawk"
        ref="$up/bin/goawk"
        sha256sum "$ref" "$WORK/goawk" > "$EVIDENCE/goawk.sha256"
        python3 -B "$p/awk_cli_upstream.py" "$up/goawk" "$ref" "$WORK/goawk" "$EVIDENCE/awk_cli.json"
        for name in output_checks output_guards input_checks file_guards abort_checks stream_checks; do
            python3 -B "$p/awk_$name.py" "$ref" "$WORK/goawk" "$EVIDENCE/awk_$name.json"
        done
        python3 -B "$p/awk_fifo_checks.py" "$p" "$ref" "$WORK/goawk" "$EVIDENCE/awk_fifo.json" --timeout 5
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
b2sum)
    bash "$p/upstream.sh" b2sum-cli
    "$CLI" build "$p/b2sum.ko" -o "$WORK/b2sum"
    python3 -B "$p/b2_cli_checks.py" "$WORK/b2sum" "$up" "$EVIDENCE/b2sum.json"
    ;;
rg)
    checkout ripgrep https://github.com/BurntSushi/ripgrep.git 669cb4c755db20b26c3af3d923c042ae224c7496
    (cd "$up/ripgrep" && cargo build --locked --release --bin rg --target-dir "$WORK/rg-target")
    ref="$WORK/rg-target/release/rg"
    "$CLI" build --project "$p/project.toml" --entry rg.runLinux -o "$WORK/rg"
    sha256sum "$ref" "$WORK/rg" > "$EVIDENCE/rg.sha256"
    python3 -B "$p/rg_byte_checks.py" "$WORK/rg" "$ref" "$EVIDENCE/rg_byte_checks.json"
    for check in rg_path_checks rg_mode_checks rg_unicode_checks rg_stdin_checks; do
        python3 -B "$p/$check.py" "$WORK/rg" "$ref" | tee "$EVIDENCE/$check.txt"
    done
    ;;
jq)
    bash "$p/upstream.sh" jq-cli
    "$CLI" build --project "$p/text/project.toml" --entry jq.run -o "$WORK/jq"
    mkdir "$WORK/jq-home"
    export HOME="$WORK/jq-home"
    ref="$up/bin/jq"
    sha256sum "$ref" "$WORK/jq" > "$EVIDENCE/jq.sha256"
    for check in jq_atom_checks jq_line_checks jq_loop_checks jq_parameter_checks \
                 jq_consumer_checks jq_interpolation_checks jq_demand_checks jq_error_checks jq_literals jq_diagnostics; do
        python3 -B "$p/$check.py" "$ref" "$WORK/jq" "$EVIDENCE/$check.json"
    done
    python3 -B "$p/jq_program_name.py" "$ref" "$WORK/jq" "$EVIDENCE/jq_atom_checks.json" "$EVIDENCE/jq_program_name.json"
    python3 -B "$p/jq_home_checks.py" "$ref" "$WORK/jq" "$EVIDENCE/jq_home_checks.json"
    python3 -B "$p/jq_path_checks.py" "$ref" "$WORK/jq" "$EVIDENCE/jq_path_checks.json"
    python3 -B "$p/jq_definition_checks.py" "$ref" "$WORK/jq" "$EVIDENCE/jq_definition_checks.json"
    python3 -B "$p/jq_module_checks.py" "$WORK/extended/ref/jq" "$ref" "$WORK/jq" "$EVIDENCE/jq_module_checks.json"
    python3 -B "$p/jq_input_checks.py" "$WORK/jq" "$ref" | tee "$EVIDENCE/jq_input.txt"
    python3 -B "$p/jq_entry_checks.py" "$WORK/extended/ref/jq" "$ref" "$WORK/jq" "$EVIDENCE/jq_entry_checks.json"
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
    python3 -B "$d/matrix_calls.py" "$CLI" "$previous/matmul.ko" "$WORK/matrix-calls"
    mkdir "$EVIDENCE/matrix-calls"
    cp "$WORK/matrix-calls/"*.json "$EVIDENCE/matrix-calls/"
    ;;
leveldb)
    export TMPDIR="$WORK"
    cd "$WORK"
    # Reuse the verified CMake packages extracted by the preceding Ledger step.
    prefix="$WORK/ledger-deps/usr"
    test -x "$prefix/bin/cmake"
    checkout leveldb https://github.com/google/leveldb.git 29465588d3dfdc80fba5e198037582b8fdb5dd60
    src="$up/leveldb"
    build="$up/level-build"
    (
        export PATH="$prefix/bin:$PATH" LD_LIBRARY_PATH="$prefix/lib/x86_64-linux-gnu"
        cmake -S "$src" -B "$build" -DCMAKE_BUILD_TYPE=Release \
            -DCMAKE_C_COMPILER=clang -DCMAKE_CXX_COMPILER=clang++ \
            -DLEVELDB_BUILD_TESTS=OFF -DLEVELDB_BUILD_BENCHMARKS=OFF \
            -DHAVE_SNAPPY=OFF -DHAVE_ZSTD=OFF -DHAVE_CRC32C=OFF -DHAVE_TCMALLOC=OFF
        cmake --build "$build" --parallel 2 --target leveldbutil
    )
    # The reference accepts only scratch databases below its own directory.
    mkdir -m 700 "$WORK/level"
    ref="$WORK/level/level_ref"
    clang++ -std=c++17 -O2 -fno-rtti -Wall -Wextra -Werror -I"$src" -I"$src/include" \
        "$d/leveldb/level_ref.cc" "$build/libleveldb.a" -pthread -o "$ref"
    "$CLI" build --project "$p/storage/project.toml" --entry logfile.snapshot -o "$WORK/level/snapshot"
    sha256sum "$build/libleveldb.a" "$build/leveldbutil" "$ref" "$WORK/level/snapshot" > "$EVIDENCE/leveldb.sha256"
    python3 -B "$d/leveldb/check_reference.py" "$ref" | tee "$EVIDENCE/level_reference.txt"
    python3 -B "$p/level_overlap.py" "$ref" "$WORK/level/snapshot" "$build/leveldbutil" "$EVIDENCE/level_overlap.json"
    python3 -B "$p/level_directory.py" "$WORK/level/snapshot" "$EVIDENCE/level_directory.json"
    clang++ -std=c++17 -O2 -fno-rtti -Wall -Wextra -Werror -I"$src" -I"$src/include" \
        "$d/level_fixture.cc" "$build/libleveldb.a" -pthread -o "$WORK/level/fixture"
    "$CLI" build --project "$p/storage/project.toml" --entry logfile.dump -o "$WORK/level/dump"
    sha256sum "$WORK/level/fixture" "$WORK/level/dump" > "$EVIDENCE/level-dump.sha256"
    python3 -B "$p/level_checks.py" "$WORK/level/dump" "$build/leveldbutil" \
        --create "$WORK/level/fixture" --evidence "$WORK/level/dump-results" | tee "$EVIDENCE/level-dump.txt"
    cp "$WORK/level/dump-results/"{dump-paths,stdout-errors}.json "$EVIDENCE/"
    ;;
mapreduce)
    export TMPDIR="$WORK"
    cd "$WORK"
    rev=dcc14f912bf8790792a2df082eddc82ab2539229
    url="https://raw.githubusercontent.com/rust-lang/rust-by-example/$rev/src/std_misc/threads/testcase_mapreduce.md"
    curl -fsSL --retry 3 --max-time 180 "$url" -o "$up/mapreduce.md"
    echo "e01fde1be67af1483bf16e2af512b9904b778c8058067408da111aae11a6c400  $up/mapreduce.md" | sha256sum --check -
    printf '%s\t%s\n' "$url" "$rev" >> "$EVIDENCE/upstream.tsv"
    sed -n '/^```rust,editable$/,/^```$/p' "$up/mapreduce.md" | sed '1d;$d' > "$up/mapreduce.rs"
    rustc -O "$up/mapreduce.rs" -o "$up/bin/mapreduce"
    "$CLI" build "$p/mapreduce.ko" -o "$WORK/mapreduce"
    sha256sum "$up/mapreduce.md" "$up/mapreduce.rs" "$up/bin/mapreduce" "$WORK/mapreduce" > "$EVIDENCE/mapreduce.sha256"
    python3 -B "$p/mapreduce_oracle.py" "$up" "$WORK/mapreduce" "$EVIDENCE/mapreduce.json" --trials 1
    python3 -B "$p/mapreduce_oracle.py" "$up" "$WORK/mapreduce" "$EVIDENCE/mapreduce_pressure.json" --pressure --trials 2
    python3 -B "$d/mapreduce_streams.py" "$up" "$WORK/mapreduce" "$EVIDENCE/mapreduce_streams.json"
    "$CLI" build "$previous/mapreduce.ko" -o "$WORK/mapreduce-old"
    sha256sum "$WORK/mapreduce-old" >> "$EVIDENCE/mapreduce.sha256"
    python3 -B "$d/mapreduce_costs.py" "$up" "$WORK/mapreduce-old" "$WORK/mapreduce" "$WORK/mapreduce-costs"
    mkdir "$EVIDENCE/mapreduce-costs"
    cp "$WORK/mapreduce-costs/"*.json "$EVIDENCE/mapreduce-costs/"
    ;;
minigrep|pool)
    export TMPDIR="$WORK"
    cd "$WORK"
    rev=0dc9b6b273e51160f839868c1b8287a4e4221cec
    if [[ ! -d "$up/rust-book" ]]; then
        checkout rust-book https://github.com/rust-lang/book.git "$rev"
    fi
    [[ "$(git -C "$up/rust-book" rev-parse HEAD)" == "$rev" ]]
    git -C "$up/rust-book" diff --quiet HEAD --
    if [[ $1 == pool ]]; then
        K="$CLI" P="$p" BOOK="$up/rust-book" bash "$d/rust_book.sh" pool
        exit 0
    fi
    src="$up/rust-book/listings/ch12-an-io-project/listing-12-24/src"
    bin="$WORK/minigrep"
    mkdir "$bin"
    rustc --edition=2024 --test "$src/lib.rs" -o "$bin/tests"
    "$bin/tests" | tee "$EVIDENCE/minigrep-unit.txt"
    grep -F '2 passed; 0 failed; 0 ignored' "$EVIDENCE/minigrep-unit.txt"
    rustc --edition=2024 --crate-name minigrep --crate-type=rlib "$src/lib.rs" -o "$bin/libminigrep.rlib"
    rustc --edition=2024 --extern "minigrep=$bin/libminigrep.rlib" "$src/main.rs" -o "$bin/minigrep"
    for entry in book testInsensitive run; do
        "$CLI" build --project "$p/text/project.toml" --entry "minigrep.$entry" -o "$bin/$entry"
    done
    python3 -B "$p/minigrep_checks.py" "$up/rust-book" "$bin/minigrep" "$bin/book" \
        "$bin/testInsensitive" "$bin/run" "$EVIDENCE/minigrep.json"
    python3 -B "$p/minigrep_paths.py" "$bin/minigrep" "$bin/book" "$EVIDENCE/minigrep-paths.json"
    ;;
wc)
    "$CLI" build --project "$p/text/project.toml" --entry wc.run -o "$WORK/wc"
    sha256sum "$WORK/wc" > "$EVIDENCE/wc.sha256"
    python3 -B "$p/wc_checks.py" "$WORK/wc" | tee "$EVIDENCE/wc.txt"
    python3 -B "$p/wc_host_checks.py" --fixed "$WORK/wc" | tee "$EVIDENCE/wc-hints.txt"
    ;;
gzip)
    export TMPDIR="$WORK/gzip-tmp"
    mkdir -m 700 "$TMPDIR"
    prepare_zlib
    make -C "$up/zlib" minigzip
    cp "$up/zlib/minigzip" "$up/bin/minigzip"
    checkout pigz https://github.com/madler/pigz.git fe4894f57739e3039a2ffc2a2a360d35e19bacbe
    make -C "$up/pigz" -j2 CC=clang CFLAGS="-O2 -I$up/zlib" LIBS="-lm -lpthread $up/zlib/libz.a" pigz
    "$CLI" build --project "$p/codec/project.toml" --entry gzip.minigzip -o "$WORK/minigzip"
    "$CLI" build --project "$p/codec/project.toml" --entry gzip.run -o "$WORK/pigz"
    sha256sum "$up/bin/minigzip" "$up/pigz/pigz" "$WORK/minigzip" "$WORK/pigz" > "$EVIDENCE/gzip.sha256"
    python3 -B "$p/gzip_checks.py" "$WORK/minigzip" "$WORK/pigz" --upstream "$up" --require-case-sensitive | tee "$EVIDENCE/gzip.txt"
    python3 -B "$p/gzip_stream_checks.py" "$WORK/pigz" "$WORK/minigzip" "$up" | tee "$EVIDENCE/gzip-stream.txt"
    python3 -B "$p/gzip_list_checks.py" "$WORK/pigz" "$up/pigz/pigz" | tee "$EVIDENCE/gzip-list.txt"
    sha256sum -c "$EVIDENCE/gzip.sha256" "$EVIDENCE/zlib.sha256"
    ;;
png)
    checkout libpng https://github.com/pnggroup/libpng.git cd08bc1a156bbea2a981977936c7405d985a06f6
    prepare_zlib
    src="$up/libpng"
    build="$up/png-build"
    (
        prefix="$WORK/ledger-deps/usr"
        export PATH="$prefix/bin:$PATH" LD_LIBRARY_PATH="$prefix/lib/x86_64-linux-gnu"
        cmake -S "$src" -B "$build" -DCMAKE_BUILD_TYPE=Release -DCMAKE_C_COMPILER=clang \
            -DZLIB_LIBRARY="$up/zlib/libz.a" -DZLIB_INCLUDE_DIR="$up/zlib" -DPNG_SHARED=OFF
        cmake --build "$build" --parallel 2 --target png_static
    )
    for name in pngtest samples; do
        input="$src/pngtest.c"
        if [[ $name == samples ]]; then input="$d/png_samples.c"; fi
        clang -O2 -I"$build" -I"$src" -I"$up/zlib" "$input" "$build/libpng18.a" "$up/zlib/libz.a" -lm -o "$up/bin/$name"
    done
    "$CLI" build --project "$p/codec/project.toml" --entry png.run -o "$WORK/png"
    sha256sum "$up/zlib/libz.a" "$build/libpng18.a" "$up/bin/pngtest" "$up/bin/samples" "$WORK/png" > "$EVIDENCE/png.sha256"
    python3 -B "$p/png_suite.py" "$WORK/png" "$src" "$up/bin/pngtest" "$up/bin/samples" "$EVIDENCE/png.json" --color-order
    ;;
*) exit 2 ;;
esac
