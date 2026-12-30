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
```

历史对照 `ledger_delta.py --reports` 要求旧版严格符合 #997 的 116 条通过记录摘要。
按[原配方](https://github.com/Halckon/Koven/blob/82d77fc2b5f0a68ffd754a3b552c511962a16aa3/bench/v1-repairs/README.md#定向复跑-ledger-与-wc)
用 `stage.py --before-reports` 准备旧版，确保两侧源码不同，驱动、测试输入、夹具、编译器和参考程序一致。

## 同输入计时

先核对退出码、输出、诊断和副作用，再查看每组实际参与计时的版本与样本。
`UP` 是上游构建目录，`PREVIOUS` 和 `CURRENT` 是两版已构建的程序目录。
流对照要求两份目录都含 `tsort`、`countwords`，上游提供 `sbase/tsort`、`bin/countwords`。
矩阵对照使用 clang、`plb2` 1181b3b8 和 `bin/matmul`，直接构建当前源码。

```sh
python3 -B "$d/record_costs.py" "$p" "$UP" "$PREVIOUS" "$CURRENT" "$work/streams" --streams
python3 -B "$d/matrix_costs.py" "$CLI" "$p" "$UP" "$work/matrix"
```

- `record_costs.py --help` 列出其他组。默认组需要 jq、rg 和 LevelDB。
- `compare.py FROZEN CLI OUTPUT` 对照旧编译器的替代写法、新编译器的替代写法和直接写法。
  `recheck.py CLI P OUTPUT` 使用本仓 `bench/v1/repro` 的历史预期，遇到差异即停止。
- `replay_costs.py`、`codec_costs.py` 和 `wal/` 需要相应旧版二进制、原有行为或特定源码结构。
  例如 WAL 插桩依赖仍采用整段写的旧版，不能用当前源码冒充旧版。
  [原始配方](https://github.com/Halckon/Koven/blob/82d77fc2b5f0a68ffd754a3b552c511962a16aa3/bench/v1-repairs/README.md)
  中的历史导出和 [program_costs.py](https://github.com/Halckon/Koven/blob/82d77fc2b5f0a68ffd754a3b552c511962a16aa3/bench/v1-repairs/program_costs.py)
  依赖冻结 Git 对象、补丁阶段或编译器所有权检查，按原提交复现。本仓无需应用历史补丁。
