#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""商品期货交割压力与月差扫描看板（离线，python3 -B，标准库）。
用法:
  python3 -B scripts/scan.py --out DIR [--input input.json | --replay --date YYYYMMDD]
      [--date YYYYMMDD] [--product CU,RB,M] [--contract M2701]
  无 --input/--replay 时调用同目录 fetch.mjs 取最新（node），结果写入 OUT/auto_input_*.json。
输出: 看板.md, 看板.csv, 重点复核清单.csv, 月差观察清单.csv。仅研究参考，不构成投资建议；
100bp 仅为结算月差走阔，不是逼仓；时滞/发布时点为假设。
"""
import argparse, csv, json, os, re, subprocess, sys, time

SD = os.path.dirname(os.path.abspath(__file__))
DD = os.path.join(os.path.dirname(SD), "data")
PKG = os.path.dirname(SD)


def rd(n):
    with open(os.path.join(DD, n), newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def fv(x):
    try:
        return None if x in (None, "", "None") else float(x)
    except Exception:
        return None


def fm(x, d=2):
    return "—" if x is None else ("%." + str(d) + "f") % x


def pct25(vals):
    s = sorted(vals); n = len(s)
    if n == 0:
        return None
    p = (n - 1) * 0.25; lo = int(p); hi = min(lo + 1, n - 1)
    return s[lo] + (s[hi] - s[lo]) * (p - lo)


def mean(v):
    v = [x for x in v if x is not None]
    return sum(v) / len(v) if v else None


def med(v):
    v = sorted(x for x in v if x is not None)
    if not v: return None
    n = len(v)
    return v[n // 2] if n % 2 else 0.5 * (v[n // 2 - 1] + v[n // 2])


def normc(c):
    c = c.strip().upper()
    m = re.fullmatch(r"([A-Z]{1,2})(\d{4})(?:\.([A-Z]{2,4}))?", c)
    if m: return m.group(1) + m.group(2), m.group(1) + "_" + m.group(2)
    m = re.fullmatch(r"([A-Z]{1,2})_(\d{4})", c)
    if m: return m.group(1) + m.group(2), m.group(1) + "_" + m.group(2)
    return None, None


def prodl(s):
    if not s: return None
    out = [x.strip().upper() for x in re.split(r"[,\s]+", s) if x.strip()]
    for x in out:
        if x not in ("CU", "RB", "M"):
            raise SystemExit("--product 仅支持 CU/M/RB: %r" % x)
    return out


def exp_suffix(root):
    return "DCE" if re.match(r"[A-Z]+", root).group(0) == "M" else "SHF"


def wr_csv(path, cols, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore"); w.writeheader(); w.writerows(rows)


# ---------------- 历史对照（只读包内历史） ----------------
def load_hist():
    mon = rd("monthly_labels.csv"); dl = rd("daily_alert_history.csv"); wt = rd("waiting_costs.csv")
    ml = {r["tag"]: r for r in mon}; hd = {}
    for r in dl:
        hd.setdefault(r["tag"], {})[r["offset_D"]] = r
    return mon, ml, hd, wt


def hist_compare(mon, hd, wt, variety, dmonth, offset, qdate, tag, cur_rise, cur_ns, cur_ns25):
    if offset is None or offset < -25 or offset > -5:
        return None
    s = [m for m in mon if m["variety"] == variety and m["delivery_month"] == dmonth and m["B0"] and m["B0"] < qdate and m["tag"] != tag]
    s.sort(key=lambda r: r["tag"])
    rise = []; ns = []; nsd = []
    for m in s:
        d = hd.get(m["tag"], {}); r = d.get(str(offset))
        if r:
            if fv(r.get("rise_vs_W25_bp")) is not None: rise.append(fv(r.get("rise_vs_W25_bp")))
            x = fv(r.get("near_share"))
            if x is not None:
                ns.append(x); w = d.get("-25")
                if w and fv(w.get("near_share")) is not None: nsd.append(x - fv(w.get("near_share")))
    net = [fv(m["net_bp"]) for m in s if fv(m["net_bp"]) is not None]
    dh = [fv(m["delta_H_B0"]) for m in s if fv(m["delta_H_B0"]) is not None]
    dch = [fv(m["delta_CH_C"]) for m in s if fv(m["delta_CH_C"]) is not None]
    arms = {}
    for arm in ("1", "3", "5", "C"):
        ws = [w for w in wt if w["tag"] in {m["tag"] for m in s} and w["arm"] == arm]
        if ws:
            arms[arm] = {"n": len(ws), "wl": mean([fv(w["wait_loss_bp"]) for w in ws]), "ec": mean([fv(w["early_cost_bp"]) for w in ws]),
                         "days": mean([fv(w["actual_days"]) for w in ws])}
    return {"tags": [m["tag"] for m in s], "n": len(s), "rise": rise, "ns": ns, "nsd": nsd, "net": net, "dh": dh, "dch": dch,
            "arms": arms, "cur_rise": cur_rise, "cur_ns": cur_ns, "cur_ns25": cur_ns25, "offset": offset}


ROLL_COLS = ["模式", "查询日", "品种", "近月", "远月", "交割年月", "D", "D−5普通计划日", "W25(D−25)", "交易日", "当前偏移", "阶段",
             "当日H", "H说明", "u日期", "u仓单", "仓单状态", "60日P25", "自算比值", "官方比值", "官方比值日期",
             "当日结算价差S", "W25价差S", "已走阔bp", "价格状态", "首次100bp日", "最高走阔bp",
             "首警日", "首警偏移", "首警今日新增", "复核状态", "首日远仓领先", "持仓反超日", "C执行日",
             "近月持仓占比", "W25近月占比", "库存状态", "库存日期", "库存数值", "库存变化", "跨期API值", "接口核对", "资料/缺口说明"]
REV_COLS = ["查询日", "品种", "近月", "远月", "D−5普通计划日", "当前偏移", "首警日", "首警偏移", "今日新增", "复核状态",
            "复核方向", "u日期", "u仓单", "仓单状态", "自算比值", "官方比值", "已走阔bp", "价格状态", "持仓反超日", "C执行日",
            "首日远仓领先", "库存日期", "库存数值", "库存变化", "跨期API值", "接口核对", "资料/缺口说明"]
OBS_COLS = ["查询日", "品种", "近月", "远月", "D−5普通计划日", "当前偏移", "当日结算价差S", "W25价差S", "已走阔bp", "最高走阔bp",
            "价格状态", "首次100bp日", "100bp事件", "近月持仓占比", "W25近月占比", "库存日期", "库存数值", "库存变化", "跨期API值", "接口核对",
            "观察提示", "资料/缺口说明"]
REV_DIR = "人工核对：近月仓单低位/零与自算比值、官方比值；近远月持仓是否反超；结算月差是否达/曾达100bp；按既定规则决定是否提前复核（不自动交易）"


def phase_of(off):
    if off is None: return "不适用（偏移未知）"
    if off > -5: return "已过 D−5 计划日（仅展示）"
    if off >= -6: return "仅展示（D−6..D−5，不新增首警）"
    if off >= -25: return "首警观察窗（D−25..D−7）"
    return "太早（未入 D−25 窗口，不适用）"


def mk(rec, **kw):
    rec.update(kw); return rec


def write_out(out, recs, rev, obs, md_head, md_hist, mode, qdate):
    wr_csv(os.path.join(out, "看板.csv"), ROLL_COLS, [r for r in recs])
    wr_csv(os.path.join(out, "重点复核清单.csv"), REV_COLS, rev)
    wr_csv(os.path.join(out, "月差观察清单.csv"), OBS_COLS, obs)
    L = []; A = L.append
    A("# 商品期货交割压力与月差扫描看板（%s）" % mode)
    A("")
    A("- 查询日（as_of）：**%s**；本看板只用该日及以前可得的信息；不含未来绩效与事后标签。" % qdate)
    A("- 时点假设：仓单与持仓/仓单比值用 u = t 前一交易日；库存统计日 ≤ t−5 交易日（周频，不按日判缺）；t 日收盘出信号，最早 t+1 日盘开盘动作；发布时点为假设，未证实。")
    A("- 价格：近月结算 − 远月结算；100bp = 相对 D−25 近月结算价归一的月差走阔，**只是价格事实，不是逼仓确认**。仅研究参考，不构成交易建议。")
    A("")
    L.extend(md_head)
    A("")
    latest = {}
    for r in recs:
        latest[(r.get("品种"), r.get("近月"))] = r
    if latest:
        A("## 当日状态（各合约最新一行；含库存与跨期接口核对）")
        A("")
        A("| 品种/近月 | 交易日 | 偏移 | 阶段 | 当日H | u日期/u仓单 | 比值(自算/官方) | S | 已走阔bp | 价格状态 | 首警日/复核 | 持仓反超/C执行 | 库存日期/数值/变化 | 跨期API值/接口核对 |")
        A("|---|---|---:|---|---|---|---|---:|---:|---|---|---|---|---|")
        for r in latest.values():
            A("| %s/%s | %s | %s | %s | %s | %s / %s | %s / %s | %s | %s | %s | %s / %s | %s / %s | %s / %s / %s | %s / %s |" % (
                r.get("品种", ""), r.get("近月", ""), r.get("交易日", ""), r.get("当前偏移", ""), r.get("阶段", ""), r.get("当日H", ""),
                r.get("u日期", ""), r.get("u仓单", ""), r.get("自算比值", ""), r.get("官方比值", ""), r.get("当日结算价差S", ""),
                r.get("已走阔bp", ""), r.get("价格状态", ""), r.get("首警日", ""), (r.get("复核状态", "") or "").replace("|", "/"),
                r.get("持仓反超日", ""), r.get("C执行日", ""), r.get("库存日期", "—"), r.get("库存数值", "—"), r.get("库存变化", "—"),
                r.get("跨期API值", "—"), (r.get("接口核对", "—") or "").replace("|", "/")))
        A("")
    A("## 滚动复核（D−25..min(T,D−5)）")
    A("")
    if recs:
        A("| 交易日 | 偏移 | 品种/近月 | 当日H | u日期 | u仓单 | 自算/官方比值 | S | 已走阔bp | 价格状态 | 复核/首警 | 说明 |")
        A("|---|---:|---|---:|---|---:|---|---:|---:|---|---|---|")
        for r in recs:
            h = "未知" if str(r["当日H"]) == "未知" else r["当日H"]
            ratio = "%s / %s" % (r["自算比值"], r["官方比值"])
            A("| %s | %s | %s/%s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
                r["交易日"], r["当前偏移"], r["品种"], r["近月"], h, r["u日期"], r["u仓单"], ratio,
                fm(fv(r["当日结算价差S"]), 1), fm(fv(r["已走阔bp"])), r["价格状态"], r["复核状态"],
                (r["资料/缺口说明"] or "").replace("|", "/")))
    else:
        A("无有效数据（原因见上）。")
    A("")
    A("## 重点复核清单")
    A("")
    if rev:
        A("| 查询日 | 品种/近月 | 偏移 | 首警日 | 今日新增 | 复核状态 | u仓单 | 比值(自算/官方) | 已走阔bp | 价格状态 |")
        A("|---|---|---:|---|---|---|---:|---|---:|---|")
        for r in rev:
            A("| %s | %s/%s | %s | %s | %s | %s | %s | %s / %s | %s | %s |" % (
                r["查询日"], r["品种"], r["近月"], r["当前偏移"], r["首警日"], r["今日新增"], r["复核状态"],
                r["u仓单"], r["自算比值"], r["官方比值"], r["已走阔bp"], r["价格状态"]))
    else:
        A("无：当前筛选下没有需要首次人工复核的合约（空清单仍保留 CSV 表头）。")
    A("")
    A("## 月差观察清单")
    A("")
    if obs:
        A("| 查询日 | 品种/近月 | 偏移 | S | 已走阔bp | 最高走阔bp | 价格状态 | 首次100bp | 观察提示 |")
        A("|---|---|---:|---:|---:|---:|---|---|---|")
        for r in obs:
            A("| %s | %s/%s | %s | %s | %s | %s | %s | %s | %s |" % (
                r["查询日"], r["品种"], r["近月"], r["当前偏移"], r["当日结算价差S"], r["已走阔bp"], r["最高走阔bp"],
                r["价格状态"], r["首次100bp日"], r["观察提示"]))
    else:
        A("无：当前筛选下没有可评估的合约对（空清单仍保留 CSV 表头）。")
    A("")
    L.extend(md_hist)
    A("## 口径、证据与限制")
    A("")
    A("- 首警：D−25..−7 交易日首次 H=1（t−1 仓单低位且同日近月持仓/仓单折手≥10；显式报零直接 H 且不除；缺报保持缺失、写未知，不当 0）；首日远仓已领先记不可比，已反超记计划已触发，否则首次要求人工复核；后续不重复新报。")
    A("- 缺失或历史不足显式写「资料不足/未知」，不伪造首次、计划或安全；缺报翌日仍可保留之前首警。")
    A("- 历史对照只用包内 3 品种 2021–2026 已看过的历史（同品种、同交割月、早于查询日已结束、排除当前合约），样本少、非新样本外、不代表全市场；固定日历月差与移仓/等待均为模拟价、每腿 1bp、无冲击成本。")
    A("- 100bp 仅为结算月差走阔，不是逼仓；不给出虚构概率、不自动交易、不承诺获利。")
    A("")
    A("本报告基于公开数据与规则化分析生成，仅供研究参考，不构成任何投资建议。")
    with open(os.path.join(out, "看板.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")


# ---------------- 输入数据（live） ----------------
def scan_live(doc, products, contract, out, mode):
    as_of = doc["as_of"]["date"]; cal = doc["calendar"]["trading_days"]; ix = {d: i for i, d in enumerate(cal)}
    mon, ml, hd, wt = load_hist()
    recs = []; rev = []; obs = []; hist_md = ["## 历史对照（同品种、同交割月、早于查询日已结束；排除当前合约）", ""]
    gaps = doc.get("gaps", [])
    # 数据时点与缺口
    heads = []
    src = doc.get("source_summary", {})
    heads.append("## 数据时点与缺口")
    heads.append("")
    heads.append("| 项目 | 状态/最后日期 | 说明 |")
    heads.append("|---|---|---|")
    for k, lab in (("get_future_warehouse_receipt", "仓单"), ("get_future_inventory", "库存"), ("get_future_daily", "日线"),
                   ("get_future_virtual_ratio", "官方虚实比"), ("get_future_calendar_arbitrage", "跨期接口")):
        s = src.get(k)
        if s:
            heads.append("| %s | %s 行；%s ~ %s；失败 %s | %s |" % (lab, s.get("rows"), s.get("first_date"), s.get("last_date"),
                                                                s.get("failed_calls"), "见 gaps" if s.get("errors") else "ok"))
    for g in gaps[:12]:
        heads.append("| 缺口 | %s | %s %s |" % (g.get("code"), g.get("scope", ""), (g.get("detail") or "").replace("|", "/")[:120]))
    heads.append("")
    heads.append("- 说明：库存为周频，不按日判缺；as_of 当日仓单缺报不等于 u=t−1 缺报，逐日按 u 判定。")
    heads.append("")
    # 合约对与窗口
    heads.append("## 合约对与窗口")
    heads.append("")
    heads.append("| 品种 | 近月 | 远月 | 交割年月 | D | D−5（普通计划） | W25（D−25） | 当前偏移 | 阶段 |")
    heads.append("|---|---|---|---|---|---|---|---:|---|")
    states = []
    for prod in products:
        v = doc["products"].get(prod)
        if not v:
            states.append((prod, None, "input 中无该品种数据")); continue
        pairs = v.get("pairs", [])
        if not pairs:
            reason = v.get("uncovered_reason") or "无合约对"
            detail = v.get("uncovered_detail") or ""
            heads.append("| %s | — | — | — | — | — | — | — | 不适用（无合约对）：%s；%s |" % (prod, reason, detail))
            states.append((prod, None, "无合约对：%s %s" % (reason, detail)))
            continue
        for p in pairs:
            root, tag = normc(p["near"])
            if contract and (root != contract[0] or p["near"].upper().split(".")[-1] != exp_suffix(root)):
                continue
            off = p.get("offset_td"); D = p.get("D"); W25 = p.get("W25")
            B0 = None
            if off is not None and as_of in ix:
                bi = ix[as_of] + (-5 - off)
                if 0 <= bi < len(cal): B0 = cal[bi]
            heads.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
                prod, p["near"], p["far"], p.get("delivery", ""), D or "—（D 未定）", B0 or "—", W25 or "—", off if off is not None else "—", phase_of(off)))
            states.append((prod, p, None))
    heads.append("")
    # 逐对计算
    for prod, p, err in states:
        if err:
            rec = mk({c: "" for c in ROLL_COLS}, 模式=mode, 查询日=as_of, 品种=prod, **{"资料/缺口说明": err})
            rec["当日H"] = "—"; rec["阶段"] = "不适用"; rec["价格状态"] = "不适用"; recs.append(rec)
            ob = {c: "" for c in OBS_COLS}; ob.update({"查询日": as_of, "品种": prod, "价格状态": "不适用", "观察提示": "不适用：" + err,
                                                        "资料/缺口说明": err}); obs.append(ob)
            continue
        v = doc["products"][prod]; near, far = p["near"], p["far"]
        root, tag = normc(near); dmonth = (p.get("delivery") or "")[5:7]
        off0 = p.get("offset_td"); D = p.get("D"); W25 = p.get("W25")
        wr_map = {}
        for r in v["warehouse_receipt"]["rows"]:
            wr_map[r["date"]] = fv(r.get("wr_lot_quantity"))
        inv_rows = sorted([(r["date"], fv(r.get("inventory_qty"))) for r in v["inventory"]["rows"] if r.get("inventory_qty") is not None])
        vr_map = {r["date"]: fv(r.get("ratio")) for r in p["virtual_ratio"]["rows"]}
        daily = {}
        for r in p["daily"]["rows"]:
            daily.setdefault(r["date"], {})[r["symbol"]] = r
        def dd(date, sym): return daily.get(date, {}).get(sym, {})
        def S_of(date):
            a = fv(dd(date, near).get("settlement")); b = fv(dd(date, far).get("settlement"))
            return None if a is None or b is None else a - b
        def oi_of(date, sym): return fv(dd(date, sym).get("open_interest"))
        wi = ix.get(W25); ai = ix.get(as_of)
        if wi is None or ai is None or off0 is None:
            rec = mk({c: "" for c in ROLL_COLS}, 模式=mode, 查询日=as_of, 品种=prod, 近月=near, 远月=far, 交割年月=p.get("delivery", ""),
                     D=D or "—", W25=W25 or "—", 当日H="—", 阶段="不适用（日历或 W25 缺失）", **{"资料/缺口说明": "资源不足：W25/交易日历缺失，不伪造"})
            recs.append(rec); continue
        b0i = ai + (-5 - off0); B0 = cal[b0i] if 0 <= b0i < len(cal) else None
        end = min(as_of, B0) if B0 else as_of
        ei = ix.get(end)
        eval_days = cal[wi:ei + 1] if ei is not None and ei >= wi else []
        Sw25 = S_of(W25); nsw25 = None
        a25, b25 = oi_of(W25, near), oi_of(W25, far)
        if a25 is not None and b25 is not None and a25 + b25 > 0: nsw25 = a25 / (a25 + b25)
        left_cens = None
        if a25 is not None and b25 is not None: left_cens = bool(b25 > a25)
        first_alert = None; first_off = None; first_review = 0; first_status = ""
        cross_day = None; first100 = None; maxrise = None; path_bad = []
        pair_recs = []
        for t in eval_days:
            ti = ix.get(t); off = off0 - (ai - ti) if ti is not None else None
            u = cal[ti - 1] if ti is not None and ti > 0 else None
            wu = wr_map.get(u) if u in wr_map else None
            if u is not None and u not in wr_map:
                wrstate = "缺报"
            elif wu is None:
                wrstate = "缺报" if u is not None else "无u"
            elif wu == 0:
                wrstate = "报零"
            else:
                wrstate = "正数"
            p25 = None; nwin = 0
            if ti is not None:
                d60 = cal[max(0, ti - 61):ti - 1]
                vals = [wr_map[x] for x in d60 if x in wr_map and wr_map[x] is not None]
                nwin = len(vals)
                if nwin >= 20: p25 = pct25(vals)
            oi_u = oi_of(u, near) if u else None
            selfr = (oi_u / wu) if (oi_u is not None and wu not in (None, 0)) else None
            apir = vr_map.get(u) if u else None
            if u is None: H = "unknown"; hnote = "无前一交易日"
            elif u not in wr_map or wu is None: H = "unknown"; hnote = "u 缺报：H 未知（不当作 0）"
            elif wu == 0: H = 1; hnote = "u 报零：显式 0 直接 H=1，不除"
            elif nwin < 20 or p25 is None: H = "unknown"; hnote = "历史不足（有效 %d<20）：H 未知" % nwin
            elif selfr is None: H = "unknown"; hnote = "u 近月持仓缺失：自算比值不可得，H 未知"
            else:
                low = wu <= p25; ratio_ok = selfr >= 10
                H = 1 if (low and ratio_ok) else 0
                hnote = "仓单%sP25 且 自算比值%s10" % ("≤" if low else ">", "≥" if ratio_ok else "<")
            S = S_of(t); rise = None
            if S is not None and Sw25 is not None and fv(dd(W25, near).get("settlement")):
                rise = (S - Sw25) / fv(dd(W25, near).get("settlement")) * 1e4
            if S is None or oi_of(t, near) is None or oi_of(t, far) is None:
                path_bad.append(t)
            if rise is not None:
                maxrise = rise if maxrise is None else max(maxrise, rise)
                if first100 is None and rise >= 100: first100 = t
            if rise is None: pstate = "资料不足"
            elif first100 is None and path_bad: pstate = "路径不全"
            elif first100 is None: pstate = "未触"
            elif rise >= 100: pstate = "已达"
            else: pstate = "曾达后回落"
            n_t, f_t = oi_of(t, near), oi_of(t, far)
            ns = n_t / (n_t + f_t) if (n_t is not None and f_t is not None and n_t + f_t > 0) else None
            if left_cens is not True and n_t is not None and f_t is not None and f_t > n_t and cross_day is None:
                cross_day = t
            cexec = None
            if cross_day is not None and cross_day in ix:
                ci = ix[cross_day] + 1
                cexec = cal[ci] if ci < len(cal) else None
                if cexec and B0 and cexec > B0: cexec = B0
            lo = (off is not None and -25 <= off <= -7)
            first_today = False
            if first_alert is None and H == 1 and lo:
                first_alert = t; first_off = off; first_today = True
                if left_cens is True:
                    first_status = "首警当日不可比（首日远仓已领先 left_censored）"; first_review = 0
                elif left_cens is None:
                    first_status = "首日持仓数据不足，无法判定可比性（不确认 review=1，不列入重点复核）"; first_review = 0
                elif cross_day is not None and cross_day <= t:
                    first_status = "首警当日持仓计划已触发（含同日），不新增复核"; first_review = 0
                else:
                    first_status = "首警当日新增复核 review=1"; first_review = 1
            if first_alert is None:
                if path_bad:
                    rtxt = "资料不全：评估路径缺日线/持仓（%s），不判定安全或未首警" % "、".join(path_bad)
                elif H == "unknown":
                    rtxt = "资料不足：当日 H 未知，不判定安全（D−25..−7 尚未出现可确认 H=1）"
                elif off is not None and off >= -6:
                    rtxt = "仅展示：D−6..−5 不产生首警"
                else:
                    rtxt = "未首警（D−25..−7 尚未出现 H=1）"
                    if any((rr["当日H"] == "未知") for rr in pair_recs) and H != "unknown":
                        rtxt = "未首警；但此前有 u 缺报/历史不足日（H 未知），不等于安全"
            elif first_today:
                rtxt = first_status
            else:
                if path_bad:
                    rel = "路径不全（缺日线/持仓：%s），无法确认是否仍在计划前" % "、".join(path_bad)
                elif cross_day is not None and cexec:
                    cpart = ("已过 C（%s）" % cexec) if t > cexec else ("今日为 C（%s）" % cexec if t == cexec else "C（%s）未到" % cexec)
                    bpart = ("B0（%s）未到" % B0) if (B0 and t < B0) else (("今日为 B0（%s）" % B0) if (B0 and t == B0) else (("已过 B0（%s）" % B0) if B0 else ""))
                    rel = cpart + ("；" + bpart if bpart else "")
                elif B0:
                    rel = ("仍在计划前（B0=%s 未到）" % B0) if t < B0 else ("今日为 B0（%s）" % B0 if t == B0 else "已过 B0（%s）" % B0)
                else:
                    rel = "计划日未知"
                rtxt = "首警后（%s 已首警），不重复新报；%s" % (first_alert, rel)
                if cross_day is not None and t >= cross_day:
                    rtxt += "；持仓已反超（%s），计划已触发，不列入重点复核" % cross_day
                if H == "unknown": rtxt += "；当日 u 缺报/不足，H 未知"
            # I 库存（统计日 ≤ t−5 交易日，周频不按日判缺）
            invtxt = "未知（不足两期或最新距 t>20 交易日）"; inv_date = inv_val = inv_chg = "—"
            if ti is not None and ti >= 5:
                cut = cal[ti - 5]
                ps = [x for x in inv_rows if x[0] <= cut]
                if len(ps) >= 2:
                    (d0, q0), (d1, q1) = ps[-2], ps[-1]
                    age = ti - ix.get(d1, ti)
                    if age <= 20 and q0 is not None and q1 is not None:
                        inv_date = d1; inv_val = fm(q1, 2)
                        inv_chg = "%s（前值 %s；%s→%s）" % ("下降" if q1 < q0 else "未降", fm(q0, 2), fm(q0, 2), fm(q1, 2))
                        invtxt = "%s（%s→%s，统计日 %s）" % ("下降 I=1" if q1 < q0 else "未降 I=0", fm(q0, 2), fm(q1, 2), d1)
            gapnote = ""
            if H == "unknown": gapnote = "u=%s 仓单缺报/不足 → H 未知，不当作 0" % (u or "—")
            if path_bad:
                gapnote = (gapnote + "；" if gapnote else "") + "路径不全：缺日线结算/持仓（%s）" % "、".join(path_bad)
            ca = p.get("calendar_arbitrage") or {}; cc = ca.get("cross_check") or {}
            if t == as_of and ca.get("value") is not None:
                xa_val = fm(fv(ca.get("value")), 1)
                tol = fv(cc.get("tolerance")) or 0.011
                if S is None:
                    xa_chk = "不可用（当日缺日线结算价，无法核对）"
                else:
                    dif = abs(S - fv(ca.get("value")))
                    xa_chk = "%s（结算S=%s，接口=%s，差=%s；容差 %s）" % ("一致" if dif <= tol else "不一致", fm(S, 1), xa_val, fm(dif, 2), tol)
            else:
                xa_val = "—（仅查询日核对）"; xa_chk = "—"
            rec = mk({c: "" for c in ROLL_COLS}, 模式=mode, 查询日=as_of, 品种=prod, 近月=near, 远月=far, 交割年月=p.get("delivery", ""),
                     D=D or "—（D 未定）", **{"D−5普通计划日": B0 or "—"}, **{"W25(D−25)": W25 or "—"}, 交易日=t, 当前偏移=off, 阶段=phase_of(off),
                     当日H=("未知" if H == "unknown" else H), H说明=hnote, u日期=u or "—", u仓单=("—" if wu is None else fm(wu, 1)),
                     仓单状态=wrstate, **{"60日P25": fm(p25, 2)}, 自算比值=fm(selfr, 2), 官方比值=fm(apir, 2), 官方比值日期=(u if apir is not None else "—"),
                     **{"当日结算价差S": fm(S, 1), "W25价差S": fm(Sw25, 1), "已走阔bp": fm(rise), "价格状态": pstate,
                        "首次100bp日": first100 or "—", "最高走阔bp": fm(maxrise),
                        "首警日": first_alert or "—", "首警偏移": first_off if first_off is not None else "—",
                        "首警今日新增": "是" if first_today else "否", "复核状态": rtxt,
                        "首日远仓领先": ("未知" if left_cens is None else ("是" if left_cens else "否")),
                        "持仓反超日": cross_day or "—", "C执行日": cexec or "—",
                        "近月持仓占比": fm(None if ns is None else ns * 100, 1) + ("%" if ns is not None else ""),
                        "W25近月占比": fm(None if nsw25 is None else nsw25 * 100, 1) + ("%" if nsw25 is not None else "")},
                     库存状态=invtxt, 库存日期=inv_date, 库存数值=inv_val, 库存变化=inv_chg, 跨期API值=xa_val, 接口核对=xa_chk,
                     **{"资料/缺口说明": gapnote})
            # 保留数值供后续
            rec["_rise"] = rise; rec["_ns"] = ns; rec["_review"] = first_review; rec["_first"] = bool(first_alert)
            pair_recs.append(rec)
        if not pair_recs:
            rec = mk({c: "" for c in ROLL_COLS}, 模式=mode, 查询日=as_of, 品种=prod, 近月=near, 远月=far,
                     阶段=phase_of(off0), 当日H="—", **{"资料/缺口说明": "无有效交易日数据（窗口未到或已过），不伪造"})
            rec["_first"] = False; rec["_review"] = 0; rec["_rise"] = None; rec["_ns"] = None
            pair_recs.append(rec)
        if B0 and as_of > B0 and pair_recs:
            last = pair_recs[-1]
            disp = mk({c: "" for c in ROLL_COLS}, 模式=mode, 查询日=as_of, 品种=prod, 近月=near, 远月=far, 交割年月=p.get("delivery", ""),
                      D=D or "—", **{"D−5普通计划日": B0, "W25(D−25)": W25 or "—"}, 交易日=as_of, 当前偏移=off0,
                      阶段=phase_of(off0), 当日H="—", u日期="—", u仓单="—", 仓单状态="—", **{"60日P25": "—"}, 自算比值="—", 官方比值="—", 官方比值日期="—",
                      **{"当日结算价差S": fm(S_of(as_of), 1), "W25价差S": fm(Sw25, 1), "已走阔bp": "—", "价格状态": "仅展示（已过计划日）",
                         "首次100bp日": last.get("首次100bp日", "—"), "最高走阔bp": last.get("最高走阔bp", "—"),
                         "首警日": last.get("首警日", "—"), "首警偏移": last.get("首警偏移", "—"), "首警今日新增": "否",
                         "复核状态": (last.get("复核状态", "") + "；已过 D−5 计划日（B0=%s），当日不评估" % B0).strip("；"),
                         "首日远仓领先": last.get("首日远仓领先", ""), "持仓反超日": last.get("持仓反超日", "—"), "C执行日": last.get("C执行日", "—"),
                         "近月持仓占比": last.get("近月持仓占比", ""), "W25近月占比": last.get("W25近月占比", ""),
                         "库存状态": last.get("库存状态", ""), "库存日期": last.get("库存日期", "—"), "库存数值": last.get("库存数值", "—"),
                         "库存变化": last.get("库存变化", "—"), "跨期API值": "—", "接口核对": "—",
                         "资料/缺口说明": "已过 D−5（B0=%s）；不把 D−5 旧行冒充当日，不评估首警/H/安全" % B0})
            disp["_first"] = False; disp["_review"] = 0; disp["_rise"] = None; disp["_ns"] = None
            pair_recs.append(disp)
        recs.extend(pair_recs)
        cur = pair_recs[-1]
        # 重点复核清单：仅保留尚有人工复核选择的首次首警（未到 B0、尚未反超、资料可确认）
        review_ok = (bool(first_alert) and first_review == 1 and first_status == "首警当日新增复核 review=1"
                     and (B0 is None or as_of < B0) and (cross_day is None) and not path_bad)
        if review_ok:
            rv = {k: cur.get(k, "") for k in REV_COLS}
            rv["今日新增"] = cur["首警今日新增"]; rv["复核方向"] = REV_DIR
            rv["复核状态"] = "首警日 %s：%s；当前：%s" % (first_alert, first_status, cur["复核状态"])
            rev.append(rv)
        # 月差观察清单
        ob = {k: cur.get(k, "") for k in OBS_COLS}
        rr = cur.get("_rise"); ps = cur["价格状态"]
        if ps == "已达": hint = "月差已达100bp（仅价格事实，不等于逼仓）"
        elif ps == "曾达后回落": hint = "曾达100bp后回落（首次 %s）" % cur["首次100bp日"]
        elif ps == "路径不全": hint = "路径不全：评估期缺日线/持仓，不能确认未触或已触"
        elif ps == "资料不足": hint = "资料不足：缺日线或 W25 结算价，不能判断"
        elif rr is not None and rr >= 50: hint = "未触100bp，已走阔 %s bp（≥50bp）" % fm(rr, 1)
        elif rr is not None: hint = "未触100bp（已走阔 %s bp）" % fm(rr, 1)
        else: hint = "不适用（窗口未进入或已过）"
        ob["100bp事件"] = "是" if cur["首次100bp日"] != "—" else ("未知" if ps in ("资料不足", "路径不全") else "否")
        ob["观察提示"] = hint
        obs.append(ob)
        # 历史对照
        hist_md.append("### %s %s / %s（当前偏移 %s）" % (prod, near, far, cur["当前偏移"] if cur["当前偏移"] != "" else "—"))
        hist_md.append("")
        hc = hist_compare(mon, hd, wt, prod, dmonth, cur["当前偏移"] if isinstance(cur["当前偏移"], int) else None, as_of,
                          tag, rr, cur.get("_ns"), nsw25)
        hist_md.extend(hist_lines(hc, cur, prod))
    return recs, rev, obs, heads, hist_md


def hist_lines(hc, cur, prod):
    L = []
    if hc is None:
        L.append("- 不适用：当前偏移未知或未进入 D−25 窗口。")
        return L
    tags = hc["tags"]
    L.append("- 历史样本（同品种、同交割月、B0<查询日、排除当前合约）：n=%d（%s）。" % (hc["n"], "、".join(tags) if tags else "无"))
    if not tags:
        L.append("- 无历史样本，不做对照；不把无样本当作安全。")
        return L
    L.append("| 项目 | 样本 n | 历史均值 | 历史中位 | 当前 |")
    L.append("|---|---:|---:|---:|---:|")
    L.append("| 同倒计时价差（偏移 %s，较 D−25 近价 bp） | %d | %s | %s | %s |" % (
        hc["offset"], len(hc["rise"]), fm(mean(hc["rise"])), fm(med(hc["rise"])), fm(hc["cur_rise"])))
    L.append("| 近月持仓占比（%s） | %d | %s | %s | %s |" % (
        hc["offset"], len(hc["ns"]), fm(None if mean(hc["ns"]) is None else mean(hc["ns"]) * 100, 1),
        fm(None if med(hc["ns"]) is None else med(hc["ns"]) * 100, 1),
        "—" if hc["cur_ns"] is None else fm(hc["cur_ns"] * 100, 1)))
    L.append("| 近月占比相对 D−25 变化（百分点） | %d | %s | %s | %s |" % (
        len(hc["nsd"]), fm(None if mean(hc["nsd"]) is None else mean(hc["nsd"]) * 100, 1),
        fm(None if med(hc["nsd"]) is None else med(hc["nsd"]) * 100, 1),
        "—" if (hc["cur_ns"] is None or hc["cur_ns25"] is None) else fm((hc["cur_ns"] - hc["cur_ns25"]) * 100, 1)))
    L.append("| 固定日历月差（D−15→D−5，1bp 净，bp） | %d | %s | %s | 未入场/未知（不展示当前结果） |" % (
        len(hc["net"]), fm(mean(hc["net"])), fm(med(hc["net"]))))
    L.append("| 空头移仓 H−B0 少付（bp） | %d | %s | %s | — |" % (len(hc["dh"]), fm(mean(hc["dh"])), fm(med(hc["dh"]))))
    L.append("| 空头移仓 C+H−C 少付（bp；仅可比月） | %d | %s | %s | — |" % (len(hc["dch"]), fm(mean(hc["dch"])), fm(med(hc["dch"]))))
    L.append("")
    if hc["arms"]:
        L.append("- 等待成本（main58 复核月，仅历史复核月（含误报））：" + "；".join(
            "%s n=%d 等待多付 %.2f / 提前成本 %.2f" % (("等至持仓计划C" if k == "C" else "等 %s 日" % k), v["n"], v["wl"], v["ec"]) for k, v in hc["arms"].items()))
    else:
        L.append("- 等待成本：历史样本不在 main58 复核月，无等待样本。")
    L.append("- 限制：同品种同交割月样本很少（n=%d）、3 品种 2021–2026 已看过非新样本外；固定日历月差为 D−15→D−5 日盘开盘模拟 1bp；移仓/等待为模拟、无冲击；不可当作概率或预测。" % hc["n"])
    L.append("")
    return L


# ---------------- 历史回放 ----------------
def scan_replay(date, products, contract, out):
    mon, ml, hd, wt = load_hist()
    rows = [r for r in rd("daily_alert_history.csv") if r["date"] == date]
    if products: rows = [r for r in rows if r["variety"] in products]
    if contract:
        root, tag = contract
        rows = [r for r in rows if r["tag"] == tag]
    mode = "历史回放（包内 32 表，截至当日；不含未来）"
    recs = []; rev = []; obs = []
    heads = ["## 数据时点与缺口", "", "- 历史回放：只用包内逐日历史表在查询日当天的行；D 与 D−5 在包内不全时，D 写「—」，给出 D−5（B0）与当前偏移；不展示未来绩效或事后标签。", ""]
    hist_md = ["## 历史对照（同品种、同交割月、早于查询日已结束；排除当前合约）", ""]
    if not rows:
        # 解释原因
        why = "无有效数据：该日期没有历史逐日行（非交易日或不在任何合约的 D−25..D−5 窗口内）。"
        if contract:
            m = ml.get(contract[1])
            if not m: why = "无有效数据：合约 %s 不在包内历史样本（2021–2026 三品种）" % contract[1]
            if m:
                if date < m["W25"]: why = "太早：查询日 %s 早于该合约 W25=%s（尚未进入 D−25 窗口），不适用。" % (date, m["W25"])
                elif date > m["B0"]: why = "已过计划日：查询日 %s 晚于该合约 D−5（B0=%s），仅展示已过计划日。" % (date, m["B0"])
        heads.append("- " + why)
        heads.append("")
        wr_csv(os.path.join(out, "看板.csv"), ROLL_COLS, [])
        wr_csv(os.path.join(out, "重点复核清单.csv"), REV_COLS, [])
        wr_csv(os.path.join(out, "月差观察清单.csv"), OBS_COLS, [])
        L = ["# 商品期货交割压力与月差扫描看板（%s）" % mode, "", "- 查询日：**%s**" % date, "- " + why, "",
             "本报告基于公开数据与规则化分析生成，仅供研究参考，不构成任何投资建议。"]
        with open(os.path.join(out, "看板.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(L) + "\n")
        return
    heads += ["| 品种 | 近月 | 远月 | 交割年月 | D | D−5（普通计划，包内 B0） | W25（D−25） | 当前偏移 | 阶段 |", "|---|---|---|---|---|---|---|---:|---|"]
    for r in rows:
        m = ml[r["tag"]]
        heads.append("| %s | %s | %s | %s | —（包内无 D） | %s | %s | %s | %s |" % (
            r["variety"], r["near_code"], r["far_code"], r["delivery"], m["B0"], m["W25"], r["offset_D"], phase_of(int(r["offset_D"]))))
    heads.append("")
    for r in rows:
        m = ml[r["tag"]]; tag = r["tag"]; off = int(r["offset_D"])
        w25row = hd[tag].get("-25", {})
        d_prev = [x for x in rd("daily_alert_history.csv") if x["tag"] == tag and x["date"] <= date]
        maxrise = None; rise_vals = [fv(x.get("rise_vs_W25_bp")) for x in d_prev]
        rise_vals = [x for x in rise_vals if x is not None]
        if rise_vals: maxrise = max(rise_vals)
        Hu = r["H_unknown"] == "1"
        wr_u = r["wr_lot_u"]
        wrstate = "缺报" if wr_u == "" else ("报零" if fv(wr_u) == 0 else "正数")
        ns = fv(r.get("near_share")); ns25 = fv(w25row.get("near_share"))
        first = r.get("firstH_running") or ""
        first_off = ""
        if first:
            fr = hd[tag].get(str(off))
            for dd_ in hd[tag].values():
                if dd_["date"] == first: first_off = int(dd_["offset_D"])
        path_bad = [x["date"] for x in d_prev if not x.get("rise_vs_W25_bp") or not x.get("near_open_interest") or not x.get("far_open_interest") or not x.get("near_share")]
        review_first = any(x.get("review") == "1" for x in d_prev)
        review_req = (bool(first) and review_first and not r.get("C_cross_running") and date < m["B0"]
                      and r.get("left_censored") != "1" and not path_bad)
        gapnote = ""
        if Hu: gapnote = "u 日仓单缺报/历史不足 → H 未知，不当作 0；缺报翌日仍可保留之前首警"
        if path_bad: gapnote = (gapnote + "；" if gapnote else "") + "路径不全：截止查询日缺日线/持仓（%s）" % "、".join(path_bad)
        rtxt = r.get("复核状态") or ""
        if path_bad:
            rtxt += "；路径不全（截止查询日有评估日缺日线/持仓：%s），无法确认未触或仍在计划前" % "、".join(path_bad)
        if first and r.get("C_cross_running"):
            rtxt += "；持仓已反超（%s），计划已触发，不列入重点复核" % r.get("C_cross_running")
        if first and date >= m["B0"]:
            rtxt += "；已到/已过 B0（D−5=%s）" % m["B0"]
        rec = mk({c: "" for c in ROLL_COLS}, 模式="历史回放", 查询日=date, 品种=r["variety"], 近月=r["near_code"], 远月=r["far_code"],
                 交割年月=r["delivery"], D="—（包内无 D）", **{"D−5普通计划日": m["B0"], "W25(D−25)": m["W25"]},
                 交易日=date, 当前偏移=off, 阶段=phase_of(off),
                 当日H=("未知" if Hu else r["H"]), H说明=(r.get("仓单事实") or ""), u日期=r.get("u_date") or "—",
                 u仓单=(wr_u if wr_u not in ("", None) else "—"), 仓单状态=wrstate,
                 **{"60日P25": "%s（n=%s）" % (r.get("pct25_60d_u") or "—", r.get("pct25_n_u") or "—")},
                 自算比值=(r.get("oi_over_wr_u") or "—"), 官方比值=(r.get("ratio_api_u") or "—"),
                 官方比值日期=(r.get("u_date") if r.get("ratio_api_u") else "—"),
                 **{"当日结算价差S": r.get("S") or "—", "W25价差S": (w25row.get("S") or "—"), "已走阔bp": r.get("rise_vs_W25_bp") or "—",
                    "价格状态": (("路径不全" if (r.get("价格状态") == "未触" and path_bad) else (r.get("价格状态") or "—"))), "首次100bp日": r.get("first100_running") or "—", "最高走阔bp": fm(maxrise),
                    "首警日": first or "—", "首警偏移": first_off if first_off != "" else "—",
                    "首警今日新增": "是" if r.get("first") == "1" else "否", "复核状态": rtxt,
                    "首日远仓领先": ("是" if r.get("left_censored") == "1" else ("否" if r.get("left_censored") == "0" else "未知")),
                    "持仓反超日": r.get("C_cross_running") or "—", "C执行日": (m["C_exec"] if r.get("C_cross_running") else "—"),
                    "近月持仓占比": (fm(ns * 100, 1) + "%" if ns is not None else "—"),
                    "W25近月占比": (fm(ns25 * 100, 1) + "%" if ns25 is not None else "—")},
                 库存状态=(r.get("库存事实") or "未知"), 库存日期=(r.get("I_latest_date") or "—"),
                    库存数值=(r.get("I_latest_qty") or "—"), 库存变化=(r.get("库存事实") or "—"),
                    跨期API值="不可用（回放无接口值）", 接口核对="—（回放只用结算价差 S）", **{"资料/缺口说明": gapnote})
        rec["_rise"] = fv(r.get("rise_vs_W25_bp")); rec["_ns"] = ns; rec["_review"] = 1 if review_req else 0; rec["_first"] = bool(first)
        recs.append(rec)
        if review_req:
            rv = {k: rec.get(k, "") for k in REV_COLS}
            rv["今日新增"] = rec["首警今日新增"]; rv["复核方向"] = REV_DIR
            rev.append(rv)
        ob = {k: rec.get(k, "") for k in OBS_COLS}
        ps = rec["价格状态"]; rr = rec["_rise"]
        if ps == "已达": hint = "月差已达100bp（仅价格事实，不等于逼仓）"
        elif ps == "曾达后回落": hint = "曾达100bp后回落（首次 %s）" % rec["首次100bp日"]
        elif ps == "路径不全": hint = "路径不全：不能确认未触或已触"
        elif ps == "资料不足": hint = "资料不足"
        elif rr is not None and rr >= 50: hint = "未触100bp，已走阔 %s bp（≥50bp）" % fm(rr, 1)
        elif rr is not None: hint = "未触100bp（已走阔 %s bp）" % fm(rr, 1)
        else: hint = "不适用"
        ob["100bp事件"] = "是" if rec["首次100bp日"] != "—" else ("未知" if rec["价格状态"] in ("资料不足", "路径不全") else "否"); ob["观察提示"] = hint
        obs.append(ob)
        # 历史对照
        hist_md.append("### %s %s / %s（当前偏移 %s）" % (r["variety"], r["near_code"], r["far_code"], off))
        hist_md.append("")
        hc = hist_compare(mon, hd, wt, r["variety"], r["delivery"][5:7], off, date, tag, rec["_rise"], ns, ns25)
        hist_md.extend(hist_lines(hc, rec, r["variety"]))
    write_out(out, recs, rev, obs, heads, hist_md, mode, date)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--date"); ap.add_argument("--product"); ap.add_argument("--contract")
    ap.add_argument("--input"); ap.add_argument("--replay", action="store_true")
    a = ap.parse_args()
    out = os.path.abspath(a.out)
    if out == PKG or out.startswith(PKG + os.sep):
        raise SystemExit("--out 不能指向技能包目录内（包内只读）")
    os.makedirs(out, exist_ok=True)
    products = prodl(a.product)
    contract = None
    if a.contract:
        raw = a.contract.strip().upper()
        m1 = re.fullmatch(r"([A-Z]{1,2})(\d{4})(?:\.([A-Z]{2,4}))?", raw)
        m2 = re.fullmatch(r"([A-Z]{1,2})_(\d{4})", raw)
        if m1: letters, ymd, sfx = m1.group(1), m1.group(2), m1.group(3)
        elif m2: letters, ymd, sfx = m2.group(1), m2.group(2), None
        else: raise SystemExit("--contract 格式无效，如 M2701、CU2611.SHF 或 CU_2611")
        if letters not in ("CU", "RB", "M"):
            raise SystemExit("--contract 仅支持 CU/RB/M 品种")
        if sfx and sfx != exp_suffix(letters + ymd):
            raise SystemExit("--contract 交易所后缀不符：%s 的正确后缀为 %s" % (letters, exp_suffix(letters + ymd)))
        if products and letters not in products:
            raise SystemExit("--product 与 --contract 品种矛盾：%s vs %s" % (",".join(products), letters))
        contract = (letters + ymd, letters + "_" + ymd)
    if a.replay:
        if not a.date or not re.fullmatch(r"\d{8}", a.date):
            raise SystemExit("--replay 需要 --date YYYYMMDD")
        return scan_replay(a.date, products, contract, out)
    src = a.input
    if not src:
        if not os.path.exists(os.path.join(SD, "fetch.mjs")):
            raise SystemExit("缺少 --input 且同目录 fetch.mjs 不存在；请提供 --input 或 --replay")
        tmp = os.path.join(out, "auto_input_%s.json" % time.strftime("%Y%m%d_%H%M%S"))
        cmd = ["node", os.path.join(SD, "fetch.mjs"), "--out", tmp]
        if a.date: cmd += ["--date", a.date]
        if products: cmd += ["--product", ",".join(products)]
        if contract: cmd += ["--contract", contract[0]]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            raise SystemExit("fetch.mjs 失败：%s" % (r.stderr.strip()[-300:] or r.stdout.strip()[-300:]))
        src = tmp
    with open(src, encoding="utf-8") as f:
        doc = json.load(f)
    as_of = doc["as_of"]["date"]
    if a.date and a.date != as_of:
        raise SystemExit("--date %s 与 input 的 as_of.date=%s 不一致" % (a.date, as_of))
    if contract:
        found = False
        for v in doc.get("products", {}).values():
            for p in v.get("pairs", []):
                if normc(p["near"])[0] == contract[0] and p["near"].upper().split(".")[-1] == exp_suffix(contract[0]): found = True
        if not found:
            raise SystemExit("input 中没有指定合约 %s（near 代码），不替换其他合约" % contract[0])
    prods = products or [p for p in ("CU", "RB", "M") if p in doc.get("products", {})] or list(doc.get("products", {}))
    for p in products or []:
        if p not in doc.get("products", {}):
            raise SystemExit("input 中没有品种 %s 的数据" % p)
    recs, rev, obs, heads, hist_md = scan_live(doc, prods, contract, out, "新数据（input JSON，截至查询日）")
    write_out(out, recs, rev, obs, heads, hist_md, "新数据（input JSON，截至查询日）", as_of)


if __name__ == "__main__":
    main()
