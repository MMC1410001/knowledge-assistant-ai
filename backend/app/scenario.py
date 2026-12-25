"""Scenario planning: the What-If Studio's Monte Carlo engine, ported to Python.

The same method as the studio page: 2,000 yearly market paths, lognormal equity
(NSE Nifty 50 TRI compound return and volatility), normal debt floored at -20%,
the baseline and the what-if on the same random draws so differences come from
the decision and not from luck. Vectorised across paths with numpy.

Customer values come from the stored JSON. What the workbook does not hold (age,
retirement age, retirement spending) is asked for in the chat and remembered for
the rest of that chat only. Every figure here is computed in code; the model only
writes the words around it.
"""
import math
import re

import numpy as np

from . import analysis as an, msfit
from .blocks import kpis, table, lst, note
from .fmt import inr, short, pct

N_SIMS = 2000
T_MAX = 80
TARGET = 0.85
_g = np.random.default_rng(20260)
Z1 = _g.standard_normal((N_SIMS, T_MAX))
Z2 = _g.standard_normal((N_SIMS, T_MAX))

# Market assumptions: the studio's defaults and their sources
MARKET = {"eq_mean": 10.4, "eq_vol": 21.0, "debt_mean": 7.0, "debt_vol": 3.0, "corr": 0.1, "infl": 5.0,
          "health_share": 10.0, "health_extra": 3.0, "eq_post": 40.0}
SOURCES = [
    "Equity 10.4% a year and 21% volatility: NSE Indices, Nifty 50 TRI over 15 years to Mar 2023 (includes 2008).",
    "Debt 7% a year: NSE G-Sec index returns 6.9% to 7.4% since inception; 10-year G-Sec near 7.2%.",
    "Inflation 5%: inside the RBI's 2% to 6% band. Healthcare 3 points above that (judgment, informed by Aon 2026).",
    "Debt volatility 3%, equity-debt correlation 0.1 and 40% equity after retirement are judgment, not published figures.",
    "2,000 Monte Carlo paths; a plan succeeds only if every cost, goal and living expense is paid to the planning age. Taxes and exit loads are not included.",
    "As in the studio, down payments, EMIs, running costs and one-off bills are paid from investments; only the SIP is added from income.",
]


# ======================================================================
# ENGINE
# ======================================================================
def emi_of(loan, rate_pct, years):
    r, n = rate_pct / 1200, round(years * 12)
    if n <= 0:
        return 0.0
    if r == 0:
        return loan / n
    return loan * r / (1 - (1 + r) ** -n)


def _frac(t, from_m, dur_m):
    a, b = 12 * t, 12 * t + 12
    return max(0.0, min(b, from_m + dur_m) - max(a, from_m)) / 12


def _num(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def _purchase(s, infl, N, flows):
    start = max(0, round(_num(s.get("start"))))
    price = _num(s.get("price")) * _num(s.get("scale"), 1) * (1 + infl) ** start
    fees = price * _num(s.get("fees")) / 100
    if start < N:
        if s.get("funding") == "loan":
            ltv = min(100, max(0, _num(s.get("ltv")))) / 100
            loan = price * ltv
            flows[start] += price - loan + fees
            annual = emi_of(loan, _num(s.get("rate")), _num(s.get("tenure"))) * 12
            for y in range(start, min(N, start + round(_num(s.get("tenure"))))):
                flows[y] += annual
        else:
            flows[start] += price + fees
    ry = round(_num(s.get("run_years")))
    for y in range(start, min(N, start + ry)):
        flows[y] += _num(s.get("running")) * 12 * (1 + infl) ** y
    rs = _num(s.get("resale")) / 100
    if rs > 0 and ry > 0 and start + ry < N:
        flows[start + ry] -= price * rs


def build(P, cards):
    """P: the profile in the studio's units (percent values as %). cards: the what-if changes."""
    plan = int(P["plan_age"])
    for s in cards:
        if s["type"] == "longevity":
            plan = int(_num(s.get("plan_age"), plan))
    age = int(P["age"])
    N = max(1, min(T_MAX, plan - age))
    p = dict(age=age, plan_age=age + N, N=N, retire_age=int(P["retire_age"]), corpus=float(P["corpus"]), sip=float(P["sip"]) + float(P.get("other_contrib") or 0),
             expense=float(P["retire_spend"]), other=float(P.get("pension") or 0), infl=P["infl"] / 100,
             health_share=P["health_share"] / 100, health_extra=P["health_extra"] / 100,
             eq_mean=P["eq_mean"] / 100, eq_vol=P["eq_vol"] / 100, debt_mean=P["debt_mean"] / 100, debt_vol=P["debt_vol"] / 100,
             corr=P["corr"], eq_pre=P["eq_pre"] / 100, eq_post=P["eq_post"] / 100,
             flows=np.zeros(N), mask=np.ones(N), delta=np.zeros(N), sip_extra=0.0, expense_mult=1.0, shift=0.0, crash=None, goals=[])
    growth = np.full(N, P["step_up"] / 100)
    goal_infl = 0.0
    cur_exp = float(P.get("cur_expense") or 0)
    for s in cards:
        t = s["type"]
        if t == "retire":
            p["retire_age"] += round(_num(s.get("years")))
        elif t == "returns":
            p["shift"] += _num(s.get("shift")) / 100
        elif t == "inflation":
            p["infl"] += _num(s.get("shift")) / 100
            goal_infl += _num(s.get("shift")) / 100
        elif t == "expense":
            p["expense_mult"] *= 1 + _num(s.get("pct")) / 100
        elif t == "health":
            p["health_extra"] += _num(s.get("shift")) / 100
        elif t == "crash":
            p["crash"] = {"drop": _num(s.get("drop")) / 100, "rel": s.get("mode", "beforeret") == "beforeret", "when": _num(s.get("when"))}
        elif t == "salary":
            for k in range(min(N, round(_num(s.get("years"))))):
                growth[k] = _num(s.get("growth")) / 100
    p["retire_age"] = max(age, min(p["plan_age"] - 1, p["retire_age"]))
    mult = np.ones(N)
    for k in range(1, N):
        mult[k] = mult[k - 1] * (1 + growth[k - 1])
    p["mult"] = mult
    fl, infl = p["flows"], p["infl"]

    def job_loss(frm, months, benefit):
        for k in range(N):
            fr = _frac(k, frm, months)
            if fr > 0:
                fl[k] += max(0.0, cur_exp - benefit) * 12 * fr * (1 + infl) ** k
                p["mask"][k] *= 1 - fr

    for s in cards:
        t = s["type"]
        if t == "purchase":
            _purchase(s, infl, N, fl)
        elif t == "lump":
            y = round(_num(s.get("year")))
            if 0 <= y < N:
                fl[y] += (-1 if s.get("dir") == "in" else 1) * _num(s.get("amount")) * (1 + infl) ** y
        elif t == "recurring":
            st, yrs, per = round(_num(s.get("start"))), round(_num(s.get("years"))), 1 if s.get("freq") == "year" else 12
            for y in range(max(0, st), min(N, st + yrs)):
                fl[y] += (-1 if s.get("dir") == "in" else 1) * _num(s.get("amount")) * per * (1 + infl) ** y
        elif t == "sippause":
            for k in range(N):
                p["mask"][k] *= 1 - _frac(k, _num(s.get("from")), _num(s.get("months")))
        elif t == "sipchange":
            f, yrs = round(_num(s.get("from"))), round(_num(s.get("years")))
            end = f + yrs if yrs > 0 else p["retire_age"] - age
            for k in range(max(0, f), min(N, end)):
                p["delta"][k] += _num(s.get("delta"))
        elif t == "jobloss":
            job_loss(_num(s.get("from")), _num(s.get("months")), _num(s.get("benefit")))
        elif t == "concentrated":
            fl[0] += _num(s.get("holding")) * _num(s.get("drop")) / 100
            if _num(s.get("job_months")) > 0:
                job_loss(0, _num(s.get("job_months")), 0)
        elif t == "goal":
            gt = max(0, round(_num(s.get("years"))))
            if gt < N:
                amt = _num(s.get("cost")) * _num(s.get("scale"), 1) * (1 + _num(s.get("infl")) / 100 + _num(s.get("fx")) / 100 + goal_infl) ** gt
                p["goals"].append({"name": s.get("name") or "Goal", "t": gt, "amount": amt})
    return p


def _q(sorted_arr, q):
    n = len(sorted_arr)
    return float(sorted_arr[min(n - 1, max(0, int(math.floor(q * (n - 1)))))])


def run(p, mode=0):
    """mode 0: success only; 1: statistics; 2: statistics and yearly bands."""
    n, N = N_SIMS, p["N"]
    mu, sd = math.log(1 + p["eq_mean"] + p["shift"]), p["eq_vol"]
    dmean, cr = p["debt_mean"] + p["shift"], math.sqrt(max(0.0, 1 - p["corr"] ** 2))
    B = np.full(n, p["corpus"])
    failed = np.zeros(n, bool)
    ruin = np.full(n, p["plan_age"] + 1, float)
    short_pv = np.zeros(n)
    goal_fail = [0] * len(p["goals"])
    paths = np.empty((n, N + 1)) if mode == 2 else None
    ret_idx = p["retire_age"] - p["age"]
    ret_v = None
    ct = -1
    if p["crash"]:
        ct = ret_idx - round(p["crash"]["when"]) if p["crash"]["rel"] else round(p["crash"]["when"])
        ct = max(0, min(N - 1, ct))
    by_t = {}
    for i, g in enumerate(p["goals"]):
        by_t.setdefault(g["t"], []).append(i)
    for t in range(N):
        a = p["age"] + t
        inf = (1 + p["infl"]) ** t
        if paths is not None:
            paths[:, t] = B
        if t == ret_idx:
            ret_v = B.copy()

        def pay(x, gi=None):
            nonlocal B
            if x <= 0:
                return
            sh = B < x
            if sh.any():
                short_pv[sh] += (x - B[sh]) / inf
                new = sh & ~failed
                ruin[new] = a
                failed[sh] = True
                if gi is not None:
                    goal_fail[gi] += int(sh.sum())
            B = np.where(sh, 0.0, B - x)

        fl = p["flows"][t]
        if fl < 0:
            B = B - fl
        else:
            pay(fl)
        for gi in by_t.get(t, []):
            pay(p["goals"][gi]["amount"], gi)
        retired = a >= p["retire_age"]
        if retired:
            hinf = (1 + p["infl"] + p["health_extra"]) ** t
            living = max(0.0, (p["expense"] * p["expense_mult"] * ((1 - p["health_share"]) * inf + p["health_share"] * hinf) - p["other"] * inf) * 12)
            pay(living)
        re_ = np.exp(mu + sd * Z1[:, t]) - 1
        if t == ct:
            re_ = np.full(n, -p["crash"]["drop"])
        rd = np.maximum(dmean + p["debt_vol"] * (p["corr"] * Z1[:, t] + cr * Z2[:, t]), -0.2)
        w = p["eq_post"] if retired else p["eq_pre"]
        rp = np.maximum(w * re_ + (1 - w) * rd, -0.95)
        c = 0.0 if retired else max(0.0, (p["sip"] + p["delta"][t] + p["sip_extra"]) * p["mult"][t] * p["mask"][t] * 12)
        B = B * (1 + rp) + c * np.sqrt(1 + rp)
    if paths is not None:
        paths[:, N] = B
    out = {"success": float(1 - failed.mean()), "N": N, "retire_age": p["retire_age"], "plan_age": p["plan_age"], "age": p["age"]}
    if not mode:
        return out
    if ret_v is None:
        ret_v = B.copy()
    sE, sR, sU = np.sort(B), np.sort(ret_v), np.sort(ruin)
    out.update(med_end=_q(sE, .5), p10_end=_q(sE, .1), med_ret=_q(sR, .5), p10_ret=_q(sR, .1), p90_ret=_q(sR, .9),
               ruin10=_q(sU, .1), ruin25=_q(sU, .25), ruin50=_q(sU, .5))
    out["goals"] = [{"name": g["name"], "t": g["t"], "amount": g["amount"], "success": 1 - goal_fail[i] / n} for i, g in enumerate(p["goals"])]
    if ret_idx < N:
        inf = (1 + p["infl"]) ** ret_idx
        hinf = (1 + p["infl"] + p["health_extra"]) ** ret_idx
        l0 = max(0.0, (p["expense"] * p["expense_mult"] * ((1 - p["health_share"]) * inf + p["health_share"] * hinf) - p["other"] * inf) * 12)
        out["wd"] = l0 / max(1.0, out["med_ret"])
        out["first_year_spend"] = l0
    fm = ruin <= p["plan_age"]
    out["fail_share"] = float(fm.mean())
    if fm.any():
        out["fail_age_med"] = int(np.median(ruin[fm]) // 1)
        out["short_med"] = float(np.median(short_pv[fm]))
    if mode == 2:
        sp = np.sort(paths, axis=0)
        idx = lambda q: min(n - 1, int(math.floor(q * (n - 1))))
        out["bands"] = {"ages": list(range(p["age"], p["age"] + N + 1)), "p10": sp[idx(.1)].tolist(), "p50": sp[idx(.5)].tolist(), "p90": sp[idx(.9)].tolist()}
    return out


def success(P, cards):
    return run(build(P, cards))["success"]


def _bisect_up(f, lo, hi, it, target):
    if f(lo) >= target:
        return lo
    if f(hi) < target:
        return None
    for _ in range(it):
        m = (lo + hi) / 2
        if f(m) >= target:
            hi = m
        else:
            lo = m
    return hi


def gap_lump(P, cards, target=TARGET):
    p = build(P, cards)
    c0 = p["corpus"]

    def f(x):
        p["corpus"] = c0 + x
        return run(p)["success"]
    return _bisect_up(f, 0, 3e8, 14, target)


def gap_sip(P, cards, target=TARGET):
    p = build(P, cards)

    def f(x):
        p["sip_extra"] = x
        return run(p)["success"]
    return _bisect_up(f, 0, 6e5, 13, target)


def gap_spend(P, cards, target=TARGET):
    p = build(P, cards)
    m0 = p["expense_mult"]

    def f(x):
        p["expense_mult"] = m0 * (1 - x)
        return run(p)["success"]
    return _bisect_up(f, 0, 0.7, 11, target)


def earliest_retire(P, cards, target=TARGET):
    p = build(P, cards)

    def f(a):
        p["retire_age"] = int(a)
        return run(p)["success"]
    lo, hi = p["age"], p["plan_age"] - 1
    if f(lo) >= target:
        return lo
    if f(hi) < target:
        return None
    L, H = lo, hi
    while H - L > 1:
        m = (L + H) // 2
        if f(m) >= target:
            H = m
        else:
            L = m
    return H


def back_on_track(P, cards, w, sip=None, lump=None, spend_pct=None, retire_at=None):
    """Each single change that brings the plan back to the aim with every what-if kept, and the chance it gives.
    Values already worked out can be passed in; the rest are found here. Empty when the plan already meets the aim."""
    if w["success"] >= TARGET:
        return []
    sip = _r(gap_sip(P, cards), 500) if sip is None else sip
    lump = _r(gap_lump(P, cards), 50000) if lump is None else lump
    if spend_pct is None:
        g = gap_spend(P, cards)
        spend_pct = None if g is None else math.ceil(g * 200) / 2
    retire_at = earliest_retire(P, cards) if retire_at is None else retire_at

    def chance(**patch):
        p = build(P, cards)
        if "mult" in patch:
            patch["expense_mult"] = p["expense_mult"] * patch.pop("mult")
        if "add_corpus" in patch:
            patch["corpus"] = p["corpus"] + patch.pop("add_corpus")
        p.update(patch)
        return round(run(p)["success"] * 100)
    out = []
    if sip:
        out.append({"kind": "sip", "label": f"Save {inr(sip)} more a month", "detail": "Added to the SIP from today, rising with the yearly step-up.",
                    "amount": sip, "chance": chance(sip_extra=sip)})
    if lump:
        out.append({"kind": "lump", "label": f"Invest {short(lump)} now", "detail": "A one-time amount added to investments today.",
                    "amount": lump, "chance": chance(add_corpus=lump)})
    if retire_at and retire_at > w["retire_age"]:
        n = retire_at - w["retire_age"]
        out.append({"kind": "delay", "label": f"Retire {n} year{'s' if n != 1 else ''} later", "detail": f"At {retire_at} instead of {w['retire_age']}. Each extra working year adds savings and shortens retirement.",
                    "years": n, "chance": chance(retire_age=retire_at)})
    if spend_pct:
        out.append({"kind": "cut", "label": f"Spend {pct(spend_pct)} less in retirement", "detail": "A lower retirement lifestyle, applied for life.",
                    "pct": spend_pct, "chance": chance(mult=1 - spend_pct / 100)})
    return out


def track_block(items, w):
    """'How to get back on track': the single changes that each bring the plan back to the aim."""
    tgt = round(TARGET * 100)
    now = round(w["success"] * 100)
    if not items:
        intro = (f"The plan works in {now}% of futures with the what-if. No single change brings it back to {tgt}%; "
                 "combine two or more changes, or review the goals.")
    else:
        lo, hi = min(i["chance"] for i in items), max(i["chance"] for i in items)
        to = f"{lo}%" if lo == hi else f"at least {lo}%"
        intro = (f"{'Any one of these brings' if len(items) > 1 else 'This brings'} the chance of success back to {to}, "
                 f"keeping every what-if in place (now {now}%).")
    return {"type": "track", "title": "How to get back on track", "intro": intro,
            "items": [{"label": i["label"], "detail": i["detail"], "chance": f"{i['chance']}%"} for i in items]}


def max_price(P, cards, idx, target=TARGET):
    def f(x):
        c = [dict(z) for z in cards]
        c[idx].update(price=x, scale=1)
        return success(P, c)
    top = max(1e6, _num(cards[idx].get("price")) * 6)
    if f(0) < target:
        return 0.0
    if f(top) >= target:
        return top
    lo, hi = 0.0, top
    for _ in range(13):
        m = (lo + hi) / 2
        if f(m) >= target:
            lo = m
        else:
            hi = m
    return lo


def prepay_vs_invest(o, P):
    """Prepay a loan with spare cash, then invest the freed EMI, against investing the cash. 3,000 monthly paths."""
    n, M = 3000, round(o["years"] * 12)
    eq_mu = math.log(1 + P["eq_mean"] / 100) / 12
    eq_sd = P["eq_vol"] / 100 / math.sqrt(12)
    dm, dv, w, corr = P["debt_mean"] / 100 / 12, P["debt_vol"] / 100 / math.sqrt(12), o["eq_pct"] / 100, P["corr"]
    cr = math.sqrt(1 - corr * corr)
    i = o["rate"] / 1200
    emi = emi_of(o["outstanding"], o["rate"], o["years"])
    bal = max(0.0, o["outstanding"] - o["cash"])
    n2 = 0
    if bal > 0:
        if i == 0:
            n2 = math.ceil(bal / emi)
        else:
            x = 1 - i * bal / emi
            n2 = M if x <= 0 else math.ceil(-math.log(x) / math.log(1 + i))
    n2 = min(n2, M)
    interest_saved = (emi * M - o["outstanding"]) - (emi * n2 - bal)
    g = np.random.default_rng(4242)
    A, Bv = np.zeros(n), np.full(n, float(o["cash"]))
    for k in range(1, M + 1):
        z1, z2 = g.standard_normal(n), g.standard_normal(n)
        rp = w * (np.exp(eq_mu + eq_sd * z1) - 1) + (1 - w) * (dm + dv * (corr * z1 + cr * z2))
        Bv *= 1 + rp
        A *= 1 + rp
        if k > n2:
            A += emi
    diff = np.sort(Bv - A)

    def gfn(mo):
        f = (1 + mo) ** M
        fa = emi * (M - n2) if mo == 0 else emi * (((1 + mo) ** (M - n2) - 1) / mo)
        return o["cash"] * f - fa
    lo, hi = 0.0, 0.03
    if gfn(hi) < 0:
        hi = 0.08
    for _ in range(50):
        mid = (lo + hi) / 2
        if gfn(mid) >= 0:
            hi = mid
        else:
            lo = mid
    return {"emi": emi, "months_saved": M - n2, "interest_saved": interest_saved, "p_invest_wins": float((Bv > A).mean()),
            "med_diff": _q(diff, .5), "p10_diff": _q(diff, .1), "p90_diff": _q(diff, .9), "break_even_pct": round(((1 + hi) ** 12 - 1) * 100, 1)}


# ======================================================================
# CUSTOMER DATA -> PROFILE
# ======================================================================
def data_profile(c):
    """Values that can be taken straight from the stored workbook data."""
    items = c["assets"]["items"]
    inv = [i for i in items if i["class"] != "Real Estate"]
    corpus = sum(i["value"] for i in inv)
    eq = sum(i["value"] for i in inv if i["class"] == "Equity")
    em = next((i for i in c["scoring"]["emergency"]["items"] if i["metric"] == "Emergency Funds"), None)
    liquid = em["actual"] if em else sum(i["value"] for i in inv if i["class"] == "Debt")   # the workbook's own liquid reserve
    ex = c["expense"]["annual"]
    living = round((ex["fixed"] + ex["variable"] + ex["miscellaneous"]) / 12)
    emi = c["liabilities"]["total_emi"]
    sip, other = an.monthly_investments(c)
    return {"corpus": corpus, "liquid": liquid, "networth": c["net_worth"]["net"], "sip": sip, "other_contrib": other,
            "living": living, "cur_expense": living + emi, "emi": emi, "income_month": round(c["income"]["total"] / 12),
            "eq_pre": round(eq / corpus * 100) if corpus else 0, "age": c["profile"].get("age")}


PROFILE_FIELDS = [
    {"key": "age", "label": "Current age", "kind": "n", "req": True, "ph": "e.g. 38"},
    {"key": "cur_expense", "label": "Monthly household spending now, incl. EMIs (₹)", "kind": "inr", "hint": "From the workbook: living costs plus EMIs"},
    {"key": "sip", "label": "Monthly SIP: mutual funds and ETFs (₹)", "kind": "inr", "hint": "From the workbook: fund and ETF SIPs"},
    {"key": "other_contrib", "label": "Other monthly contributions: EPF, PPF, NPS, ESOP, gold (₹)", "kind": "inr", "hint": "From the workbook; counted in projections too"},
    {"key": "retire_age", "label": "Planned retirement age", "kind": "n", "req": True, "ph": "e.g. 60"},
    {"key": "retire_spend", "label": "Monthly spending in retirement, today's ₹", "kind": "inr", "req": True,
     "hint": "Suggested: current living costs from the workbook"},
    {"key": "plan_age", "label": "Plan until age", "kind": "n", "default": 90, "hint": "Allows for a long life"},
    {"key": "step_up", "label": "Yearly SIP step-up (%)", "kind": "n", "default": 7},
    {"key": "pension", "label": "Pension or rent in retirement (₹ a month)", "kind": "inr", "default": 0},
]
PKEYS = {f["key"] for f in PROFILE_FIELDS}


def stored(c):
    """Profile inputs the customer record already holds (age, spending, SIP, a stored retirement goal)."""
    d = data_profile(c)
    out = {"cur_expense": d["cur_expense"], "sip": d["sip"], "other_contrib": d["other_contrib"]}
    if c["profile"].get("age"):
        out["age"] = c["profile"]["age"]
    r = c["profile"].get("retirement") or {}
    if r.get("retire_age"):
        out["retire_age"] = r["retire_age"]
    if r.get("monthly_spend_today"):
        out["retire_spend"] = r["monthly_spend_today"]
    return out


def goal_cards(c):
    """Goals stored on the record, funded from the same portfolio in every projection."""
    return [{"type": "goal", "name": g["name"], "cost": g["cost"], "years": g["years"], "infl": g.get("infl", 6), "fx": g.get("fx", 0)}
            for g in c["profile"].get("goals") or []]


def profile(c, known):
    d = data_profile(c)
    st = stored(c)
    P = dict(MARKET)
    P.update(corpus=d["corpus"], sip=d["sip"], other_contrib=d["other_contrib"], cur_expense=d["cur_expense"], eq_pre=d["eq_pre"])
    for f in PROFILE_FIELDS:
        P[f["key"]] = known.get(f["key"], st.get(f["key"], f.get("default")))
    return P, d


def profile_missing(c, known):
    P, d = profile(c, known)
    st = stored(c)
    miss = [f for f in PROFILE_FIELDS if f.get("req") and known.get(f["key"]) is None and st.get(f["key"]) is None]
    probs = []
    if not miss:
        if not (P["age"] < P["retire_age"] < P["plan_age"]):
            probs.append("Current age, retirement age and planning age must increase in that order")
        elif P["plan_age"] - P["age"] > 79:
            probs.append("The planning horizon cannot be longer than 79 years")
    return miss, probs


# ======================================================================
# THE SCENARIOS (What-If tab), grouped as on the studio page
# ======================================================================
def F(key, label, kind="n", default=None, **kw):
    """A form field. card: the index of the change it fills (default 0); to: the key on that change (default: key)."""
    return dict(key=key, label=label, kind=kind, default=default, **kw)


def _y(n):
    n = round(_num(n))
    return f"{n} year{'s' if n != 1 else ''}"


def _m(n):
    n = round(_num(n))
    return f"{n} month{'s' if n != 1 else ''}"


def _buy_desc(what):
    def d(v):
        how = (f"on a {pct(v['ltv'], 0)} loan at {pct(v['rate'], 2)}" if v.get("funding", "cash") == "loan" else "in cash")
        when = "now" if not _num(v.get("start")) else f"in {_y(v['start'])}"
        return f"{what} for {short(v['price'])} {how} {when}"
    return d


def _buy_alts(v, P):
    return [("Pay cash today", {"funding": "cash", "start": 0}), ("Loan, 50% financed", {"funding": "loan", "ltv": 50, "start": 0}),
            ("Loan, 80% financed", {"funding": "loan", "ltv": 80, "start": 0}), ("Cheaper option, 70% of the price", {"price": _num(v["price"]) * .7}),
            ("Wait 3 more years", {"start": _num(v.get("start")) + 3})]


def _scaled(key, ks, fmt, unit=""):
    return lambda v, P: [(f"{fmt(_num(v[key]) * k)}{unit}", {key: _num(v[key]) * k}) for k in ks]


FUND = [("cash", "Cash from investments"), ("loan", "Loan")]
BUY = [F("funding", "Pay by", "sel", "cash", options=FUND), F("start", "Buy in (years from now)", "n", 0, r=(0, 15, 1)),
       F("ltv", "Loan share of price (%)", "n", 80, loan=True, r=(0, 100, 5)), F("rate", "Loan interest (%)", "n", 9.5, loan=True, r=(0, 20, 0.25)),
       F("tenure", "Loan term (years)", "n", 7, loan=True, r=(1, 10, 1))]
LOAN = [F("outstanding", "Loan outstanding (₹)", "inr"), F("rate", "Loan interest (%)", "n", r=(0, 20, 0.25)), F("years", "Remaining term (years)", "n", r=(0.5, 30, 0.5))]
CATS = ["Lifestyle", "Family", "Career", "Investing", "Travel", "Debt & property", "Health & safety", "Market forces", "Uncontrolled events"]


def _set(**kw):
    """A hook that copies form values onto other changes: _set(year=(1, lambda v, P: ...))."""
    def h(cards, v, P):
        for k, (i, f) in kw.items():
            cards[i][k] = f(v, P)
    return h


SC = {
    # ---------------- Lifestyle ----------------
    "sc_car": {"cat": "Lifestyle", "title": "Dream car vs retirement", "cards": [{"type": "purchase", "name": "Car", "fees": 0, "resale": 0}], "key": ["price"],
               "fields": [F("price", "Car price today (₹)", "inr", 2000000, r=(100000, 20000000, 50000))] + BUY +
                         [F("running", "Extra running cost (₹ a month)", "inr", 6000, r=(0, 50000, 500)), F("run_years", "Running cost for (years)", "n", 8, r=(0, 20, 1))],
               "desc": _buy_desc("buys the car"), "alts": _buy_alts},
    "sc_home": {"cat": "Lifestyle", "title": "Upgrade the house or financial freedom", "cards": [{"type": "purchase", "name": "Home", "resale": 0}], "key": ["price"],
                "fields": [F("price", "Price of the home, or the extra cost of the upgrade, today (₹)", "inr", 5000000, r=(500000, 50000000, 100000)),
                           F("funding", "Pay by", "sel", "loan", options=FUND), F("start", "Buy in (years from now)", "n", 0, r=(0, 15, 1)),
                           F("ltv", "Loan share of price (%)", "n", 80, loan=True, r=(0, 90, 5)), F("rate", "Loan interest (%)", "n", 8.75, loan=True, r=(0, 15, 0.25)),
                           F("tenure", "Loan term (years)", "n", 20, loan=True, r=(1, 30, 1)), F("fees", "Stamp duty and upfront costs (%)", "n", 7, r=(0, 15, 0.5)),
                           F("running", "Extra maintenance (₹ a month)", "inr", 5000, r=(0, 50000, 500)), F("run_years", "Maintenance for (years)", "n", 20, r=(0, 40, 1))],
                "desc": _buy_desc("buys the home"), "alts": _buy_alts},
    "sc_wedding": {"cat": "Lifestyle", "title": "The big wedding vs family security", "cards": [{"type": "purchase", "name": "Wedding (extra cost)", "funding": "cash", "resale": 0}], "key": ["price"],
                   "fields": [F("price", "Extra cost of the wedding over the plan (₹, today's ₹)", "inr", 3500000, r=(100000, 30000000, 50000)),
                              F("start", "Wedding in (years from now)", "n", 2, r=(0, 15, 1))],
                   "desc": lambda v: f"spends {short(v['price'])} more on a wedding in {_y(v['start'])}",
                   "alts": lambda v, P: [("Half the extra cost", {"price": _num(v["price"]) * .5}), ("Three quarters of the extra cost", {"price": _num(v["price"]) * .75}),
                                         ("Wedding 2 years later", {"start": _num(v["start"]) + 2})]},
    "sc_maxlife": {"cat": "Lifestyle", "title": "What is the most I can afford?", "cards": [{"type": "purchase", "name": "Big purchase", "fees": 0, "resale": 0}], "key": ["price"],
                   "focus": "maxprice",
                   "fields": [F("price", "Price you have in mind today (₹)", "inr", 3000000, r=(100000, 50000000, 50000))] + BUY,
                   "desc": _buy_desc("makes the purchase"), "alts": _buy_alts},
    # ---------------- Family ----------------
    "sc_parents": {"cat": "Family", "title": "Supporting parents", "cards": [{"type": "recurring", "name": "Support for parents", "dir": "out", "freq": "month"}], "key": ["amount"],
                   "fields": [F("amount", "Support (₹ a month, today's ₹)", "inr", 40000, r=(0, 300000, 1000)), F("start", "Starts in (years from now)", "n", 0, r=(0, 20, 1)),
                              F("years", "For (years)", "n", 25, r=(1, 40, 1))],
                   "desc": lambda v: f"supports parents with {inr(v['amount'])} a month for {_y(v['years'])}",
                   "alts": lambda v, P: [(f"{inr(_num(v['amount']) * k)} a month", {"amount": _num(v["amount"]) * k}) for k in (.5, 1.5)]},
    "sc_edu": {"cat": "Family", "title": "Child's education abroad", "cards": [{"type": "goal", "name": "Education abroad"}], "key": ["cost", "years"],
               "fields": [F("cost", "Cost of the degree today (₹)", "inr", 10000000, r=(500000, 30000000, 100000)), F("years", "Due in (years)", "n", 9, r=(0, 25, 1)),
                          F("infl", "Fee inflation abroad (% a year)", "n", 3, r=(0, 12, 0.5)), F("fx", "Rupee depreciation (% a year)", "n", 4.5, r=(0, 10, 0.5))],
               "desc": lambda v: f"funds a {short(v['cost'])} degree abroad in {_y(v['years'])}",
               "alts": lambda v, P: [("Overseas university, as entered", {"scale": 1}), ("Indian private university, 30% of the cost", {"scale": .3}),
                                     ("Mixed funding, 60% of the cost", {"scale": .6})]},
    "sc_childlater": {"cat": "Family", "title": "A child later than planned", "key": ["monthly"],
                      "cards": [{"type": "lump", "name": "Delivery and first-year costs", "dir": "out"}, {"type": "recurring", "name": "Childcare and baby costs", "dir": "out", "freq": "month"},
                                {"type": "sipchange"}],
                      "fields": [F("start", "Child expected in (years from now)", "n", 2, r=(0, 10, 1)),
                                 F("first_cost", "Delivery and first-year costs (₹)", "inr", 600000, to="amount", r=(0, 3000000, 10000)),
                                 F("monthly", "Childcare and baby costs (₹ a month)", "inr", 25000, card=1, to="amount", r=(0, 200000, 1000)),
                                 F("care_years", "Childcare for (years)", "n", 8, card=1, to="years", r=(1, 20, 1)),
                                 F("delta", "Change in monthly saving meanwhile (₹, − is a cut)", "inr", -20000, card=2, r=(-200000, 0, 1000)),
                                 F("cut_years", "Saving changed for (years)", "n", 2, card=2, to="years", r=(0, 10, 1))],
                      "hook": _set(year=(0, lambda v, P: _num(v["start"])), start=(1, lambda v, P: _num(v["start"])), **{"from": (2, lambda v, P: _num(v["start"]))}),
                      "desc": lambda v: f"has a child in {_y(v['start'])}, with {short(v['first_cost'])} of first-year costs and {inr(v['monthly'])} a month of childcare for {_y(v['care_years'])}",
                      "alts": lambda v, P: [("Childcare at half the cost", {"monthly": _num(v["monthly"]) * .5}), ("Keep the monthly saving unchanged", {"delta": 0}),
                                            ("Child 3 years later", {"start": _num(v["start"]) + 3})]},
    "sc_spouse": {"cat": "Family", "title": "One spouse stops working", "cards": [{"type": "sipchange"}], "key": ["years"],
                  "fields": [F("delta", "Change in monthly saving (₹, − is a cut)", "inr", -30000, r=(-300000, 0, 1000)),
                             F("from", "Break starts in (years from now)", "n", 1, r=(0, 15, 1)), F("years", "Career break for (years)", "n", 5, r=(1, 20, 1))],
                  "desc": lambda v: f"has one spouse stop working for {_y(v['years'])}, so the household saves {inr(abs(_num(v['delta'])))} less a month",
                  "alts": lambda v, P: [(f"A {_y(n)} break", {"years": n}) for n in (2, 3, 8) if n != round(_num(v["years"]))]},
    # ---------------- Career ----------------
    "sc_retire": {"cat": "Career", "title": "Retire earlier or later", "cards": [{"type": "retire"}], "key": ["years"],
                  "fields": [F("years", "Change in retirement age (years, − is earlier)", "n", -5, r=(-15, 10, 1))],
                  "desc": lambda v: (f"retires {abs(round(_num(v['years'])))} years {'earlier' if _num(v['years']) < 0 else 'later'}" if round(_num(v["years"])) else "retires as planned"),
                  "alts": lambda v, P: [(f"Retire at {a}", {"years": a - P["retire_age"]}) for a in [P["retire_age"] + d for d in (-5, -3, -1, 2)] if P["age"] < a < P["plan_age"]]},
    "sc_salary": {"cat": "Career", "title": "Salary stops growing", "cards": [{"type": "salary"}], "key": ["growth"],
                  "fields": [F("growth", "Salary and SIP growth (% a year)", "n", 3, r=(0, 15, 0.5)), F("years", "For the next (years)", "n", 10, r=(1, 30, 1))],
                  "desc": lambda v: f"has salary and saving growth of only {pct(_num(v['growth']), 1)} a year for {_y(v['years'])}",
                  "alts": lambda v, P: [("No growth at all", {"growth": 0}), ("Slow growth for 5 years only", {"years": 5})]},
    "sc_jobloss": {"cat": "Career", "title": "Loss of income", "cards": [{"type": "jobloss"}], "key": ["months"],
                   "fields": [F("months", "Months without income", "n", 12, r=(1, 36, 1)), F("from", "Starting in month (0 = now)", "n", 0, r=(0, 36, 1)),
                              F("benefit", "Income still coming in (₹ a month)", "inr", 0, r=(0, 300000, 1000))],
                   "desc": lambda v: f"has no income for {_m(v['months'])}",
                   "alts": lambda v, P: [(f"{m} months without income", {"months": m}) for m in (6, 12, 18, 24) if m != round(_num(v["months"]))]},
    "sc_longevity": {"cat": "Career", "title": "Retire early but live longer", "cards": [{"type": "longevity"}], "key": ["live_to"],
                     "fields": [F("live_to", "Plan until age", "n", 100, to="plan_age", r=(80, 110, 1))],
                     "desc": lambda v: f"lives to age {round(_num(v['live_to']))}",
                     "alts": lambda v, P: [(f"Plan to age {a}", {"live_to": a}) for a in (95, 100, 105) if a != round(_num(v["live_to"]))]},
    "sc_switch": {"cat": "Career", "title": "A lower-paying passion career", "cards": [{"type": "jobloss", "benefit": 0}, {"type": "sipchange", "from": 1, "years": 0}], "key": ["delta"],
                  "fields": [F("from", "Gap between jobs starts in month", "n", 6, r=(0, 60, 1)), F("months", "Gap between jobs (months)", "n", 6, r=(0, 24, 1)),
                             F("delta", "Change in monthly saving after the switch (₹, − is a cut)", "inr", -20000, card=1, r=(-300000, 0, 1000))],
                  "hook": _set(**{"from": (1, lambda v, P: math.ceil((_num(v["from"]) + _num(v["months"])) / 12))}),
                  "desc": lambda v: f"moves to a lower-paying career after a {round(_num(v['months']))}-month gap, saving {inr(abs(_num(v['delta'])))} less a month",
                  "alts": lambda v, P: [("Build a transition fund first: switch in 3 years", {"from": _num(v["from"]) + 36}), ("A 3-month gap", {"months": 3}),
                                        ("Saving cut by half as much", {"delta": _num(v["delta"]) * .5})]},
    "sc_fi": {"cat": "Career", "title": "Financial independence over maximum wealth", "key": ["years"],
              "cards": [{"type": "retire"}, {"type": "recurring", "name": "Part-time income", "dir": "in", "freq": "month"}],
              "fields": [F("years", "Stop full-time work earlier by (years, −)", "n", -8, r=(-20, 0, 1)),
                         F("income", "Part-time income (₹ a month, today's ₹)", "inr", 50000, card=1, to="amount", r=(0, 500000, 1000)),
                         F("inc_years", "Part-time work for (years)", "n", 10, card=1, to="years", r=(0, 30, 1))],
              "hook": _set(start=(1, lambda v, P: max(0, P["retire_age"] + round(_num(v["years"])) - P["age"]))),
              "desc": lambda v: f"stops full-time work {abs(round(_num(v['years'])))} years early and earns {inr(v['income'])} a month part-time for {_y(v['inc_years'])}",
              "alts": lambda v, P: [("No part-time income", {"income": 0}), ("Stop 5 years early instead", {"years": -5}), ("Part-time for 15 years", {"inc_years": 15})]},
    # ---------------- Investing ----------------
    "sc_sip": {"cat": "Investing", "title": "Raise or cut the monthly SIP", "cards": [{"type": "sipchange"}], "key": ["delta"],
               "fields": [F("delta", "Change in monthly SIP (₹, − is a cut)", "inr", 5000, r=(-100000, 200000, 500)), F("from", "From (years from now)", "n", 0, r=(0, 20, 1)),
                          F("years", "For (years, 0 = until retirement)", "n", 0, r=(0, 30, 1))],
               "desc": lambda v: f"{'raises' if _num(v['delta']) >= 0 else 'cuts'} the monthly SIP by {inr(abs(_num(v['delta'])))}",
               "alts": lambda v, P: [(f"SIP change of {inr(_num(v['delta']) * k)} a month", {"delta": _num(v["delta"]) * k}) for k in (.5, 2)]},
    "sc_stopinv": {"cat": "Investing", "title": "Stop investing for a while", "cards": [{"type": "sippause"}], "key": ["months"],
                   "fields": [F("months", "Pause for (months)", "n", 24, r=(1, 120, 1)), F("from", "Starting in month (0 = now)", "n", 0, r=(0, 60, 1))],
                   "desc": lambda v: f"pauses all monthly investing for {_m(v['months'])}",
                   "alts": lambda v, P: [(f"Pause for {_m(m)}", {"months": m}) for m in (6, 12, 36, 60) if m != round(_num(v["months"]))]},
    "sc_prop": {"cat": "Investing", "title": "Most of the wealth is in property", "cards": [{"type": "retire"}], "key": ["retire_in"], "focus": "property",
                "fields": [F("retire_in", "Retire in (years from now)", "n", 5, r=(1, 30, 1))],
                "hook": lambda cards, v, P: cards[0].update(years=P["age"] + round(_num(v["retire_in"])) - P["retire_age"]),
                "desc": lambda v: f"retires in {_y(v['retire_in'])} on investable assets alone, without selling property",
                "alts": lambda v, P: [(f"Retire in {_y(n)}", {"retire_in": n}) for n in (8, 10, 15) if n > round(_num(v["retire_in"]))]},
    "sc_employer": {"cat": "Investing", "title": "Employer stock crashes", "cards": [{"type": "concentrated"}], "key": ["holding"],
                    "fields": [F("holding", "Value of the single holding (₹)", "inr", 4000000, r=(100000, 100000000, 100000)), F("drop", "Fall in value (%)", "n", 50, r=(5, 100, 5)),
                               F("job_months", "Months of lost income too (0 if none)", "n", 0, r=(0, 24, 1))],
                    "desc": lambda v: f"sees a {short(v['holding'])} single holding fall {pct(_num(v['drop']), 0)}" + (f" and loses income for {_m(v['job_months'])}" if _num(v.get("job_months")) else ""),
                    "alts": lambda v, P: [(f"The holding falls {d}%", {"drop": d}) for d in (30, 70) if d != round(_num(v["drop"]))] + [("Plus 6 months of lost income", {"job_months": 6})]},
    "sc_lumpvs": {"cat": "Investing", "title": "Lump sum or gradual investing", "tool": "lumpvs", "key": ["amount"],
                  "fields": [F("amount", "Amount to invest (₹)", "inr", 5000000), F("stage_months", "Staged over (months)", "n", 12, r=(1, 36, 1)),
                             F("years", "Horizon (years)", "n", 10, r=(1, 30, 1)), F("eq_pct", "Equity share (%)", "n", 70, r=(0, 100, 5))]},
    # ---------------- Travel ----------------
    "sc_vacation": {"cat": "Travel", "title": "The annual luxury vacation", "cards": [{"type": "recurring", "name": "Luxury travel (extra)", "dir": "out", "freq": "year"}], "key": ["amount"],
                    "fields": [F("amount", "Extra travel spend (₹ a year, today's ₹)", "inr", 300000, r=(0, 5000000, 10000)), F("start", "Starts in (years from now)", "n", 0, r=(0, 20, 1)),
                               F("years", "For (years)", "n", 15, r=(1, 40, 1))],
                    "desc": lambda v: f"spends {inr(v['amount'])} more on travel every year for {_y(v['years'])}",
                    "alts": lambda v, P: [("Half the extra spend", {"amount": _num(v["amount"]) * .5}), ("Only for 5 years", {"years": 5})]},
    "sc_sabbatical": {"cat": "Travel", "title": "A year off to travel", "key": ["months"],
                      "cards": [{"type": "jobloss", "benefit": 0}, {"type": "lump", "name": "Travel during the break", "dir": "out"}],
                      "fields": [F("months", "Time off work (months)", "n", 12, r=(1, 36, 1)), F("from", "Break starts in month (0 = now)", "n", 6, r=(0, 60, 1)),
                                 F("trip", "Cost of the travel (₹, today's ₹)", "inr", 1000000, card=1, to="amount", r=(0, 10000000, 50000))],
                      "hook": _set(year=(1, lambda v, P: _num(v["from"]) // 12)),
                      "desc": lambda v: f"takes {_m(v['months'])} off work to travel, spending {short(v['trip'])} on the trip",
                      "alts": lambda v, P: [("A 6-month break", {"months": 6}), ("A 3-month break", {"months": 3}), ("Half the travel budget", {"trip": _num(v["trip"]) * .5})]},
    "sc_bigtrip": {"cat": "Travel", "title": "A once-in-a-lifetime trip", "cards": [{"type": "lump", "name": "Once-in-a-lifetime trip", "dir": "out"}], "key": ["amount"],
                   "fields": [F("amount", "Cost of the trip (₹, today's ₹)", "inr", 1500000, r=(50000, 20000000, 50000)), F("year", "In (years from now)", "n", 1, r=(0, 30, 1))],
                   "desc": lambda v: f"spends {short(v['amount'])} on a once-in-a-lifetime trip in {_y(v['year'])}",
                   "alts": lambda v, P: [("Half the budget", {"amount": _num(v["amount"]) * .5}), ("Take the trip at retirement", {"year": max(0, P["retire_age"] - P["age"])})]},
    # ---------------- Debt & property ----------------
    "sc_prepay": {"cat": "Debt & property", "title": "Prepay the loan or invest", "tool": "prepay", "needs_loan": True, "key": ["years", "cash"],
                  "fields": LOAN + [F("cash", "Cash available to prepay (₹)", "inr"), F("eq_pct", "Equity share if invested instead (%)", "n", 60, r=(0, 100, 5))]},
    "sc_rate": {"cat": "Debt & property", "title": "Home-loan rate rises", "tool": "rate", "needs_loan": True, "key": ["years", "rise"],
                "fields": LOAN + [F("rise", "Rate rises by (% points)", "n", 2, r=(0.25, 6, 0.25))]},
    "sc_second": {"cat": "Debt & property", "title": "A second property on a loan", "key": ["price", "rent"],
                  "cards": [{"type": "purchase", "name": "Second property", "funding": "loan", "resale": 0}, {"type": "recurring", "name": "Rent received", "dir": "in", "freq": "month"}],
                  "fields": [F("price", "Price of the property today (₹)", "inr", 8000000, r=(1000000, 100000000, 100000)), F("start", "Buy in (years from now)", "n", 0, r=(0, 15, 1)),
                             F("ltv", "Loan share of price (%)", "n", 70, r=(0, 90, 5)), F("rate", "Loan interest (%)", "n", 8.75, r=(0, 15, 0.25)),
                             F("tenure", "Loan term (years)", "n", 20, r=(1, 30, 1)), F("fees", "Stamp duty and upfront costs (%)", "n", 7, r=(0, 15, 0.5)),
                             F("running", "Maintenance (₹ a month)", "inr", 4000, r=(0, 50000, 500)), F("run_years", "Maintenance for (years)", "n", 20, r=(0, 40, 1)),
                             F("rent", "Rent received (₹ a month, today's ₹)", "inr", 20000, card=1, to="amount", r=(0, 300000, 1000))],
                  "hook": _set(start=(1, lambda v, P: _num(v["start"]) + 1), years=(1, lambda v, P: max(1, _num(v["run_years"]) - 1))),
                  "desc": lambda v: f"buys a second property for {short(v['price'])} on a {pct(_num(v['ltv']), 0)} loan and rents it out for {inr(v['rent'])} a month",
                  "alts": lambda v, P: [("Property stays empty, no rent", {"rent": 0}), ("Loan, 50% financed", {"ltv": 50}), ("Cheaper property, 70% of the price", {"price": _num(v["price"]) * .7})]},
    "sc_lux": {"cat": "Debt & property", "title": "A loan for a luxury purchase", "cards": [{"type": "purchase", "name": "Luxury purchase", "fees": 0}], "key": ["price"],
               "fields": [F("price", "Price today (₹)", "inr", 5000000, r=(100000, 50000000, 50000)), F("funding", "Pay by", "sel", "loan", options=FUND),
                          F("start", "Buy in (years from now)", "n", 0, r=(0, 15, 1)), F("ltv", "Loan share of price (%)", "n", 80, loan=True, r=(0, 100, 5)),
                          F("rate", "Loan interest (%)", "n", 9.5, loan=True, r=(0, 20, 0.25)), F("tenure", "Loan term (years)", "n", 5, loan=True, r=(1, 10, 1)),
                          F("running", "Running cost (₹ a month)", "inr", 15000, r=(0, 100000, 500)), F("run_years", "Running cost for (years)", "n", 8, r=(0, 20, 1)),
                          F("resale", "Resale value at the end (% of price)", "n", 20, r=(0, 100, 5))],
               "desc": _buy_desc("makes the luxury purchase"), "alts": _buy_alts},
    # ---------------- Health & safety ----------------
    "sc_medical": {"cat": "Health & safety", "title": "Large medical expense", "cards": [{"type": "lump", "name": "Medical expense", "dir": "out"}], "key": ["amount"],
                   "fields": [F("amount", "Amount insurance will not pay (₹, today's ₹)", "inr", 2500000, r=(50000, 10000000, 50000)), F("year", "In (years from now)", "n", 1, r=(0, 20, 1))],
                   "desc": lambda v: f"pays a {short(v['amount'])} medical bill in {_y(v['year'])}",
                   "alts": lambda v, P: [(inr(_num(v["amount"]) * k), {"amount": _num(v["amount"]) * k}) for k in (.5, 1.5)]},
    "sc_disab": {"cat": "Health & safety", "title": "Cannot work for a long period", "cards": [{"type": "jobloss"}], "key": ["months"],
                 "fields": [F("months", "Months unable to work", "n", 24, r=(1, 60, 1)), F("from", "Starting in month (0 = now)", "n", 0, r=(0, 60, 1)),
                            F("benefit", "Confirmed benefits or insurance payouts (₹ a month)", "inr", 0, r=(0, 300000, 1000))],
                 "desc": lambda v: f"cannot work for {_m(v['months'])}" + (f", with {inr(v['benefit'])} a month of benefits" if _num(v.get("benefit")) else ""),
                 "alts": lambda v, P: [(f"{_m(m)} unable to work", {"months": m}) for m in (12, 36) if m != round(_num(v["months"]))] +
                                      [("With a disability cover paying half the monthly spending", {"benefit": round(P["cur_expense"] * .5, -3)})]},
    "sc_healthinfl": {"cat": "Health & safety", "title": "Healthcare inflation much higher", "cards": [{"type": "health"}], "key": ["shift"],
                      "fields": [F("shift", "Extra healthcare inflation (% points)", "n", 7, r=(1, 15, 0.5))],
                      "desc": lambda v: f"faces healthcare costs rising {_num(v['shift']):g} points a year faster than assumed",
                      "alts": lambda v, P: [(f"{d} points faster", {"shift": d}) for d in (3, 5, 10) if d != _num(v["shift"])]},
    "sc_protect": {"cat": "Health & safety", "title": "If the main earner passes away", "tool": "protect", "key": ["years"],
                   "fields": [F("monthly_needs", "Family spending the income supports (₹ a month)", "inr"), F("years", "Years the family needs support", "n", 20, r=(1, 40, 1)),
                              F("liabilities", "Loans and debts to clear (₹)", "inr"), F("cover", "Existing life cover (₹)", "inr"),
                              F("survivor", "Survivor income (₹ a month)", "inr", 0, r=(0, 500000, 1000))]},
    # ---------------- Market forces ----------------
    "sc_crash": {"cat": "Market forces", "title": "Market crash before retirement", "cards": [{"type": "crash", "mode": "beforeret"}], "key": ["drop"],
                 "fields": [F("drop", "Equity falls by (%)", "n", 30, r=(5, 70, 5)), F("when", "Years before retirement", "n", 1, r=(0, 15, 1))],
                 "desc": lambda v: f"faces a {pct(_num(v['drop']), 0)} equity fall {_y(v['when'])} before retirement",
                 "alts": lambda v, P: [(f"{d}% fall, same timing", {"drop": d}) for d in (20, 30, 40)] + [(f"{pct(_num(v['drop']), 0)} fall early in the career (year 3)", {"mode": "fromnow", "when": 3})]},
    "sc_crashearly": {"cat": "Market forces", "title": "Market crash early in the career", "cards": [{"type": "crash", "mode": "fromnow"}], "key": ["drop"],
                      "fields": [F("drop", "Equity falls by (%)", "n", 30, r=(5, 70, 5)), F("when", "In (years from now)", "n", 3, r=(0, 30, 1))],
                      "desc": lambda v: f"faces a {pct(_num(v['drop']), 0)} equity fall in {_y(v['when'])} from now",
                      "alts": lambda v, P: [(f"{d}% fall, same timing", {"drop": d}) for d in (20, 40) if d != _num(v["drop"])] + [("Same fall 1 year before retirement", {"mode": "beforeret", "when": 1})]},
    "sc_lowret": {"cat": "Market forces", "title": "Returns lower than expected", "cards": [{"type": "returns"}], "key": ["shift"],
                  "fields": [F("shift", "Change in all returns (% points, − is lower)", "n", -2, r=(-5, 2, 0.5))],
                  "desc": lambda v: f"earns returns {abs(_num(v['shift'])):g} points a year {'lower' if _num(v['shift']) < 0 else 'higher'} than assumed",
                  "alts": lambda v, P: [(f"Returns {abs(d)} points lower", {"shift": d}) for d in (-1, -3) if d != _num(v["shift"])]},
    "sc_inflation": {"cat": "Market forces", "title": "Inflation stays higher", "cards": [{"type": "inflation"}], "key": ["shift"],
                     "fields": [F("shift", "Add to inflation (% points)", "n", 2, r=(0.5, 6, 0.5))],
                     "desc": lambda v: f"faces inflation {_num(v['shift']):g} points a year above the 5% assumption",
                     "alts": lambda v, P: [(f"Inflation {d} points higher", {"shift": d}) for d in (1, 3) if d != _num(v["shift"])]},
    # ---------------- Uncontrolled events ----------------
    "sc_shocks": {"cat": "Uncontrolled events", "title": "Three shocks at once", "key": ["months"],
                  "cards": [{"type": "jobloss", "from": 0, "benefit": 0}, {"type": "crash", "mode": "fromnow", "when": 1}, {"type": "lump", "name": "Family expense", "dir": "out", "year": 1}],
                  "fields": [F("months", "Months without income", "n", 12, r=(1, 36, 1)), F("drop", "Equity falls by (%)", "n", 30, card=1, r=(5, 70, 5)),
                             F("amount", "Family expense (₹, today's ₹)", "inr", 1500000, card=2, r=(0, 10000000, 50000))],
                  "desc": lambda v: f"loses income for {_m(v['months'])}, sees a {pct(_num(v['drop']), 0)} market fall and pays a {short(v['amount'])} family expense, all in the same year",
                  "alts": lambda v, P: [("Only the income loss", {"_off": [1, 2]}), ("Only the market fall", {"_off": [0, 2]}), ("Only the family expense", {"_off": [0, 1]})]},
    "sc_disaster": {"cat": "Uncontrolled events", "title": "Natural disaster damages the home", "key": ["amount"],
                    "cards": [{"type": "lump", "name": "Home repairs and temporary housing", "dir": "out"}, {"type": "jobloss", "from": 0, "benefit": 0}],
                    "fields": [F("amount", "Repairs and temporary housing not covered by insurance (₹)", "inr", 1500000, r=(50000, 20000000, 50000)),
                               F("year", "In (years from now)", "n", 0, r=(0, 20, 1)), F("months", "Months of lost income too (0 if none)", "n", 0, card=1, r=(0, 24, 1))],
                    "hook": _set(**{"from": (1, lambda v, P: _num(v["year"]) * 12)}),
                    "desc": lambda v: f"pays {short(v['amount'])} for repairs after a natural disaster " + (f"in {_y(v['year'])}" if round(_num(v["year"])) else "now") + (f" and loses income for {_m(v['months'])}" if _num(v.get("months")) else ""),
                    "alts": lambda v, P: [("Half the cost, with home insurance", {"amount": _num(v["amount"]) * .5}), ("Plus 3 months of lost income", {"months": 3})]},
    "sc_accident": {"cat": "Uncontrolled events", "title": "An accident stops work", "key": ["months"],
                    "cards": [{"type": "jobloss", "from": 0}, {"type": "lump", "name": "Treatment after the accident", "dir": "out", "year": 0}],
                    "fields": [F("months", "Months unable to work", "n", 6, r=(1, 36, 1)), F("benefit", "Insurance or employer payout (₹ a month)", "inr", 0, r=(0, 300000, 1000)),
                               F("treatment", "Treatment not covered by insurance (₹)", "inr", 800000, card=1, to="amount", r=(0, 10000000, 50000))],
                    "desc": lambda v: f"has an accident that stops work for {_m(v['months'])} and costs {short(v['treatment'])} in treatment",
                    "alts": lambda v, P: [("With a personal accident cover paying half the monthly spending", {"benefit": round(P["cur_expense"] * .5, -3)}),
                                          (f"{_m(12)} unable to work", {"months": 12})]},
    "sc_legal": {"cat": "Uncontrolled events", "title": "A legal or liability claim", "cards": [{"type": "lump", "name": "Legal or liability claim", "dir": "out"}], "key": ["amount"],
                 "fields": [F("amount", "Claim and legal costs (₹, today's ₹)", "inr", 2000000, r=(50000, 50000000, 50000)), F("year", "In (years from now)", "n", 1, r=(0, 20, 1))],
                 "desc": lambda v: f"pays a {short(v['amount'])} legal or liability claim in {_y(v['year'])}",
                 "alts": lambda v, P: [("Half the amount, with liability insurance", {"amount": _num(v["amount"]) * .5}), (f"{short(_num(v['amount']) * 2)} claim", {"amount": _num(v["amount"]) * 2})]},
}
TITLES = {k: s["title"] for k, s in SC.items()}


def fields_for(pid, c=None):
    fs = [dict(f) for f in SC[pid]["fields"]]
    if c is None:
        return fs
    loans = c["liabilities"]["items"]
    if SC[pid].get("needs_loan") and loans:
        ln = max(loans, key=lambda x: x["outstanding"])
        for f in fs:
            if f["key"] == "outstanding":
                f["default"] = ln["outstanding"]
            elif f["key"] == "cash":
                top = max(100000, ln["outstanding"])
                f["r"] = (0, top, _auto_range(top)[2])
            elif f["key"] == "rate":
                f["default"] = ln["interest_rate_pct"]
            elif f["key"] == "years" and ln.get("pending_months") and ln.get("suspect") != "tenure_inconsistent":
                f["default"] = round(ln["pending_months"] / 12, 1)
    if pid == "sc_protect":
        d = data_profile(c)
        dv = {"monthly_needs": d["living"], "liabilities": sum(x["outstanding"] for x in loans), "cover": c["insurance"]["life"].get("existing") or 0}
        for f in fs:
            if f["key"] in dv:
                f["default"] = round(dv[f["key"]])
    if pid == "sc_lumpvs":
        d = data_profile(c)
        for f in fs:
            if f["key"] == "eq_pct" and d["eq_pre"]:
                f["default"] = int(round(d["eq_pre"] / 5) * 5)
    return fs


def describe(pid, v):
    s = SC[pid]
    return s["desc"](v) if s.get("desc") else s["title"].lower()


def _alts(pid, v, P):
    s = SC[pid]
    return s["alts"](v, P) if s.get("alts") else []


def cards_of(pid, v, P=None):
    """The changes for one scenario, with the form values copied onto them."""
    s = SC[pid]
    cards = [dict(x) for x in s["cards"]]
    fkeys = {f["key"]: f for f in s["fields"]}
    for k, x in v.items():
        if x is None or k == "_off":
            continue
        f = fkeys.get(k)
        if f:
            cards[f.get("card", 0)][f.get("to", k)] = x
        else:
            cards[0][k] = x
    if s.get("hook") and P is not None:
        s["hook"](cards, v, P)
    off = set(v.get("_off") or [])
    return [x for i, x in enumerate(cards) if i not in off]


def card_of(pid, v):
    return cards_of(pid, v)[0]


# ======================================================================
# PARSING TYPED REPLIES (no model): "age 38, retire at 58, spend 50k"
# ======================================================================
_AMT = r"(-?₹?\s*\d[\d,]*(?:\.\d+)?)\s*(crores?|cr|lakhs?|lacs?|l|k|thousand)?"
_MUL = {"cr": 1e7, "crore": 1e7, "crores": 1e7, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5, "l": 1e5, "k": 1e3, "thousand": 1e3}
ALIASES = {
    "age": [r"(?<!retirement )(?<!plan )\bage(?:d)?\s*(?:is|of|=|:)?\s*", r"\bi am\s*", r"\bhe is\s*", r"\bshe is\s*"],
    "retire_age": [r"retire(?:s|ment)?\s*(?:age)?\s*(?:at|by|is|=|:)?\s*(?:age\s*)?"],
    "retire_spend": [r"(?:spend(?:ing)?|expenses?|needs?)\s*(?:in retirement)?\s*(?:of|is|=|:)?\s*"],
    "plan_age": [r"(?:plan(?:ning)?\s*(?:until|till|to)\s*(?:age)?|life expectancy(?: of)?|live (?:to|until|till))\s*"],
    "step_up": [r"step[- ]?up\s*(?:of|is|=|:)?\s*"],
    "pension": [r"(?:pension|rent(?:al)?(?: income)?)\s*(?:of|is|=|:)?\s*"],
    "price": [r"(?:price|cost(?:ing|s)?|worth|for)\s*(?:of|is|=|:)?\s*", r"(?=₹)"],
    "cost": [r"(?:cost(?:ing|s)?|fees?|worth|for)\s*(?:of|is|=|:)?\s*", r"(?=₹)"],
    "amount": [r"(?:amount|support|bill|expense|of|for)\s*(?:of|is|=|:)?\s*", r"(?=₹)"],
    "rate": [r"(?:interest|rate)\s*(?:of|is|at|=|:)?\s*"],
    "tenure": [r"(?:tenure|term)\s*(?:of|is|=|:)?\s*"],
    "ltv": [r"(?:ltv|loan share|financed?)\s*(?:of|is|=|:)?\s*"],
    "cash": [r"(?:cash|surplus|spare|lump ?sum)\s*(?:of|is|available|=|:)?\s*"],
    "outstanding": [r"(?:outstanding|balance)\s*(?:of|is|=|:)?\s*"],
    "drop": [r"(?:fall(?:s)?|drop(?:s)?|crash(?:es)?|down)\s*(?:of|by|=|:)?\s*"],
    "running": [r"running cost\s*(?:of|is|=|:)?\s*", r"maintenance\s*(?:of|is|=|:)?\s*"],
    "benefit": [r"(?:benefit|severance|still coming in)\s*(?:of|is|=|:)?\s*"],
}


RANGE = {"age": (15, 90), "retire_age": (30, 90), "plan_age": (60, 110), "step_up": (0, 30), "rate": (0, 30), "tenure": (1, 40),
         "ltv": (0, 100), "drop": (1, 100), "pension": (0, 1e8), "benefit": (0, 1e8), "eq_pct": (0, 100)}


def _amount(numtxt, unit):
    v = float(numtxt.replace("₹", "").replace(",", "").strip())
    return v * _MUL.get((unit or "").lower(), 1)


def parse_typed(text, fields):
    """A small deterministic reader for typed answers. Returns {key: value} for what it is sure of."""
    t = " " + re.sub(r"\b(?:rs\.?|inr)\s*(?=\d)", "₹", (text or "").lower()) + " "
    keys = {f["key"] for f in fields}
    out = {}
    for f in fields:
        k = f["key"]
        if f["kind"] == "sel":
            if re.search(r"\b(loan|emi|financ\w*|borrow\w*)\b", t) and k == "funding":
                out[k] = "loan"
            elif re.search(r"\bcash\b", t) and k == "funding":
                out[k] = "cash"
            continue
        lo, hi = RANGE.get(k, (1000, 1e10) if f["kind"] == "inr" else (-1e9, 1e9))
        for a in ALIASES.get(k, []):
            hit = next((v for m in re.finditer(a + _AMT, t) for v in [_amount(m.group(1), m.group(2))] if lo <= v <= hi), None)
            if hit is not None:
                out[k] = hit
                break
    if "age" in keys and "age" not in out:
        m = re.search(r"\b(\d{2})\s*(?:years? old|yrs? old|y/?o)\b", t)
        if m:
            out["age"] = float(m.group(1))
    if "years" in keys:
        m = re.search(r"\b(\d{1,2})\s*(?:years?|yrs?)\s*(earlier|early|sooner|before|later|late|after|more)\b", t)
        if m and "retire" in t:
            out["years"] = float(m.group(1)) * (-1 if m.group(2) in ("earlier", "early", "sooner", "before") else 1)
        else:
            m = re.search(r"\bin\s*(\d{1,2})\s*(?:years?|yrs?)\b", t) or re.search(r"\bfor\s*(\d{1,2})\s*(?:years?|yrs?)\b", t) or re.search(r"\b(\d{1,2})\s*(?:years?|yrs?)\s*(?:left|remaining|to go)\b", t)
            if m:
                out["years"] = float(m.group(1))
    if "months" in keys:
        m = re.search(r"\b(\d{1,2})\s*months?\b", t) or re.search(r"\b(?:a|one)\s*year\b", t)
        if m:
            out["months"] = float(m.group(1)) if m.groups() else 12.0
    if "year" in keys:
        m = re.search(r"\bin\s*(\d{1,2})\s*(?:years?|yrs?)\b", t)
        if m:
            out["year"] = float(m.group(1))
    if "start" in keys:
        m = re.search(r"\bin\s*(\d{1,2})\s*(?:years?|yrs?)\b", t)
        if m:
            out["start"] = float(m.group(1))
    if "delta" in keys:
        m = re.search(r"\b(cut|reduce|lower|decrease|stop)\w*\b", t)
        n_ = re.search(_AMT, t[t.find("sip"):] if "sip" in t else t)
        if n_:
            v = _amount(n_.group(1), n_.group(2))
            out["delta"] = -abs(v) if m else abs(v)
    if "drop" in keys and "drop" not in out:
        m = re.search(r"\b(\d{1,2})\s*%", t)
        if m:
            out["drop"] = float(m.group(1))
    return out


# ======================================================================
# FORM AND STATE
# ======================================================================
def _auto_range(v):
    """A slider range for an amount with no fixed range: 0 to about three times the value, in round steps."""
    v = abs(float(v or 0))
    hi = max(100000.0, v * 3)
    e = 10 ** math.floor(math.log10(hi))
    hi = math.ceil(hi / e) * e
    step = max(100, int(round(hi / 200, -int(math.floor(math.log10(hi / 200))))))
    return 0, int(hi), step


def form_block(pid, title, submit, profile_fields, scen_fields, values, note_text=""):
    def fld(f, group):
        v = values.get(f["key"], f.get("default"))
        d = {"key": f["key"], "label": f["label"], "kind": f["kind"], "group": group, "value": "" if v is None else v,
             "req": bool(f.get("req")) or f["key"] in SC.get(pid, {}).get("key", []), "ph": f.get("ph", ""), "hint": f.get("hint", "")}
        if f.get("options"):
            d["options"] = [{"v": a, "l": b} for a, b in f["options"]]
        if f.get("loan"):
            d["loan"] = True
        if group == "scenario" and f["kind"] in ("n", "inr"):
            lo, hi, st = f.get("r") or _auto_range(v if isinstance(v, (int, float)) else f.get("default"))
            if isinstance(v, (int, float)):
                lo, hi = min(lo, v), max(hi, v)
            d.update(min=lo, max=hi, step=st)
        return d
    return {"type": "form", "pid": pid, "title": title, "submit": submit, "note": note_text,
            "fields": [fld(f, "profile") for f in profile_fields] + [fld(f, "scenario") for f in scen_fields]}


def suggest(c, known):
    d = data_profile(c)
    s = {**stored(c), **{k: v for k, v in known.items() if k in PKEYS}}
    if "retire_spend" not in s:
        s["retire_spend"] = int(round(d["living"], -3))
    if "age" not in s and d["age"]:
        s["age"] = d["age"]
    return s


def _ageof(v, r):
    return f"Beyond age {r['plan_age']}" if v > r["plan_age"] else f"Age {round(v)}"


def chart_block(title, base, w, note_text=""):
    b, a = base["bands"], w["bands"]
    marks = [{"x": w["retire_age"], "label": "Retirement" + (" (what-if)" if w["retire_age"] != base["retire_age"] else "")}]
    if w["retire_age"] != base["retire_age"]:
        marks.append({"x": base["retire_age"], "label": "Planned retirement"})
    return {"type": "chart", "title": title, "x": a["ages"], "xlabel": "Age", "yfmt": "inr",
            "band": {"lo": [round(v) for v in a["p10"]], "hi": [round(v) for v in a["p90"]], "name": "Likely range, what-if (8 in 10 futures)"},
            "series": [{"name": "Today's plan, typical", "values": [round(v) for v in b["p50"]], "style": "dash", "tone": "before"},
                       {"name": "With the what-if, typical", "values": [round(v) for v in a["p50"]], "style": "line", "tone": "after"}],
            "marks": marks, "note": note_text}


def _r(x, step):
    return None if x is None else int(math.ceil(x / step) * step)


# ======================================================================
# THE ANSWER FOR ONE SCENARIO
# ======================================================================



def _clean(d):
    out = {}
    for k, v in (d or {}).items():
        if v in (None, ""):
            continue
        if isinstance(v, str) and k not in ("funding", "mode"):
            try:
                v = float(v.replace(",", "").replace("₹", ""))
            except ValueError:
                continue
        out[k] = v
    return out


def _data_rows(fn, d):
    return [f"Investable assets {inr(d['corpus'])} (property is not counted)", f"Monthly SIP {inr(d['sip'])} (funds and ETFs)",
            f"Other monthly contributions {inr(d['other_contrib'])} (EPF, PPF, NPS, ESOP, gold)",
            f"Living costs {inr(d['living'])} a month" + (f", plus EMIs of {inr(d['emi'])}" if d["emi"] else ""),
            f"Liquid reserve (savings) {inr(d['liquid'])}", f"Equity share of investable assets {pct(d['eq_pre'], 0)}"]


def result(pid, c, ctx, fn):
    """Returns the keyword arguments for prompts.Answer."""
    spec = SC[pid]
    scn = ctx.get("scn") or {}
    known = {k: v for k, v in _clean(scn.get("known")).items() if k in PKEYS}
    vals = _clean({**(scn.get("params") or {}), **(scn.get("values") or {})}) if scn.get("for") in (None, pid) else {}
    submitted = bool(scn.get("submitted"))
    for k in PKEYS:
        if k in vals:
            known[k] = vals[k]
    sfields = fields_for(pid, c)
    given = {f["key"]: vals[f["key"]] for f in sfields if f["key"] in vals}
    title = TITLES[pid]
    state = {"for": pid, "known": known}

    if spec.get("tool"):
        if spec.get("needs_loan") and not c["liabilities"]["items"]:
            return dict(status="na", reason=f"{fn} has no loan in the workbook, so there is no loan to test.", alts=["sc_sip", "sc_medical", "cashflow"])
        pfields = []
        miss = []
    else:
        pfields = PROFILE_FIELDS
        mf, probs = profile_missing(c, known)
        miss = [f["label"].split(",")[0].lower() for f in mf] + probs
    defaults = {f["key"]: f.get("default") for f in sfields}
    v = {k: given.get(k, defaults.get(k)) for k in defaults}
    scen_missing = [f["label"] for f in sfields if f["key"] in spec["key"] and v.get(f["key"]) is None]
    keys_stated = all(k in given for k in spec["key"])
    if miss or scen_missing or not (submitted or keys_stated):
        d = data_profile(c)
        need = miss + ([x.lower() for x in scen_missing] if scen_missing else ([] if keys_stated else ["the details of the scenario"]))
        what = ", ".join(need[:-1]) + (" and " if len(need) > 1 else "") + need[-1] if need else "a confirmation of the inputs"
        lead = (f"To run this for {fn}, I need {what}. These are not in the workbook." if miss else f"To run this for {fn}, please confirm {what}.") + \
            " Fill in the form below, or reply in your own words."
        if submitted and (miss or scen_missing):
            lead = f"A few inputs are still missing or do not fit together: {what}. Please complete the form below."
        fvals = dict(suggest(c, known))
        fvals.update(given)
        blocks = [form_block(pid, f"Inputs for: {title}", "Run the scenario", pfields, sfields, fvals,
                             "Suggested values are pre-filled. Everything you enter is remembered for the rest of this chat only.")]
        if pfields:
            blocks.append(lst(f"Taken from {fn}'s data", _data_rows(fn, d), "Market return, inflation and healthcare cost assumptions use the studio defaults and are listed with the results."))
        if spec.get("needs_loan") and any(l.get("suspect") == "tenure_inconsistent" for l in c["liabilities"]["items"]):
            blocks.append(note("flag", "Check the loan term", "The stored loan tenure does not match the outstanding balance and EMI, so the remaining term must come from a loan statement."))
        return dict(status="input", lead=lead, blocks=blocks, facts={}, cacheable=False, areas=[],
                    scenario=dict(state, pending=pid, params=given))

    state["params"] = {k: x for k, x in v.items() if x is not None}
    if spec.get("tool"):
        return globals()["_" + spec["tool"]](c, fn, v, state, sfields)
    P, d = profile(c, known)
    cards = cards_of(pid, v, P)
    G = goal_cards(c)
    base = run(build(P, G), 2)
    w = run(build(P, G + cards), 2)
    bp, wp = round(base["success"] * 100), round(w["success"] * 100)
    dpts = wp - bp
    desc = describe(pid, v)
    tgt = round(TARGET * 100)
    # alternatives
    alts = []
    for label, patch in _alts(pid, v, P):
        r = run(build(P, G + cards_of(pid, {**v, **patch}, P)), 1)
        alts.append({"option": label, "works_in_100": round(r["success"] * 100), "typical_at_retirement": short(r["med_ret"])})
    gap = None
    if w["success"] < TARGET:
        gl, gs, gsp = gap_lump(P, G + cards), gap_sip(P, G + cards), gap_spend(P, G + cards)
        gap = {"lump_sum_now": _r(gl, 50000), "extra_sip_a_month": _r(gs, 500), "retirement_spending_cut_pct": None if gsp is None else math.ceil(gsp * 200) / 2}
    e0, e1 = earliest_retire(P, G), earliest_retire(P, G + cards)
    buy = cards[0]["type"] == "purchase"
    maxp = max_price(P, G + cards, len(G)) if buy and base["success"] >= TARGET else None
    reserve = _reserve(cards, P, d)

    meas = measures
    facts = {"scenario": f"{fn} {desc}", "futures": 100, "target_out_of_100": tgt, "today": meas(base), "with_change": meas(w), "change_pts": dpts,
             "retirement_age_today": base["retire_age"], "retirement_age_with_change": w["retire_age"], "plan_age": w["plan_age"],
             "earliest_retirement_at_target_today": e0, "earliest_retirement_at_target_with_change": e1, "funding_gap": gap and {"lump_sum_now": short(gap["lump_sum_now"]) if gap["lump_sum_now"] else "more than ₹30 Cr",
                                       "extra_sip_a_month": inr(gap["extra_sip_a_month"]) if gap["extra_sip_a_month"] else "more than ₹6 L",
                                       "retirement_spending_cut_pct": gap["retirement_spending_cut_pct"]},
             "alternatives": alts, "highest_price_that_keeps_target": short(_r(maxp, 50000)) if maxp is not None else None, "reserve_check": reserve,
             "inputs": {"from_data": _data_rows(fn, d), "entered": {k: x for k, x in known.items()}, "scenario": state["params"]},
             "goals": measures(w)["goals"], "amounts_note": "Amounts are already rounded for writing; copy them exactly as given."}

    blocks = [kpis([("Plan works in, with the what-if", f"{wp} of 100", f"today {bp} of 100 futures"),
                    ("Change", f"{'+' if dpts > 0 else '−' if dpts < 0 else ''}{abs(dpts)} pts", f"aim {tgt} of 100"),
                    (f"Typical savings at retirement (age {w['retire_age']})", short(w["med_ret"]), f"today {short(base['med_ret'])}"),
                    ("Money lasts until, tough markets", _ageof(w["ruin10"], w), f"today {_ageof(base['ruin10'], base).lower()}")]),
              chart_block("Savings through life", base, w, "Future rupees. The shaded band is where savings land in 8 of 10 simulated futures with the what-if.")]
    rows = [["Plan works in (of 100 futures)", str(bp), str(wp)],
            [f"Typical savings at retirement", short(base["med_ret"]), short(w["med_ret"])],
            ["Savings at retirement, tough markets (worst 1 in 10)", short(base["p10_ret"]), short(w["p10_ret"])],
            [f"Typical amount left at age {w['plan_age']}", short(base["med_end"]), short(w["med_end"])],
            ["Money lasts until, tough markets", _ageof(base["ruin10"], base), _ageof(w["ruin10"], w)],
            ["Money lasts until, a typical future", _ageof(base["ruin50"], base), _ageof(w["ruin50"], w)],
            [f"Earliest retirement with {tgt} of 100", "Not reachable" if e0 is None else f"Age {e0}", "Not reachable" if e1 is None else f"Age {e1}"]]
    if base.get("wd") is not None:
        rows.append(["Starting withdrawal rate at retirement", pct(round(base["wd"] * 100, 1)), pct(round(w["wd"] * 100, 1))])
    for g in w["goals"]:
        rows.append([f"{g['name']}: paid in full (of 100), {short(g['amount'])} in {g['t']} years", "–", str(round(g["success"] * 100))])
    blocks.append(table("Today's plan against the what-if", ["Measure", "Today's plan", "With the what-if"], rows,
                        "Amounts are in future rupees except where marked. Same 2,000 market paths for both, so the difference comes from the decision."))
    if alts:
        blocks.append(table("Other choices, one change at a time", ["Option", "Plan works in (of 100)", "Typical savings at retirement"],
                            [[f"As entered: {desc}", str(wp), short(w["med_ret"])]] + [[a["option"], str(a["works_in_100"]), a["typical_at_retirement"]] for a in alts]))
    if not gap:
        blocks.append(note("info", "No extra saving needed", f"With this change the plan still works in {wp} of 100 futures, at or above the {tgt} aim."))
    if maxp is not None:
        price = _num(v["price"])
        blocks.append(kpis([("Price entered", short(price), ""), (f"Highest price that keeps {tgt} of 100", short(_r(maxp, 50000)), "same way of paying"),
                            ("Verdict", "Within budget" if price <= maxp else "Above budget", "" if price <= maxp else f"by {short(price - maxp)}")]))
    elif buy:
        blocks.append(note("gap", "Highest affordable price not shown", f"Even without the purchase, today's plan works in {bp} of 100 futures, below the {tgt} aim, so there is no price that keeps the aim."))
    if reserve and "months_without_income" in reserve:
        lasts = reserve["reserve_lasts_months"]
        blocks.append(kpis([("Cost of the income gap", inr(reserve["cost"]), f"{reserve['months_without_income']} months of spending incl. EMIs" + (" plus one-off bills" if reserve.get("bills") else "")),
                            ("Liquid reserve", inr(reserve["liquid_reserve"]), "savings"),
                            ("Reserve lasts", "indefinitely" if lasts is None else f"{lasts} months", ""),
                            ("Sold from investments", inr(reserve["shortfall_beyond_reserve"]), "or borrowed")]))
    elif reserve:
        blocks.append(kpis([("One-off cost", inr(reserve["bill"]), "paid from savings"), ("Liquid reserve", inr(reserve["liquid_reserve"]), "savings"),
                            ("Beyond the reserve", inr(reserve["beyond_reserve"]), "from investments or a loan")]))
    blocks.append(lst("Inputs used", [f"From data: {x}" for x in _data_rows(fn, d)] +
                      [f"{'Entered in this chat' if f['key'] in known else 'From the record' if f['key'] in stored(c) else 'Default'}: {f['label']} = {_fmt_in(f, P.get(f['key']))}" for f in PROFILE_FIELDS] +
                      [f"Goal on the record: {g['name']}, {inr(g['cost'])} today in {g['years']} years" for g in G] +
                      [f"Scenario: {f['label']} = {_fmt_in(f, v.get(f['key']))}" for f in sfields if v.get(f["key"]) is not None and (not f.get("loan") or v.get("funding") == "loan")]))
    blocks.append(form_block(pid, "Change the inputs and run again", "Run again", PROFILE_FIELDS, sfields, dict(known, **state["params"])))
    lead = f"If {fn} {desc}, the plan works in {wp} of 100 simulated futures, against {bp} today."
    if spec.get("focus") == "maxprice" and maxp is not None:
        lead = f"The highest price that keeps {poss(fn)} plan at {tgt} of 100 futures is about {short(_r(maxp, 50000))}; at {short(_num(v['price']))} the plan works in {wp} of 100."
    if spec.get("focus") == "property":
        share = d["corpus"] / d["networth"] * 100 if d["networth"] > 0 else None
        facts["net_worth"], facts["investable_assets"] = short(d["networth"]), short(d["corpus"])
        facts["investable_share_of_net_worth_pct"] = None if share is None else round(share)
        blocks.insert(1, kpis([("Net worth", short(d["networth"]), "incl. property"), ("Investable assets", short(d["corpus"]), "property not counted"),
                               ("Share that can fund retirement", "–" if share is None else pct(round(share), 0), "of net worth")]))
    if gap and (gap["extra_sip_a_month"] is not None or gap["lump_sum_now"] is not None):
        fix = (f"about {inr(gap['extra_sip_a_month'])} more in the SIP each month" if gap["extra_sip_a_month"] is not None
               else f"about {short(gap['lump_sum_now'])} invested now")
        sw = f"To get back to {tgt} of 100 with this change, {fn} would need {fix}" + \
             (f", or to retire at {e1}" if e1 is not None and e1 != w["retire_age"] else "") + "."
        facts["easiest_fix"] = fix
    elif gap:
        sw = f"That is below the {tgt} of 100 aim, and no single fix in the table closes the gap on its own."
    else:
        sw = f"That stays at or above the {tgt} of 100 aim, so no extra saving is needed."
    ask = ("Bullet 1: the chance the plan works, today against with the change (of 100 futures). "
           "Bullet 2: typical savings at retirement, today against with the change. "
           "Bullet 3: if below the aim, give easiest_fix from the fact pack as the easiest way to reach it (all options are listed under the answer); otherwise say no extra saving is needed. "
           "Bullet 4, only if it helps: the best alternative choice, or the reserve check. One point in each bullet. Use only the figures in the fact pack.")
    reach = f"brings the plan to {tgt} of 100 futures"
    if gap:
        opts = ([{"label": f"Add about {inr(gap['extra_sip_a_month'])} a month to the SIP", "detail": reach + ", rising with the step-up", "kind": "gradual"}] if gap["extra_sip_a_month"] else []) + \
               ([{"label": f"Invest about {short(gap['lump_sum_now'])} now as a lump sum", "detail": reach, "kind": "lump"}] if gap["lump_sum_now"] else []) + \
               ([{"label": f"Retire at {e1} instead of {w['retire_age']}", "detail": reach, "kind": "delay"}] if e1 and e1 != w["retire_age"] else []) + \
               ([{"label": f"Spend {pct(gap['retirement_spending_cut_pct'])} less in retirement", "detail": reach + ", for life", "kind": "cut"}] if gap["retirement_spending_cut_pct"] else [])
    else:
        opts = [{"label": f"Go ahead as entered: {desc}", "detail": f"the plan works in {wp} of 100 futures", "kind": msfit.kind_of(desc)}]
    opts += [{"label": a["option"], "detail": f"the plan works in {a['works_in_100']} of 100 futures", "kind": msfit.kind_of(a["option"])} for a in alts if a["works_in_100"] >= tgt]
    rb = recs_block(c, fn, opts, "No single change in this answer brings the plan back to the aim. Combine two or more of the options above, or review the goal itself.")
    blocks.insert(len(blocks) - 1, rb)
    if gap:                              # below the aim: close with the single changes that each fix it (0 = already known not to)
        track = back_on_track(P, G + cards, w, sip=gap["extra_sip_a_month"] or 0, lump=gap["lump_sum_now"] or 0,
                              spend_pct=gap["retirement_spending_cut_pct"] or 0, retire_at=e1 or 0)
        facts["back_on_track"] = [{"change": i["label"], "chance_of_success_pct": i["chance"]} for i in track]
        blocks.insert(len(blocks) - 1, track_block(track, w))          # just above the "run again" form
    return dict(status="ready", blocks=blocks, facts=facts, lead=lead, sowhat=sw, ask=ask, cacheable=False, areas=["assets"], paras=2,
                scenario=dict(state, pending=None))


def recs_block(c, fn, opts, empty=""):
    """All the recommendations, with the one that best suits the customer's Money Sign marked."""
    mf = msfit.fit(c, [{"label": o["label"], "kind": o["kind"]} for o in opts])
    best = mf[0]["suggested_option"] if mf else None
    b = {"type": "recs", "title": "Recommendations", "items": [{"label": o["label"], "detail": o.get("detail", ""), "best": o["label"] == best} for o in opts],
         "empty": empty, "sign": "", "why": ""}
    if mf:
        f, text = mf
        b["sign"] = f["money_sign"]
        k = next(i for i, o in enumerate(opts) if o["label"] == best) + 1
        t = text.replace("Money Sign fit: ", "", 1)
        a, z = t.find("most comfortable with "), t.find(", because ")
        if a >= 0 and z > a:
            t = t[:a] + f"most comfortable with option {k}" + t[z:]
        b["why"] = t[0].upper() + t[1:]
    return b


def poss(n):
    return n + ("'" if n.endswith("s") else "'s")


def _reserve(cards, P, d):
    """Can the liquid reserve absorb the income gap and one-off bills without selling investments?"""
    jl = [x for x in cards if x["type"] == "jobloss" and _num(x.get("months")) > 0] +          [{"months": x.get("job_months"), "benefit": 0} for x in cards if x["type"] == "concentrated" and _num(x.get("job_months")) > 0]
    bills = sum(_num(x.get("amount")) for x in cards if x["type"] == "lump" and x.get("dir") != "in")
    if jl:
        months = sum(_num(x.get("months")) for x in jl)
        burn = max(0.0, P["cur_expense"] - max(_num(x.get("benefit")) for x in jl))
        cost = burn * months + bills
        return {"months_without_income": round(months), "cost": round(cost), "bills": round(bills), "liquid_reserve": d["liquid"],
                "reserve_lasts_months": round(d["liquid"] / burn, 1) if burn else None, "shortfall_beyond_reserve": round(max(0, cost - d["liquid"]))}
    if bills:
        left = d["liquid"] - bills
        return {"bill": round(bills), "liquid_reserve": d["liquid"], "reserve_left": round(max(0, left)), "beyond_reserve": round(max(0, -left))}
    return None


def _fmt_in(f, x):
    if x is None:
        return "–"
    if f["kind"] == "inr":
        return inr(x)
    if f["kind"] == "sel":
        return dict(f.get("options") or []).get(x, str(x))
    return ("%g" % x) if isinstance(x, (int, float)) else str(x)


def _prepay(c, fn, v, state, sfields):
    r = prepay_vs_invest({k: _num(v[k]) for k in ("outstanding", "rate", "years", "cash", "eq_pct")}, MARKET)
    yrs, mo = divmod(r["months_saved"], 12)
    facts = {"loan_outstanding": round(_num(v["outstanding"])), "rate_pct": _num(v["rate"]), "remaining_years": _num(v["years"]), "cash": round(_num(v["cash"])),
             "emi": round(r["emi"]), "interest_saved_by_prepaying": round(r["interest_saved"]), "loan_ends_early_by": f"{yrs} years {mo} months",
             "investing_ends_ahead_in_100": round(r["p_invest_wins"] * 100), "typical_gain_from_investing": round(r["med_diff"]),
             "tough_markets_investing_vs_prepaying": round(r["p10_diff"]), "break_even_return_pct": r["break_even_pct"], "futures": 100, "equity_share_pct": _num(v["eq_pct"])}
    blocks = [kpis([("Prepay: certain saving", inr(round(r["interest_saved"])), f"interest saved; loan ends {yrs} yrs {mo} mo early"),
                    ("Investing ends ahead in", f"{round(r['p_invest_wins'] * 100)} of 100", "simulated futures"),
                    ("Typical gain from investing", short(r["med_diff"]), "at the end of the original term"),
                    ("Break-even return", pct(r["break_even_pct"]) + " a year", "investing must beat this after tax")]),
              table("Prepay or invest", ["Item", "Value"], [["Loan outstanding", inr(_num(v["outstanding"]))], ["Interest rate", pct(_num(v["rate"]), 2)],
                                                            ["Remaining term", f"{'%g' % _num(v['years'])} years"], ["EMI", inr(round(r["emi"]))],
                                                            ["Cash used", inr(_num(v["cash"]))], ["Tough markets (worst 1 in 10): investing minus prepaying", short(r["p10_diff"])]],
                    "Prepaying keeps the EMI and closes the loan early; the freed EMI is then invested. Both are compared at the end of the original term. 3,000 monthly market paths."),
              note("info", "Liquidity", "Investing keeps the cash available for emergencies. Prepaying is a guaranteed return equal to the loan rate. Tax benefits on the loan and taxes on gains are not included."),
              note("flag", "Check the loan term", "The stored loan tenure does not match the outstanding balance and EMI; the remaining term used here is the one entered in this chat."),
              form_block("sc_prepay", "Change the inputs and run again", "Run again", [], sfields, state["params"])]
    lead = f"Prepaying {inr(_num(v['cash']))} saves {fn} about {inr(round(r['interest_saved']))} of interest for certain, while investing it ends ahead in {round(r['p_invest_wins'] * 100)} of 100 simulated futures."
    sw = f"The break-even is {pct(r['break_even_pct'])} a year after tax: investing has to beat that to come out ahead."
    ask = ("Bullet 1: the certain interest saved by prepaying. Bullet 2: the chance investing ends ahead. "
           "Bullet 3: the break-even return. Bullet 4: that investing keeps the cash available. One point in each bullet. Use only the fact pack.")
    return _tool_answer(c, facts, blocks, lead, sw, ask,
                        [{"label": f"Prepay the loan with the {inr(_num(v['cash']))}", "detail": f"a certain saving of {inr(round(r['interest_saved']))} in interest", "kind": "certain"},
                         {"label": "Invest the cash instead", "detail": f"ends ahead in {round(r['p_invest_wins'] * 100)} of 100 futures; must beat {pct(r['break_even_pct'])} a year", "kind": "growth"}],
                        "liabilities", state)


def _tool_answer(c, facts, blocks, lead, sw, ask, options, area, state):
    blocks.insert(len(blocks) - 1, recs_block(c, first_name(c), options))
    return dict(status="ready", blocks=blocks, facts=facts, lead=lead, sowhat=sw, cacheable=False, areas=[area], ask=ask, paras=2,
                scenario=dict(state, pending=None))


def first_name(c):
    return c["meta"]["name"].split()[0]


def lump_vs_staged(o, P):
    """All at once against equal monthly instalments from a cash account. 3,000 monthly paths."""
    n, M, S = 3000, round(o["years"] * 12), max(1, round(o["stage_months"]))
    eq_mu, eq_sd = math.log(1 + P["eq_mean"] / 100) / 12, P["eq_vol"] / 100 / math.sqrt(12)
    dm, dv, w, corr = P["debt_mean"] / 100 / 12, P["debt_vol"] / 100 / math.sqrt(12), o["eq_pct"] / 100, P["corr"]
    cr = math.sqrt(1 - corr * corr)
    g = np.random.default_rng(777)
    lump, inv, cash = np.full(n, float(o["amount"])), np.zeros(n), np.full(n, float(o["amount"]))
    for k in range(M):
        z1, z2 = g.standard_normal(n), g.standard_normal(n)
        rd = dm + dv * (corr * z1 + cr * z2)
        rp = w * (np.exp(eq_mu + eq_sd * z1) - 1) + (1 - w) * rd
        if k < S:
            cash -= o["amount"] / S
            inv += o["amount"] / S
        lump *= 1 + rp
        inv *= 1 + rp
        cash *= 1 + rd
    st = inv + cash
    a, b = np.sort(lump), np.sort(st)
    return {"p_staged_wins": float((st > lump).mean()), "med_lump": _q(a, .5), "med_staged": _q(b, .5), "p10_lump": _q(a, .1), "p10_staged": _q(b, .1),
            "p90_lump": _q(a, .9), "p90_staged": _q(b, .9)}


def _lumpvs(c, fn, v, state, sfields):
    o = {k: _num(v[k]) for k in ("amount", "stage_months", "years", "eq_pct")}
    r = lump_vs_staged(o, MARKET)
    sw_ = round(r["p_staged_wins"] * 100)
    sm = round(o["stage_months"])
    facts = {"amount": short(o["amount"]), "staged_over_months": sm, "horizon_years": round(o["years"]), "equity_share_pct": round(o["eq_pct"]),
             "staged_ends_ahead_in_100": sw_, "lump_sum_ends_ahead_in_100": 100 - sw_, "typical_lump_sum": short(r["med_lump"]), "typical_staged": short(r["med_staged"]),
             "tough_markets_lump_sum": short(r["p10_lump"]), "tough_markets_staged": short(r["p10_staged"]), "futures": 100}
    blocks = [kpis([("Staged investing ends ahead in", f"{sw_} of 100", f"lump sum ahead in {100 - sw_} of 100"),
                    ("Typical result, lump sum", short(r["med_lump"]), f"staged {short(r['med_staged'])}"),
                    ("Tough markets (worst 1 in 10), lump sum", short(r["p10_lump"]), f"staged {short(r['p10_staged'])}")]),
              table(f"Lump sum or staged over {sm} months", ["Measure", "All at once", "Staged"],
                    [["Typical result", short(r["med_lump"]), short(r["med_staged"])], ["Tough markets (worst 1 in 10)", short(r["p10_lump"]), short(r["p10_staged"])],
                     ["Good markets (best 1 in 10)", short(r["p90_lump"]), short(r["p90_staged"])], ["Ends ahead (of 100 futures)", str(100 - sw_), str(sw_)]],
                    f"{short(o['amount'])} for {round(o['years'])} years at {round(o['eq_pct'])}% equity. The amount not yet invested waits in debt. 3,000 monthly market paths. Taxes are not included."),
              note("info", "Regret, not return", "Neither approach is certain to win. Staging mostly reduces regret if markets fall soon after investing."),
              form_block("sc_lumpvs", "Change the inputs and run again", "Run again", [], sfields, state["params"])]
    lead = f"Investing {short(o['amount'])} all at once ends ahead in {100 - sw_} of 100 simulated futures; staging it over {sm} months ends ahead in {sw_}."
    sw = f"In tough markets (worst 1 in 10) the lump sum ends at {short(r['p10_lump'])} against {short(r['p10_staged'])} staged."
    ask = ("Bullet 1: how often each approach ends ahead (of 100 futures). Bullet 2: the typical result of each. Bullet 3: the tough-markets result of each. "
           "Bullet 4: that staging mostly reduces regret. One point in each bullet. Use only the fact pack.")
    return _tool_answer(c, facts, blocks, lead, sw, ask, [{"label": "Invest it all at once", "detail": f"ends ahead in {100 - sw_} of 100 futures; typical {short(r['med_lump'])}", "kind": "lump"},
                                                          {"label": f"Stage it over {sm} months", "detail": f"ends ahead in {sw_} of 100 futures; tough markets {short(r['p10_staged'])}", "kind": "gradual"}], "assets", state)


def rate_rise(o):
    emi0, emi1 = emi_of(o["outstanding"], o["rate"], o["years"]), emi_of(o["outstanding"], o["rate"] + o["rise"], o["years"])
    i1, M = (o["rate"] + o["rise"]) / 1200, o["years"] * 12
    x = 1 - i1 * o["outstanding"] / emi0 if emi0 else 0
    n1 = -math.log(x) / math.log(1 + i1) if x > 0 else math.inf
    return {"emi0": emi0, "emi1": emi1, "extra_emi": emi1 - emi0, "extra_interest_same_term": (emi1 - emi0) * M,
            "new_months": n1, "extra_months": n1 - M, "extra_interest_same_emi": emi0 * n1 - emi0 * M if math.isfinite(n1) else None}


def _rate(c, fn, v, state, sfields):
    o = {k: _num(v[k]) for k in ("outstanding", "rate", "years", "rise")}
    r = rate_rise(o)
    fin = math.isfinite(r["new_months"])
    em = round(r["extra_months"]) if fin else None
    xi = r["extra_interest_same_emi"]
    facts = {"loan_outstanding": inr(round(o["outstanding"])), "rate_now_pct": o["rate"], "rate_after_pct": round(o["rate"] + o["rise"], 2), "remaining_years": o["years"],
             "emi_today": inr(round(r["emi0"])), "option_a_keep_term_new_emi": inr(round(r["emi1"])), "option_a_extra_emi_a_month": inr(round(r["extra_emi"])),
             "option_a_extra_interest": inr(round(r["extra_interest_same_term"])), "option_b_keep_emi_extra_months": em,
             "option_b_extra_interest": inr(round(xi)) if xi is not None else "the EMI no longer covers the interest"}
    blocks = [kpis([("EMI today", inr(round(r["emi0"])), f"{pct(o['rate'], 2)}, {'%g' % o['years']} years left"),
                    ("Option A: keep the term", inr(round(r["emi1"])), f"+{inr(round(r['extra_emi']))} a month, {inr(round(r['extra_interest_same_term']))} more interest"),
                    ("Option B: keep the EMI", f"+{em} months" if fin else "Never repaid",
                     f"{inr(round(xi))} more interest" if xi is not None else "EMI no longer covers the interest")]),
              table(f"If the loan rate rises {'%g' % o['rise']} points", ["Item", "Value"],
                    [["Loan outstanding", inr(round(o["outstanding"]))], ["Rate now", pct(o["rate"], 2)], ["Rate after the rise", pct(o["rate"] + o["rise"], 2)],
                     ["EMI today", inr(round(r["emi0"]))], ["Keep the term: new EMI", inr(round(r["emi1"]))],
                     ["Keep the EMI: extra months", str(em) if fin else "Never repaid"]],
                    "Lenders usually extend the term first. Tax benefits on the loan are not included."),
              form_block("sc_rate", "Change the inputs and run again", "Run again", [], sfields, state["params"])]
    lead = f"If the rate on {poss(fn)} loan rises {'%g' % o['rise']} points, the EMI goes from {inr(round(r['emi0']))} to {inr(round(r['emi1']))} to keep the same term."
    sw = (f"Keeping the EMI instead adds about {em} months and {inr(round(xi))} of interest." if fin and xi is not None
          else "Keeping the EMI is not possible: it no longer covers the interest.")
    ask = ("Bullet 1: the EMI today and the new EMI if the term stays the same. Bullet 2: the extra interest under that option. "
           "Bullet 3: the extra months and interest if the EMI stays the same. One point in each bullet. Use only the fact pack.")
    return _tool_answer(c, facts, blocks, lead, sw, ask, [{"label": "Pay the higher EMI and keep the term", "detail": f"{inr(round(r['emi1']))} a month; {inr(round(r['extra_interest_same_term']))} more interest", "kind": "certain"}] +
                        ([{"label": "Keep the EMI and extend the term", "detail": f"about {em} more months; {inr(round(xi))} more interest", "kind": "delay"}] if fin and xi is not None else []), "liabilities", state)


def protection(o):
    real = (1 + o["discount"]) / (1 + o["infl"]) - 1
    pv_needs = sum(o["monthly_needs"] * 12 / (1 + real) ** k for k in range(int(o["years"])))
    pv_inc = sum(o["survivor"] * 12 / (1 + real) ** k for k in range(int(o["years"])))
    return {"pv_needs": pv_needs, "pv_inc": pv_inc, "gap": pv_needs + o["liabilities"] + o["goals_pv"] - o["assets"] - o["cover"] - pv_inc}


def _protect(c, fn, v, state, sfields):
    d = data_profile(c)
    o = {k: _num(v[k]) for k in ("monthly_needs", "years", "liabilities", "cover", "survivor")}
    gpv = sum(g["cost"] * ((1 + g["infl"] / 100) / (1 + MARKET["debt_mean"] / 100)) ** max(0, g["years"]) for g in goal_cards(c))
    o.update(goals_pv=gpv, assets=d["corpus"], discount=MARKET["debt_mean"] / 100, infl=MARKET["infl"] / 100)
    r = protection(o)
    have, need, gap = d["corpus"] + o["cover"] + r["pv_inc"], r["pv_needs"] + o["liabilities"] + gpv, r["gap"]
    facts = {"living_costs_for_years_present_value": short(r["pv_needs"]), "years": round(o["years"]), "loans_to_clear": short(o["liabilities"]), "goals_present_value": short(gpv),
             "total_need": short(need), "investments": short(d["corpus"]), "existing_life_cover": short(o["cover"]), "survivor_income_present_value": short(r["pv_inc"]),
             "already_available": short(have), ("protection_gap" if gap > 0 else "surplus"): short(abs(gap))}
    blocks = [kpis([(f"Living costs for {round(o['years'])} years", short(r["pv_needs"]), "present value"), ("Loans to clear", short(o["liabilities"]), ""),
                    ("Goals, present value", short(gpv), ""), ("Protection gap" if gap > 0 else "Surplus", short(abs(gap)), "additional cover to discuss" if gap > 0 else "cover looks sufficient")]),
              table("Protection need for the family", ["Item", "Amount"],
                    [[f"Family living costs, {inr(o['monthly_needs'])} a month for {round(o['years'])} years", short(r["pv_needs"])], ["Loans and debts to clear", short(o["liabilities"])],
                     ["Goals on the record, present value", short(gpv)], ["Less: investments", short(d["corpus"])], ["Less: existing life cover", short(o["cover"])],
                     ["Less: survivor income, present value", short(r["pv_inc"])], ["Protection gap" if gap > 0 else "Surplus", short(abs(gap))]],
                    "Needs analysis under stated assumptions, not a prediction. Living costs grow with 5% inflation and are discounted at 7%. Property is not counted."),
              form_block("sc_protect", "Change the inputs and run again", "Run again", [], sfields, state["params"])]
    lead = (f"If {fn} passed away, the family would need about {short(need)} and has {short(have)}, a protection gap of {short(gap)}." if gap > 0 else
            f"If {fn} passed away, the family would need about {short(need)} and already has {short(have)}, a surplus of {short(-gap)}.")
    sw = "Additional term cover of about that amount closes the gap." if gap > 0 else "The existing cover and investments look sufficient on these inputs."
    ask = ("Bullet 1: the total need and what is already available. Bullet 2: the gap or surplus. Bullet 3: the largest part of the need. "
           "One point in each bullet. Use only the fact pack. Do not recommend any product.")
    return _tool_answer(c, facts, blocks, lead, sw, ask, ([{"label": f"Add about {short(gap)} of term cover", "detail": "closes the protection gap on these inputs", "kind": "certain"},
                          {"label": "Build investments to close the gap over time", "detail": "the gap stays open until the investments grow", "kind": "gradual"}] if gap > 0 else
                         [{"label": "Keep the current cover", "detail": f"a surplus of {short(-gap)} on these inputs", "kind": "certain"}]),
                        "insurance", state)


def measures(r):
    return {"works_in_100": round(r["success"] * 100), "typical_savings_at_retirement": short(r["med_ret"]),
            "savings_at_retirement_tough_markets": short(r["p10_ret"]), "typical_left_at_plan_age": short(r["med_end"]),
            "money_lasts_until_tough_markets": _ageof(r["ruin10"], r), "money_lasts_until_typical": _ageof(r["ruin50"], r),
            "starting_withdrawal_rate_pct": round(r["wd"] * 100, 1) if r.get("wd") is not None else None,
            "when_it_fails_typical_age": r.get("fail_age_med"), "unfunded_spending_when_it_fails_todays_rupees": short(r["short_med"]) if r.get("short_med") else None,
            "retirement_age": r["retire_age"], "plan_age": r["plan_age"],
            "goals": [{"name": g["name"], "due_in_years": g["t"], "amount_then": short(g["amount"]), "paid_in_full_in_100": round(g["success"] * 100)} for g in r.get("goals", [])]}


def projection_blocks(label, base, w, track=None):
    """The what-if analyst's tables; ends with how to get back on track when the plan is below the aim (track is a list then)."""
    out = _projection_blocks(label, base, w)
    if track is not None:
        out.append(track_block(track, w))
    return out


def _projection_blocks(label, base, w):
    bp, wp = round(base["success"] * 100), round(w["success"] * 100)
    d = wp - bp
    return [kpis([("Plan works in, with the what-if", f"{wp} of 100", f"today {bp} of 100 futures"),
                  ("Change", f"{'+' if d > 0 else '−' if d < 0 else ''}{abs(d)} pts", label),
                  (f"Typical savings at retirement (age {w['retire_age']})", short(w["med_ret"]), f"today {short(base['med_ret'])}"),
                  ("Money lasts until, tough markets", _ageof(w["ruin10"], w), f"today {_ageof(base['ruin10'], base).lower()}")]),
            chart_block(f"Savings through life: {label}", base, w, "Future rupees. Shaded: 8 of 10 simulated futures with the what-if."),
            table("Today's plan against the what-if", ["Measure", "Today's plan", "With the what-if"],
                  [["Plan works in (of 100 futures)", str(bp), str(wp)], ["Typical savings at retirement", short(base["med_ret"]), short(w["med_ret"])],
                   ["Savings at retirement, tough markets", short(base["p10_ret"]), short(w["p10_ret"])],
                   [f"Typical amount left at age {w['plan_age']}", short(base["med_end"]), short(w["med_end"])],
                   ["Money lasts until, tough markets", _ageof(base["ruin10"], base), _ageof(w["ruin10"], w)]],
                  "Simulated by the scenario engine: 2,000 market paths, same draws for both.")]


CHANGE_TYPES = ["purchase", "lump", "recurring", "retire", "longevity", "crash", "returns", "inflation", "health", "expense",
                "sippause", "sipchange", "salary", "jobloss", "concentrated", "goal"]


def project(c, known, prof_over, changes, market=None):
    """For the open what-if agent. Returns (result_json, blocks) or (error_json, None)."""
    k = dict(known)
    for key, v in (prof_over or {}).items():
        if key in PKEYS and v is not None:
            k[key] = _num(v)
    P, d = profile(c, k)
    for key in ("corpus", "sip", "other_contrib", "eq_pre"):
        if (prof_over or {}).get(key) is not None:
            P[key] = _num(prof_over[key])
    for key in ("eq_mean", "eq_vol", "debt_mean", "infl"):
        if (market or {}).get(key) is not None:
            P[key] = _num(market[key])
    miss = [f["key"] for f in PROFILE_FIELDS if f.get("req") and P.get(f["key"]) is None]
    if miss:
        return {"error": "missing inputs", "missing": miss, "hint": "Call request_inputs to ask the RIA for these."}, None
    if not (P["age"] < P["retire_age"] < P["plan_age"]):
        return {"error": "ages must increase: age < retire_age < plan_age"}, None
    bad = [x.get("type") for x in changes if x.get("type") not in CHANGE_TYPES]
    if bad:
        return {"error": f"unknown change types {bad}", "allowed": CHANGE_TYPES}, None
    G = goal_cards(c)
    base = run(build(P, G), 2)
    w = run(build(P, G + changes), 2)
    out = {"today": measures(base), "with_change": measures(w), "change_pts": round((w["success"] - base["success"]) * 100),
           "target_out_of_100": round(TARGET * 100), "inputs_used": {k_: P[k_] for k_ in ("age", "retire_age", "retire_spend", "plan_age", "step_up", "pension", "corpus", "sip", "other_contrib", "eq_pre", "eq_mean", "infl")}}
    track = None
    if w["success"] < TARGET:
        out["funding_gap"] = {"lump_sum_now": _r(gap_lump(P, G + changes), 50000), "extra_sip_a_month": _r(gap_sip(P, G + changes), 500)}
        out["earliest_retirement_at_target_with_change"] = earliest_retire(P, G + changes)
        track = back_on_track(P, G + changes, w, sip=out["funding_gap"]["extra_sip_a_month"] or 0, lump=out["funding_gap"]["lump_sum_now"] or 0,
                              retire_at=out["earliest_retirement_at_target_with_change"] or 0)
        out["back_on_track"] = [{"change": i["label"], "chance_of_success_pct": i["chance"]} for i in track]
    return out, (base, w, track)


async def extract(text, fields):
    """Values the RIA stated in a typed reply. The deterministic reader runs first; Claude, when available, reads the rest."""
    from . import config, llm
    import json
    det = parse_typed(text, fields)
    if not llm.available() or not fields:
        return det
    props = {}
    for f in fields:
        if f.get("kind") == "sel":
            props[f["key"]] = {"anyOf": [{"type": "string", "enum": [o[0] if isinstance(o, (list, tuple)) else o["v"] for o in f.get("options", [])]}, {"type": "null"}], "description": f["label"]}
        else:
            props[f["key"]] = {"anyOf": [{"type": "number"}, {"type": "null"}], "description": f["label"]}
    schema = {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}
    sysmsg = ("Extract only the values the adviser actually stated in the message, for the listed fields. Use null for anything not stated; never guess or fill typical values. "
              "Amounts are rupees as plain numbers (15 lakh = 1500000, 2 Cr = 20000000, 45k = 45000). Percentages as plain numbers (9.5% = 9.5). "
              "A change in retirement age is negative when earlier. Ages and years are plain numbers.")
    try:
        r = await llm.client().messages.create(model=config.MODEL, max_tokens=2000, system=sysmsg,
                                               output_config={"format": {"type": "json_schema", "schema": schema}, "effort": "low"},
                                               messages=[{"role": "user", "content": "FIELDS: " + "; ".join(f"{f['key']} = {f['label']}" for f in fields) + "\nMESSAGE: " + text}])
        txt = next((b.text for b in r.content if getattr(b, "type", "") == "text"), "{}")
        got = {k: v for k, v in json.loads(txt).items() if v is not None and k in props}
        return {**det, **got}
    except Exception:
        return det


def chart_one(title, r, note_text=""):
    """One plan: the typical path and the likely range, no comparison."""
    b = r["bands"]
    return {"type": "chart", "title": title, "x": b["ages"], "xlabel": "Age", "yfmt": "inr",
            "band": {"lo": [round(v) for v in b["p10"]], "hi": [round(v) for v in b["p90"]], "name": "Likely range (8 in 10 futures)"},
            "series": [{"name": "Typical future", "values": [round(v) for v in b["p50"]], "style": "line", "tone": "after"}],
            "marks": [{"x": r["retire_age"], "label": "Retirement"}], "note": note_text}
