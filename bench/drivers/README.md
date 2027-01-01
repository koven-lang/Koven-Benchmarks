# V1 对照与计时

在仓库根目录运行，`CLI` 指向支持当前[源码](../v1/README.md)和标准库的原生 kovenc。
各组单独执行，使用绝对路径，每次指定新的输出目录。仅需 Python 3.11+ 和本机工具链的例子如下。

```sh
p="$PWD/bench/v1"
d="$PWD/bench/drivers"
work=$(mktemp -d)
python3 -B "$d/map_key_probe.py" "$CLI" "$work/map" --measure
```

脚本先在单文件和项目中核对六种写法，再对借用和复制两种写法交替采样。
`checks.json` 区分构建结果，`batch-a.json` 与 `batch-b.json` 分列预热、各轮样本和噪声。
有其他构建或测量并行时，只用于验证流程。

## 上游对照

按需准备[上游项目](../v1/upstream.sh)和对应构建。以下 Bash 脚本使用 `sha256sum`。
每条命令单独运行，仅设置该条所需的变量。编译器最小复现由 Koven 主仓单独维护。

```sh
# jq 1.7.1 的检出目录与同版可执行文件
K="$CLI" P="$p" JQ_SRC="$JQ_SRC" JQ_REF="$JQ_REF" OUT="$work/jq" bash "$d/jq_files.sh"

# SRC 指向干净的 craftinginterpreters 71981404
K="$CLI" P="$p" SRC="$SRC" OUT="$work/clox" bash "$d/clox/run.sh"

# UP 含干净的 leveldb 29465588，GT 为其 googletest 子模块的独立检出 a35bc769
cmake -S "$UP/leveldb" -B "$UP/level-build" -DCMAKE_BUILD_TYPE=Release \
  -DLEVELDB_BUILD_TESTS=OFF -DLEVELDB_BUILD_BENCHMARKS=OFF \
  -DHAVE_SNAPPY=OFF -DHAVE_ZSTD=OFF -DHAVE_CRC32C=OFF -DHAVE_TCMALLOC=OFF
cmake --build "$UP/level-build" --target leveldbutil
K="$CLI" P="$p" UP="$UP" GT="$GT" OUT="$work/level" bash "$d/leveldb/run.sh"

# BOOK 指向 rust-lang/book 0dc9b6b2，需 rustc 及本机回环端口 7878
mkdir "$work/book-results"
K="$CLI" P="$p" WORK="$work" BOOK="$BOOK" EVIDENCE="$work/book-results" bash "$d/rust_book.sh"

# XSV 指向干净的 BurntSushi/xsv 2b4cbaa0，保留同一次构建的可执行文件和测试驱动
(cd "$XSV" && CARGO_TARGET_DIR="$work/xsv-target" cargo test --locked --no-run --test tests \
  --message-format=json > "$work/xsv-build.jsonl")
K="$CLI" P="$p" UP="$XSV" CARGO_LOG="$work/xsv-build.jsonl" OUT="$work/xsv" bash "$d/xsv/run.sh"
```

Ledger 的 `WORK` 下应有 `upstream/ledger` 81c26c7b 和 `upstream/bin/ledger`。
`posting_reports.py` 固定历史通过清单的摘要，新增匹配也可能触发清单差异。


```sh
python3 -B "$d/posting_reports.py" "$WORK" "$CLI" "$p" "$work/posting"
python3 -B "$p/ledger_ratio_checks.py" "$CLI"
entry=ledger.run
if [ "$(uname -s)" = Linux ]; then entry=ledger.runLinux; fi
"$CLI" build --project "$p/text/project.toml" --entry "$entry" -o "$work/ledger"
python3 -B "$p/ledger_price_checks.py" --totals "$work/ledger" "$WORK/upstream/bin/ledger" "$WORK/upstream/ledger" "$work/totals.json"
python3 -B "$p/ledger_price_checks.py" --amounts "$work/ledger" "$WORK/upstream/bin/ledger" "$WORK/upstream/ledger" "$work/amounts.json"
python3 -B "$p/ledger_price_checks.py" --range "$work/ledger" "$WORK/upstream/bin/ledger" "$WORK/upstream/ledger" "$work/range.json"
python3 -B "$p/ledger_price_checks.py" --lot-limits "$work/ledger" "$WORK/upstream/bin/ledger" "$WORK/upstream/ledger" "$work/lot_limits.json"
python3 -B "$p/ledger_cash_checks.py" "$work/ledger" "$WORK/upstream/bin/ledger" "$WORK/upstream/ledger" "$work/cash.json"
python3 -B "$p/ledger_balance_sort.py" "$work/ledger" "$WORK/upstream/bin/ledger" "$WORK/upstream/ledger" "$work/balance-sort.json"
python3 -B "$p/ledger_price_checks.py" "$work/ledger" "$WORK/upstream/bin/ledger" "$WORK/upstream/ledger" "$work/expressions.json"
```

Linux 的 libstdc++ 和 macOS 的 libc++ 对短账户列表的比较顺序不同。按上方入口选择与本机 Ledger 一致的排序方式。另用固定版本的 RegressTests 读取 65 个余额排序断言，分别核对原版与复写。以下命令和上面的自建用例都纳入 Linux 定向验证，出现差异时返回非零。

```sh
python3 -B "$p/ledger_balance_sort.py" --upstream "$work/ledger" "$WORK/upstream/bin/ledger" "$WORK/upstream/ledger" "$work/balance-sort-original.json"
python3 -B "$p/ledger_balance_sort.py" --register "$work/ledger" "$WORK/upstream/bin/ledger" "$WORK/upstream/ledger" "$work/register.json"
python3 -B "$p/ledger_item_checks.py" "$work/ledger" "$WORK/upstream/bin/ledger" "$WORK/upstream/ledger" "$work/items.json"
```

历史对照 `ledger_delta.py --reports` 要求旧版严格符合 #997 的 116 条通过记录摘要。
按[原配方](https://github.com/Halckon/Koven/blob/82d77fc2b5f0a68ffd754a3b552c511962a16aa3/bench/v1-repairs/README.md#定向复跑-ledger-与-wc)
用 `stage.py --before-reports` 准备旧版，确保两侧源码不同，驱动、测试输入、夹具、编译器和参考程序一致。

## wc 的宿主提示

`WC` 指向 GNU coreutils 9.12 的 wc 或 gwc。完整对照要求 C 和可用的 UTF-8 locale。
前两项仅使用固定期望，适合在缺少同版 GNU wc 的宿主回放。

```sh
"$CLI" build --project "$p/text/project.toml" --entry wc.run -o "$work/wc"
python3 -B "$p/wc_checks.py" "$work/wc"
python3 -B "$p/wc_host_checks.py" --fixed "$work/wc"
python3 -B "$p/wc_host_checks.py" "$WC" "$work/wc"
python3 -B "$p/wc_command_checks.py" "$WC" "$work/wc" "$work/commands.json"
```

## wc 缺失路径与标准输出失败

[路径计时](wc_path_costs.py)使用 GNU coreutils 9.12。将 `WC` 设为原版的绝对路径。
用同一编译器分别构建旧版和当前源码。两份临时工程仅含 wc 和 runes。
驱动每次传入 160 个相同路径，路径的第一个分量即缺失。只有退出码 1、
标准输出为空、错误流与预期逐字节一致时才记入计时。结果仅反映错误处理成本。

```sh
mkdir -p "$work/old" "$work/current/bench/v1/text/src"
git archive 670e19ca924709ee1a4bc857b156934eadab1508 \
  bench/v1/text/project.toml bench/v1/text/src/wc bench/v1/text/src/runes | tar -xf - -C "$work/old"
cp "$p/text/project.toml" "$work/current/bench/v1/text/"
cp -R "$p/text/src/wc" "$p/text/src/runes" "$work/current/bench/v1/text/src/"
for side in old current; do
  "$CLI" build --project "$work/$side/bench/v1/text/project.toml" --entry wc.run -o "$work/$side/wc"
done
python3 -B "$d/wc_path_costs.py" "$WC" "$work/old/wc" "$work/current/wc" "$work/wc-paths.json"
```

单独核对 [cat、tsort 写失败](../v1/sbase_write_checks.py)。`UP` 指向包含 sbase 目录的上游工作区。
只在临时子进程中设置输出描述符和文件大小上限。

```sh
for tool in cat tsort; do
  "$CLI" build "$p/$tool.ko" -o "$work/$tool"
  python3 -B "$p/sbase_write_checks.py" "$UP/sbase/$tool" "$work/$tool" "$tool"
done
```

## sort 同值代表行

令 `UP/sbase` 含 `52f075d1` 的源码和已构建的 `sort`。只复制排序入口所需的包和数值转换文件。

```sh
mkdir -p "$work/text/src/numbers"
cp "$p/text/project.toml" "$work/text/"
for pkg in linesort pattern runes wire; do cp -R "$p/text/src/$pkg" "$work/text/src/"; done
cp "$p/text/src/numbers/number.ko" "$p/text/src/numbers/parse.ko" "$work/text/src/numbers/"
"$CLI" build --project "$work/text/project.toml" --entry linesort.run -o "$work/sort"
cc -std=c11 -I "$UP/sbase" "$d/sort_representative.c" -o "$work/host-sort"
python3 -B "$p/sort_key_checks.py" "$work/sort" "$UP/sbase/sort"
python3 -B "$p/sort_numeric_checks.py" "$work/sort" "$UP/sbase/sort"
python3 -B "$p/sort_representative_checks.py" "$UP/sbase/sort" "$work/sort" "$work/host-sort" "$work/representatives.json"
```

[同值对照](../v1/coverage.md#sort-同值代表行复查)按输入顺序记录从零开始的行号。
原 52 项保存在 `cases`，另 110 项保存在 `mixed`。混合输入逐项核对每个数值的行号，
要求原版匹配同布局的 C 探针、Koven 匹配首行。严格匹配数看两行汇总和各项 `exact`。

## 队列和存储的定向验收

队列回放使用本机回环端口。令 `WORK` 为已有输入根目录，包含 `upstream/beanstalkd` 25085c5f 的源码和同名可执行程序、
`extended/legacy-bin/real-1.4.6` 历史写入器。小写 `work` 为本轮新建的空结果目录。
`crash.py` 向自己启动的临时写入进程发送 SIGKILL，重启时两端各读独立副本。
`generations.py` 包含 [短记录和段回收](wal/updates.py)，核对未损坏的双向读取、损坏拒绝及降限重启。
`current_costs.py` 只依赖当前 network 源码及工具链，可单独运行，不要求旧版编译器或开启套接字。

```sh
python3 -B "$d/wal/crash.py" "$CLI" "$WORK" "$work/crash"
python3 -B "$d/wal/generations.py" "$CLI" "$WORK" "$work/generations"
python3 -B "$d/wal/current_costs.py" "$CLI" "$p" "$work/wal-costs"
```

C 原测保留原版断言。锁定版本的 `binlog_v5` 在重启后仍期望未加引号的管道名，现代参考程序和 Koven 都带引号，
所以第一条命令当前会返回失败。第二条只在临时副本里改重启后的两处引号，回执标为 `compat-quoted-v5-restart`，单独运行。
省略 `--compiler` 时沿用冻结编译器门禁，本地编译器模式只记录二进制摘要。

```sh
python3 -B "$p/queue_cases.py" "$WORK" '^binlog_' --compiler "$CLI" --out "$work"
python3 -B "$p/queue_cases.py" "$WORK" '^binlog_v5$' --quoted-v5 --compiler "$CLI" --out "$work"
```

bbolt 使用 `UP/bbolt` eeed89ec 和同一版本的 `UP/bin/bbolt`。原版夹具在临时目录中做回滚、提交和跨提交快照，
父进程分别在提交前和提交返回后终止专用写入进程。两个 CLI 读取同一组关闭后的文件。
`--generations` 另查第 9 至 11 代的页复用，并在已关闭的副本上模拟元页发布边界。最后一条为独立的 Go 桥接测试。

```sh
"$CLI" build --project "$p/storage/project.toml" --entry bolt.info -o "$work/info"
go -C "$UP/bbolt" build -mod=readonly -buildvcs=false -o "$work/create-tx" "$p/fixtures/bbolt/transactions.go"
python3 -B "$p/bolt_page_checks.py" "$work/info" "$UP/bin/bbolt" "$work/create-tx" > "$work/pages.json"
python3 -B "$p/bolt_transactions.py" "$work/info" "$UP/bin/bbolt" "$work/create-tx" > "$work/transactions.json"
python3 -B "$p/bolt_transactions.py" "$work/info" "$UP/bin/bbolt" "$work/create-tx" --generations > "$work/generations.json"
python3 -B "$p/bolt_upstream.py" "$UP/bbolt" "$work/info" "$work/bridge.json"
```

上面的 LevelDB 驱动也会执行 [两份 WAL 的重启测试](../v1/level_restart.py)，使用真实原版生成的数据库和第二份日志，
首份日志由 Koven 生成并与原生字节比对。只合成带正确校验和的 VersionEdit，覆盖 32 位与 64 位变长整数边界。

同一入口还会执行[多层表重叠与清单诊断](../v1/level_overlap.py)。19 项覆盖压缩前后、L1 与新 WAL、L1 与 L0，以及自定义比较器拒绝。
只复跑这组时，在已构建的驱动目录外指定新的回执路径。

```sh
python3 -B "$p/level_overlap.py" "$work/level/level_ref" "$work/level/snapshot" "$UP/level-build/leveldbutil" "$work/overlap.json"
```

## 同输入计时

先核对退出码、输出、诊断和副作用，再查看每组实际参与计时的版本与样本。
`UP` 是上游构建目录，`PREVIOUS` 和 `CURRENT` 是两版已构建的程序目录。
流对照要求两份目录都含 `tsort`、`countwords`，上游提供 `sbase/tsort`、`bin/countwords`。
隐式报价和重复打开文件的对照要求三方都有 `ledger` 和 `goawk`。每组 Ledger 检查 64 笔原始秒价及显示列，或等量的价格表达式，包括换算、超大单价和固定成本，另验 300 次打开、写入和关闭的中间值和最终文件内容。结果不符的旧版不计时。
`--awk-read` 只需 `bin/goawk` 及两份同名复写可执行文件 `goawk`。复跑本批取 `9dc3ff6f1` 和当前源，编译入口见下方 GoAWK 一节。首条退出只报时间和内存。
`--direct` 使用同一编译器构建的两份 jq、goawk、ledger。旧源为 `8a6826f98`，上游三份同名程序在 `UP/bin`。两版各用独立目录，保存源码与编译器提交号，结果目录必须尚未创建。先校验组合个数、正则匹配数和指定日期的报价，再做六组等输出对照。
`--passthrough` 使用 `UP/pigz/pigz` 和两个目录中的 `pigz`。用同一编译器分别从 `1dbf5d7` 和当前源构建 `gzip.run`。三者都要把 32 MiB 普通输入逐字节输出，详情见[复制成本](../v1/coverage.md#编解码器的复制成本)。
矩阵对照使用 clang、`plb2` 1181b3b8 和 `bin/matmul`，直接构建当前源码。

```sh
python3 -B "$d/record_costs.py" "$p" "$UP" "$PREVIOUS" "$CURRENT" "$work/streams" --streams
python3 -B "$d/record_costs.py" "$p" "$UP" "$PREVIOUS" "$CURRENT" "$work/prices" --prices
python3 -B "$d/record_costs.py" "$p" "$UP" "$PREVIOUS" "$CURRENT" "$work/awk-read" --awk-read
python3 -B "$d/record_costs.py" "$p" "$UP" "$PREVIOUS" "$CURRENT" "$work/direct" --direct
python3 -B "$d/record_costs.py" "$p" "$UP" "$PREVIOUS" "$CURRENT" "$work/passthrough" --passthrough
python3 -B "$d/matrix_costs.py" "$CLI" "$p" "$UP" "$work/matrix"
```

### Ledger 标准库迁移

`--ledger-prices` 只跑六项报价负载，原版、Koven 手写版与标准库版必须先逐项匹配，任一不符就停止计时。
下面使用同一编译器和两个 text 项目。上游是固定版本的 `UP/bin/ledger`，旧项目取自工作流当前锁定的提交。

```sh
mkdir "$work/old" "$work/current"
git archive c5f6d7fea0ddb1ec09a4f834ea2f26b32ebb673c bench/v1/text | tar -x -C "$work/old"
"$CLI" build --project "$work/old/bench/v1/text/project.toml" --entry ledger.run -o "$work/old/ledger"
entry=ledger.run
if [ "$(uname -s)" = Linux ]; then entry=ledger.runLinux; fi
"$CLI" build --project "$p/text/project.toml" --entry "$entry" -o "$work/current/ledger"
python3 -B "$d/record_costs.py" "$p" "$UP" "$work/old" "$work/current" "$work/ledger-costs" --ledger-prices
```

### 矩阵与 FFT

矩阵默认对照上游 C、分块 C 和分块 Koven。要测旧版 Koven 的普通三重循环，
将 `KOVEN` 指向有相应 Git 对象的编译器仓，按下列命令导出源码。驱动先核实 SHA-256，
再用同一个编译器构建旧版和现版。跨宿主对照接受另一端的 `checks.json`，
也接受 [1497 的 Linux 回执](https://github.com/Halckon/Koven/actions/runs/52296554131/artifacts/18051885844) 中的 `matrix.json`。
两端都须保留相同的输入源码、校验副本和 39 个尺寸。Koven 输出摘要不同时返回非零，需要进一步对照实际数值。

```sh
git -C "$KOVEN" show 1acda016f2784af1ed9c27faf22a32bf3b045143:bench/v1/matmul.ko > "$work/scalar.ko"
python3 -B "$d/matrix_costs.py" "$CLI" "$p" "$UP" "$work/scalar" --scalar "$work/scalar.ko"
python3 -B "$d/matrix_compare.py" "$OTHER_HOST_CHECKS" "$work/matrix/checks.json"
```

FFT 精度检查需要 NumPy。使用同一版 KissFFT 的 `fftutil`，分别核对上游、复写与 NumPy 的结果。

```sh
"$CLI" build "$p/fft.ko" -o "$work/fft"
python3 -B "$p/fft_precision.py" "$work/fft" "$UP/bin/fftutil" "$work/precision.json"
```

- `record_costs.py --help` 列出其他组。默认组需要 jq、rg 和 LevelDB。
- `compare.py FROZEN CLI OUTPUT` 对照旧编译器的替代写法、新编译器的替代写法和直接写法。
  `recheck.py CLI P OUTPUT` 使用本仓 `bench/v1/repro` 的历史预期，遇到差异即停止。
- `replay_costs.py`、`codec_costs.py` 和 `wal/` 下的历史对照需要相应旧版二进制、原有行为或特定源码结构。
  例如 WAL 整段写对照依赖仍采用整段写的旧版，不能用当前源码冒充旧版。
  [原始配方](https://github.com/Halckon/Koven/blob/82d77fc2b5f0a68ffd754a3b552c511962a16aa3/bench/v1-repairs/README.md)
  中的历史导出和 [program_costs.py](https://github.com/Halckon/Koven/blob/82d77fc2b5f0a68ffd754a3b552c511962a16aa3/bench/v1-repairs/program_costs.py)
  依赖冻结 Git 对象、补丁阶段或编译器所有权检查，按原提交复现。本仓无需应用历史补丁。

## 矩阵标量传参与索引

从本仓提取既有的 8×8 分块程序。[驱动](matrix_calls.py)校验旧源码摘要，生成两个单因素对照。
每批包含三组轮换，输出 `checks.json` 和按组命名的六份计时。C 由同一份分块源码编译，禁用浮点收缩。

```sh
git show c5f6d7fea0ddb1ec09a4f834ea2f26b32ebb673c:bench/v1/matmul.ko > "$work/previous-matrix.ko"
python3 -B "$d/matrix_calls.py" "$CLI" "$work/previous-matrix.ko" "$work/matrix-calls"
```

## mapreduce 压力与分段对照

`UP` 含原始 `mapreduce.md`、`mapreduce.rs` 和 `bin/mapreduce`。原程序与新程序用同一 CLI 构建。
普通回放附带六个非数字拒绝用例，压力模式覆盖长行和暂停读取。计时独立执行，使用默认写线程模式。

```sh
git show c5f6d7fea0ddb1ec09a4f834ea2f26b32ebb673c:bench/v1/mapreduce.ko > "$work/previous.ko"
"$CLI" build "$work/previous.ko" -o "$work/builder"
"$CLI" build "$p/mapreduce.ko" -o "$work/slice"
python3 -B "$d/mapreduce_streams.py" "$UP" "$work/slice" "$work/mapreduce_streams.json"
python3 -B "$p/mapreduce_oracle.py" "$UP" "$work/slice" "$work/pressure.json" --pressure --trials 2
python3 -B "$d/mapreduce_costs.py" "$UP" "$work/builder" "$work/slice" "$work/timing"
```

## GoAWK 文件输出与 cron 字段

以普通用户运行。文件用例只在临时目录内比较，刻意制造写入失败和软链别名。
`awk_stream_checks.py` 分别要求原生和文件转接的 375 个结果与上游完全相同。
输入及动态 CSV 模式原有 268 项，新增 3 项数组读取，共 271 项。FIFO 与改名 49 项用命名管道握手，三方逐项核对退出、输出、路径与文件内容。原生的中止保护和失败路径继续单独核对。下例在 macOS 使用 `goawk.runDarwin`，Linux 使用 `goawk.run`。

```sh
entry=goawk.run
if test "$(uname -s)" = Darwin; then entry=goawk.runDarwin; fi
"$CLI" build --project "$p/text/project.toml" --entry "$entry" -o "$work/goawk"
for group in output_checks output_guards input_checks file_guards abort_checks stream_checks; do
    python3 -B "$p/awk_$group.py" "$UP/bin/goawk" "$work/goawk" "$work/$group.json"
done
python3 -B "$p/awk_fifo_checks.py" "$p" "$UP/bin/goawk" "$work/goawk" "$work/fifo.json"
"$CLI" build --project "$p/text/project.toml" --entry cron.run -o "$work/cron"
python3 -B "$p/cron_field_checks.py" "$UP/bin/cronexpr" "$work/cron" "$work/cron.json"
```

单独重放循环赋值和报价查找时，使用同一份上游目录。

```sh
python3 -B "$p/jq_loop_checks.py" "$UP/bin/jq" "$CURRENT/jq" "$work/jq-loops.json"
python3 -B "$p/ledger_context_checks.py" --prices "$UP/bin/ledger" "$CURRENT/ledger" "$work/ledger-quotes.json"
```

## xsv 分区对照

在支持权限位和 FIFO 的本地文件系统以普通账户执行。`REFERENCE` 指向已构建的 xsv `2b4cbaa0`。
`PREVIOUS` 和 `CURRENT` 指向同一编译器构建的两版 `csvtool.run`。复测原生索引和分区时以 `8192a566c` 为旧版，Linux 工作流仍用 `c5f6d7fea`。
`c5f6d7fea` 与 `5390f32dd` 的 text 项目只有 wc 的两个文件不同。原生 Linux 计时使用 Cargo release 原版。
`long_names.json`、`writers.json` 中的 `protected` 只判文件行为、退出与有无报错。完整一致看 `match`。

```sh
python3 -B "$d/xsv/chunk_cases.py" "$CURRENT" "$REFERENCE" "$work/chunks.json"
python3 -B "$d/partition_costs.py" "$REFERENCE" "$PREVIOUS" "$CURRENT" "$work/partition-costs"
```

## 实时字节与长输入

上方 `clox/run.sh` 同时构建直接读取字节的实时入口和从文件读取的录制入口。
[同输入回放](clox/recording.py)要求两者分别与 clox 一致，[生命周期检查](clox/lifetime.py)核对实时提示符、跨包字节与存活值。
xsv 的 [文件差分](xsv/file_cases.py)同时报告上游逐字节一致数和预置文件保护数。
[链接与写入次序](xsv/io_cases.py)由同一脚本调用，单列上游差分和本地拒绝覆盖断言。
索引时间测试要求文件系统能表示负纳秒，输出检查要求普通账户、硬链接、软链接和 FIFO。
`split_directories.json` 另记目录状态。损坏索引和拒绝覆盖输入的检查单列，未计入上游匹配数。
[分块与分区](xsv/chunk_cases.py)单独检查首个文件写入超限后的其余输出。文件大小限制只作用于测试子进程。

以下命令分别演示原生实时输入和复跑 countwords。`UP` 包含 countwords 检出目录和 `bin/countwords`。
最后一条检查开放管道、文件偏移和峰值内存，详见[边界记录](../v1/coverage.md#countwords-词长与描述符)。

```sh
printf 'print 7;' | "$work/clox/bin/candidate"
"$CLI" build --project "$p/text/project.toml" --entry countwords.run -o "$work/countwords"
python3 -B "$p/countwords_checks.py" "$work/countwords" "$UP" --corpus
python3 -B "$p/countwords_checks.py" "$work/countwords" "$UP" --limits --memory
```
