---
name: futures-warehouse-squeeze
description: 商品期货交割压力与月差机会分析专家：面向 CU、M、RB 三个品种，在 D-25 至 D 的观察窗内，用仓单、库存、持仓与仓单折手比、结算月差和交易日历，给出交割压力首警线索、空头移仓复核提示与月差观察，并支持历史时点回放和 104 个合约月的完整复盘。中文触发语：交割压力、交割月风险、仓单低位、仓单报零、仓单缺报、近月逼仓疑云、空头移仓、提前移仓复核、月差走阔、50bp/100bp、虚实盘比、持仓反超、D-25 窗口、指定近月如 M2701 复核、最新可用交易日扫描、历史时点回放、当时怎么提示、为什么没提示、逐月复盘、案例证据。仅供研究参考，不认定逼仓、不下单、不接交易接口。
---

# 商品期货交割压力与月差机会分析专家

V1.0.1 · 本地原生 Skill，技术 ID `skill-futures-warehouse-squeeze` · 只读研究：不下单、不接交易接口、不装定时监控、不改技能包与平台。
规则与统计口径与 V1.0 相同：V1.0.1 只加了包内两组固定离线样例与内置的在线传输，不改任何判据、阈值或数据。

## 何时用

- 想看 CU / M / RB 最近一个交易日有没有交割压力线索，以及现在落在观察窗的哪一天。
- 有人说"某个近月可能要被逼仓"，想按固定规则核对当时可见的仓单、持仓与月差事实。
- 手里有近月空头，想复核要不要提前移仓、早移与等到 D-5 的差别（本技能只给复核提示，不替你决定）。
- 想回看某一天当时能看到什么（例如 20260923 的 CU2611），或做 2021-03 至 2026-12 的逐月复盘与证据案例查询。

## 先跑通离线样例（不用联网、不用 Node、不用任何个人路径）

包内自带两组**固定历史样例**，只读包内 `examples/`，用 `--input` 走离线扫描最省事。在解压后的技能包根执行：

```sh
cd <解压后的技能包根>          # 例如 quantskills-drafts/skill/skill-futures-warehouse-squeeze
python3 -B scripts/scan.py --date 20261222 --input examples/multi-product/input.json --out ../output/ws-example-multi-product
python3 -B scripts/scan.py --date 20260923 --input examples/cu-gap/input.json --out ../output/ws-example-cu-gap
```

- `examples/multi-product`：20261222 的 CU / RB / M 同日看板（重点复核清单为空，月差观察 3 行）。
- `examples/cu-gap`：20260923 的 CU2611 仓单缺报日（保留已有复核，首警不是当天新增，当日 H 记「未知」）。
- 每组含 `input.json`、`request.md` 与 `expected/` 四份期望输出；`--out` 写在技能包旁边的 `output/`（与包同级，别写进包内），跑完可与 `expected/` 对照。
- 这两组是固定历史样例，只用查询日当天及以前的信息，不是实时数据。只有查**最新交易日**时才需要 Node 与联网的 `fetch.mjs`，也可改用已有的采集 JSON 走 `--input`。
- 离线样例不需要 `history_npz`、不需要个人路径、不联网、不需要 Node，也不读任何令牌。

## 0. 先做两件事（都在工作区根执行）

1. **把 `SK` 设成本技能的绝对包根**：`SK` 是实际加载本技能时本 SKILL.md 的绝对路径所在目录（已安装时就是该技能的包根）。**不要**用 `pwd` 充当 `SK`，不要写相对路径；设完先确认脚本与数据都在：

   ```sh
   SK="$(cd "$(dirname "<本 SKILL.md 的绝对路径>")" && pwd)"   # 取自实际加载本技能的 SKILL.md 路径
   test -f "$SK/scripts/fetch.mjs" && test -f "$SK/scripts/scan.py" \
     && test -f "$SK/scripts/history.py" && test -f "$SK/data/monthly_labels.csv" \
     || echo "SK 指错了：请确认它指向本技能包根目录"
   ```

2. **建本次运行的时间戳根目录**（上海时间），所有产物都在它下面；一次任务一个独立子目录，多任务不共用、不相互覆盖：

   ```sh
   RUN="output/futures-warehouse-squeeze/$(TZ=Asia/Shanghai date +%Y%m%d-%H%M%S)"
   ```

脚本用 `python3 -B`（不写 `__pycache__`）和 `node` 运行，都不改包内文件。

## 1. 最新日联合扫描（默认上海当日）

```sh
OUT="$RUN/01-最新日扫描"
python3 -B "$SK/scripts/scan.py" --out "$OUT"
```

- 不传 `--input` 时 `scan.py` 自己调用同目录 `fetch.mjs` 取最新数据（会先在 `$OUT` 写 `auto_input_*.json`），产出 `看板.md`、`看板.csv`、`重点复核清单.csv`、`月差观察清单.csv`；`--out` 给本任务目录，**以脚本返回的真实文件路径为准**，不要猜文件名。
- 想先留一份采集底稿、再让扫描读它，就两步走（`--input` 必须与 `--date` 一致，否则脚本会拒绝）：

  ```sh
  node "$SK/scripts/fetch.mjs" --out "$OUT/input.json"
  python3 -B "$SK/scripts/scan.py" --out "$OUT" --input "$OUT/input.json"
  ```

- `fetch.mjs` 只采数与配对、不做判断：自动找出当日落在 `[D-25, D]` 的标准合约对（CU 逐月，RB 01/05/10，M 01/05/09，远月按周期跨年，允许重叠对），并交代每个未覆盖品种的原因。D = 交割月前最后一个交易日。
- `fetch.mjs` 的 `--out` 必须是不存在的新文件：已存在时拒绝覆盖，也不允许写进技能包目录；`scan.py` 的 `--out` 同样不能指向技能包内。换新目录即可。

## 2. 指定近月、按当日复核

```sh
OUT="$RUN/02-M2701复核"
node "$SK/scripts/fetch.mjs" --date 20261222 --product M --contract M2701 --out "$OUT/input.json"
python3 -B "$SK/scripts/scan.py" --out "$OUT" --date 20261222 --product M --contract M2701 --input "$OUT/input.json"
```

- `--contract` 限定这个近月，**不替换**成别的合约：不在 `[D-25,D]` 就写"不在窗口"，既不评估，也不当作安全；若 `input` 里没有该近月，`scan.py` 会直接报错退出，不会换成别的合约。
- **日期不偷换**：当天休市、日线还没更新、仓单缺报时，原样保留该日状态并给出缺口和最后数据日期。要算"最新可用交易日"，就按返回的交易日历与共同完整日，用 `--date` 指到那个交易日并**另开新目录**（新的 `$RUN` 或新子目录），原目录状态保留不动。
- 首警只在 `D-25` 至 `D-7`；`D-6`、`D-5` 及更晚只展示，不产生新首警。

## 3. 历史时点回放（离线）

```sh
OUT="$RUN/03-回放20260923"
python3 -B "$SK/scripts/scan.py" --out "$OUT" --replay --date 20260923 --product CU --contract CU2611
```

- `--replay` 必须带 `--date`，只读包内 `data/` 的当日历史数据、不联网；只用当天及以前的信息，**不附带该合约的事后标签与绩效**。
- 想看当时采集能拿到什么（例如仓单与虚实盘比缺报，缺口逐条列出并写明最后数据日期），在同一目录再跑一次采集（新文件名，不复用已有文件）：

  ```sh
  node "$SK/scripts/fetch.mjs" --date 20260923 --product CU --contract CU2611 --out "$OUT/采集.json"
  ```

## 4. 完整复盘 / 指定交割月·品种·证据案例（离线，每条用不同子目录）

```sh
python3 -B "$SK/scripts/history.py" --out "$RUN/04-复盘/全部"
python3 -B "$SK/scripts/history.py" --out "$RUN/04-复盘/品种M" --product M
python3 -B "$SK/scripts/history.py" --out "$RUN/04-复盘/2025年09月" --year 2025 --month 09 --period oos
python3 -B "$SK/scripts/history.py" --out "$RUN/04-复盘/合约M2309" --contract M2309
python3 -B "$SK/scripts/history.py" --out "$RUN/04-复盘/案例SR1801" --case SR1801
```

- 输出：`复盘.md`、`逐月.csv`；加 `--contract` 另出 `逐日_<tag>.csv`；`--case` 只出 `案例.md` 与 `案例.csv`，不混入 104 个月统计。`--out` 不能指向技能包内；每条命令各用一个子目录，否则会相互覆盖。
- 案例证据 54 条（SR、J、JM、AP、AO 等），来源含监管文书、交易所纪律处分与通报、公开报道等多类证据，并带 `evidence_strength`、`caveats`、`missing_note` 与对照案例 `control_note`（缺失与对照都写明，不当作已核实）；只作事实参考，不是本规则的历史样本。

## 5. 边界与红线（每次都要说清）

- **缺口不是 0**：仓单缺报、虚实盘比缺报、库存不足、日线未更新，一律写"缺报 / 未知 / 数据不足"，不填 0、不补数、不前向填充；**仓单报零是显式 0**，只说明注册仓单为零，不代表可交货货源为零，也不推出逼仓。
- **窗口纪律**：只有 `D-25..D-7` 有首警；`D-6..D`（含 D）只展示；不在 `[D-25,D]` 内的合约对不评估，也**不能当作安全**。D 只是对齐锚点，不是法定退出日或最后交易日。
- **复核不等于移仓**：H（低仓单提醒）与首警只是"该复核"的提示，不是自动移仓指令；移不移动、哪天动由人决定。历史模拟里"转仓 H"按 D-25 至 D-7 首警次日移仓、未报回到 B0(D-5)。
- **价格不等于逼仓**：50bp / 100bp 只是近减远结算月差相对 D-25 走阔的价格事实；价格变化不等于逼仓认定。
- **月差只做观察**：月差清单是观察项，未被验证为可盈利筛选（失败面见 `references/口径与边界.md`）。
- **样本不是新样本外**：104 个合约月（CU 70、M 17、RB 17；开发 68 + 原留出 36）两段历史都已反复看过，属于旧样本；原留出只作敏感性对照，不构成独立验证。
- **费用与风险**：历史数字是情景模拟（每腿每次 1bp 费滑假设、日盘开盘成交、每对初始名义 1/6、非复利、未入场记 0），不是真实费率与真实成交；同时展示机会与失败、误报与等待成本；不承诺收益。
- **数据来源**：只用本机 QuantStudio 已配置的 PandaData 国内数据（走本机 `127.0.0.1`，默认 `http://127.0.0.1:3097`），不访问外部接口、不读令牌，取不到就报缺口。
  `fetch.mjs` 默认用内置 HTTP 传输直连本机 `/api/pandaMcp/databaseFetch` 与 `/api/pandaMcp/databaseQuery`，**不再默认加载外部 `client.mjs`**。
  地址优先级 `QS_BASE_URL` / `QUANTSTUDIO_BASE_URL` > `config.json` 的 `baseUrl`（可选）> 缺省 `http://127.0.0.1:3097`，只接受 `http://127.0.0.1:<port>`；
  仍兼容显式 `QS_CLIENT_MJS` / `QUANTSTUDIO_CLIENT_MJS`。本包不附客户端与令牌，脚本不读令牌。

## 6. 交付要求

- 只打印本次真实产出、确实存在的文件；每个文件单独用单反引号给出**以 `output/` 开头的工作区相对路径**（就在本次 `$RUN` 的时间戳目录与任务子目录里），不打印不存在的文件，也不引用别处的样例或测试目录。
- 交代日期口径：实际用了哪一天、是否交易日、各数据源最后数据日期、有哪些缺口。
- 结论按"可见事实 → 提示 → 需要你决定的事"写，不写收益承诺、不写"必涨必跌"。

## 7. 包内文件

| 路径 | 用途 |
|---|---|
| `scripts/fetch.mjs` | 单日采数 + 标准合约配对 + 缺口记录（Node 22+，无外部依赖） |
| `scripts/scan.py` | 当日看板、重点复核与月差观察清单（读采集 JSON、自行取数或 `--replay` 离线回放） |
| `scripts/history.py` | 104 个合约月复盘、指定品种 / 交割月 / 合约查询、证据案例 |
| `data/monthly_labels.csv` | 104 个合约月的历史标签与模拟结果 |
| `data/daily_alert_history.csv` | D-25..D-5 逐日识别明细（2184 行） |
| `data/waiting_costs.csv` | 等待与提前移仓成本明细（58 个复核月 × 4 方案） |
| `data/portfolio_summary.csv` | 开发期与原留出汇总对照（B0 / C / C_H / H / UNS） |
| `data/cases_evidence.csv` | 案例证据（54 条，多来源，含缺失与对照说明） |
| `references/口径与边界.md` | 术语、时间锚点、阈值、结果与失败面、已知缺口 |
| `examples/multi-product/` | 固定历史样例：20261222 三品种同日看板（`input.json`、`request.md`、`expected/`） |
| `examples/cu-gap/` | 固定历史样例：20260923 CU2611 仓单缺报日（`input.json`、`request.md`、`expected/`） |
