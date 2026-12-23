#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""商品期货交割压力与月差机会｜历史复盘入口（离线、只读包内 data/，只写 --out 目录）。

用法（在任意目录运行，路径相对本脚本）：
  python3 -B scripts/history.py                          # 默认全样本 104 个月
  python3 -B scripts/history.py --product M
  python3 -B scripts/history.py --contract M2309        # 也接受 M2309.DCE、RB_2110、CU2612
  python3 -B scripts/history.py --year 2025 --month 09 --period oos
  python3 -B scripts/history.py --case SR1801 --out ./case-out   # 仅案例事实与 案例.csv

输出：<out>/复盘.md 与 <out>/逐月.csv；--contract 另出 <out>/逐日_<tag>.csv；
--case 只出 <out>/案例.md 与 <out>/案例.csv（不混入 104 个月样本统计）。
数据均为历史衍生数据（3 品种、104 合约月），两段历史均已看过，不是新样本外；
仅研究参考，不构成投资建议。100bp 月差走阔不是逼仓。
"""
import argparse
import csv
import os
import re
import statistics
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PKG_DIR = os.path.dirname(SCRIPT_DIR)
DATA_DIR = os.path.join(PKG_DIR, "data")
DISCLAIMER = "本报告基于公开数据与规则化分析生成，仅供研究参考，不构成任何投资建议。"


def rd(name):
    p = os.path.join(DATA_DIR, name)
    with open(p, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def fv(x):
    return float(x) if x not in (None, "", "nan") else None


def mean(v):
    v = [x for x in v if x is not None]
    return sum(v) / len(v) if v else None


def median(v):
    v = [x for x in v if x is not None]
    return statistics.median(v) if v else None


def fm(x, d=2):
    return "—" if x is None else ("%." + str(d) + "f") % x


def fms(x, d=2):
    return "—" if x is None else ("%+." + str(d) + "f") % x


def ratio(num, den):
    return "不适用" if den == 0 else "%.1f%%（%d/%d）" % (100.0 * num / den, num, den)


def resolve_contract(arg, monthly, ap):
    """校验并解析完整合约代码：CU2612 / M2309.DCE / RB_2110（不接受 M230999）。"""
    raw = arg.strip().upper()
    m = re.fullmatch(r"([A-Z]{1,2})(\d{4})(?:\.([A-Z]{2,4}))?", raw)
    if m:
        v, ymd, suffix = m.groups()
    else:
        m = re.fullmatch(r"([A-Z]{1,2})_(\d{4})", raw)
        if not m:
            ap.error("--contract 须为完整合约代码，如 CU2612、M2309.DCE 或 RB_2110（字母 1–2 位 + 4 位年月，可加交易所后缀）；收到 %r" % arg)
        v, ymd, suffix = m.group(1), m.group(2), None
    mm = int(ymd[2:])
    if not 1 <= mm <= 12:
        ap.error("--contract 月份须在 01–12；收到 %r" % arg)
    tag = v + "_" + ymd
    root = v + ymd
    hits = [r for r in monthly if r["tag"] == tag and r["near"].upper().split(".")[0] == root]
    if not hits:
        ap.error("--contract %s 格式有效，但不在本包三品种 104 个合约月样本中（例：CU2612、M2309.DCE、RB_2110）" % arg)
    r = hits[0]
    if suffix and r["near"].upper().split(".")[1] != suffix:
        ap.error("--contract %s 的交易所后缀与样本记录 %s 不一致" % (arg, r["near"]))
    return r


def resolve_out(a, ap):
    out = a.out or os.path.join(os.getcwd(), "warehouse-squeeze-history")
    out = os.path.abspath(out)
    pkg_abs = os.path.abspath(PKG_DIR)
    if out == pkg_abs or out.startswith(pkg_abs + os.sep):
        ap.error("--out 不能指向技能包目录内（运行时不写包），请换一个目录。")
    os.makedirs(out, exist_ok=True)
    return out


def run_case(a, evid, out):
    """案例查询：只列事实、来源、限制与匹配案例 CSV，不使用 104 个月样本。"""
    raw = a.case.strip()
    q = raw.upper()
    if re.fullmatch(r"[A-Z]{1,3}", q):
        hits = [e for e in evid if e["variety"].upper() == q]
        how = "品种精确匹配 variety=%s（不会用 M 去匹配 JM）" % q
    else:
        hits = [e for e in evid if q in e["pair_id"].upper() or q in e["near"].upper() or q in e["far"].upper()
                or q in e["item_id"].upper()]
        how = "合约/案例片段匹配（pair_id / near / far / item_id 含 %s）" % q
    L = []
    A = L.append
    A("# 案例证据查询：%s" % raw)
    A("")
    A("- 查询方式：%s" % how)
    A("- 命中：**%d 条**；本结果只列案例事实、来源、限制和匹配案例 CSV，不使用 104 个合约月样本（不混入月差/预警统计）。" % len(hits))
    A("")
    if not hits:
        A("## 空组")
        A("")
        A("案例证据表中没有匹配「%s」的记录。" % raw)
        if re.fullmatch(r"[A-Z]{1,3}", q):
            A("- 品种按精确匹配；证据表含 SR、J、JM、AP、AO 等，不含 CU/M/RB 的案例。")
        A("")
    else:
        A("| 编号 | 合约对 | 组 | 品种 | 行为期 | 来源 | 强度 | 适用范围 | 事实摘要 |")
        A("|---|---|---|---|---|---|---|---|---|")
        for e in hits:
            A("| %s | %s | %s | %s | %s ~ %s | %s %s | %s | %s | %s |" % (
                e["item_id"], e["pair_id"], e["group"], e["variety"], e["behavior_start"] or "—", e["behavior_end"] or "—",
                e["source_org"], e["doc_no"], e["evidence_strength"], e["in_scope"], e["fact_summary"].replace("|", "/")))
        A("")
        A("**来源**")
        any_url = False
        for e in hits:
            if e["urls"]:
                any_url = True
                A("- %s：%s" % (e["item_id"], e["urls"]))
        if not any_url:
            A("- 原表未附链接，仅记文书机构与文号。")
        A("")
        A("**限制与注意**")
        for e in hits:
            if e["caveats"]:
                A("- %s：%s" % (e["item_id"], e["caveats"]))
            if e["missing_note"]:
                A("- %s 缺失说明：%s" % (e["item_id"], e["missing_note"]))
        outside = sorted(set(e["variety"] for e in hits) - set(("CU", "M", "RB")))
        if outside:
            A("- 命中品种（%s）不在本包三品种 CU/M/RB 样本内：**无逐日信号、无月差收益**；仅为监管文书事实与日期参照，日期体系与样本独立。" % "、".join(outside))
        if any(e["in_scope"] == "不适用" for e in hits):
            A("- 含「不适用」案例（如近月合约不存在），不能当作正常样本。")
        A("- U 组（证据未知）不代表「正常」；证据强度沿用 cases 原表，仅作事实记录，不构成交易判断。")
        A("")
    A("**匹配案例CSV**：同目录 `案例.csv`（原始 19 列字段，%d 行）。" % len(hits))
    A("")
    A(DISCLAIMER)
    with open(os.path.join(out, "案例.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")
    with open(os.path.join(out, "案例.csv"), "w", newline="", encoding="utf-8") as fh:
        cols = list(evid[0].keys())
        w = csv.DictWriter(fh, fieldnames=cols); w.writeheader(); w.writerows(hits)
    print("案例：%s 命中 %d 条；已写 %s" % (raw, len(hits), out))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="商品期货交割压力与月差机会｜历史复盘（离线）")
    ap.add_argument("--product", help="品种 CU / M / RB")
    ap.add_argument("--contract", help="完整合约代码，例如 M2309、M2309.DCE、CU2612、RB_2110")
    ap.add_argument("--year", help="近月交割年份，4 位，例如 2025")
    ap.add_argument("--month", help="近月交割月份，1–12，例如 09")
    ap.add_argument("--period", help="dev（开发）或 oos（原留出）")
    ap.add_argument("--case", help="查案例：品种代码精确匹配（SR、JM…）或合约片段（SR1801）")
    ap.add_argument("--out", help="输出目录（默认 ./warehouse-squeeze-history，须在包外）")
    a = ap.parse_args(argv)

    monthly = rd("monthly_labels.csv")
    daily = rd("daily_alert_history.csv")
    wait = rd("waiting_costs.csv")
    port = rd("portfolio_summary.csv")
    evid = rd("cases_evidence.csv")
    out = resolve_out(a, ap)

    if a.case:
        return run_case(a, evid, out)

    cond = []
    rows = list(monthly)
    if a.product:
        p = a.product.strip().upper()
        if p not in ("CU", "M", "RB"):
            ap.error("--product 只接受 CU / M / RB；收到 %r" % a.product)
        rows = [r for r in rows if r["variety"] == p]
        cond.append("品种=%s" % p)
    if a.contract:
        cr = resolve_contract(a.contract, monthly, ap)
        rows = [r for r in rows if r["tag"] == cr["tag"]]
        cond.append("合约=%s（%s）" % (cr["tag"], cr["near"]))
    if a.year:
        ys = str(a.year).strip()
        if not re.fullmatch(r"\d{4}", ys) or not 1900 <= int(ys) <= 2100:
            ap.error("--year 须为 4 位年份（如 2025）；收到 %r" % a.year)
        rows = [r for r in rows if r["delivery_year"] == ys]
        cond.append("交割年=%s" % ys)
    if a.month:
        ms = str(a.month).strip()
        if not re.fullmatch(r"\d{1,2}", ms) or not 1 <= int(ms) <= 12:
            ap.error("--month 须为 1–12（或 01–12）；收到 %r" % a.month)
        mm = "%02d" % int(ms)
        rows = [r for r in rows if r["delivery_month"] == mm]
        cond.append("交割月=%s" % mm)
    if a.period:
        per = a.period.strip().lower()
        if per in ("dev", "开发"):
            rows = [r for r in rows if r["period"] == "dev"]
            cond.append("分期=开发(dev)")
        elif per in ("oos", "原留出", "留出"):
            rows = [r for r in rows if r["period"] == "oos"]
            cond.append("分期=原留出(oos)")
        else:
            ap.error("--period 只接受 dev 或 oos")
    tags = set(r["tag"] for r in rows)
    sub_wait = [w for w in wait if w["tag"] in tags]
    sub_daily = [d for d in daily if d["tag"] in tags]

    L = []
    A = L.append
    A("# 商品期货交割压力与月差机会｜历史复盘")
    A("")
    A("- 过滤条件：%s" % ("；".join(cond) if cond else "无（全样本 104 个合约月，CU 70 / M 17 / RB 17）"))
    A("- 样本：**%d 个合约月**（开发 %d、原留出 %d）；品种：%s。" % (
        len(rows), sum(1 for r in rows if r["period"] == "dev"), sum(1 for r in rows if r["period"] == "oos"),
        "、".join("%s %d" % (v, sum(1 for r in rows if r["variety"] == v)) for v in ("CU", "M", "RB"))))
    A("- 数据为包内历史衍生数据（2021–2026 三品种），两段历史均已看过，**不是新样本外**；本工具不取新数据、不测信号、不调参。")
    A("")

    if not rows:
        A("## 空组")
        A("")
        A("所选条件下没有匹配的合约月（0 行）。不输出统计结论，请放宽条件后重试。")
        A("")
        A(DISCLAIMER)
        with open(os.path.join(out, "复盘.md"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(L) + "\n")
        with open(os.path.join(out, "逐月.csv"), "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(monthly[0].keys())); w.writeheader()
        print("空组：0 个合约月。已写", out)
        return 0

    NS = [0]

    def SEC(title):
        NS[0] += 1
        A("## %d %s" % (NS[0], title))

    # ---------- 1 预警命中/误报/漏报 ----------
    cat = {}
    for r in rows:
        cat[r["category"]] = cat.get(r["category"], 0) + 1
    timely = cat.get("及时", 0)
    late = cat.get("晚报", 0)
    missed_raw = cat.get("漏报(未报)", 0)
    miss = late + missed_raw
    fp = cat.get("误报", 0)
    tn = cat.get("TN", 0)
    warned = sum(1 for r in rows if r["H_sig"])
    review = sum(1 for r in rows if r["review"] == "1")
    cens = sum(1 for r in rows if r["left_censored"] == "1")
    exp_t = sum(fv(r["expected_timely"]) or 0.0 for r in rows)
    event = sum(1 for r in rows if r["event"] == "1")
    no_event = len(rows) - event
    SEC("交割压力预警（低仓单首警）命中 / 误报 / 漏报")
    A("")
    A("规则：仓单与持仓/仓单比值按 **t−1 日数据**（t−1 仓单），库存统计截至 **t−5 交易日**（实际滞后 7–21 个自然日）；**t 日收盘出信号，t+1 日盘开盘才可行动**（时滞假设，不是 t 日仓单当日已知）。首次触发 H 记「首警」。")
    A("")
    A("| 项目 | 数量 | 说明 |")
    A("|---|---:|---|")
    A("| 合约月 | %d | 筛选后样本 |" % len(rows))
    A("| 有首警 | %d | `H_sig` 非空 |" % warned)
    A("| 及时命中 | %d | H 次日执行日 `H_exec` 严格早于首次 100bp 日期 `first100` |" % timely)
    A("| 漏报（晚报计漏报） | %d | 晚报 %d（事件月但 H 次日不早于 first100）+ 未报 %d |" % (miss, late, missed_raw))
    A("| 误报 | %d | 有首警但该月无 100bp 事件 |" % fp)
    A("| 真阴性 TN | %d | 无首警且无 100bp 事件 |" % tn)
    A("| 100bp 月差事件月 | %d | 仅月差走阔，不等于逼仓 |" % event)
    A("| 首警中进入复核 | %d | 首警日复核清单 |" % review)
    A("| 左删失月 | %d | 行为起点早于窗口；只影响 C 基准可比性，不剔除出及时性统计 |" % cens)
    A("")
    A("| 指标 | 值 | 定义 |")
    A("|---|---|---|")
    A("| 准确率 | %s | (及时 + TN)/n |" % ratio(timely + tn, len(rows)))
    A("| 及时/报警 | %s | 及时/有首警 |" % ratio(timely, warned))
    A("| 误报/无事件 | %s | 误报/无 100bp 事件月 |" % ratio(fp, no_event))
    A("| 漏报/事件 | %s | 漏报（含晚报）/100bp 事件月 |" % ratio(miss, event))
    A("")
    if not cond:
        A("- 全样本置换基准：在每个「期别×品种×交割月份」内置换 H 次日时点（含空信号，触线日固定）得到的及时命中期望为 %s 笔，实际 %d 笔；它只是全样本对照，不是任何单月的及时概率，子组不适用。" % (fm(exp_t), timely))
    A("- 口径：事件为「D−25 结算月差起算的 100bp 走阔」，是价差事实，**不是逼仓确认**；时滞假设见文末「口径、时滞假设与局限」。")
    A("")

    # ---------- 2 固定窗口月差 ----------
    SEC("固定窗口月差（冻结基线：D−15 日盘开盘买近卖远，D−5 日盘开盘平仓，1bp 费滑）")
    A("")
    A("| 范围 | n | 净均值 bp | 净中位 bp | 正/负/平 | 去最大1笔均值 | 毛均 | 费均 | 3bp净均 |")
    A("|---|---:|---:|---:|---|---:|---:|---:|---:|")
    def nrow(label, ms):
        v = [fv(r["net_bp"]) for r in ms]
        p = sum(1 for x in v if x > 0); n_ = sum(1 for x in v if x < 0); f_ = len(v) - p - n_
        ex = mean(sorted(v)[:-1]) if len(v) > 1 else None
        A("| %s | %d | %s | %s | %d/%d/%d | %s | %s | %s | %s |" % (
            label, len(v), fm(mean(v)), fm(median(v)), p, n_, f_, fm(ex),
            fm(mean([fv(r["gross_bp"]) for r in ms])), fm(mean([fv(r["cost_bp"]) for r in ms])),
            fm(mean([fv(r["net_3bp"]) for r in ms]))))
    nrow("所选样本", rows)
    for per, lab in (("dev", "开发"), ("oos", "原留出")):
        sub = [r for r in rows if r["period"] == per]
        if sub:
            nrow(lab, sub)
    A("")
    A("- 价格用日盘开盘**模拟价**、无实际成交回执；费用为四笔各按对应腿模拟价计提 1bp =（开近+开远+平近+平远）/开近×1bp；金额=净bp/1e4×开近价×合约乘数（CU 5，M/RB 10）。")
    A("- 净收益为 bp/对；均值受极端合约月影响，须与中位数、正数笔数同看。")
    A("")

    # ---------- 3 空头换月少付 ----------
    def delta_stat(vals, label, note):
        vals = [v for v in vals if v is not None]
        p = sum(1 for x in vals if x > 0); n_ = sum(1 for x in vals if x < 0); f_ = len(vals) - p - n_
        ex = mean(sorted(vals)[:-1]) if len(vals) > 1 else None
        A("| %s | %d | %s | %s | %d / %d / %d | %s | %s | %s |" % (
            label, len(vals), fm(mean(vals)), fm(median(vals)), p, n_, f_, fm(ex), fm(min(vals) if vals else None), note))
    SEC("空头换月少付：相对 D−5（B0）与相对持仓反超（C）两个基准")
    A("")
    A("口径：W25 结算时持 1 手近月空头，原计划 B0=D−5 日盘开盘换月。少付 bp = 基准成本 − 候选成本，**正 = 比计划少付，负 = 多付**；每腿 1bp；分母为 D−25 近月结算价。**移仓 H** = D−25..−7 期间首个低仓单首警的次一交易日开盘换月（H_exec）；C = 远月持仓首次反超近月的次日开盘（最迟 B0）；C+H = 两者取更早。**月差 H（spread 筛选）是另一规则**：仅 D−16 当日 H=1 才在 D−15 开盘入场，两者不可混用。")
    A("")
    A("| 规则对基准 | n | 均值 bp | 中位 bp | 少付/多付/持平 | 去最大正贡献 | 最差 bp | 改期说明 |")
    A("|---|---:|---:|---:|---|---:|---:|---|")
    delta_stat([fv(r["delta_H_B0"]) for r in rows], "H−B0", "%d 月 H 真的提前" % sum(1 for r in rows if r["H_changed"] == "1"))
    ch_rows = [r for r in rows if r["valid_CH"] == "1"]
    delta_stat([fv(r["delta_CH_C"]) for r in ch_rows], "C+H−C（仅首日未反超可比月）", "%d 月真正提前" % sum(1 for r in ch_rows if r["CH_changed"] == "1"))
    A("")
    A("- 分母：H−B0 用所选样本 %d 个月；C+H−C 仅用首日未反超的 %d 个月（另 %d 个月左删失或首日远仓已领先，不可比）。左删失只影响 C 基准可比性，不影响及时性统计。" % (
        len(rows), len(ch_rows), len(rows) - len(ch_rows)))
    A("- 少付是平均意义上的，改期月里仍有相当部分多付；无首警或未提前的月，H_exec 退回 B0，差为 0。")
    A("")

    # ---------- 4 等待风险 ----------
    SEC("等待风险与提前成本（仅 main58 复核月；1/3/5 日等待与 C 基准）")
    A("")
    if not sub_wait:
        A("所选样本没有复核月等待明细（等待表只覆盖 main58：58 个「首警当日新增复核」合约月，不含 cal65 对照），本节省略。")
    else:
        A("口径：main58 主样本（58 个复核月，不含 cal65 对照）；决策时点 t 收盘，参照 e=t+1 日盘开盘立即移仓。等待到 1/3/5 个交易日后的开盘（期间 C 先到则在 C 换），或直接等到 C（事后评价基准，不用于当日选择）。成本差 x = K(等待后目标日) − K(e)：**正为等待多付（等贵了，wait_loss），负为提前成本（立即移仓相对等待的代价，early_cost）**；单位 bp。实际等待天数 = 目标日与 e 的交易日数，若被 C 提前截止则缩短。")
        A("")
        A("| 档 | n | 实际等待天数均值 | 提前截止月数 | 等待多付均值 | 等待多付中位 | 等待多付月数 | 提前成本均值 | 提前成本月数 | 沿途压力均值 | 压力≥50bp | 压力≥100bp |")
        A("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for arm, lab in (("1", "等 1 日"), ("3", "等 3 日"), ("5", "等 5 日"), ("C", "等到 C（基准）")):
            ws = [w for w in sub_wait if w["arm"] == arm]
            if not ws:
                continue
            wl = [fv(w["wait_loss_bp"]) or 0.0 for w in ws]
            ec = [fv(w["early_cost_bp"]) or 0.0 for w in ws]
            st = [fv(w["stress_max_bp"]) or 0.0 for w in ws]
            A("| %s | %d | %s | %d | %s | %s | %d | %s | %d | %s | %d | %d |" % (
                lab, len(ws), fm(mean([fv(w["actual_days"]) or 0 for w in ws]), 1),
                sum(1 for w in ws if w["cutoff"] == "1"), fm(mean(wl)), fm(median(wl)),
                sum(1 for x in wl if x > 0), fm(mean(ec)), sum(1 for x in ec if x > 0),
                fm(mean(st)), sum(1 for w in ws if w["stress_ge50"] == "1"),
                sum(1 for w in ws if w["stress_ge100"] == "1")))
        A("")
        A("- 等待多付均值 / 提前成本均值按全部所选月平均（未发生记 0）；「等待多付月数 / 提前成本月数」为实际发生笔数。提前截止 = 等待期内持仓反超 C 先到，实际在 C 换月，不越过原计划。")
        A("- 等待表只覆盖 main58 复核月：全样本 58 个，其中落入本次筛选 %d 个，不是全样本；压力值为等待期沿途最大不利变化。" % len(set(w["tag"] for w in sub_wait)))
    A("")

    # ---------- 5 旧基准全组合业绩 ----------
    SEC("旧基准全组合业绩与回撤（全样本，不是本次筛选子集的绩效）")
    A("")
    A("以下为既有全组合（104 合约月整体，1bp，模拟）的业绩，**不随 --product/--contract/--year 等子集变化，也不能当作子集绩效**；收益单位 bp 为每对名义口径，期末累计与回撤按初始名义每对 1/6、非复利，来自包内 `portfolio_summary.csv`。")
    A("")
    per_of = {m["tag"]: m["period"] for m in monthly}
    h16 = sorted({d["tag"] for d in daily if d["offset_D"] == "-16" and d["H"] == "1"})
    A("- 两种 H 规则不同：**移仓 H（roll）** = 首警次日开盘换月（时点提前，见第 3 节）；**月差 H（spread）** = 仅 D−16 当日 H=1 才在 D−15 开盘入场（时点不变，未入场记 0）。逐日表中 D−16 当日 H=1 共 %d 个月（开发 %d、原留出 %d），与 spread H 的模拟入场月数一致。" % (
        len(h16), sum(1 for t in h16 if per_of[t] == "dev"), sum(1 for t in h16 if per_of[t] == "oos")))
    A("")
    A("| 模块 | 规则 | 分期 | n月 | 已执行 | 净均 bp | 配对均差(月差对UNS、移仓对B0) | 对C均差 | 期末累计 bp | 最大回撤 bp |")
    A("|---|---|---|---:|---:|---:|---:|---:|---:|---:|")
    for mod, rule in (("spread", "UNS"), ("spread", "H"), ("roll", "B0"), ("roll", "H"), ("roll", "C"), ("roll", "C_H")):
        for per in ("dev", "oos"):
            r = next((x for x in port if x["module"] == mod and x["rule"] == rule and x["period"] == per and x["variety"] == "ALL"), None)
            if r is None:
                continue
            A("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
                "月差 spread" if mod == "spread" else "移仓 roll", rule, "开发" if per == "dev" else "原留出",
                r["n_months"], r["n_executed"], fm(fv(r["mean_net_bp"])), fm(fv(r["paired_mean_bp"])),
                fm(fv(r["pairedC_mean_bp"])), fm(fv(r["terminal_cum_bp"])), fm(fv(r["max_dd_bp"]))))
    A("")
    def pr(mod, rule, per, key="paired_mean_bp"):
        r = next((x for x in port if x["module"] == mod and x["rule"] == rule and x["period"] == per and x["variety"] == "ALL"), None)
        return fv(r[key]) if r else None
    sh_d, sh_o = pr("spread", "H", "dev"), pr("spread", "H", "oos")
    if sh_d is not None and sh_o is not None:
        A("- 月差 H 筛选相对全做（UNS）：开发 %s bp、原留出 %s bp，**两期方向相反**（去最大贡献后 %s / %s bp）；入场月数分别 %s / %s，样本少且两段历史已看过，不能据此定论。" % (
            fms(sh_d), fms(sh_o), fms(pr("spread", "H", "dev", "paired_exmax_bp")), fms(pr("spread", "H", "oos", "paired_exmax_bp")),
            next(x["n_executed"] for x in port if x["module"] == "spread" and x["rule"] == "H" and x["period"] == "dev"),
            next(x["n_executed"] for x in port if x["module"] == "spread" and x["rule"] == "H" and x["period"] == "oos")))
    rb0_d, rb0_o = pr("roll", "B0", "dev"), pr("roll", "B0", "oos")
    rh_d, rh_o = pr("roll", "H", "dev"), pr("roll", "H", "oos")
    if None not in (rb0_d, rb0_o, rh_d, rh_o):
        A("- 移仓 roll：B0 为基准（配对差 0）；H 对 B0 开发 %s、原留出 %s bp（正=少付）。**C 为持仓反超基准**（n=63/35，仅首日未反超月，自身对 C 差 0），C_H 对 C 用「对C均差」列（开发 %s、原留出 %s bp）。" % (
            fms(fv(next(x for x in port if x["module"] == "roll" and x["rule"] == "H" and x["period"] == "dev")["paired_mean_bp"])),
            fms(fv(next(x for x in port if x["module"] == "roll" and x["rule"] == "H" and x["period"] == "oos")["paired_mean_bp"])),
            fms(fv(next(x for x in port if x["module"] == "roll" and x["rule"] == "C_H" and x["period"] == "dev")["pairedC_mean_bp"])),
            fms(fv(next(x for x in port if x["module"] == "roll" and x["rule"] == "C_H" and x["period"] == "oos")["pairedC_mean_bp"]))))
    A("")

    # ---------- 6 合约复盘 ----------
    contract_tag = None
    if a.contract:
        r = rows[0] if rows else None
        if r is not None:
            contract_tag = r["tag"]
            has_h = bool(r["H_sig"])
            SEC("合约复盘：%s（%s → %s）" % (r["tag"], r["near"], r["far"]))
            A("")
            A("**当时可见信号与执行时点**（D = 交割月前最后交易日；仓单/比值为 t−1 日数据、库存截至 t−5 交易日；t 日收盘出信号，t＋1 日盘开盘执行）：")
            A("")
            A("| 项目 | 日期 | 说明 |")
            A("|---|---|---|")
            A("| W25（D−25） | %s | 观察窗口起点 |" % (r["W25"] or "—"))
            A("| 首警信号 H_sig | %s | %s |" % (r["H_sig"] or "无首警", "低仓单首警（收盘出信号）" if has_h else "窗口内未触发 H"))
            A("| 移仓 H 执行 | %s | %s |" % (
                r["H_exec"] or "—", "首警次日开盘换月（roll H）" if has_h else "无首警，退回原计划 B0（不是首警换仓）"))
            A("| 持仓反超 C 执行 | %s | 远月持仓首次超过近月的次日开盘（最迟 B0） |" % (r["C_exec"] or "—"))
            A("| C+H 执行 | %s | 两者取更早；无 H 时取 C |" % (r["CH_exec"] or "—"))
            A("| B0（D−5） | %s | 原计划换月日 |" % (r["B0"] or "—"))
            A("| B1（D−15） | %s | 另一基准日 |" % (r["B1"] or "—"))
            A("")
            A("- 月差 H 筛选是另一规则（仅 D−16 当日 H=1 才在 D−15 开盘入场），与本合约的移仓 H 不同；两种 H 的全组合业绩见上一节。")
            A("")
            A("**事后标签与结局**（以下均为事后判定，不能当作当时已知信号）：")
            A("")
            A("| 项目 | 值 |")
            A("|---|---|")
            A("| 事后类别 | %s |" % r["category"])
            A("| 及时（H 次日严格早于首次 100bp） | %s |" % ("是" if r["timely"] == "1" else "否"))
            A("| 100bp 事件与首次日期 | %s / %s |" % ("有" if r["event"] == "1" else "无", r["first100"] or "—"))
            A("| 进入复核 | %s |" % ("是" if r["review"] == "1" else "否"))
            A("| 左删失 | %s（仅影响 C 基准可比性） |" % ("是" if r["left_censored"] == "1" else "否"))
            A("| H−B0 少付 bp | %s |" % fm(fv(r["delta_H_B0"])))
            A("| C+H−C 少付 bp | %s |" % (fm(fv(r["delta_CH_C"])) if fv(r["delta_CH_C"]) is not None else "不适用（左删失或首日已反超）"))
            A("| 月差基线净（1bp） | %s bp（毛 %s，费 %s，3bp 净 %s），折元/对 %s |" % (
                fm(fv(r["net_bp"])), fm(fv(r["gross_bp"])), fm(fv(r["cost_bp"])), fm(fv(r["net_3bp"])), fm(fv(r["net_yuan_per_pair"]))))
            A("| 模拟入场/平仓价 | 近 %s→%s，远 %s→%s |" % (r["exec_near_px"], r["exit_near_px"], r["exec_far_px"], r["exit_far_px"]))
            A("")
            dd = sub_daily
            if dd:
                A("**完整 21 日窗口（D−25..D−5，共 %d 个交易日；按日只用当日及以前信息复现，非事后重算）：**" % len(dd))
                A("")
                A("| 日期 | D偏移 | H | H_unknown | I | L | R | 月差较W25 bp | 首警 | 首警日复核 | 价格状态 | 复核状态 |")
                A("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|")
                for d in dd:
                    hs = "未知" if d["H_unknown"] == "1" else d["H"]
                    A("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
                        d["date"], d["offset_D"], hs, d["H_unknown"], d["I"], d["L"], d["R"], d["rise_vs_W25_bp"] or "—",
                        "是" if d["first"] == "1" else "", "是" if d["review"] == "1" else "", d["价格状态"], d["复核状态"]))
                A("")
                A("- H=低仓单（t−1 仓单与 t−1 持仓/仓单比值，t 日收盘出信号）；H_unknown=1 表示缺报或历史不足，H 记「未知」（不是 0）；I=库存状态（库存统计截至 t−5 交易日）；L/R 为规则标志；月差较 W25 = 结算月差相对 D−25 的涨幅。首警后行不重复新报，D−6/−5 不产生首警。")
                A("")
            ww = sub_wait
            if ww:
                A("**等待与提前成本（该合约，main58 主样本）**：")
                A("")
                A("| 档 | e 日（立即移仓参照） | 目标日 | 实际等待天数 | 等待多付 bp | 提前成本 bp | 沿途压力 bp |")
                A("|---|---|---|---:|---:|---:|---:|")
                for w in ww:
                    A("| %s | %s | %s | %s | %s | %s | %s |" % (
                        "等到 C" if w["arm"] == "C" else "等 %s 日" % w["arm"], w["e_date"], w["target_date"], w["actual_days"],
                        fm(fv(w["wait_loss_bp"])), fm(fv(w["early_cost_bp"])), fm(fv(w["stress_max_bp"]))))
                A("")
                A("- 等待多付 = K(晚) − K(e) 的正部（正=等贵了）；提前成本 = 其负部的绝对值（立即移仓的代价）。")
                A("")

    # ---------- 8 口径与局限 ----------
    SEC("口径、时滞假设与局限")
    A("")
    A("- 时点：仓单与持仓/仓单比值按 t−1 日数据，库存统计截至 t−5 交易日（滞后 7–21 自然日），现货同日；t 日收盘出信号，最早 t+1 日盘开盘动作；均为假设，未验证真实发布时点，绝不表示 t 日仓单当日已知。")
    A("- 价格：日盘开盘模拟价，无实际成交回执；未计冲击成本与滑点差异，费用按每腿每次 1bp 情景。")
    A("- 样本：仅 CU/M/RB 三品种、104 个合约月（开发 68 + 原留出 36），两段历史均已看过，**不是新样本外**；不能外推为全市场规律。")
    A("- 100bp 是结算月差走阔事件，**不是逼仓确认**；期货仓单、库存与虚实盘比数据有口径与日期差异，证据未知不作真阴性。")
    A("- 少付、等待与月差收益均为历史模拟描述，不代表未来；不构成任何投资或交易建议。")
    A("")
    A(DISCLAIMER)

    with open(os.path.join(out, "复盘.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")
    with open(os.path.join(out, "逐月.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(monthly[0].keys())); w.writeheader(); w.writerows(rows)
    if contract_tag:
        with open(os.path.join(out, "逐日_%s.csv" % contract_tag), "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(daily[0].keys())); w.writeheader(); w.writerows(sub_daily)
    print("已写：%s（%d 合约月；及时 %d / 误报 %d / 漏报 %d / TN %d；净均 %s bp）" % (
        out, len(rows), timely, fp, miss, tn, fm(mean([fv(r["net_bp"]) for r in rows]))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
