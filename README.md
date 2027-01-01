# Koven Benchmarks

用真实程序检查 Koven 能否表达原版逻辑、哪些写法需要绕路，以及行为对齐后的运行成本。
[程序目录](bench/v1/README.md)覆盖 14 个领域的 28 个目标，共用 24 个构建入口。部分目标仅实现原版的一个子集。
[逐程序推进清单](bench/v1/checklist.md)列出下一项验收条件。[核查增量](bench/v1/coverage.md)记录已测范围和差异。[对照与计时](bench/drivers/README.md)列出直接使用本仓源码的运行方法。

## 原生 Linux 定向验证

[GitHub Actions](.github/workflows/native.yml) 对主干和拆仓分支的相关 PR 检查合并候选，记录 head、base、
实际检出的提交和编译器版本。工作流在 x86_64 的固定工具链镜像中构建 Koven，分组运行 WAL、Mongoose、cat、sort、tsort、Kilo、Bubble Tea、bbolt、
GoAWK、countwords、Lox、cronexpr、rg、jq、b2sum、FFT、矩阵乘法、Ledger、xsv、wc、PNG、pigz、minigzip、LevelDB、minigrep、HTTP 线程池和 mapreduce。
矩阵、mapreduce、Ledger 和 xsv 使用本仓 `c5f6d7fea` 的旧源码作同编译器对照。PNG 与 LevelDB 复用 Ledger 步骤提取的 CMake。
各组独立报告失败，原始回执作为短期 Actions 产物保留 7 天。
[上游构建](scripts/build_references.sh)和[执行脚本](scripts/native_checks.sh)使用临时目录，依赖网络获取固定版本。
通过表示符合各驱动的断言，已知差异见[复核记录](bench/v1/coverage.md)。

## 快速验证

在 macOS ARM64 或 Linux x86_64 的仓库根目录运行。需要 Python 3.11 或更高版本、原生 `kovenc` 和可用的本机链接工具链。
先将 `CLI` 设为本机编译器的绝对路径。cat、tsort 和 minigrep 使用 IoError.reason，countwords 使用 stdin.awaitBytes。队列使用 koven.collections 的 PriorityQueue 和 Deque。请使用含上述接口和五参数 IoError 构造器的编译器。当前工作流固定在 [Koven 057d5d296](https://github.com/Halckon/Koven/commit/057d5d2961e19a717831a7c6d4f132803eea373c)。

```sh
CLI=/path/to/kovenc
python3 -B scripts/smoke.py "$CLI"
```

脚本在临时目录构建 cat 和 tsort，核对二进制标准输入、标准输出、诊断及文件输出。不下载依赖，也不向源码目录写入结果。

## 复跑 Ledger 批次估值与交易配对

文本项目使用 Koven v0.105 的 `koven.math.BigInt` 和 `BigDecimal`，已用编译器 `d9f7e20e5` 定向复验。
`LEDGER` 指向原版可执行文件，`UPSTREAM` 指向对应的 [Ledger 源码检出目录](https://github.com/ledger/ledger/tree/81c26c7b97cb511a5d274dd4017a289ef820877b)。
驱动读取上游测试文件，校验输入摘要，再比较退出码、标准输出和错误流。原版未启用 Python 绑定时会明确列出跳过的一项。

```sh
work=$(mktemp -d)
p=bench/v1
entry=ledger.run
if [ "$(uname -s)" = Linux ]; then entry=ledger.runLinux; fi
"$CLI" build --project "$p/text/project.toml" --entry "$entry" -o "$work/ledger"
python3 -B "$p/ledger_fuzzy_checks.py" "$work/ledger" "$LEDGER" "$UPSTREAM" "$work/lot-prices.json"
python3 -B "$p/ledger_value_lot_checks.py" "$work/ledger" "$LEDGER" "$UPSTREAM" "$work/lot-values.json"
python3 -B "$p/ledger_lot_inventory.py" "$work/ledger" "$LEDGER" "$UPSTREAM" "$work/inventory.json"
python3 -B "$p/ledger_matching.py" "$work/ledger" "$LEDGER" "$UPSTREAM" "$work/matching.json"
python3 -B "$p/ledger_match_amounts.py" "$work/ledger" "$LEDGER" "$work/amounts.json"
python3 -B "$p/ledger_match_sessions.py" "$work/ledger" "$LEDGER" "$work/sessions.json"
```

## 来源与边界

- 初始程序为 [Koven #1008 的固定提交](https://github.com/Halckon/Koven/commit/c5c031e75564877d606ca7b9d2ff127f18d15696) 在 [冻结语料](https://github.com/Halckon/Koven/tree/1acda016f2784af1ed9c27faf22a32bf3b045143/bench/v1) 上的完整展开。这里直接维护可读源码，无需依次应用历史补丁。
- 317 份 Koven 文件按原仓库 [source_digest](https://github.com/Halckon/Koven/blob/c5c031e75564877d606ca7b9d2ff127f18d15696/bench/v1-repairs/stage.py) 计算的初始摘要为 `fbf827bb58d2cd4d0c564ee79286779d273d2ad198c049483e9fe6ff65afbb77`，包含历史探针。编译器修复和最小回归仍由 [Koven](https://github.com/Halckon/Koven) 维护。
- [上游版本与构建步骤](bench/v1/upstream.sh)及 `hosted.py` 保留原验证环境的约束。历史跨宿主验证还依赖原仓库的 conformance 语料、编译器回执和外部夹具。普通程序构建与上述快速验证不依赖这些文件。
- 按需在独立临时目录提取历史夹具。下方命令要求 `KOVEN` 指向含冻结提交的 Koven Git 工作副本。历史工具使用时应放在对应的临时工作副本中。

```sh
fixtures=$(mktemp -d)
git -C "$KOVEN" archive 1acda016f2784af1ed9c27faf22a32bf3b045143 \
  bench/v1/fixtures/lots.json bench/v1/fixtures/portable | tar -x -C "$fixtures"
```

先复现上游行为，再记录编译器限制与替代实现。只有同输入、同输出、同副作用且主机和构建参数可核实的程序才做性能对比。
原始回执、日志、压缩包和本机构建产物不提交。历史统计不能视为当前编译器的全量验证结果。

## 许可

保留原仓库的 [MIT](LICENSE-MIT) 和 [Apache-2.0](LICENSE-APACHE) 许可文件。相关第三方材料另见
[Go](bench/v1/text/GO-LICENSE.txt)、[sbase](bench/v1/text/SBASE-LICENSE.txt)、
[Unicode 宽度表](bench/v1/text/WIDTH-LICENSE.txt) 和 [ripgrep](bench/v1/search/RIPGREP-LICENSE-MIT) 的许可。
