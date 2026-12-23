# 商品期货交割压力与月差机会分析专家

[下载 v1.0.0 技能包](https://github.com/zccajpe/skill-futures-warehouse-squeeze/releases/download/v1.0.0/skill-futures-warehouse-squeeze-v1.0.0.zip) · [安装](#安装) · [自测](#仓库根自测与调用示例)

看铜、豆粕、螺纹钢最近一个交易日的交割压力线索，按固定规则给出近月空头复核提示与月差观察，并交代数据日期和缺口。包内版本 V1.0，对应本仓库 v1.0.0。只读研究，不下单、不接交易接口、不装定时监控，不认定逼仓，不承诺收益。

装好后直接这样问：

> 帮我看铜、豆粕、螺纹钢最新可用交易日的交割压力线索，哪些近月空头需要复核，哪些月差值得观察？

## 安装

在 QuantStudio 工作区根执行，也就是能看到 `quantskills-drafts/` 的那一层。

1. 下载上面的 Release 附件，然后在工作区根执行：

   ```sh
   mkdir -p quantskills-drafts/skill
   test ! -e quantskills-drafts/skill/skill-futures-warehouse-squeeze \
     && python3 -B -m zipfile -e "$HOME/Downloads/skill-futures-warehouse-squeeze-v1.0.0.zip" quantskills-drafts/skill/
   ```

   ZIP 里只有一层 `skill-futures-warehouse-squeeze/`，解开后 `SKILL.md` 就在 `quantskills-drafts/skill/skill-futures-warehouse-squeeze/SKILL.md`，这个目录名不要改。`test ! -e` 用来防止覆盖已存在的同名目录，已有目录请先改名或手工合并。手动解压也可以，用访达或 `ditto -x -k` 即可。部分 macOS 环境的 `unzip` 可能无法正确解压中文文件名，建议用上述 Python 命令。

2. 打开 技能 → 创作，整句粘贴：

   > 请按原样导入当前工作区的 `quantskills-drafts/skill/skill-futures-warehouse-squeeze`，这是完整技能包，请不要改动里面的文件。直接对 `quantskills-drafts/skill/skill-futures-warehouse-squeeze` 调用 `quantskills_asset_draft` 的 `prepare`，把确认卡给我看，我确认后你再生成。

3. 核对确认卡。确认卡上的技能名可能显示为 `skill-futures-warehouse-squeeze`，包内 `SKILL.md` 声明的 name 是 `futures-warehouse-squeeze`，两者是同一个包，核对后点 确认生成。之后在技能库里用 `futures-warehouse-squeeze` 查找。

以上是本版实测过的安装路径。

## 四种用法与依赖

| 用法 | 入口 | 依赖 |
|---|---|---|
| 最新交易日联合扫描，默认查上海当日 | `scan.py` 不带 `--input`，自动调 `fetch.mjs` | Python 3、Node 22+、本机已连接 PandaData 的 QuantStudio 与配套本地 headless 客户端 |
| 读已有采集 JSON 出看板 | `scan.py --input input.json` | 只要 Python 3 标准库 |
| 历史时点回放 | `scan.py --replay --date YYYYMMDD` | 只要 Python 3 标准库，离线 |
| 复盘、指定合约、证据案例 | `history.py` | 只要 Python 3 标准库，离线 |

- 最新日扫描用配套本地 headless 客户端，默认 `~/.local/share/quantstudio-headless/client.mjs`，同目录 `config.json` 只读 `baseUrl`，须为 `http://127.0.0.1:<port>`。换位置就设 `QS_CLIENT_MJS=/path/to/client.mjs`。本包不附客户端，也不附令牌，脚本不读令牌。
- 默认按上海当日查，休市日不会自动换成别的交易日，要看上一个交易日就显式传 `--date`。采集只看 D−25..D 内的合约对，首警只在 D−25..D−7 产生，历史逐日回放覆盖 D−25..D−5。
- 取不到数据就写缺报、未知、数据不足，不填 0，不补数。

## 安装后常用问法

- 现在是 D 几，离普通计划日 D−5 还有几天？
- 回放 20260923 的 CU2611，那天当时能提示什么？
- 把豆粕 M2309 单独复盘，首警哪一天，算晚报还是及时，移仓和等到 D−5 差多少？
- 查一下 SR1801 的案例证据来源与适用范围。

## 样本与统计口径

D 是交割月前最后一个交易日，H 是仓单报零，或仓单处于低位且近月持仓与仓单折手之比达到 10 的提醒。首警只在 D−25 至 D−7 产生。仅在持仓反超计划尚未触发、未到普通移仓日且日线资料足够时，才列入重点复核。

三品种 104 个旧合约月，CU 70、M 17、RB 17，2021-03 至 2026-12，开发 68 加原留出 36。及时指 H 次日执行日严格早于首次 100bp 日期，及时与漏报都按首次 100bp 判定，50bp 只作价格事实，不作绩效标签。65 次首警里含 2 次晚报，全样本分类为及时 13、误报 50、漏报 3、真阴性 38，首警中进入复核 58 个。两段历史都已反复看过，不是新样本外。50bp 与 100bp 只是结算月差走阔的价格事实，月差筛选两期方向不一致，只做观察。缺报不当 0，仓单报零不代表可交货货源为零。历史数字是每腿 1bp 的情景模拟，结论不外推到这三品种之外。

## 仓库根自测与调用示例

都在仓库根执行，输出写到已被 `.gitignore` 忽略的 `output/`，不要写进技能目录。

`node --check` 只验证需要联网采集的 `fetch.mjs`，纯离线使用可以不做。自测通过时应看到 `smoke ok: 4 checks passed`。

```sh
node --check skill-futures-warehouse-squeeze/scripts/fetch.mjs
python3 -B tests/smoke.py
python3 -B skill-futures-warehouse-squeeze/scripts/history.py --out output/ws-all
python3 -B skill-futures-warehouse-squeeze/scripts/history.py --contract M2309 --out output/ws-m2309
python3 -B skill-futures-warehouse-squeeze/scripts/scan.py --out output/ws-cu2611 --replay --date 20260923 --product CU --contract CU2611
python3 -B skill-futures-warehouse-squeeze/scripts/history.py --case SR1801 --out output/ws-case
```

`tests/smoke.py` 也可以指向解压出来的包根，用来核对下载到的附件：

```sh
python3 -B -m zipfile -e "$HOME/Downloads/skill-futures-warehouse-squeeze-v1.0.0.zip" output/unzipped
python3 -B tests/smoke.py output/unzipped/skill-futures-warehouse-squeeze
```

## 文档

- [SKILL.md](skill-futures-warehouse-squeeze/SKILL.md)
- [口径与边界](skill-futures-warehouse-squeeze/references/口径与边界.md)
- [变更记录](CHANGELOG.md)

---

历史研究与方法论参考，不构成任何投资建议、交易信号或获利保证。
