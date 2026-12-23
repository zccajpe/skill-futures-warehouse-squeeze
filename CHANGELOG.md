# 变更记录

## v1.0.1 — 2026-12-23

包内版本 V1.0.1。规则、阈值与统计口径与 V1.0 完全一致，只补离线样例与在线采集的可移植性。

- 新增包内 `examples/multi-product`（20261222 三品种同日）与 `examples/cu-gap`（20260923 CU2611 仓单缺报日），各含 `input.json`、`request.md` 与 `expected/` 四份期望输出，都是固定历史样例的脱敏字段子集。
- `scripts/fetch.mjs` 改用 Node 内置 fetch 直连本机 `/api/pandaMcp/databaseFetch` 与 `/api/pandaMcp/databaseQuery`，不再默认加载外部 `client.mjs`。地址优先级 `QS_BASE_URL` / `QUANTSTUDIO_BASE_URL` > `config.json` 的 `baseUrl` > 缺省 `http://127.0.0.1:3097`，只接受 `http://127.0.0.1:<port>`，显式 `QS_CLIENT_MJS` 仍兼容。
- 采集报错改为固定安全提示，不回显输入地址原文，也不输出远端原始错误文本。
- `SKILL.md` 增加离线样例跑法（`--input` 优先，不需要联网、Node 或个人路径），`README.md` 更新下载链接、样例链接、依赖与客户端说明。
- `tests/smoke.py` 保留原四项，新增两组样例的离线复跑与逐文件比对。

不附客户端与令牌，也不升级本机已安装版本。样本边界与限制同 v1.0.0。

## v1.0.0 — 2026-12-23

首个公开版本。包内版本 V1.0 的 10 个文件原样收录，未改规则、未改数据、未调参。

- 附件 `skill-futures-warehouse-squeeze-v1.0.0.zip` 解压后只有一层 `skill-futures-warehouse-squeeze/`，含 `SKILL.md`、3 个脚本、5 张衍生表与 `references/口径与边界.md`。
- 仓库层新增 `README.md`、`CHANGELOG.md`、`.gitignore` 与 `tests/smoke.py`，都不进附件。
- 安装解压用 `python3 -B -m zipfile -e "$HOME/Downloads/skill-futures-warehouse-squeeze-v1.0.0.zip" quantskills-drafts/skill/`，部分 macOS 环境的 `unzip` 可能无法正确解压中文文件名，建议用上述 Python 命令。
- `tests/smoke.py` 只用 Python 3 标准库，在临时目录里跑全样本复盘、M2309 首警与仓单报零缺报、CU2611 在 20260923 的回放、SR1801 案例，可传入解压后的包根。

样本边界沿用 V1.0：三品种 104 个旧合约月，两段历史都已看过，不是新样本外。65 次首警含 2 次晚报，分类为及时 13、误报 50、漏报 3、真阴性 38。50bp 与 100bp 只是月差走阔的价格事实，不是逼仓认定。月差筛选两期方向不一致，只做观察。历史数字是每腿 1bp 的情景模拟，缺口不当 0。

限制沿用 V1.0：只覆盖 CU、M、RB 与 2021-03 至 2026-12，不外推。最新日扫描依赖本机已连接 PandaData 的 QuantStudio 与配套 headless 客户端，本包不附客户端与令牌。离线复盘与历史回放不需要 Node 与网络。
