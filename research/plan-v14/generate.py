#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成季度定投计划报告 v14.1（硬门 + V1 连续评分）。

数据来源只有一个：`review.py --json` 的快照。报告与 skill 同源，避免两套口径。
证据数字来自两份研究报告的 JSON（T-State Validation / Gate Redesign）。

输出：reports/etf/allocation/<快照日期>-季定投计划-v14.4.html

两种入口：
  generate.py                       # 现场跑一次 review.py --json 再生成
  generate.py --snapshot snap.json  # 吃外部快照（review.py --report 走这条，避免二次取数）
"""

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SKILL = os.path.join(ROOT, ".workbuddy/skills/etf-quarterly-plan-review")
OUT_TMPL = os.path.join(ROOT, "reports/etf/allocation/%s-季定投计划-v14.4.html")
OUT = None  # 由 main() 按快照日期赋值，避免覆盖历史决策存档
ECHARTS = os.path.join(ROOT, "research/assets/echarts.min.js")

sys.path.insert(0, SKILL)
import v1_score                                                        # noqa: E402


def load_json(p, default=None):
    try:
        return json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError):
        return default


def run_review(snapshot=None):
    """拿 review.py 的快照。

    传 snapshot 路径时直接读该文件——由 review.py --report 传入本次判定的快照，
    保证报告数字与同一次运行的控制台输出逐位一致（否则二次取数会让评分漂移）。
    未传时自行跑一次 review.py（用临时状态文件，不改生产状态）。
    """
    if snapshot:
        return json.load(open(snapshot, encoding="utf-8"))
    tmp = os.path.join(tempfile.mkdtemp(), "plan_state.json")
    shutil.copy(os.path.join(SKILL, "plan_state.json"), tmp)
    r = subprocess.run([sys.executable, os.path.join(SKILL, "review.py"),
                        "--state", tmp, "--json"],
                       capture_output=True, text=True, timeout=900)
    if r.returncode != 0:
        raise SystemExit("review.py failed:\n" + r.stderr[-2000:])
    txt = r.stdout
    i = txt.rindex("\n{")
    return json.loads(txt[i:])


def n(x, nd=2, sign=False):
    if x is None:
        return "—"
    return (("%+.*f" if sign else "%.*f") % (nd, x)).replace("-", "\u2212")


def sp(x, nd=2):
    if x is None:
        return "—"
    c = "up" if x > 0 else ("down" if x < 0 else "")
    return '<span class="%s">%s</span>' % (c, n(x, nd, True))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot", default=None,
                    help="review.py --json 快照文件；省略则现场跑一次 review.py")
    a = ap.parse_args(argv)

    global OUT
    S = run_review(a.snapshot)
    OUT = OUT_TMPL % str(S["date"]).replace("-", "")
    spec = v1_score.load_spec()
    GR = load_json(os.path.join(ROOT, "research/gate-redesign/gate_results.json"), {})
    SEG = load_json(os.path.join(HERE, "seg_ic.json"), {})
    PS = load_json(os.path.join(ROOT, ".workbuddy/skills/etf-quarterly-plan-review/plan_state.json"), {})
    RULES = PS.get("rules") or {}
    PREM_CAP = float(RULES.get("max_premium_pct", 5.0))
    MIN_TRADE = float(RULES.get("min_trade", 2000))
    TV = load_json(os.path.join(ROOT, "research/tstate-validation/tstate_validation.json"), {})
    JS = open(ECHARTS, encoding="utf-8").read()

    rows = S["rows"]
    codes = [r["code"] for r in rows]
    sc = S["scores"]

    def pr_line(code):
        """静态 → 估算溢价，供 §十 口径说明引用（数字来自同一次快照）。"""
        st = (S.get("premium_static") or {}).get(code)
        rg = (S.get("premium_range") or {}).get(code) or [None, None]
        cur = (S.get("premium") or {}).get(code)
        if st is None or cur is None:
            return "—"
        z = lambda v: 0.0 if abs(v) < 0.005 else v
        if rg[0] is not None and rg[1] is not None and abs(rg[1] - rg[0]) < 1e-9:
            return "静态 %+.2f%%（未缩放）" % z(st)
        if rg[0] is not None and rg[1] is not None:
            return "静态 %+.2f%% → 估算 %+.2f~%+.2f%%" % (z(st), z(rg[0]), z(rg[1]))
        return "静态 %+.2f%% → 估算 %+.2f%%" % (z(st), z(cur))

    def _rep(legc):
        return next((x for x in rows if x.get("leg") == legc), None)

    def pr_leg(legc):
        r0 = _rep(legc)
        return ("%s %s" % (r0["code"][2:], pr_line(r0["code"]))) if r0 else "—"

    def pr_gap(legc):
        """估算区间相对静态值的偏离（pp），给「±1~2pp 是否够」提供实测依据。"""
        r0 = _rep(legc)
        if not r0:
            return "—"
        st = (S.get("premium_static") or {}).get(r0["code"])
        rg = (S.get("premium_range") or {}).get(r0["code"]) or [None, None]
        if st is None or rg[0] is None:
            return "—"
        hi = rg[1] if rg[1] is not None else rg[0]
        lo, hi = sorted([rg[0] - st, hi - st])
        if abs(hi - lo) < 0.05:
            return "约 %.1fpp" % lo
        return "%.1f~%.1fpp" % (lo, hi)
    thr = spec["threshold"]
    floor, band = thr["absolute_floor"], thr["relative_band"]

    # 证据数字
    gr_variants = {v["label"][:2]: v for v in GR.get("signal", {}).get("variants", [])}
    V1 = gr_variants.get("V1", {})
    V6 = gr_variants.get("V6", {})
    TH = GR.get("policy", {}).get("thresholds", {})
    dec = TH.get("decisions", [])
    tv_dec = TV.get("decomposition", {})
    tv_conc = TV.get("concentration", {})
    tv_exq = tv_conc.get("ex_top_quarter", {})

    # 图表数据
    srows = sorted(rows, key=lambda x: -(x["score"] or -1))
    chart = {
        "names": [r["name"].replace("ETF", "")[:6] for r in srows],
        "trend": [(sc[r["code"]] or {}).get("trend", 0) for r in srows],
        "mom": [(sc[r["code"]] or {}).get("momentum", 0) for r in srows],
        "risk": [(sc[r["code"]] or {}).get("risk", 0) for r in srows],
        "div": [(sc[r["code"]] or {}).get("div", 0) for r in srows],
        "total": [(sc[r["code"]] or {}).get("total", 0) for r in srows],
        "floor": [int(k) for k in sorted((TH.get("pass_rate") or {}).keys(), key=lambda z: int(z))],
        "pass": [TH.get("pass_rate", {}).get(k, 0) for k in
                 sorted((TH.get("pass_rate") or {}).keys(), key=lambda z: int(z))],
        "dec_dates": [d["d"] for d in dec],
        "dec_best": [d["best"] for d in dec],
        "dec_floor": [floor] * len(dec),
    }

    def score_rows():
        out = []
        for r in sorted(rows, key=lambda x: -(x["score"] or -1)):
            c = r["code"]
            s = sc.get(c) or {}
            tag = "✓ 可买" if r.get("pass_all") else ("硬门：" + "/".join(r["blocked"]) if r["blocked"] else "分数不足")
            cls = "g" if r.get("pass_all") else ("r" if r["blocked"] else "y")
            out.append("<tr><td><b>%s</b></td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td><span class='tag %s'>%s</span></td></tr>"
                       % (r["name"][:10], n(s.get("trend"), 1), n(s.get("momentum"), 1),
                          n(s.get("risk"), 1), n(s.get("div"), 1), n(r.get("drc50"), 3),
                          "<b>%s</b>" % n(s.get("total"), 1), n(r["gap"], 0, True), cls, tag))
        return "".join(out)

    def gate_rows():
        out = []
        for r in rows:
            pm = S["premium"].get(r["code"])
            over = pm is not None and pm > PREM_CAP
            if "锁定不买" in (r.get("blocked") or []):
                prem = "不计算（锁定）"
            elif pm is None:
                prem = "数据缺失"
            else:
                pm_static = str((S.get("premium_method") or {}).get(r["code"]) or "").startswith("static")
                prem = "%s%%%s%s" % (n(pm, 2, True), " !" if over else "",
                                     "<br><span class='muted' style='font-size:11px'>静态（未缩放）</span>"
                                     if pm_static else "")
            gate = "—" if not r["blocked"] else "、".join(r["blocked"])
            g = r.get("group") or []
            grp = ""
            if len(g) > 1:
                grp = ("<br><span class='muted' style='font-size:11px'>组内 "
                       + " ".join("%s%s" % (x["code"][2:], ("%+.1f%%" % x["prem"]) if x["prem"] is not None else "缺数据")
                                   + ("*" if x["code"] == r["code"] else "") for x in g)
                       + "</span>")
            out.append("<tr><td>%s%s</td><td>%s</td><td class='l'>%s</td><td>%s</td></tr>"
                       % (r["name"][:10], grp, prem, gate, "通过" if not r["blocked"] else "否决"))
        return "".join(out)


    def prem_note():
        """本次被溢价否决的是哪条腿、组内最低多少。"""
        bad = [r for r in rows if any(b.startswith("溢价") for b in r["blocked"])]
        if not bad:
            return "本次没有被溢价否决的标的。"
        parts = []
        for r in bad:
            pm = S["premium"].get(r["code"])
            parts.append("%s（组内最低 <b>%s%%</b>）" % (r["name"][:8], n(pm, 2, True)))
        return ("本次被溢价否决的是 <b>%s</b>，超过 <b>%.1f%%</b> 上限。"
                % ("、".join(parts), PREM_CAP))


    def tail_note():
        passed = [r for r in rows if not r["blocked"]]
        small = [r for r in passed if r["score"] is not None and r["score"] >= floor and r["gap"] < MIN_TRADE]
        if small:
            return ("<b>本季真正的约束不是「买不买得到」，是「差得不够多」。</b>"
                    "%s 已经通过硬门与 Floor，但该腿已接近目标权重，缺口 %s 元不足以构成一笔合法交易"
                    "（下限 %s 元）。这与「等形态」「等溢价」是三种不同的等待——前者等的是价格，这里等的是<b>权重被摊薄</b>。"
                    % ("、".join(r["name"][:10] for r in small),
                       "、".join("{:,.0f} 元".format(r["gap"]) for r in small),
                       "{:,.0f}".format(MIN_TRADE)))
        hard = [r for r in rows if r["blocked"]]
        if hard:
            return ("<b>与旧版的差别不在结论，在「什么时候会买」。</b>旧版等一个可能永不出现的 T 码组合；"
                    "新版每季重算分数，但硬门必须先放行——本季卡在硬门。")
        return "<b>本季有可执行标的。</b>按第五节上方的下单指令执行。"


    def verdict_html():
        """结论句：按「硬门 → Floor → 缺口」三段归因，全部由快照生成。"""
        hard = [r for r in rows if r["blocked"]]
        passed = [r for r in rows if not r["blocked"]]
        low = [r for r in passed if r["score"] is None or r["score"] < floor]
        small = [r for r in passed if r["score"] is not None and r["score"] >= floor and r["gap"] < MIN_TRADE]
        buy = [r for r in passed if r["score"] is not None and r["score"] >= floor and r["gap"] >= MIN_TRADE]
        bits = []
        if hard:
            bits.append("<b>硬门否决 %d 只</b>（%s）" % (len(hard), "、".join(
                "%s %s" % (r["name"][:10], "/".join(r["blocked"])) for r in hard)))
        if low:
            bits.append("通过硬门但<b>分数不足 Floor %d</b> 的是 %s" % (floor, "、".join(
                "%s %s 分" % (r["name"][:10], n(r["score"], 1)) for r in low)))
        if small:
            bits.append("同时通过硬门与 Floor 的 <b>%s</b>（%s 分、溢价 %s%%）<b>缺口只剩 %s 元 &lt; 最小交易额 %s 元</b>，无法下单"
                        % ("、".join(r["name"][:10] for r in small),
                           "、".join(n(r["score"], 1) for r in small),
                           "、".join(n(S["premium"].get(r["code"]), 2, True) for r in small),
                           "、".join("{:,.0f}".format(r["gap"]) for r in small),
                           "{:,.0f}".format(MIN_TRADE)))
        if buy:
            bits.append("<b>可执行：%s</b>" % "、".join(r["name"][:10] for r in buy))
        return "本季不买。" if not buy else "本季应买入。", "；".join(bits) + "。"


    def _split():
        hard = [r for r in rows if r["blocked"]]
        passed = [r for r in rows if not r["blocked"]]
        low = [r for r in passed if r["score"] is None or r["score"] < floor]
        small = [r for r in passed if r["score"] is not None and r["score"] >= floor and r["gap"] < MIN_TRADE]
        buy = [r for r in passed if r["score"] is not None and r["score"] >= floor and r["gap"] >= MIN_TRADE]
        return hard, passed, low, small, buy

    def hero_note():
        hard, passed, low, small, buy = _split()
        prem_n = sum(1 for r in hard if any(b.startswith("溢价") for b in r["blocked"]))
        txt = ("<b>「不买」有三个来源：硬门（独立否决，不可被高分抵消）、Eligibility Floor、最小交易额（规则 2）。"
               "Candidate Band 只收窄候选集，永远不会单独造成不买。</b>")
        if small:
            txt += ("今天的实际路径是：硬门否决 %d 只（其中溢价 %d 只）；%s 过了硬门但分数不足；"
                    "<b>%s 硬门与 Floor 都过了，卡在最小交易额</b>——不是买不到，是差得不够多。"
                    % (len(hard), prem_n,
                       "、".join("%s（%s 分）" % (r["name"][:8], n(r["score"], 1)) for r in low) or "无",
                       "、".join(r["name"][:10] for r in small)))
        elif buy:
            txt += "今天有可执行标的：%s。" % "、".join(r["name"][:10] for r in buy)
        else:
            txt += "今天的实际路径是：硬门否决 %d 只；其余通过硬门者分数均不足 %d。" % (len(hard), floor)
        return txt

    def today_why():
        hard, passed, low, small, buy = _split()
        if small:
            return ("本季即反例：硬门只否决了 %d 只，%s 也过了 Floor，最后卡在最小交易额——"
                    "<b>挡住买入的不再是溢价，而是「缺口不够」</b>。" % (len(hard), "、".join(r["name"][:10] for r in small)))
        if buy:
            return "本季有可执行标的，投出率 = 1。"
        return "本季全部候选都停在硬门或 Floor 上。"

    def today_line():
        """§七 用：今天的分数与硬门对照，全部取快照。"""
        hard, passed, low, small, buy = _split()
        best = max(rows, key=lambda r: (r["score"] or -1))
        gmax = max((r["score"] for r in passed if r["score"] is not None), default=None)
        if small:
            return ("按今天的实测：五条腿里最高分 <b>%s</b> 来自 %s（被硬门否决），硬门通过者最高 <b>%s</b>；"
                    "后者已过 Floor，但缺口 %s 元 &lt; 2,000，仍不买。"
                    % (n(best["score"], 1), best["name"][:10], n(gmax, 1),
                       "、".join("{:,.0f}".format(r["gap"]) for r in small)))
        if buy:
            return ("按今天的实测：全池最高分 <b>%s</b>（%s），硬门通过者最高 <b>%s</b>；有可执行标的。"
                    % (n(best["score"], 1), best["name"][:10], n(gmax, 1)))
        return ("按今天的实测：全池最高分 <b>%s</b>（%s），硬门通过者最高 <b>%s</b>，未达 Floor。"
                % (n(best["score"], 1), best["name"][:10], n(gmax, 1)))

    def prem_near():
        near = [r for r in rows if S["premium"].get(r["code"]) is not None
                and abs(PREM_CAP - S["premium"][r["code"]]) <= 2.0]
        if not near:
            return "本次没有标的落在 ±2pp 内"
        return "；".join("%s %s%%、距门槛 %.2fpp" % (r["name"][:10], n(S["premium"][r["code"]], 2, True),
                                                  PREM_CAP - S["premium"][r["code"]]) for r in near) + "，属于误差范围"

    def bar_note():
        if S.get("intraday") is None:
            intraday = (S.get("bar_date") == S.get("date"))
        else:
            intraday = bool(S.get("intraday"))
        if intraday:
            return "<span style=\"color:#c0392b\">（含当日未定稿 bar，盘中口径）</span>"
        return "（收盘）"

    def cash_path():
        """持续不买时，现金占比的 4 季路径（不计涨跌）。"""
        t, c = S["total"], S["cash"]
        out = []
        for _ in range(4):
            c += 3000.0
            t += 3000.0
            out.append(c / t * 100)
        return ("%s（基于现金 %s / 总资产 %s，不计涨跌）"
                % (" → ".join("%.1f%%" % x for x in out),
                   "{:,.0f}".format(S["cash"]), "{:,.0f}".format(S["total"])))

    def rob_rows():
        """§九 稳健性：总分 t 在四种口径下 + 非重叠符号。"""
        S0, S1, S2 = SEG["全样本"]["total"], SEG["剔除2025Q3"]["total"], SEG["2026"]["total"]
        rows_ = [("普通 t（lag=0）", "tstat"), ("NW(3)（正文用）", "nw_tstat"),
                 ("HH(3)（等权，重叠结构下更合适）", "hh_tstat"), ("NW(8)", "nw8_tstat")]
        out = []
        for lab, k in rows_:
            out.append("<tr><td class=\"l\">%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"
                       % (lab, n(S0[k], 2, True), n(S1[k], 2, True), n(S2[k], 2, True)))
        no = [(x["nonoverlap"] or {}) for x in (S0, S1, S2)]
        cells = []
        for d in no:
            if not d:
                cells.append("<span class=muted>—</span>")
            else:
                cells.append("<b>%d/%d</b> 正" % (d["n_pos"], d["n_offsets"]))
        out.append("<tr><td class=\"l\">非重叠子样本（4 起点）符号</td><td>%s</td><td>%s</td><td>%s</td></tr>"
                   % tuple(cells))
        out.append("<tr class=\"muted\"><td class=\"l\">　└ 每个起点的点数</td><td>%s</td><td>%s</td><td>%s</td></tr>"
                   % tuple("/".join(str(x) for x in (d.get("pts") or [])) or "—" for d in no))
        return "".join(out)


    def thr_rows():
        out = []
        read = {50: "等于不设门", 55: "仅极端弱市挡住", 60: "只在最弱季度挡住",
                65: "约七分之一的日子无标的", 70: "近三成日子无标的", 75: "半数日子空仓"}
        for f, p_ in zip(chart["floor"], chart["pass"]):
            hl = ' style="background:#f2f7fd"' if f == floor else ""
            out.append("<tr%s><td><b>%d</b></td><td>%s%%</td><td class='l'>%s</td></tr>" % (hl, f, n(p_, 1), read.get(f, "")))
        return "".join(out)

    def seg_rows():
        """V1 各组件的分段 IC（全样本 / 剔除2025Q3 / 2026）。"""
        def cell(d):
            if not d:
                return '<span class="muted">—</span>'
            c = "up" if d["mean"] > 0 else ("down" if d["mean"] < 0 else "")
            return ('<span class="%s">%s</span><br><span class="muted" style="font-size:11px;white-space:nowrap">'
                    't %s → %s</span>' % (c, n(d["mean"], 3, True),
                                          n(d["tstat"], 2, True), n(d["nw_tstat"], 2, True)))
        rows_ = [("Trend", "30", "trend", "普通 t 唯一过 2；NW 修正后 1.31，剔除 2025Q3 后 &lt;1"),
                 ("Momentum<br>（钟形）", "30", "mom", "三段均值为正、幅度都小——最稳也最弱"),
                 ("Risk", "20", "risk", "IC≈0 甚至为负；它的作用是压波动，不是选券"),
                 ("Diversification", "20", "div", "依赖组合持仓，信号层无定义；政策层恒 20、横截面方差为零"),
                 ("<b>总分</b>", "100", "total", "三段均值为正；普通 t 也只 1.65，NW 后 1.07")]
        out = []
        for name, w, key, note in rows_:
            if key == "div":
                out.append("<tr><td><b>%s</b> <span class=\"muted\">(%s)</span></td>"
                           "<td colspan=\"3\" style=\"text-align:center\"><span class=\"muted\">不可评估</span></td>"
                           "<td class=\"l\">%s</td></tr>" % (name, w, note))
                continue
            out.append("<tr><td><b>%s</b> <span class=\"muted\">(%s)</span></td><td>%s</td><td>%s</td><td>%s</td>"
                       "<td class=\"l\">%s</td></tr>" % (name, w, cell(SEG["全样本"][key]),
                                                          cell(SEG["剔除2025Q3"][key]), cell(SEG["2026"][key]), note))
        return "".join(out)

    def dec_rows():
        out = []
        for d in dec:
            ok60 = "放行" if d["n60"] > 0 else '<span class="muted">不放行</span>'
            hl = ' style="background:#fdeeee"' if d["n60"] == 0 else ""
            out.append("<tr%s><td>%s</td><td>%s</td><td>%d</td><td>%d</td><td>%s</td></tr>"
                       % (hl, d["d"], n(d["best"], 1), d["n60"], d["n70"], ok60))
        return "".join(out)

    act = S.get("action") or {}
    buying = bool(act.get("code"))
    is_dec = bool(S.get("is_decision_day"))
    hero_title = ("本季买入：%s %s 份" % (act.get("name"), "{:,}".format(act.get("shares") or 0))) if buying \
        else ("本季不买：留现金" if is_dec else "当前观察：若今日为决策日 → 不买")
    hero_sub = (("分数 %s ≥ %d，缺口 %s 元" % (n(act.get("score"), 1), floor, "{:,.0f}".format(act.get("gap") or 0)))
                if buying else S.get("selection", ""))

    rcl = S["rc50"]
    rcabs = S["rc50_abs"]
    style2, style1 = S["style2"], S["style1"]
    style_over = max(style2, style1) > spec["hard_gates"]["style_group_max_pct"]

    # ── HTML
    HTML = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>季度定投计划 v14.4 · 硬门 + 连续评分</title>
<script>__ECHARTS__</script>
<style>
  *{box-sizing:border-box;margin:0;padding:0}
  body{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;background:#f5f6f8;color:#2c3e50;line-height:1.72;padding:24px}
  .wrap{max-width:1120px;margin:0 auto}
  h1{font-size:25px;font-weight:700;margin-bottom:4px;letter-spacing:-.3px}
  .sub{color:#7f8c8d;font-size:13px;margin-bottom:20px}
  .card{background:#fff;border-radius:12px;padding:22px 26px;margin-bottom:18px;box-shadow:0 1px 4px rgba(0,0,0,.06)}
  .card.hero{background:linear-gradient(135deg,#12263a,#1f3a5f);color:#fff}
  .card.hero h2{color:#fff;border:none}.card.hero p{color:#cfe0ef}.card.hero b{color:#fff}
  h2{font-size:18px;font-weight:700;margin-bottom:12px;padding-bottom:8px;border-bottom:2px solid #ecf0f1;color:#1f3a5f}
  h3{font-size:15px;font-weight:600;margin:18px 0 8px;color:#34495e}
  p{font-size:14px;color:#4a5a6a;margin-bottom:10px}
  table{width:100%;border-collapse:collapse;font-size:13px;margin:10px 0}
  th,td{padding:8px 10px;text-align:right;border-bottom:1px solid #eef1f4;vertical-align:top}
  th{background:#f8fafc;color:#5a6b7b;font-weight:600;white-space:nowrap}
  th:first-child,td:first-child{text-align:left}
  td.l{text-align:left}
  tbody tr:hover{background:#fafbfc}
  .up{color:#c0392b;font-weight:600}.down{color:#27ae60;font-weight:600}
  .tw{overflow-x:auto}
  .chart{width:100%;height:340px}
  .note{background:#fff9e6;border-left:3px solid #f0c040;padding:10px 14px;border-radius:4px;font-size:13px;color:#7a6a30;margin:12px 0}
  .note.warn{background:#fdeeee;border-left-color:#e74c3c;color:#8b3a3a}
  .note.ok{background:#eafaf1;border-left-color:#27ae60;color:#1e6b45}
  .note.blue{background:#eaf3fb;border-left-color:#2c5c8f;color:#1f4e79}
  .legend{font-size:12px;color:#7f8c8d;margin-top:6px}
  .kpi{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:14px 0 4px}
  .kpibox{background:rgba(255,255,255,.10);border-radius:9px;padding:14px 12px;text-align:center;border:1px solid rgba(255,255,255,.14)}
  .kpibox .n{font-size:21px;font-weight:700;letter-spacing:-.5px}
  .kpibox .l{font-size:11.5px;color:#b9cddf;margin-top:4px;line-height:1.4}
  ul,ol{margin:8px 0 8px 22px;font-size:14px;color:#4a5a6a}
  li{margin-bottom:6px}
  .muted{color:#95a5a6;font-size:12px}
  .tag{display:inline-block;padding:1px 8px;border-radius:4px;font-size:11px;font-weight:600;background:#e8f4ff;color:#2c5c8f}
  .tag.g{background:#eafaf1;color:#1e8449}.tag.y{background:#fff4e6;color:#c77c1f}.tag.r{background:#fdeeee;color:#c0392b}
  code{background:#eef2f5;padding:1px 5px;border-radius:3px;font-size:12px}
  .foot{color:#95a5a6;font-size:12px;text-align:center;padding:6px 0 24px}
  .nw{white-space:nowrap}
  .flow{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin:14px 0;font-size:12.5px;text-align:center}
  .flow div{background:#f8fafc;border-radius:8px;padding:10px 8px;border:1px solid #eef1f4}
  .flow b{display:block;font-size:12px;color:#1f3a5f;margin-bottom:3px}
  .flow .g{background:#fdeeee;border-color:#f6d5d1}
  .flow .s{background:#eaf3fb;border-color:#d3e3f2}
  .flow .t{background:#eafaf1;border-color:#cdeada}
</style></head><body><div class="wrap">

<h1>季度定投计划 <span class="tag">v14.4</span> <span style="color:#95a5a6;font-weight:400">/</span> 硬门 + 连续评分</h1>
<div class="sub">每季新增 3,000 元 · 快照 __DATE__ __TIME__ · K 线 __BAR__ __BARNOTE__ · 规格 v__SPECV__（预注册，变更分级见 §十一） · 距季末 __DTOQ__ 个交易日 · 全部数字由 review.py 同源产出 · 非投资建议</div>

<div class="card hero">
  <h2>__HERO__</h2>
  <p style="margin-bottom:12px">__HEROSUB__。架构已从「T0-T8 状态门」换成「<b>硬门 + 连续评分</b>」：硬门只否决不可接受的风险，评分只负责排序。__HERONOTE__</p>
  <div class="kpi">
    <div class="kpibox"><div class="n">__TOTAL__</div><div class="l">总资产<br>现金 __CASHPCT__%</div></div>
    <div class="kpibox"><div class="n">__SMAX__</div><div class="l">硬门通过者最高分<br>Eligibility Floor __FLOOR__</div></div>
    <div class="kpibox"><div class="n">__RC__</div><div class="l">RC50 占比<br>绝对 __RCABS__%</div></div>
    <div class="kpibox"><div class="n">__STYLE2__ / __STYLE1__</div><div class="l">风格组风险 %<br>2 年 / 1 年</div></div>
  </div>
</div>

<div class="card">
  <h2>一、架构：三个职责分离</h2>
  <div class="flow">
    <div class="g"><b>HARD GATES</b>溢价 ≤__PREMCAP__%<br>回撤 ≥15%（DD ≤ −15%）暂停<br>风格组 ≤60%（组内）<br>锁定不买<br>数据质量作废</div>
    <div class="s"><b>SOFT SCORE</b>Trend 30<br>Momentum 30（钟形）<br>Risk 20<br>Diversification 20</div>
    <div class="t"><b>ELIGIBILITY</b>Floor = __FLOOR__<br>Band = max − __BAND__<br>两者同时满足<br>否则 → 现金</div>
    <div><b>EXECUTE</b>按分排序<br>→ 缺口<br>→ 单笔 ≥2,000<br>→ 买入 ≤3,000</div>
  </div>
  <table>
    <thead><tr><th>层</th><th>回答的问题</th><th>典型规则</th><th>能否被「分数高」抵消</th></tr></thead>
    <tbody>
      <tr><td><b>硬门</b></td><td class="l">这个风险我是否根本不该承担？</td><td class="l">溢价（规则 0）、风格组（4/5）、锁定（L）、数据质量（6）、回撤（D）<br><span class="muted">注：单笔 &lt;2,000 不是风险门，是执行规则（规则 2），在最后一格</span></td><td>不能</td></tr>
      <tr><td><b>软分</b></td><td class="l">在可买的里面，哪个现在更值得优先？</td><td class="l">趋势 / 动量 / 波动 / 分散</td><td>能</td></tr>
      <tr><td><b>阈值</b></td><td class="l">今天到底有没有值得买的？</td><td class="l"><b>Eligibility Floor</b> = __FLOOR__（绝对资格线）<br><b>Candidate Band</b> = max − __BAND__（相对候选带）</td><td>—</td></tr>
    </tbody>
  </table>
  <div class="note blue">这三个问题的答案性质不同，混在一张表里就会互相抵消。
    最典型的是 <b>Risk 组件</b>：横截面 IC 是 __ICRISK__（负），单看预测收益像是有害的；但它把 <b>top 20%</b> 的收益标准差从 __SDT__ 压到 __SD1__、5% 尾部从 __CVT__ 改善到 __CV1__。
    <b>用 IC 评价保险，会得出「保险有害」的结论——但保费必须写明：</b>代价是 top 20% 的同日横截面超额从 __EXC_NORISK__pp 降到 __EXC_V1__pp（−__COST__pp/20 日）。
    口径：__POOL__ 个观测、319 只 ETF，取总分前 20%（3,322 条）；标准差与尾部单位均为「20 日收益 %」，尾部＝最差 5% 的均值。</div>
</div>

<div class="card">
  <h2>二、为什么废除状态门：三条证据 ＋ 一条限定</h2>
  <ol>
    <li><b>+4.33pp 里 64% 是时间效应。</b>完整链条：T3b 日原始 20 日收益 <b>5.62%</b>，池化基准 1.29%，差 <b>4.33pp</b>；
      这 4.33pp 中，同日全市场平均（<b>4.05%</b>）比池化基准高出的 <b>2.76pp（64%）</b>来自「那些日子什么都在涨」，
      T3b 相对同日全市场只再多 <b>__CSEX__pp（36%）</b>，这才是选券效应。<span class="muted">（不要用 4.05/4.33=94% 解读——分母不是超额，是绝对收益。）</span></li>
    <li><b>一个季度撑起全部结论。</b>2025Q3 一季贡献 <b>__TOPQS__%</b> 的观测；剔除后横截面超额 <b>__EXQ__pp</b>、胜率 __EXQW__%。2026 样本外 <b>__OOS26__pp</b>。</li>
    <li><b>在 5 只标的的菜单上，它几乎不投。</b>政策层回测的 5 个季度里，状态门只放行 <b>__M0T__ 次</b>买入。
      <b>这是「上限」不是「预期」</b>：该回测（Gate-Redesign 政策层）没有逐日溢价序列，等于假设溢价门永远通过；
      现在可以用 <code>etf detail --date</code> 补月度采样（26 个月，见 <code>research/premium/</code>），但补不出「当日是否可申购」。实际能买的次数只会更少。
      它不只是在防止错误投资，也在阻止资产配置发生——<b>「只稀释不卖出」的前提是「有钱投得出去」。</b></li>
  </ol>
  <div class="note warn" style="margin-bottom:0">同日置换检验 p&lt;0.002 只说明：<b>全样本存在统计可识别的横截面关联，但稳定性和样本外表现不足以支持其作为交易硬门。</b>
    所以正确的处理不是删掉它，而是<b>降级为描述性特征</b>——报告里仍然显示 T 码，但它不再决定买卖。</div>
</div>

<div class="card">
  <h2>三、今日评分</h2>
  <div class="tw"><table>
    <thead><tr><th>标的</th><th>Trend</th><th>Mom</th><th>Risk</th><th>Div</th><th>ΔRC50</th><th>合计</th><th>缺口</th><th>判定</th></tr></thead>
    <tbody>__SCOREROWS__</tbody>
  </table></div>
  <div id="c1" class="chart"></div>
  <div class="legend">堆叠＝四个分项之和（0–100）。红色虚线为 <b>Eligibility Floor __FLOOR__</b>。</div>
  <div class="note">__DIVNOTE__</div>
  <div class="legend">注：合计按未取整的分项相加后取整，与表内四个一位小数分项直接相加可能差 0.1。</div>
  <div class="note"><b>打分用的是哪只券？</b>表中代码＝该腿的<b>代表标的</b>（同指数组内可申购、溢价最低者）。
    Trend / Momentum / Risk 用<b>该代表标的自己的场内价格序列</b>算；状态（T 码）用<b>底层指数</b>（usNDX / usINX）算，
    因为场内价含溢价、会把溢价扩张读成趋势；缺口用<b>整条腿的市值</b>算（含该腿已持有的其他代码）。
    所以「溢价看 A、分数看 B」在同一腿内不会发生——溢价落选的那只只作为替代品列在组内。<br>
    <b>「可申购优先」的含义：</b>指 <code>etf detail</code> 的 <code>purchaseStatus</code> 不是「不可申购」。
    对场内 ETF 来说它不决定你能不能买（二级市场随时可买），而是决定<b>一级市场套利是否存在</b>——不可申购的份额没有套利盘压价，
    溢价通常更高、也更难收敛，所以排序时把它排在后面。</div>
  <div class="note">目标权重合计 <b>__TGTSUM__%</b>（20+20+15+15+10），剩余 __CASH_TGT__% 是<b>目标现金</b>，不是闲置。两个等式分开写：
    <div style="margin:8px 0 0 12px;font-variant-numeric:tabular-nums">
      持仓 __HOLDSUM__ ＋ 现金 __CASHNEWAMT__ ≈ <b>__CAPTOT__</b>（注入后总资产）<br>
      持仓 __HOLDSUM__ ＋ 缺口 __GAPSUM__ ≈ <b>__TGTVAL__</b> ＝ __TGTSUM__% × __CAPTOT__
    </div>
    缺口之和（__GAPSUM__）不等于可用现金（__CASHNEWAMT__），因为现金本身就是配置的一部分。<br>
    <b>注意 __GAPSUM__ 里含上证50 的负缺口（__LOCKGAP__，超配、不可投）</b>，可执行的正缺口合计是 <b>__GAPPOS__</b>，
    不要把它读成「这季需要投入 __GAPSUM__ 元」。</div>
</div>

<div class="card">
  <h2>四、硬门判定</h2>
  <div class="tw"><table>
    <thead><tr><th>标的</th><th>溢价（估算）</th><th>否决原因</th><th>结果</th></tr></thead>
    <tbody>__GATEROWS__</tbody>
  </table></div>
  <p><b>「锁定不买」的定义：</b>上证50 在 <code>plan_state.json</code> 中 <code>locked=true</code>，属于
    <b>菜单政策</b>而非风险门——它不参与评分排序，也不占用候选名额。触发条件写死为「该标的 locked」，与缺口正负无关；
    缺口 __LOCKGAP__ 元只是结果，不是原因。任何要解除锁定的动作都必须改配置文件，不能由评分或规则自行放开。</p>
  <p><b>溢价门是唯一「每条腿都要查」的硬门。</b>QDII 场内价 = 净值 + 溢价；场外联接基金几乎全部暂停申购、或限额低到个位数，
    套利链条断开，溢价既可能长期维持，也可能在额度放开后的几天内收敛。__PREMNOTE__</p>
  <p class="muted"><b>表中「溢价（估算）」全部是估算净值口径</b>（规则 0，v1.4），组内那一行同样是估算值、判定取组内最低。
     静态→估算对照：标普 __PRLEG_SPX__；纳指 __PRLEG_NDX__；黄金 __PR_GOLD__。两者的差可正可负：底层这几天<b>下跌</b>时估算值更高（更严），<b>上涨</b>时更低（可能放宽）。</p>
  <p class="muted">取值规则：同指数有多只 ETF 时，<b>只取组内（可申购优先）溢价最低者</b>作为该腿的代表（表中带 <code>*</code>）。</p>
  <div class="note warn" style="margin-bottom:0"><b>更正：溢价门现在可以回测了。</b>原报告写「接口不提供历史 NAV 序列」是错的——
    <code>etf detail &lt;code&gt; --date &lt;日期&gt;</code> 能返回当日 <code>closePrice</code> 与 <code>nav</code>。
    26 个月采样（<code>research/premium/</code>）显示：溢价中位 2.5~4.7%，≤1.5% 的月份占 27%，但 <b>2025-10 之后连续 12 个月没有一个月低于 2.2%</b>。
    这就是 1.5% 的门过去一年一次都没开的原因，也是 2026-10-22 把它调成 5.0% 的依据。</div>
</div>

<div class="card" style="border:2px solid #c0392b">
  <h2 style="color:#c0392b">五、本季结论</h2>
  <p style="font-size:15px"><b>__HEADLINE__</b></p>
  <p>__VERDICT__</p>
  <div class="note warn"><b>时点说明：距季末 __DTOQ__ 个交易日，这是季中观察，不是正式决策。</b>
    正式决策在 2026-12-31 收盘后做，届时溢价可能已收敛。
    （参考：2026-09-30 若只看全池分数，最高 __DEC0930__ 会触发买入。但<b>当时没有留下决策记录</b>——
    <code>review_history.json</code> 只有 2026-10-21 起的两条，v13 报告里唯一一次逐标的溢价实测是 <b>2026-10-21</b>（四只纳指 10%~16%），不是 09-30。
    所以这一格<b>缺的是记录，不是数据</b>：即使现在回补当天的静态溢价，也只能得到「当时的价格与净值」，回补不了「当时是否可申购」。
    本报告不据此声称「错过了一次买入」。）</div>
  <div class="note">__TAILNOTE__</div>
</div>

<div class="card">
  <h2>六、组合风险</h2>
  <div class="kpi" style="grid-template-columns:repeat(4,1fr)">
    <div class="kpibox" style="background:#f8fafc;border:1px solid #eef1f4"><div class="n" style="color:#1f3a5f">__SD__%</div><div class="l" style="color:#7f8c8d">σp（组合波动）</div></div>
    <div class="kpibox" style="background:#f8fafc;border:1px solid #eef1f4"><div class="n" style="color:#1f3a5f">__RC__%</div><div class="l" style="color:#7f8c8d">上证50 风险占比</div></div>
    <div class="kpibox" style="background:#f8fafc;border:1px solid #eef1f4"><div class="n" style="color:#1f3a5f">__RCABS__%</div><div class="l" style="color:#7f8c8d">绝对风险贡献</div></div>
    <div class="kpibox" style="background:#f8fafc;border:1px solid #eef1f4"><div class="n" style="color:#1f3a5f">__DD__%</div><div class="l" style="color:#7f8c8d">回撤（取较深口径）<br>__DDBOX__</div></div>
  </div>
  <p>风格组（上证50＋红利低波）风险：<b>2 年 __STYLE2__% ／ 1 年 __STYLE1__%</b>。__STYLENOTE__</p>
  <div class="note">RC50 占比与绝对贡献要一起看：单独看占比会被「加高波动资产」机械稀释。
    251 日滚动窗口里风格组最低仍 62.1%、从未低于 60%——所以规则 4/5 的约束与窗口选择无关。</div>
  <div class="note warn"><b>回撤口径：</b>总资产口径（__DDT__%，峰值 __PEAK__ 含历次注资）会被每季 3,000 元的现金注入机械抬高，
    <b>系统性低估回撤</b>。因此回撤门取「总资产」与「持仓市值」（__DDHTXT__，峰值 __PEAKH__）中更深的那个。
    持仓口径对买入同样会抬高峰值，所以它也不是严格的资金流中性口径；真正干净的做法是用 v12 的双口径 NAV（按成交流水回放），当前未接入。__DDHNOTE__</div>
</div>

<div class="card">
  <h2>七、阈值的证据：只验证行为，不验证收益</h2>
  <p>下图是「五只标的中最高分（<b>未扣硬门</b>）」在过去 __THN__ 个交易日的通过率。<b>在评分层里，只有 Eligibility Floor 60 能产生「不买」</b>——但硬门可以先一步独立否决，今天的 4/5 就是这么被挡的；
    Candidate Band（max − __BAND__）两层都挡不住买入——当季最高分天然满足它，它只把候选集从 4 只收窄到约 2 只。
    注意两者的分母不同：<b>历史表的「全池最高分」＝政策层回测里 4 只候选的最高分</b>，而<u>今天</u>的「硬门通过者最高分」只算通过硬门的腿；
    两者不可直接比，后者才决定本季买不买。</p>
  <div class="note warn"><b>这些「通过率」是上限，不是投出率。</b>历史上只有月度溢价采样（26 个月），没有逐日序列，也补不出「当日是否可申购」；
    __TODAYLINE__
    因此下文「5 个决策日里 4 次会买」只能读作<b>「分数这一关会放行几次」</b>，不能读作「V1 每年能投出去几次」。</div>
  <div id="c2" class="chart"></div>
  <div class="tw"><table>
    <thead><tr><th>Eligibility Floor</th><th>有候选的交易日占比</th><th>读法</th></tr></thead>
    <tbody>__THRROWS__</tbody>
  </table></div>
  <h3>五个历史决策日：最弱的季度长什么样</h3>
  <div id="c3" class="chart" style="height:260px"></div>
  <div class="tw"><table>
    <thead><tr><th>季度末</th><th>全池最高分<br><span style="font-weight:400">未扣硬门</span></th><th>≥60 的候选数</th><th>≥70 的候选数</th><th>分数关放行？<br><span style="font-weight:400">不代表最终会买</span></th></tr></thead>
    <tbody>__DECROWS__</tbody>
  </table></div>
  <div class="note ok" style="margin-bottom:0">下一步要看的是：在 <b>≥4 个新的季度决策点</b>之前，不得用收益对 V1 做「优于/劣于」判断。
    计数起点是 <b>2026Q4</b>（本季为第一次），随后 2027Q1／Q2／Q3，<b>最早 2027Q3 末</b>才能凑满 4 个。
    <span class="muted">注意不要和 V1-SPEC §6 的「8 个决策点」混淆：8 个是<b>改权重/调阈值</b>的门槛，4 个是<b>允许用收益评判 V1</b> 的门槛，两者用途不同。</span>
    复评只看行为指标：符号一致性、<b>扣硬门后的真实投出率</b>、现金比、RC50 方向、纪律偏差。<b>60 与 __BAND__ 是预注册候选值，没有收益验证。</b></div>
</div>

<div class="card">
  <h2>八、执行规则</h2>
  <table>
    <thead><tr><th>#</th><th>规则</th><th>证据等级</th></tr></thead>
    <tbody>
      <tr><td>0</td><td class="l"><b>溢价门</b>：<b>估算净值口径</b>的溢价（v1.4）&gt; __PREMCAP__% 一律不买；同指数取组内（可申购优先）最低溢价者；折价不构成门槛</td><td>B 风控政策</td></tr>
      <tr><td>1</td><td class="l"><b>金额</b>：每季 3,000，单笔 ≤3,000，缺口按投入后总资产重算，不跨季结转</td><td>B</td></tr>
      <tr><td>2</td><td class="l"><b>最小额</b>：单笔 &lt;2,000 跳过（5 元佣金 = 0.25%）</td><td>B</td></tr>
      <tr><td>3</td><td class="l"><b>Eligibility Floor</b> = __FLOOR__（绝对资格线）＋ <b>Candidate Band</b> = max − __BAND__（相对候选带）。
        两个条件的 <b>max 一律指「硬门通过者中的最高分」</b>，不是全池最高分（今天两者差 __GAPMAX__ 分）。<b>评分层里只有 Floor 能产生「不买」；硬门可独立否决；Band 只收窄候选集</b></td><td>C 待验证（行为已验证）</td></tr>
      <tr><td>4</td><td class="l"><b>风格组</b>：60% 上限约束组内标的——<b>红利低波</b>与<b>上证50</b>都算。上证50 当前 <code>locked=true</code>（规则 L），锁定优先于本规则；若将来解锁，它同样受 60% 限制，不能因为「核心指数」豁免</td><td>B</td></tr>
      <tr><td>5</td><td class="l"><b>双窗口</b>：2 年与 1 年均低于 60% 才放行<b>组内标的（红利低波 ＋ 上证50）</b></td><td>B</td></tr>
      <tr><td>6</td><td class="l"><b>数据质量</b>：报价缺失 / K 线不足 60 根 / 接口异常 → <b>本次评估作废</b>（不静默降级、不部分计算）。脚本遇到这类情况直接退出码 1。<br>
        <span class="muted"><b>作用范围（v14.4 写明）</b>：只对<b>代表标的</b>（真正参与判定与下单的那只）作废；<b>组内备选</b>取不到溢价时只跳过该只、不影响本次评估——</span>
        否则一只备选接口抖动就会让整季评估作废，与「不静默降级」的本意相反。</td><td>B</td></tr>
      <tr><td>L</td><td class="l"><b>锁定（菜单政策，非风险门）</b>：<code>plan_state.holdings[].locked</code> 为真的标的不参与排序、不占候选名额、不可由评分放开。当前只有上证50</td><td>B</td></tr>
      <tr><td>D</td><td class="l"><b>回撤</b>：回撤幅度 <b>≥15%（Drawdown ≤ −15%）</b> → 暂停全部买入；收窄至 <b>&gt; −10%</b> 且复核通过后恢复。
        回撤取「总资产」与「持仓市值」两口径中<b>更深</b>的一个（见第六节）</td><td>B</td></tr>
    </tbody>
  </table>
  <h3>资金分配顺序（规则 1–3 的补充）</h3>
  <ol>
    <li>取候选集，按 Score 降序（分差 &lt;1 时比缺口）；</li>
    <li><b>按顺序逐个尝试</b>：对每只算 <code>min(3,000, 缺口)</code> 并以 100 份取整，若金额 ≥2,000 即下单；</li>
    <li>若某只不足 2,000，<b>顺延到下一只</b>（不是直接放弃本季）；</li>
    <li><b>不做拆分</b>——每季至多一笔，不允许把 3,000 拆成两只各 1,500。</li>
  </ol>
  <p class="muted">下单时点：季末最后一个交易日收盘后计算，下一交易日 14:45 之后下单（唯一一笔异常滑点 +76.8bps 来自盘中追价）。</p>
</div>

<div class="card">
  <h2>九、与 v13 的差异</h2>
  <div class="tw"><table>
    <thead><tr><th>项目</th><th>v13（状态门）</th><th>v14.4（V1）</th></tr></thead>
    <tbody>
      <tr><td>买不买由什么决定</td><td class="l">T 码 ∈ {T3b,T4}（分散腿放宽到 T1+）</td><td class="l">Eligibility Floor __FLOOR__ ＋ Candidate Band max − __BAND__</td></tr>
      <tr><td>T 码的角色</td><td class="l">硬门（有否决权）</td><td class="l">描述性特征（只展示）</td></tr>
      <tr><td>硬门</td><td class="l">溢价 / 回撤 / 风格组</td><td class="l"><b>硬门（扩充）</b>：回撤改为「总资产 / 持仓市值」双口径取更深者；<b>新增</b>锁定（菜单政策）与数据质量作废；
        <b>溢价门 1.5% → 5.0%，并改为同指数组内取最低溢价</b></td></tr>
      <tr><td>候选排序</td><td class="l">缺口最大者</td><td class="l">分数优先，分差 &lt;1 再比缺口</td></tr>
      <tr><td>「恢复」概念</td><td class="l">A 溢价收敛 / B 黄金转 T1</td><td class="l">无——每季独立按分数判定</td></tr>
      <tr><td>证据基础</td><td class="l">T3b +4.33pp（池化基准、样本内）</td><td class="l"><b>V1 自身</b>：Trend IC __ICTREND__、总分 IC __ICTOTAL__；Risk 把 top 20% 标准差 __SDT__→__SD1__、尾部 __CVT__→__CV1__（代价 __COST__pp）；
        Floor 60 在 300 日样本里 __PASS60__% 有候选、在最弱季 2026Q1 挡住</td></tr>
    </tbody>
  </table></div>
  <div class="note warn"><b>本版（V1）的证据不是 T3b 的 +1.57pp。</b>那是<b>被本版降级的方案</b>的证据，且它自身在剔除 2025Q3 后为 −0.52pp、2026 为 −1.44pp。
    用一份「三段里只有一段为正」的证据给新方案背书，逻辑上不成立。</div>

  <h3>同一套分段检验，对 V1 自己也做一遍</h3>
  <p>要避免双重标准，V1 必须接受和 T3b 完全相同的切法：全样本 → 剔除 2025Q3 → 2026 样本外。
    下表是各分项与总分的分日秩相关 IC（只用当日 ≥20 只的稠密横截面，括号内为 IC 均值的 t 值）。
    三段的采样日分别是 __SDAY0__ / __SDAY1__ / __SDAY2__ 个，但能凑出 ≥20 只横截面的只有 __ICN0__ / __ICN1__ / __ICN2__ 个——这就是 IC 的样本量。</p>
</p>
  <div class="tw"><table>
    <thead><tr><th>分项（权重）</th><th>全样本<br><span style="font-weight:400">__ICN0__ 个 IC 日<br>t → NW t</span></th>
      <th>剔除 2025Q3<br><span style="font-weight:400">__ICN1__ 个 IC 日<br>t → NW t</span></th>
      <th>2026 样本外<br><span style="font-weight:400">__ICN2__ 个 IC 日<br>t → NW t</span></th><th>读法</th></tr></thead>
    <tbody>__SEGROWS__</tbody>
  </table></div>
  <div class="note warn"><b>t 值必须看 NW 那一列。</b>IC 日平均间隔 <b>__GAP0__ 个交易日</b>，而前瞻窗口是 <b>20 日</b>——相邻 IC 的收益窗口重叠约 4 倍，普通 t 明显偏大。
    表中同时给出普通 t 与 Newey-West t（滞后 __NWLAG__ 期）。<b>全样本 Trend 的普通 t=2.04 是唯一过 2 的数字，NW 修正后只剩 __ICNWT2__；其余各项的 NW t 全部 ≤1.07。</b>
    所以「V1 未经验证」不是措辞保守，是数字本身就这样——按普通 t 不该称显著，按 NW t 更不该。</div>

  <h3>稳健性：换一种方差口径会怎样</h3>
  <div class="tw"><table>
    <thead><tr><th>口径</th><th>全样本</th><th>剔除 2025Q3</th><th>2026 样本外</th></tr></thead>
    <tbody>__ROBROWS__</tbody>
  </table></div>
  <div class="note">上表是<b>总分的 t 值</b>。Bartlett 权重在 L=3 时第 3 期只剩 0.25、会低估方差，
    所以同时给等权（Hansen-Hodrick）与 NW(8) 作对照：<b>四种口径下总分 t 均 ≤1.10，没有任何一段接近 2</b>。
    <span class="muted">NW(8) 反而略高于 NW(3)（1.10 vs 1.07），不是实现错误：总分 IC 的自相关 ρ₁…ρ₈ ＝ __ACF__，
    从 ρ₄ 起转为负值，远端负自相关抵消了前面的正自相关，所以多算几期反而让方差略降。HH(3) 最低（0.92）与理论一致——
    它把第 3 期权重从 0.25 提到 1.0。</span>
    非重叠子样本每 4 个 IC 日取 1 个、4 种起点各算一次——它<b>不是更严格的 t 检验</b>（每段只剩 6~14 个点，t 没有信息量），
    只回答「换一个起点，符号还正不正」：全样本 <b>4/4 正</b>、剔除 Q3 <b>3/4 正</b>、2026 <b>2/4 正</b>。<br>
    <span class="muted">局限：IC 日间隔不是固定的（平均 5.0 日），lag 期数按平均间隔近似；严格做法是按实际日期判断两期收益窗口是否重叠（gap &lt; 20 个交易日）。</span></div>
  <div class="note"><b>结论必须照实写：</b>三段的 IC <b>均值</b>都为正（trend / momentum / 总分），<b>但幅度、显著性和符号稳定性都由 2025Q3 支撑</b>——
    总分 IC 从全样本 __ICTOTAL_S__（普通 t=__ICTOTT__、<b>NW t=__ICNWT__</b>）掉到剔除后 __ICTTOTEX__（NW t=__ICNWEX__）、2026 __ICTTOT26__（NW t=__ICNW26__）。
    更关键的是<b>非重叠子样本的符号</b>：2026 年 4 个起点里<b>只有 2 个为正</b>，剔除 2025Q3 是 3/4——<b>「符号三段不翻」只对均值成立，对符号本身不成立</b>。
    这和 T3b 不是两种证据，是同一段行情下的同一种证据，只是均值方向稳定一点。
    <b>因此 V1 继续运行的依据是「预注册 + 按行为指标复评」，而不是「符号已被验证」。</b></div>
  <div class="note warn"><b>两个分项没有独立证据，必须点名：</b>
    <b>Momentum（权重 30）</b>的全样本 IC 只有 __ICMOM__（t=__ICMOMT__），虽然三段均值同号但幅度微弱；
    <b>Diversification（权重 20）</b>连 IC 都算不出来——它依赖组合持仓，信号层（319 只 ETF 横截面）无法定义；在政策层它又恒等于 20（饱和），<b>横截面方差为零</b>。
    也就是说 <b>50 分权重里有 20 分完全没有横截面证据</b>，这是 V1 目前最薄弱的地方，见第十节。</div>
  <div class="note blue" style="margin-bottom:0">旧报告仍保留在 <code>reports/etf/allocation/20261021-季定投计划.html</code>，作为历史决策存档；
    其中「规则 3 状态门」已被本版取代，引用时请注意。</div>
</div>

<div class="card">
  <h2>十、局限与失效条件</h2>
  <ul>
    <li><b>IC 的适用范围被外推过。</b>第九节所有 IC 都来自 <b>319 只 ETF 的横截面</b>（每日稠密日 ≥20 只），
      而本计划的菜单只有 <b>5 只，能评分的最多 4 只</b>。「在 319 只里排前 20%」和「在 4 只里排第一」不是同一个问题——
      横截面 IC 为正，<b>不保证 4 只里挑出来的那只优于另外三只</b>。政策层 5 个决策点就是这个外推的唯一实测，而它不可判定。
      这是 V1 从「研究结论」到「下单动作」之间最大的一道缝。</li>
    <li><b>权重未经证据校准。</b>30/30/20/20 是<b>预注册</b>值，不是拟合结果：Momentum 的全样本 IC 只有 __ICMOM__（NW t=__ICMOMNW__），
      却与 Trend 同权 30；Div 的 IC 根本算不出来，却占 20。这就是为什么现在调权重更危险——<b>没有一段独立验证能告诉你该往哪调</b>。</li>
    <li><b>Div 分项有设计缺陷（未修）。</b>它只看 RC50 的改善，不看风格组：红利低波买入后 RC50 下降（拿满 20 分），
      却同时推高本来就 __STYLE2__% 的风格组风险——<b>分散分项在奖励一个加剧集中度的动作</b>。
      不立即改的原因：改 Div 会改变合格集，属模型变更（V1-SPEC 第 6 节）。
      候选修法：① Div 输入改为 max(−ΔRC50, −Δ风格组)；② 风格组成员 Div 封顶（如 ≤5 分）。二者都需要样本外验证。</li>
    <li><b>Div 在当前现金比例下饱和。</b>任意非上证50 的 ΔRC50 都在 −__DLO__~−__DHI__pp（本季按标的实测），远超规格 −0.15，所以 Div 恒为 20，
      排序不受影响但 <b>Floor __FLOOR__ 实际等价于核心分 ≥40</b>。第七节的 300 日校准样本同样是「Div 饱和」状态，口径一致；
      但现金降到 10% 以下后 Div 会重新有区分度，Floor 的等效核心分会随之上移，届时必须重新校准。</li>
    <li><b>回撤口径不干净。</b>总资产口径会被注资抬高、低估回撤；持仓口径会被买入抬高。当前取两者较深者，仍非严格的资金流中性口径。
      正解是 v12 的双口径 NAV（按成交流水回放），尚未接入。</li>
    <li><b>政策层数字的口径。</b>「RC50 __RC50A__% vs __RC50B__%」出自 Gate-Redesign 政策层回测：
      初始 48,472 元、5 次季度决策、累计投入 63,472 元、2025-09~2026-10、250 日协方差窗口、<b>未计溢价门</b>；
      与今天组合的 RC50 __RC__% 不是同一时点、也不是同一资金规模，不能直接比较。</li>
    <li><b>政策层样本极短。</b>5 个季度决策、期末收益差 647 元——不可判定。只有 RC50 的方向差异有结构性含义。</li>
    <li><b>溢价的分母口径（v1.4 起改为「始终估算」，不再分误差带）。</b>可用 <code>etf detail --date</code> 取历史 NAV 做月度采样（26 个月，见 <code>research/premium/</code>），
      但<b>没有逐日序列、也补不出「当日是否可申购」</b>。<code>closePrice</code> 是当日价，<code>nav</code> 却是「最近一期已公布净值」，
      两者<b>不同日</b>，所以 <code>closePrice/nav − 1</code> 是方向性有偏的读数：下跌中低估、上涨中高估。
      <b>两类标的的偏误来源不同，不能套用同一套误差带：</b><br>
      ① <b>QDII</b>：净值滞后 1~3 个交易日（美股时差）。<b>v14.2 写的「±1~2pp」被本期实测否掉了</b>——
      静态值与估算值相差 <b>标普 __DSPX__、纳指 __DNDX__</b>（正数＝估算更高）。本期对照：__PRLEG_SPX__；__PRLEG_NDX__。<br>
      ② <b>境内商品（黄金）不是 QDII，但同样有分母滞后</b>：净值披露晚 1~3 日，而金价这两天在跳涨。
      <b>但不能用「四只黄金 ETF 静态溢价取中位数相减」来处理</b>——那按构造让中位那只的估算溢价恒≈0，
      真出现板块性溢价（申购受限、短时供需失衡）时，这道门会永远不触发，与「用场内价推净值」是同一类错误。
      也<b>不做估算</b>：<code>kline spAU9999</code> 返回空，唯一能取到的 <code>usGLD</code> 与上金所不同步
      （本期 GLD 两日 −0.15%，同期上金所约 +4%），硬套会得到 −0.86% 这种低于「正常 ±0.3%」的值。
      因此黄金保留静态值并标「静态（未缩放）」，当作<b>上界</b>使用。
      四只静态值几乎相同（本期彼此差 &lt;0.3pp）只作<b>诊断依据</b>——说明「大概率是滞后」，<b>不能当计算方法</b>。
      本期：__PR_GOLD__。<br>
      <b>方法（v1.6）：</b><br>
      ① <b>先量滞后，不猜。</b>把 <code>etf detail --date</code> 逐日拉出来比对 <code>nav</code>：本期 nav 冻结在 <b>12-04</b>
      （12-07 / 12-08 返回同一个值），即滞后 <b>2 个交易日</b>，QDII 与境内标的一致。<br>
      ② <b>QDII 仍估区间。</b><code>est_nav = nav × 指数(当日) / 指数(t−lag)</code>，lag ∈ {1,2,3}。
      接口不给「净值日期」字段，滞后只能推断，所以不给点值。<b>用 disc 反推日期是错的</b>——
      <code>disc = close(d)/nav − 1</code> 在净值日 d 恒成立，拿 <code>nav×(1+disc)</code> 去 K 线里匹配，
      等于假设「净值日溢价≈0」；对常年 7~15% 溢价的 QDII 直接失效，只会匹配到碰巧价格相近的日子
      （上一版据此把 518880 误判成 12-01，滞后 5 日）。<br>
      ③ <b>区间跨过 5% 判「不确定」、按上界（否决）处理</b>：不确定性不能只由「放行」一方承担。<br>
      ④ <b>黄金与境内股票不估算。</b>没有可靠代理：<code>kline spAU9999</code> 返回空；
      <code>usGLD</code> 与上金所不同步（本期 GLD 两日 −0.15%，同期上金所约 +4%）。硬套代理会算出
      −0.86% 这种低于「正常 ±0.3%」的值，比不估算更糟。这两类保留<b>静态值</b>、标「静态（未缩放）」，
      并明确它是<b>上界</b>：金价上涨时静态值偏高，只会更严、不会误放行。门槛 5.0% 不变。
      <b>注意不能用场内价去推净值</b>——那样算出来的溢价恒等于 0，复核会必然通过。<br>
      <b>已知不对称（v14.2 及以前）</b>：旧规则只要求复核「误差带内的<b>否决</b>」，对<b>放行</b>不复核——
      同一个带内读数，作为否决会被复核、作为放行不会，这是条文自身的不对称，与当天恰好有几只无关。
      v1.4 用「始终估算」消除这个不对称。<b>但它不是纯澄清</b>：误差是双向的，下跌市估算值更高（更严），
      上涨市更低（可能放宽），按 §6b 属<b>放宽判据</b>，<b>记为第二次预注册违反</b>（见 V1-SPEC §8.1 与变更记录 v14.4），
      不作为澄清处理。</li>
    <li><b>QDII 用场内价算协方差</b>（已用指数代理做 lag1 修正），仍含跟踪误差与汇率缺口。</li>
    <li><b>投出率不可预期。</b>第七节的「5 季 4 次」是分数关的上限，未扣硬门。__TODAYWHY__</li>
    <li><b>失效条件 ①（Floor 过严）</b>：连续 4 个季度「有候选但分数都不足 Eligibility Floor」→ 按 V1-SPEC 第 6 节走变更，不当场下调。</li>
    <li><b>失效条件 ②（硬门长期否决）</b>：连续 4 个季度「硬门把候选压到 ≤1 只」且现金占比持续上升（>45%），
      说明问题不在评分而在菜单/门槛结构——此时应复核 60% 风格组上限与 QDII 溢价容忍度，<b>而不是继续调评分</b>。
      本季现金 __CASHPCT__%，注入后 __CASHNEW__%，距离该阈值尚有余量但方向不利。
      <b>注：两个失效条件只在特定路径上重合。</b>① 要求「有候选但都不足 60 分」；② 要求「硬门把候选压到 ≤1 只」且现金 &gt;45%。
      零候选（硬门全否）只触发 ②；多只过硬门但都不足 60 只触发 ①；两者重合需要「硬门压到 ≤1 只、剩下的那只又不足 60 分」。
      <b>今天恰好是后者</b>：硬门只放行黄金一只、30.0 分。按不买路径外推（现金占比依次 __CASHPATH__），
      第 4 个季度越过 45% 时确实与「连续 4 季候选 ≤1 只」同期发生——但这是<b>这条路径</b>的性质，不是两个条件的逻辑蕴含。
      读法仍是「4 个季度不买就重检门槛」，只是别把它说成两个独立警报。</li>
    <li><b>IC 序列的远端负自相关没有解释，而且显著性被高估过。</b>§九 里 ρ₇ = −0.38、ρ₈ = −0.41。
      按白噪声算，n = 56 时标准误约 0.13，看起来像 3σ；但这条序列 ρ₁ = 0.68，自相关很强，必须用 Bartlett 放大：
      <code>SE = √(1 + 2Σρₖ²) / √n</code>，取 k = 1~6 得 √2.41 ≈ 1.56，<b>SE ≈ 0.21</b>。于是
      ρ₇ ≈ <b>−1.8σ</b>、ρ₈ ≈ <b>−2.0σ</b>——<b>处在边缘，不构成显著证据</b>。
      「远端负自相关来自 2025Q3」只是一个<b>假说</b>，不能算独立证据；支撑「结论依赖 2025Q3」的仍是 §九 的分段 IC 对比。
      实务含义：NW(8) 比 NW(3) 高 0.03 这件事更没信息量，不要拿它当论据。</li>
  </ul>
  <div class="note blue" style="margin-bottom:0"><b>一句话定性（三部分分开看，不要一句话抹平）：</b>
    <b>收益排序能力</b>——未被验证，也未被证伪；<b>风险压缩效果</b>——有样本内证据（Risk 把 top 20% 标准差 10.53 → 8.20、
    尾部 −20.80 → −12.32，代价是超额 −0.12pp/20 日），它本来就不靠 IC 证明；
    <b>硬门</b>——是独立的风控政策（B 级），正当性不依赖评分有没有效。
    继续运行的依据是「预注册 + 按行为指标复评」，<b>2027Q3 前不以收益评判</b>。</div>
</div>

<div class="card">
  <h2>十一、变更记录</h2>
  <table>
    <thead><tr><th>版本</th><th>日期</th><th>变更</th></tr></thead>
    <tbody>
      <tr><td>v14.4</td><td class="nw">2026-12-08</td><td class="l"><b>黄金代理、判定方向与治理更正</b><br>
        ① 黄金弃用「同底层 4 只静态溢价中位数扣滞后」——按构造让中位那只溢价恒≈0，板块性溢价时门永不触发；
        改用金价代理 <code>usGLD</code> 缩放，并先用 <code>disc</code> 反推<b>净值日期</b>（本期 518880 = 12-01），区间收敛为点值。<br>
        ② 「取区间下限」改为「<b>区间跨 5% 判不确定、按上界否决</b>」——原写法把不确定性单方面推给放行方，等于把上轮消除的不对称换个形式带回来。<br>
        ③ 「±1~2pp 误差带」作废：本期静态与估算相差 标普 __DSPX__、纳指 __DNDX__。<br>
        ④ 硬门表列名统一为「溢价（估算）」，补静态→估算对照；锁定的标的显示「不计算（锁定）」而不是「—」。<br>
        ⑤ 规格版本号：<code>v1_spec.json</code> 1.3 → <b>1.5</b>（方法确有变化，见 ⑨），页眉 / 规则 0 / 第十节同源。<br>
        ⑥ 规则 6 写明作用范围：数据缺失只对<b>代表标的</b>作废，组内备选跳过即可。<br>
        ⑦ 恢复 v14.2 变更记录原文（删除线标注），勘误不改写历史。<br>
        ⑧ <b>治理更正</b>：v14.3 只做 §8 登记、未按违反处理，与 v14.2 的先例不一致 →
        本次<b>记为第二次预注册违反</b>。可减轻事实：本期 QDII 估算值全部更高、黄金两种口径都 &lt;5%，
        <b>没有任何判定被放宽</b>；但机制上仍可能放宽（上涨市），故不豁免。<br>
        ⑨ <b>「用 disc 反推净值日期」作废</b>：<code>disc = close(d)/nav − 1</code> 在净值日恒成立，
        拿 <code>nav×(1+disc)</code> 匹配 K 线等于假设「净值日溢价≈0」——对常年 7~15% 溢价的 QDII 失效，
        本期把 518880 误判成 12-01（滞后 5 日），算出 −0.86%。改为<b>比对 <code>--date</code> 的 nav 序列</b>
        （实测冻结在 12-04、滞后 2 日），QDII 回到 lag1~3 区间；黄金与境内股票因无可靠代理，
        <b>不估算、保留静态并标「静态（未缩放）」</b>，作为上界。<br>
        <b>放宽评估（针对反推日期）</b>：该方法曾把黄金从 +3.87% 变成 −0.86%，机制上会放宽 → 与 ⑧ 合并计入
        <b>同一次预注册违反</b>，不单独豁免。</td></tr>
      <tr><td>v14.3</td><td class="nw">2026-12-08</td><td class="l"><b>溢价口径变更（可能放宽）</b>：溢价不再用 <code>closePrice/nav</code> 的静态值，
        改为<b>始终用估算净值</b>重算（QDII 按底层指数 lag1~3 区间缩放、判定取下限）。门槛 5.0% 数值不变。<br>
        理由：分子（当日价格）与分母（最近一期净值）不同日，静态值方向性有偏；且旧规则只复核「误差带内的否决」、对放行不复核，本身不对称。
        登记于 V1-SPEC §8.1。<span class="muted">（当时未按「预注册违反」处理，与 v14.2 先例不一致——已在 v14.4 更正，不改写本行。）</span><br>
        <b>同批勘误</b>：① 黄金不属 QDII 误差带，单列；②「RC50 拉低 1.7~2.3pp」改为按标的实测 −__DLO__~−__DHI__pp；
        ③ ρ₇/ρ₈ 显著性按 Bartlett 重算为 −1.8σ/−2.0σ（原「3σ」高估），2025Q3 归因降为假说；
        ④「两个失效条件会同时触发」改为「在本条路径上重合」；⑤ 收敛损失参照区间 0.5~2.5 → 0.3~2.5pp；
        ⑥ 缺口合计补注正缺口 __GAPPOS__。</td></tr>
      <tr><td>v14.2</td><td class="nw">2026-10-22</td><td class="l"><b>溢价门定标</b>（放宽，一次性）：1.5% → 5.0%；同指数改为「组内（可申购优先）最低溢价」。
        依据：26 个月实测（<code>research/premium/</code>）显示 ≤1.5% 的月份占 27%，但 2025-10 后连续 12 个月无一月低于 2.2%；
        场外联接基金全部暂停申购或限额个位数（广发 9-21 起暂停、华安 10-21 起暂停、易方达限 10 元），套利通道断开，换通道不可行。
        损失口径：按 3,000 元买入价 × 5% = <b>150 元</b>（组合 0.29%）；若溢价收敛到历史最低 −1.3%，
        3,000 × 6.3% = <b>189 元</b>（0.37%）。<span class="muted">（6.3% 为近似；按 NAV 口径算 (1 − 0.987/1.05) = 6.0%，约 180 元，数量级不变。）</span><br>
        <b>治理披露（两件事要分开说）：</b><br>
        ① <b>规则类别确实变了。</b>1.5% → 5.0% 之后，溢价 4.6% 这种情形从「被挡」变成「通过」，符合 §6b 的「放宽」判据，
        按 v14.1 自己的条文应走 §6 的 8 个决策点流程，本次<b>未走</b>——记为<b>一次预注册违反</b>，不是豁免。<br>
        ② <b>但它不是「为了让当天那只能买」而设的。</b>定阈当天（10-22）标普 513650 实测 <b>+6.43%</b>，5.0% 当时<b>并没有</b>让它通过；
        标普是 10-23 溢价回落到 +4.59%／+4.32% 之后才过的门（同一只代码 513650，不是换了标的）。
        所以性质是<b>看过溢价分布之后的样本内校准</b>，评 <b>C 级证据</b>合理，但不应读作选择性放行。<br>
        <b>回退触发（可量化）：</b>触发即走 §6 重新定标，<b>不机械回退到 1.5%</b>——1.5% 已有「连续 12 个月 0/12」的证据，回退等于永久关闭。
        <div style="margin:6px 0 0 12px">
          A. 已成交笔数累计的实际溢价损失 &gt; <b>组合的 0.5%</b>；或<br>
          B. 成交后 20 日的平均溢价收敛损失 &gt; <b>2.0pp</b>，且<b>需 N ≥ 3 笔</b>才判定（少于此数只记录、不触发）。
          <span class="muted">参照：买在 5% 门槛、溢价回到历史中位 2.5~4.7%，收敛损失通常就是 <s>0.5~2.5pp</s>（v14.3 勘误⑤：应为 0.3~2.5pp），所以 2.0pp 是<b>有意设得偏紧</b>的早期警报；
          更精确的写法（按买入溢价校准）是「收敛损失 &gt; 买入溢价 − 历史中位 + 1pp」——注意它<b>比 2.0pp 更宽松</b>，不是更严：
          买在 5.0%、中位取 3.6% 时触发线是 2.4pp。好处是随买点自动调整，留待 2027Q3 按实际成交重算。</span>
        </div></td></tr>
      <tr><td>v14.1</td><td class="nw">2026-10-22</td><td class="l"><b>证据与口径</b>（不改判定）：
        证据基础改为 V1 自身并补三段分段 IC；投出率标注为「未扣硬门的上限」；结论改为「硬门否决 4/5」；复评节点 2027Q4 → 2027Q3；Div / 溢价 / 回撤口径入局限。<br>
        <b>澄清性修订</b>（不改变任何历史判定，只是把已执行的行为写进条文）：
        ① Candidate Band 的 max 明确为「硬门通过者最高」；② 锁定（规则 L）本来就是 <code>plan_state</code> 里的既有事实、v14 代码也一直在执行；
        ③ 资金分配顺序（逐个尝试、不足顺延、不拆分）——政策层模拟的 5 个决策点里无一次触发顺延。<br>
        <b>行为变更</b>（会让结果更严，需说明为何不走 §6）：
        ④ 回撤改双口径取更深者——<b>总资产口径历史上从未触发 15% 门槛；持仓口径没有历史序列（本次才建基线），无法回溯</b>。
        能保证的只有一件：取两者中更深的那个，<b>只会更早暂停、不会放宽</b>。<br>
        ⑤ 数据质量作废（规则 6）——历史上从未触发（报价与 K 线一直完整），属把既有报错行为写成条文。<br>
        <span class="muted">上述 ④⑤ 都不改变权重、评分公式或阈值数值，且方向只有「更早不出结论」，因此按 V1-SPEC §6b 的判据（能否让「以前不买、现在买」）不需走 §6 的 8 个决策点流程；
        它们改变的是「什么情况下不出结论」，而不是「出什么结论」。若日后要放宽（例如把回撤门改回单口径），则必须走 §6。</span></td></tr>
      <tr><td>v14</td><td class="nw">2026-10-22</td><td class="l">架构切换：T0-T8 状态门 → 硬门 + V1 连续评分（30/30/20/20）；Eligibility Floor 60 ＋ Candidate Band 5；T 码降为描述性特征</td></tr>
      <tr><td>v13</td><td class="nw">2026-10-21</td><td class="l">规则分级 A/B/C；删自相矛盾表述；规模补口径</td></tr>
      <tr><td>v12</td><td class="nw">2026-10-21</td><td class="l">新增双口径 NAV（执行 vs 影子）</td></tr>
    </tbody>
  </table>
</div>

<div class="foot">数据：westock-data（报价 / etf detail / 500 日 K 线）+ review.py --json 快照 ｜ 规格：.workbuddy/skills/etf-quarterly-plan-review/v1_spec.json
 ｜ 证据：reports/research/{T-State-Validation,Gate-Redesign}-20261022.html ｜ 非投资建议</div>
</div>

<script>
var DATA = __DATA__;
var CLR = {red:'#c0392b', green:'#27ae60', blue:'#2c5c8f', grey:'#95a5a6', ink:'#2c3e50', grid:'#eef1f4'};
var base = {textStyle:{fontFamily:'-apple-system,PingFang SC,sans-serif'}, tooltip:{trigger:'axis'},
            grid:{left:52,right:40,top:36,bottom:46}};
function ax(o){ return Object.assign({}, base, o); }

echarts.init(document.getElementById('c1')).setOption(ax({
  legend:{data:['Trend','Momentum','Risk','Diversification'], top:4, textStyle:{fontSize:11}},
  xAxis:{type:'category', data:DATA.names, axisLabel:{fontSize:11}},
  yAxis:{type:'value', max:100, name:'分', splitLine:{lineStyle:{color:CLR.grid}}},
  series:[
    {name:'Trend', type:'bar', stack:'s', data:DATA.trend, itemStyle:{color:'#2c5c8f'}},
    {name:'Momentum', type:'bar', stack:'s', data:DATA.mom, itemStyle:{color:'#e67e22'}},
    {name:'Risk', type:'bar', stack:'s', data:DATA.risk, itemStyle:{color:'#27ae60'}},
    {name:'Diversification', type:'bar', stack:'s', data:DATA.div, itemStyle:{color:'#95a5a6'},
     markLine:{silent:true, symbol:'none', lineStyle:{color:'#c0392b', type:'dashed'},
               data:[{yAxis:__FLOOR__, label:{formatter:'下限 __FLOOR__', fontSize:11,
                                             position:'insideStartTop', color:'#c0392b'}}]}}
  ]
}));

echarts.init(document.getElementById('c2')).setOption(ax({
  xAxis:{type:'category', data:DATA.floor, axisLabel:{fontSize:11}},
  yAxis:{type:'value', name:'有候选的交易日 %', max:100, splitLine:{lineStyle:{color:CLR.grid}}},
  series:[{type:'bar', data:DATA.pass.map(function(v,i){
      return {value:v, itemStyle:{color:(DATA.floor[i]===__FLOOR__ ? CLR.red : '#c9d6e3')}};}),
    label:{show:true, position:'top', fontSize:11, formatter:'{c}%'}}]
}));

echarts.init(document.getElementById('c3')).setOption(ax({
  xAxis:{type:'category', data:DATA.dec_dates, axisLabel:{fontSize:10, rotate:20}},
  yAxis:{type:'value', name:'最高分', min:40, max:90, splitLine:{lineStyle:{color:CLR.grid}}},
  series:[
    {type:'bar', data:DATA.dec_best.map(function(v){return {value:v, itemStyle:{color:(v>=__FLOOR__?'#e8a5a0':'#b3bec9')}};}),
     label:{show:true, position:'top', fontSize:11}},
    {type:'line', data:DATA.dec_floor, symbol:'none', lineStyle:{color:CLR.red, type:'dashed', width:1.5},
     tooltip:{show:false}}
  ]
}));
</script>
</body></html>
"""

    div_sat = all((sc[c] or {}).get("div", 0) >= spec["score"]["diversification"]["points"]
                  for c in codes if c != "sh510050")
    _drcs = [abs(r["drc50"]) for r in rows if r["code"] != "sh510050" and r.get("drc50") is not None]
    _dlo, _dhi = (min(_drcs), max(_drcs)) if _drcs else (0.0, 0.0)
    divnote = ("非上证50 的四只 Div 全部取满 20 分：现金占比 %s%% 时，任何非上证50 的买入都能把 RC50 拉低 "
               "%.1f~%.1fpp（本季按标的实测），"
               "远超规格阈值 −0.15。这意味着 <b>Div 在本季不区分标的</b>（只是一个常数），"
               "阈值 %d 因此实际等价于核心分 ≥40。" % (n(S["cash_pct"], 1), _dlo, _dhi, floor)) if div_sat else \
              "Div 有区分度：ΔRC50 在候选之间存在差异，排序部分依赖分散效果。"

    acts = []
    if buying:
        acts.append("%s %s 份 × %.3f = %s 元（缺口 %s 元）" % (
            act.get("name"), "{:,}".format(act.get("shares")), act.get("px") or 0,
            "{:,.2f}".format(act.get("cost") or 0), "{:,.0f}".format(act.get("gap") or 0)))
        actline = "买入 " + acts[0]
        actdetail = "该标的分数 %s，通过全部硬门，缺口足够。下单后请更新 plan_state.json 的 shares / cash 并跑 --mark-executed。" % n(act.get("score"), 1)
    else:
        actline = ("本季不买，3,000 元并入现金。" if S.get("is_decision_day")
                   else "当前观察：若今日为决策日 → 不买（3,000 元留现金）。")
        actdetail = ("选择原因：<b>%s</b>。硬门通过者中没有一只达到 Eligibility Floor %d。"
                     "注意这不是「等某个形态出现」——下季重新计算，分数够了就买。" % (S.get("selection", ""), floor))

    style_note = ("<b>已超 60% 上限</b>，<b>组内标的（红利低波 ＋ 上证50）本季禁买</b>（低相关腿不受此限）。" if style_over
                  else "未超 60%，红利类未受额外限制。")

    rep = {
        "__ECHARTS__": JS, "__DATA__": json.dumps(chart, ensure_ascii=False),
        "__DATE__": S["date"], "__TIME__": dt.datetime.now().strftime("%H:%M"),
        "__HEADLINE__": actline,
        "__DTOQ__": str(S.get("days_to_qe", "—")),
        "__DDT__": n(S.get("drawdown_total"), 1), "__DDH__": n(S.get("drawdown_holdings"), 1),
        "__DDHTXT__": ("0.0%（基线日，无可比历史）" if S.get("drawdown_holdings") is None
                       else ("%s%%" % n(S.get("drawdown_holdings"), 1))),
        "__DDHNOTE__": ("（持仓口径本次仅建立基线，下期起才有读数）" if S.get("drawdown_holdings") is None else ""),
        "__DDBOX__": ("总资产 %s%%<br><span class=\"muted\" style=\"font-size:11px\">持仓口径 0.0%%（基线日，下期起有读数）</span>"
                      % n(S.get("drawdown_total"), 1)) if S.get("drawdown_holdings") is None
                     else ("总资产 %s%% / 持仓 %s%%" % (n(S.get("drawdown_total"), 1), n(S.get("drawdown_holdings"), 1))),
        "__PEAKH__": "{:,.0f}".format(S.get("peak_holdings") or 0),
        "__PREMNOTE__": prem_note(),
        "__VERDICT__": verdict_html()[1], "__TAILNOTE__": tail_note(),
        "__PREM_NDX__": ("%s%%" % n(pr.get("sz159941") if (pr := S.get("premium")) else None, 2, True)),
        "__PREM_SPX__": ("%s%%" % n(pr.get("sh513500") if (pr := S.get("premium")) else None, 2, True)),
        "__CASHNEW__": n((S["cash"] + 3000) / (S["total"] + 3000) * 100, 1),
        "__GAPMAX__": n(max([(v or {}).get("total", 0) for v in sc.values()]) - (S.get("score_max") or 0), 1),
        "__DEC0930__": n(next((d["best"] for d in dec if d["d"] == "2026-09-30"), None), 1),
        "__EXC_NORISK__": n(gr_variants.get("V2", {}).get("all", {}).get("exc"), 2, True),
        "__EXC_V1__": n(V1.get("all", {}).get("exc"), 2, True),
        "__COST__": n(abs((gr_variants.get("V2", {}).get("all", {}).get("exc") or 0) - (V1.get("all", {}).get("exc") or 0)), 2),
        "__POOL__": "{:,}".format(GR.get("signal", {}).get("n", 0)),
        "__ICTREND__": n(GR.get("signal", {}).get("ic", {}).get("trend", {}).get("mean"), 3, True),
        "__SEGROWS__": seg_rows(),
        "__ICN0__": str(SEG["全样本"]["total"]["n"]), "__ICN1__": str(SEG["剔除2025Q3"]["total"]["n"]),
        "__ICN2__": str(SEG["2026"]["total"]["n"]),
        "__ICTOTAL_S__": n(SEG["全样本"]["total"]["mean"], 3, True),
        "__ICTOTT__": n(SEG["全样本"]["total"]["tstat"], 2, True),
        "__ICNWT__": n(SEG["全样本"]["total"]["nw_tstat"], 2, True),
        "__ICNWEX__": n(SEG["剔除2025Q3"]["total"]["nw_tstat"], 2, True),
        "__ICNW26__": n(SEG["2026"]["total"]["nw_tstat"], 2, True),
        "__ICNWT2__": n(SEG["全样本"]["trend"]["nw_tstat"], 2, True),
        "__GAP0__": n(SEG["全样本"]["total"]["avg_gap"], 1),
        "__NWLAG__": str(SEG["全样本"]["total"]["nw_lag"]),
        "__ICTTOTEX__": n(SEG["剔除2025Q3"]["total"]["mean"], 3, True),
        "__ICTOTEXT__": n(SEG["剔除2025Q3"]["total"]["tstat"], 2, True),
        "__ICTTOT26__": n(SEG["2026"]["total"]["mean"], 3, True),
        "__ICTOT26T__": n(SEG["2026"]["total"]["tstat"], 2, True),
        "__SDAY0__": str(SEG["全样本"]["_dates"]), "__SDAY1__": str(SEG["剔除2025Q3"]["_dates"]),
        "__SDAY2__": str(SEG["2026"]["_dates"]),
        "__ROBROWS__": rob_rows(),
        "__ACF__": "、".join("%.2f" % x for x in (SEG["全样本"]["total"].get("acf") or [])),
        "__ICMOM__": n(SEG["全样本"]["mom"]["mean"], 3, True),
        "__ICMOMT__": n(SEG["全样本"]["mom"]["tstat"], 2, True),
        "__ICMOMNW__": n(SEG["全样本"]["mom"]["nw_tstat"], 2, True),
        "__ICTOTAL__": n(GR.get("signal", {}).get("ic", {}).get("total", {}).get("mean"), 3, True),
        "__PASS60__": n((TH.get("pass_rate") or {}).get("60"), 1),
        "__RC50A__": n(GR.get("policy", {}).get("models", {}).get("M0", {}).get("rc50_end"), 1),
        "__RC50B__": n(GR.get("policy", {}).get("models", {}).get("M2", {}).get("rc50_end"), 1), "__BAR__": S["bar_date"], "__SPECV__": str(S.get("spec_version")),
        "__HERO__": hero_title, "__HEROSUB__": hero_sub,
        "__TOTAL__": "{:,.0f}".format(S["total"]), "__CASHPCT__": n(S["cash_pct"], 1),
        "__SMAX__": n(S["score_max"], 1), "__FLOOR__": str(floor), "__BAND__": str(band),
        "__RC__": n(rcl, 1), "__RCABS__": n(rcabs, 2),
        "__STYLE__": "%s%% / %s%%" % (n(style2, 1), n(style1, 1)),
        "__STYLE2__": n(style2, 1), "__STYLE1__": n(style1, 1), "__STYLENOTE__": style_note,
        "__SD__": n(S["sd"], 2), "__DD__": n(S["drawdown"], 1),
        "__PEAK__": "{:,.0f}".format(S["peak"]),
        "__ICRISK__": n(GR.get("signal", {}).get("ic", {}).get("risk", {}).get("mean"), 3, True),
        "__SDT__": n(gr_variants.get("V2", {}).get("all", {}).get("sd"), 2),
        "__SD1__": n(V1.get("all", {}).get("sd"), 2),
        "__CVT__": n(gr_variants.get("V2", {}).get("all", {}).get("cvar"), 2),
        "__CV1__": n(V1.get("all", {}).get("cvar"), 2),
        "__CSDAYS__": n(tv_dec.get("cs_on_signal_days"), 2),
        "__CSEX__": n(tv_dec.get("excess_cs"), 2),
        "__TOPQS__": n(tv_conc.get("top_quarter_share"), 1),
        "__EXQ__": n(tv_exq.get("excess_cs"), 2, True), "__EXQW__": n(tv_exq.get("winrate"), 1),
        "__OOS26__": n(V6.get("y2026", {}).get("exc"), 2, True) if V6 else n(TV.get("holdout", {}).get("states", [{}])[0].get("test_excess"), 2, True),
        "__M0T__": str(GR.get("policy", {}).get("models", {}).get("M0", {}).get("trades", "—")),
        "__SCOREROWS__": score_rows(), "__GATEROWS__": gate_rows(),
        "__THRROWS__": thr_rows(), "__DECROWS__": dec_rows(),
        "__THN__": str(TH.get("n_days", "—")),
        "__DIVNOTE__": divnote, "__ACTLINE__": actline, "__ACTDETAIL__": actdetail,
        "__HERONOTE__": hero_note(), "__TODAYLINE__": today_line(), "__TODAYWHY__": today_why(),
        "__PREMCAP__": ("%g" % PREM_CAP), "__CASHPATH__": cash_path(),
        "__LOCKGAP__": "{:,.0f}".format(next((r["gap"] for r in rows if r["code"] == "sh510050"), 0)),
        "__PREMNEAR__": prem_near(), "__BARNOTE__": bar_note(),
        "__TGTSUM__": ("%g" % sum(h["target_pct"] for h in PS.get("holdings") or [])),
        "__CASH_TGT__": ("%g" % (100 - sum(h["target_pct"] for h in PS.get("holdings") or []))),
        "__GAPSUM__": "{:,.0f}".format(sum(r["gap"] for r in rows)),
        "__GAPPOS__": "{:,.0f}".format(sum(r["gap"] for r in rows if r["gap"] > 0)),
        "__DLO__": "%.1f" % _dlo, "__DHI__": "%.1f" % _dhi,
        "__PRLEG_SPX__": pr_leg("sh513500"), "__PRLEG_NDX__": pr_leg("sz159941"),
        "__DSPX__": pr_gap("sh513500"), "__DNDX__": pr_gap("sz159941"),
        "__PGOLD_STATIC__": ("静态 %+.2f%%" % ((S.get("premium_static") or {}).get("sh518880") or 0)),
        "__PR_SPX__": pr_line("sh513500"), "__PR_NDX__": pr_line("sz159941"),
        "__PR_GOLD__": pr_line("sh518880"),
        "__TGTVAL__": "{:,.0f}".format((S["total"] + 3000) * sum(h["target_pct"] for h in PS.get("holdings") or []) / 100),
        "__HOLDSUM__": "{:,.0f}".format(S["total"] - S["cash"]),
        "__CAPTOT__": "{:,.0f}".format(S["total"] + 3000),
        "__CASHNEWAMT__": "{:,.0f}".format(S["cash"] + 3000),
    }
    html = HTML
    for k, v in rep.items():
        html = html.replace(k, v)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    open(OUT, "w", encoding="utf-8").write(html)
    print("written", OUT, os.path.getsize(OUT))


if __name__ == "__main__":
    main()
