#!/usr/bin/env python3
"""tests/smoke.py — 公开版冒烟自检（只用 Python 3 标准库，不联网，输出只写临时目录）。

校验实际功能：全样本复盘、豆粕 M2309 的首警与仓单报零缺报、CU2611 在 20260923 的离线回放、SR1801 案例，
以及包内 examples 两组固定样例的离线复跑与 expected 比对。
用法：python3 -B tests/smoke.py [解压后的包根]，任一步失败打印 FAIL 并以非零退出码结束。
"""
import csv
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_PKG = os.path.join(os.path.dirname(HERE), "skill-futures-warehouse-squeeze")
PY = [sys.executable, "-B"]
ENV = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")


class Fail(AssertionError):
    pass


def need(cond, msg):
    if not cond:
        raise Fail(msg)


def run(pkg, script, *args, cwd):
    cmd = PY + [os.path.join(pkg, "scripts", script)] + [str(a) for a in args]
    p = subprocess.run(cmd, capture_output=True, text=True, env=ENV, cwd=cwd)
    need(p.returncode == 0, "%s 退出码 %d：%s" % (script, p.returncode, (p.stderr or p.stdout).strip()[-300:]))
    return p


def rows(path):
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def read_text(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def check_full_sample(pkg, tmp):
    out = os.path.join(tmp, "all")
    run(pkg, "history.py", "--out", out, cwd=tmp)
    data = rows(os.path.join(out, "逐月.csv"))
    need(len(data) == 104, "逐月.csv 应 104 行，实际 %d" % len(data))
    cats = {}
    for r in data:
        cats[r["category"]] = cats.get(r["category"], 0) + 1
    need(cats.get("及时") == 13, "及时应 13 个，实际 %s" % cats.get("及时"))
    need(cats.get("误报") == 50, "误报应 50 个，实际 %s" % cats.get("误报"))
    need(cats.get("晚报", 0) + cats.get("漏报(未报)", 0) == 3, "漏报合计应 3 个，实际 %s" % cats)
    need(sum(1 for r in data if r["H_sig"].strip()) == 65, "有首警应 65 个")
    need(sum(1 for r in data if r["review"] == "1") == 58, "首警中进入复核应 58 个")
    need(os.path.isfile(os.path.join(out, "复盘.md")), "缺 复盘.md")


def check_m2309(pkg, tmp):
    out = os.path.join(tmp, "m2309")
    run(pkg, "history.py", "--contract", "M2309", "--out", out, cwd=tmp)
    data = {r["date"]: r for r in rows(os.path.join(out, "逐日_M_2309.csv"))}
    need(len(data) == 21, "M2309 逐日窗口应 21 个交易日，实际 %d" % len(data))
    first = data["20230731"]
    need((first["H"], first["first"], first["u_date"]) == ("1", "1", "20230728"),
         "20230731 应为首警且 u 为 20230728，实际 %s/%s/%s" % (first["H"], first["first"], first["u_date"]))
    zero = data["20230801"]
    need((zero["wr_state_u"], zero["H"]) == ("zero", "1"), "仓单报零日应直接 H=1，实际 %s/%s"
         % (zero["wr_state_u"], zero["H"]))
    need(zero["oi_over_wr_u"] == "", "仓单报零日不应再算持仓与仓单比值")
    missing = data["20230802"]
    need((missing["wr_state_u"], missing["H_unknown"], missing["wr_lot_u"]) == ("missing", "1", ""),
         "仓单缺报日应记未知且仓单留空，实际 %s/%s/%r"
         % (missing["wr_state_u"], missing["H_unknown"], missing["wr_lot_u"]))


def check_replay(pkg, tmp):
    out = os.path.join(tmp, "cu2611")
    run(pkg, "scan.py", "--out", out, "--replay", "--date", "20260923",
        "--product", "CU", "--contract", "CU2611", cwd=tmp)
    data = rows(os.path.join(out, "看板.csv"))
    need(len(data) == 1, "20260923 应只有 1 个合约对，实际 %d" % len(data))
    r = data[0]
    got = (r["品种"], r["近月"], r["当日H"], r["仓单状态"])
    need(got == ("CU", "CU2611.SHF", "未知", "缺报"), "回放行应为 CU 缺报未知，实际 %s" % (got,))
    need(r["首警日"] == "20260922", "首警日应为 20260922，实际 %s" % r["首警日"])


def check_case(pkg, tmp):
    out = os.path.join(tmp, "case")
    p = run(pkg, "history.py", "--case", "SR1801", "--out", out, cwd=tmp)
    need("SR1801" in p.stdout, "案例查询没有回显 SR1801")
    need(len(rows(os.path.join(out, "案例.csv"))) == 1, "案例.csv 应 1 行")
    need(os.path.isfile(os.path.join(out, "案例.md")), "缺 案例.md")


def check_example(pkg, tmp, name, date, n_board, n_review, n_spread):
    """离线复跑包内固定样例，四个输出文件与 examples/<name>/expected/ 逐个比对（只规范行尾换行）。"""
    ex = os.path.join(pkg, "examples", name)
    out = os.path.join(tmp, "ex-" + name)
    run(pkg, "scan.py", "--date", date, "--input", os.path.join(ex, "input.json"), "--out", out, cwd=tmp)
    for f in ("看板.md", "看板.csv", "重点复核清单.csv", "月差观察清单.csv"):
        got = read_text(os.path.join(out, f)).replace("\r\n", "\n").rstrip("\n")
        want = read_text(os.path.join(ex, "expected", f)).replace("\r\n", "\n").rstrip("\n")
        need(got == want, "%s/%s 与 expected 不一致" % (name, f))
    for f, n in (("看板.csv", n_board), ("重点复核清单.csv", n_review), ("月差观察清单.csv", n_spread)):
        got = len(rows(os.path.join(out, f)))
        need(got == n, "%s/%s 应 %d 行，实际 %d" % (name, f, n, got))


def main(argv):
    pkg = os.path.abspath(argv[1]).rstrip(os.sep) if len(argv) > 1 else DEFAULT_PKG
    need(os.path.isfile(os.path.join(pkg, "SKILL.md")), "不是技能包根，缺 SKILL.md：%s" % pkg)
    print("package: %s" % pkg)
    checks = [("full-sample", check_full_sample), ("m2309", check_m2309),
              ("replay-cu2611-20260923", check_replay), ("case-sr1801", check_case),
              ("example-multi-product", lambda k, t: check_example(k, t, "multi-product", "20261222", 57, 0, 3)),
              ("example-cu-gap", lambda k, t: check_example(k, t, "cu-gap", "20260923", 5, 1, 1))]
    with tempfile.TemporaryDirectory(prefix="ws-smoke-") as tmp:
        for name, fn in checks:
            try:
                fn(pkg, tmp)
            except Fail as exc:
                print("FAIL %s: %s" % (name, exc), file=sys.stderr)
                return 1
            print("PASS %s" % name)
    print("smoke ok: %d checks passed" % len(checks))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
