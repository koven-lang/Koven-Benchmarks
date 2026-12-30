# V1 真实程序核查增量

[程序目录](README.md)列出 28 个目标、24 个构建入口和各自的回放驱动。
下列记录沿用[原仓核查表](https://github.com/Halckon/Koven/blob/82d77fc2b5f0a68ffd754a3b552c511962a16aa3/bench/v1-repairs/coverage.md)的历史结果，按批次列出 SPEC-1539 之后的增量。
各批输入与版本不同，部分样本重叠，不能相加或视为同一版本的全量验收。
文中历史命令和编译器探针链接指向当时的仓库快照，当前运行方式见[对照与计时](../drivers/README.md)。

## SPEC-1540 增量

[定向命令](https://github.com/Halckon/Koven/blob/82d77fc2b5f0a68ffd754a3b552c511962a16aa3/bench/v1-repairs/README.md#命令行与静态-http-行为)保留原表的历史基点。本批只重建三个入口。

- [wc](wc_command_checks.py) 区分参数缩写、文件清单、错误引用和列宽。
  GNU 按操作数的元数据预估列宽，重复的普通文件标准输入每次都计大小，但内容只读一次。
  管道不贡献文件大小。Koven 通过宿主提示和首次读取量模拟，已偏移的描述符仍缺少可靠元数据。
- [sort](sort_numeric_checks.py) 区分 C 空白与 Unicode 空白，十六进制指数与尾数共同舍入。
  历史 `-nu` 中多行数字键相等时，保留哪一行仍有两组差异。
- [Mongoose](http_mime_checks.py) 补七种静态文件类型并按原版区分大小写。
  使用回环上的真实服务器，范围限于静态响应，未运行整个上游单元套件。

### 如何判断绕路

1. 先对照原版及直接入口。参数、数值解析和媒体类型表可以在复写程序内修正。
2. 同一输入仅加宿主提示重新运行。标准输入类型和 locale 由宿主提供。
   [环境变量探针](https://github.com/Halckon/Koven/blob/82d77fc2b5f0a68ffd754a3b552c511962a16aa3/bench/v1-repairs/book-probes/direct/env.ko)可通过 [双入口检查](https://github.com/Halckon/Koven/blob/82d77fc2b5f0a68ffd754a3b552c511962a16aa3/bench/v1-repairs/book_probes.py)复验。
   标准库没有导出 getenv。非目录和路径不存在共用 NotFound，当前逐层枚举父目录确认。
3. 对 check 成功而 build 失败的情况保留源码和诊断，例如
   [直接遍历](https://github.com/Halckon/Koven/blob/82d77fc2b5f0a68ffd754a3b552c511962a16aa3/bench/v1-repairs/goawk-probes/direct/split_parts.ko)和[局部绑定](https://github.com/Halckon/Koven/blob/82d77fc2b5f0a68ffd754a3b552c511962a16aa3/bench/v1-repairs/goawk-probes/alternative/split_parts.ko)。
   与语言限制、缺少标准库接口、复写结果不一致分开记录。
4. 功能对齐后才在同宿主、同输入上比较上游、绕路版、补齐后的直接版本。
   目录枚举增加系统调用，整文件缓冲占用与输入相关。尚未计时的路径不填倍率。

## SPEC-1541 终端增量

同一 `terminal/events.run` 的两个模式均经 [host_tty.py](host_tty.py) 转接。
[运行说明](https://github.com/Halckon/Koven/blob/82d77fc2b5f0a68ffd754a3b552c511962a16aa3/bench/v1-repairs/README.md#kilo-与-bubble-tea-终端回放)列出原版版本和定向命令。

- Kilo 在 61 个原有会话之外，按[搜索显示及编辑](kilo_render_checks.py)和
  [导航与退出保护](kilo_navigation_checks.py)分别核对 46 和 26 个会话。
  仍保留原版 Home/End 插入异常字节等行为差异，不复制无效下标访问。
- Bubble Tea 的[计时器](timer_key_checks.py)核对 Go 原模型 66 条事件轨迹、
  原版与候选各 45 次 PTY 会话，另对候选核对 4 种传输分片。只实现示例绑定所需的按键子集。
- [编译器问题优先级](https://github.com/Halckon/Koven/blob/82d77fc2b5f0a68ffd754a3b552c511962a16aa3/bench/v1-repairs/compiler-gaps.md)按主干复测结果区分内部错误、构建失败与语言边界。

## SPEC-1542 Ledger 会话增量

[会话与金额对照](ledger_session_checks.py)沿用 `text/ledger.run`，独立于上游
1,069 条表达式清单。[复跑命令](https://github.com/Halckon/Koven/blob/82d77fc2b5f0a68ffd754a3b552c511962a16aa3/bench/v1-repairs/README.md#ledger-会话批次与金额比较)同时列出输入约束和排除项。
前批候选在这 903 条中匹配 305 条。派生用例覆盖作用域、文件名、批次和金额顺序，
不能据此推算全部 Ledger 命令的通过率。通用延迟求值、超过定点精度的金额运算和
`--lots-actual` 仍在范围外。

## SPEC-1543 命令行输入增量

[路径对照](minigrep_paths.py)在 macOS 上从 7/24 提升至 24/24，minigrep 原样 CLI
从 14/20 提升至 16/20。另有 3 个文件别名仍报不同错误，6 个环境输入中 4 个不同。
[jq 程序名](jq_program_name.py)对同一批 24 份输入各换三个进程名，
48/72 完全匹配，24/72 仅错误前缀不同。[复跑方法](https://github.com/Halckon/Koven/blob/82d77fc2b5f0a68ffd754a3b552c511962a16aa3/bench/v1-repairs/README.md#minigrep-路径和-jq-程序名)区分严格比较与已知差异。

## SPEC-1544 错误恢复和同值代表行

[交互捕获](../drivers/clox/captures.py)保留前批 32 个输入，另验[标量和对象覆盖](../drivers/clox/inactive.py)。
后者的对象负控只核对 Koven 实时与录制两种入口。[编译器第 19 组](https://github.com/Halckon/Koven/blob/82d77fc2b5f0a68ffd754a3b552c511962a16aa3/bench/v1-repairs/compiler-gaps.md#第-19-组的复现与定位)
说明为何通过可变形参清除失活标量。原先依赖无损读取字节和行尾的实时输入差异另列。
[同值选择](sort_representative_checks.py)在 macOS 复现了两条旧差异，52 条中
12 条完全匹配，另 40 条的数值键均为零，但原程序与复写保留了不同的行。

[原生 Linux](https://github.com/Halckon/Koven/blob/82d77fc2b5f0a68ffd754a3b552c511962a16aa3/docs/archive/specs/1544-v1-clox-and-ties.md)的 52 条代表行全部匹配，Koven 两端保留的行相同。

## SPEC-1545 文件错误与目录标准输入

macOS ARM64 下以同一组父路径分别验证 cat 和 tsort。前者还比较出错后继续读文件、合并追加和重复标准输入，
严格匹配从 28/56 提升到 56/56。后者直出、写文件两种模式各从 36/51 提升到 51/51。
tsort 循环图单独比较双流。合并输出时 `b c c b` 的诊断与顶点顺序仍不同。
两者各另有 5 条诊断未对齐，分别涉及指向文件的软链、大小写别名、Unicode 别名、循环链接和超长名称。
目录回查只在缺失错误后执行，按组件向上查找，每次最多列 8192 项。它会增加目录系统调用和临时分配，
无法保证目录在两次访问之间不变。识别非空目录依赖当前标准库的条目超限描述，以区别宿主资源超限。

countwords 的 22 条既有输入、18 条扩展和目录标准输入分别与 Go 对照。同频词允许交换位置。
目录类型要额外检查标准输入路径，在 Darwin 还可能枚举描述符。只写管道的错误文字和开放管道中
65536 字节长词的拒绝时机仍有差异。整体读入没有解决流式处理问题。本批未测耗时。

[1545 原生 Linux](https://github.com/Halckon/Koven/blob/82d77fc2b5f0a68ffd754a3b552c511962a16aa3/docs/archive/specs/1545-v1-command-errors.md)也通过上述严格项。
两条命令的宿主诊断各有 2/5 匹配。仍有差异的是指向普通文件的软链接子路径、循环链接与超长名称。

## SPEC-1546 CSV 切片与统计、拓扑排序输出

- 上游 xsv 的 44 条切片、250 条统计测试在修改前后均通过。[切片差分](slice_cases.py)
  从 57/280 到 280/280。范围外的坏行不再使切片退出，范围内的首个坏行保留前缀与原版位置。
  [索引互读](index_cases.py)包含 TSV、非法 UTF-8、索引跳转时的 BOM 以及坏行前的部分索引。
  复写会读入整个文件并核对所选行偏移，缺少文件修改时间和定位读。未模拟任意损坏索引。
- [统计](xsv_stats.py)从 27/81 到 81/81。显式任务数决定混合列的数值前缀分块，
  并发仍按列复制，默认 CPU 数、浮点合并次序和所有 NaN 排列不作一致性承诺。
  在 macOS 另用 release 原版覆盖 4 条整数溢出。debug 原版会中止，不能将这 4 条计入 debug 结果。
- tsort 原生直写在管道和文件合并标准错误时各 8/24 与 sbase 一致，另 16 条各自与上轮原生程序逐字节相同。
  显式转接用 Python 读取输出描述符类型和块大小，Koven 在至多一个块内缓冲。两种合并方式各 24/24，
  真实伪终端两种入口各 4/4。关闭描述符的诊断和非 glibc Linux 未覆盖。
- 本批数值为 macOS ARM64 定向结果。分组存在重叠，未做性能测试。

[1546 原生 Linux](https://github.com/Halckon/Koven/blob/82d77fc2b5f0a68ffd754a3b552c511962a16aa3/docs/archive/specs/1546-v1-slice-stats-graph.md)已核对原版 294 条、切片 280 条、统计 81 条、
索引互读 9 组和编译器观测 24 条。tsort 两种合并流各为直写 8/24、转接 24/24。release 溢出仅在 macOS 验证。

## SPEC-1547 LevelDB 离线目录快照

新增 [LevelDB 目录读取](https://github.com/Halckon/Koven/blob/82d77fc2b5f0a68ffd754a3b552c511962a16aa3/bench/v1-repairs/README.md#leveldb-批次日志互操作)。按默认比较器、清单中的存活文件、
最后可见序号和完整日志批次合并。macOS ARM64 对照原版迭代器 10/10，合计 261 行。
另测 37 项清单和日志、164 项表文件与输出。其中包含有意损坏的输入，拒绝时不能输出部分结果。
[第 21 组](https://github.com/Halckon/Koven/blob/82d77fc2b5f0a68ffd754a3b552c511962a16aa3/bench/v1-repairs/compiler-gaps.md#第-21-组的最小复现)用局部借用绕过两级字段传参的构建拒绝。
每个文件整体读入，保存十六进制键值、已见操作和墓碑，再对键排序。此批没有测量时间或峰值内存。

## PNG 和 pigz 增量

[PNG 驱动](png_suite.py)对照上游根层 PNGSuite 51 张、testpngs 106 张与生成图 75 张，
旧版 139/232，新版 232/232。旧版的 93 个差异均丢失 Adam7 标志。原版 pngtest 在三张图交换
gAMA 和 sBIT 的顺序，复写仍核对原顺序。另回放两项原版 CTest。各驱动的样本有重合。

[pigz 原配方](pigz_replay.py)在 macOS 复验两套程序各 13 组、54 个独立命令。
[列表](gzip_list_checks.py)覆盖 gzip 的 -l、-lt，非详细模式，未覆盖其他容器的列表。
[损坏流](gzip_list_corrupt.py)和[退化码表](gzip_list_boundaries.py)区分跳过坏操作数与严格解压失败。
系统 libz 快速路径偶尔合并两种非法码诊断，另测的 1460 个输入中有 7 个仅文案不同。

V1 无 lstat。每个具名操作数需读取父目录快照，最多 65536 项，按精确名称查找。
没有原子性保证，大小写和 Unicode 等价路径、不可列举的目录、强制跟随目录链接和命名管道仍有差异。
[问题 22](https://github.com/Halckon/Koven/blob/82d77fc2b5f0a68ffd754a3b552c511962a16aa3/bench/v1-repairs/compiler-gaps.md#第-22-组的最小复现)另需提取只读遍历函数。未测快照或调用耗时。

## Ledger 批次与隐式对手分录

[批次清单](ledger_lot_inventory.py)用固定上游读取器筛选 baseline、regress、manual
中带批次显示参数的 248 条断言，含两条 print 管道。原版逐条核对期望输出和退出状态。
候选从 133 条匹配增至 164 条，未丢失旧匹配。55 条明确不支持，另有 29 条其他差异。
驱动固定清单、逐条分类和通过项的原始双流摘要。驱动成功表示复现这份清单，仍有 84 条差异。

| 明确不支持的入口 | 条数 |
|---|---:|
| --lot-matching 出售配对 | 24 |
| C 换算指令 | 13 |
| 账户 value 子指令 | 7 |
| 匿名余额格式或顺序 | 5 |
| --equity、--average-lot-prices | 各 2 |
| 高精度手写批次、top_amount | 各 1 |

[批次报表](ledger_lot_checks.py)与[多商品](ledger_multi_checks.py)的原测互有重叠，
也与上述清单重叠。[精度对照](ledger_lot_precision.py)同时核对持仓和对手账户。
按交易当时的结算精度处理计算单价，保留固定成本标志和批次首次来源。
FIFO、LIFO 在此仅控制显示。交易匹配、自动挑选卖出批次、任意精度累计仍待补齐。
[表达式](ledger_lot_eval.py)覆盖隐藏标签后的合并。标签含孤立的
`}` 或 `]` 时仍有两条解析差异。批次注记、格式和精度差异归入复写。
[编译器第 23 组](https://github.com/Halckon/Koven/blob/82d77fc2b5f0a68ffd754a3b552c511962a16aa3/bench/v1-repairs/compiler-gaps.md#第-23-组的最小复现)另有独立源码与对照。

## Ledger 交易配对

[交易配对](text/src/ledger/matching.ko)在卖出时按账户、商品、批次和日期分配持仓，
同笔交易尚未入账的数量单独计算。fifo 和 lifo 在这里决定卖出成本。none 关闭自动配对。
[原版断言和策略边界](ledger_matching.py)与[金额对照](ledger_match_amounts.py)、
[脚本和回读](ledger_match_sessions.py)分别保存回执。

与上一批相同的 248 条命令中，原有 164 条匹配保留，24 条交易配对由不支持转为匹配，
合计 188 条。仍有 31 条不支持、29 条结果不同。未支持项包括换算指令 C 和账户 value。
跨账户交易中，已抵消的批次在多商品余额中保留零数量，在形成多商品余额前抵消则省略。
脚本只处理 xact 子集，尚未覆盖任意报表命令。
这些差异归入复写。[编译器第 24 组](https://github.com/Halckon/Koven/blob/82d77fc2b5f0a68ffd754a3b552c511962a16aa3/bench/v1-repairs/compiler-gaps.md#第-24-组的最小复现)
另有独立的双入口对照。
