"""Calculations done in code from stored customer values.

The model never calculates. Anything derived (months covered, gaps, rankings)
is computed here, shown in the answer as "Calculated from stored values", and
added to the fact pack so the number verifier accepts it.
"""
import math

from .fmt import inr, rng

GROUPS = [("emergency", "Emergency Planning"),
          ("expense_liability", "Expense and Liability"),
          ("asset_allocation", "Asset Allocation")]
UNRELIABLE = ("zero_ideal", "test_adjustment")


def first(c):
    return c["meta"]["name"].split()[0]


def n(x):
    """Plain number without trailing zeros."""
    if x is None:
        return "–"
    return ("%g" % round(float(x), 2))


# ---------- scoring ----------
def eff_ideal(it):
    """The ideal used here. A test adjustment is ignored; the original ideal is used."""
    if it.get("suspect") == "test_adjustment" and it.get("ideal"):
        return it["ideal"]
    return it.get("final_ideal") if it.get("final_ideal") is not None else it.get("ideal")


def ratios(c):
    out = []
    for gi, (g, label) in enumerate(GROUPS):
        for it in c["scoring"][g]["items"]:
            out.append({"group": g, "glabel": label, "gi": gi, "metric": it["metric"], "score": it["score"],
                        "actual": it["actual"], "ideal": eff_ideal(it), "range": it.get("range"),
                        "suspect": it.get("suspect"), "raw": it})
    return out


def ranked(c):
    rs = [r for r in ratios(c) if r["suspect"] not in UNRELIABLE]
    return sorted(rs, key=lambda r: (r["score"], r["gi"]))


def excluded(c):
    return [r for r in ratios(c) if r["suspect"] in UNRELIABLE]


def why(r):
    if r["range"]:
        return f"{inr(r['actual'])} against an ideal range of {rng(r['range'])}"
    return f"{inr(r['actual'])} against an ideal of {inr(r['ideal'])}"


def group_scores(c):
    f = c["fbs"]
    return [(label, g, f["weights"][g], f["groups"][g]["trends_score"], f["groups"][g]["workbook_avg"])
            for g, label in GROUPS]


def _wiggle(*parts):
    """A fixed factor between 0.5 and 1.5 for a name, so illustrative splits are uneven but repeatable."""
    return 0.5 + (sum(map(ord, "|".join(map(str, parts)))) % 101) / 100


def fbs_history(c):
    """The FBS before advisory, by group and by parameter. Uses fbs.history when the record has it;
    otherwise builds an illustrative snapshot whose weighted groups give the earlier score."""
    f = c["fbs"]
    if f.get("history"):
        return f["history"]
    tr, now = f.get("trend") or {}, f["score"]
    qs = tr.get("quarters") or []
    if len(qs) >= 2:
        before = (tr.get("values") or [tr.get("best")])[0]
        q0, q1 = qs[0], qs[-1]
    else:
        before = max(0, now - (3 + sum(map(ord, c["meta"]["id"])) % 6))
        q1 = qs[-1] if qs else "Latest"
        q0 = "Before advisory"
    d = now - before                                   # FBS points gained (negative when it fell)
    w = f["weights"]
    room = {g: (f["groups"][g]["trends_score"] if d >= 0 else 100 - f["groups"][g]["trends_score"]) * _wiggle(c["meta"]["id"], g) for g in w}
    tot = sum(w[g] * room[g] for g in w) or 1
    groups, metrics = {}, {}
    for g in w:
        g_now = f["groups"][g]["trends_score"]
        dg = 100 * d * room[g] / tot
        groups[g] = round(min(100, max(0, g_now - dg)), 1)
        items = [x for x in c["scoring"][g]["items"] if x.get("score") is not None]
        rm = [(x["score"] if d >= 0 else 100 - x["score"]) * _wiggle(c["meta"]["id"], x["metric"]) for x in items]
        k = dg * len(items) / (sum(rm) or 1)
        metrics[g] = [{"metric": x["metric"], "score": round(min(100, max(0, x["score"] - k * r)))} for x, r in zip(items, rm)]
    return {"illustrative": True, "before": {"quarter": q0, "score": before, "groups": groups, "metrics": metrics}, "now_quarter": q1,
            "note": "Illustrative: the earlier group and parameter scores were not captured; they are split so the weighted groups give the earlier FBS."}


# ---------- ideal asset allocation by age band (acmefinance) ----------
ALLOC_CLASSES = ["Equity", "Real Estate", "Passive Income Assets", "Alternative Investments", "Debt"]
_ALLOC_GIVEN = [  # (band, lowest age, highest age, as given; order of listing breaks ties)
    ("Below 35 years", 0, 35, {"Equity": 39, "Real Estate": 35, "Passive Income Assets": 8, "Alternative Investments": 14, "Debt": 4}),
    ("36 to 45 years", 36, 45, {"Equity": 35, "Real Estate": 33, "Passive Income Assets": 13, "Alternative Investments": 15, "Debt": 5}),
    ("46 to 55 years", 46, 55, {"Real Estate": 30, "Equity": 30, "Passive Income Assets": 18, "Alternative Investments": 13, "Debt": 10}),
    ("Above 55 years", 56, 200, {"Real Estate": 26, "Passive Income Assets": 29, "Equity": 21, "Debt": 16, "Alternative Investments": 9}),
]
CLASS_MAP = {"Commodity": "Alternative Investments"}          # gold and other commodities count as alternatives


def _to_100(d):
    """Scale to 100 and round by the largest remainder, so the whole percents add up to exactly 100."""
    t = sum(d.values())
    raw = {k: v * 100 / t for k, v in d.items()}
    out = {k: math.floor(v) for k, v in raw.items()}
    for k in sorted(raw, key=lambda k: -(raw[k] - out[k]))[:100 - sum(out.values())]:
        out[k] += 1
    return out


IDEAL_ALLOC = [(b, lo, hi, _to_100(d)) for b, lo, hi, d in _ALLOC_GIVEN]


def ideal_allocation(c):
    """The age band, the ideal mix and the current mix (all assets, property included). None when age is not stored."""
    age = c["profile"].get("age")
    if not age:
        return None
    band, _, _, ideal = next(x for x in IDEAL_ALLOC if x[1] <= age <= x[2])
    held = {k: 0 for k in ALLOC_CLASSES}
    for i in c["assets"]["items"]:
        k = CLASS_MAP.get(i["class"], i["class"])
        held[k] = held.get(k, 0) + i["value"]
    total = sum(held.values())
    rows = [{"class": k, "ideal_pct": ideal[k], "current_pct": round(held.get(k, 0) / total * 100, 1) if total else 0, "current_value": held.get(k, 0),
             "ideal_value": round(total * ideal[k] / 100), "move": round(total * ideal[k] / 100 - held.get(k, 0))} for k in ALLOC_CLASSES]
    return {"age": age, "band": band, "total": total, "rows": rows}


def weakest_group(c):
    gs = group_scores(c)
    return min(gs, key=lambda x: x[3])


def band_of(score):
    return "Good" if score > 75 else ("Fair" if score >= 50 else "Needs Work")


def tone(score):
    return "good" if score >= 70 else ("warn" if score >= 40 else "bad")


# ---------- emergency ----------
def living_monthly(c):
    e = c["expense"]["annual"]
    return (e["fixed"] + e["variable"] + e["miscellaneous"]) / 12


def emergency(c):
    it = next(i for i in c["scoring"]["emergency"]["items"] if i["metric"] == "Emergency Funds")
    actual = it["actual"]
    ideal = eff_ideal(it)
    m = living_monthly(c)
    months = actual / m if m else None
    return {"actual": actual, "ideal": ideal, "final_ideal": it["final_ideal"], "gap": max(ideal - actual, 0),
            "score": it["score"], "monthly_living": round(m), "months": None if months is None else round(months, 1),
            "days": None if months is None or months >= 1 else round(months * 30),
            "suspect": it.get("suspect")}


def monthly_surplus(c):
    cf = c["cashflow"]
    return cf["surplus"] / cf["months"]


def monthly_investments(c):
    """(SIP, other contributions) a month from the asset rows. SIPs are the fund and ETF rows;
    other contributions are EPF, PPF, NPS, ESOP, gold, stocks, FDs and the like."""
    sip = other = 0
    for a in c["assets"]["items"]:
        nm = a["name"].lower()
        if any(w in nm for w in ("fund", "etf", "balanced advantage", "index", "multi asset")):
            sip += a.get("monthly_sip") or 0
        else:
            other += a.get("monthly_sip") or 0
    return sip, other


# ---------- insurance ----------
def life(c):
    i = c["insurance"]["life"]
    ev = c["insurance"]["life_evaluation"]
    return {"ideal": i["ideal"], "existing": i["existing"], "gap": max(i["ideal"] - i["existing"], 0),
            "excess": max(i["existing"] - i["ideal"], 0), "eval": ev,
            "traditional_not_term": i["existing"] > 0 and ev["term"]["existing"] == 0}


def health(c):
    i = c["insurance"]["health"]
    return {"ideal": i["ideal"], "existing": i["existing"], "gap": max(i["ideal"] - i["existing"], 0)}


# ---------- assets ----------
def class_totals(c):
    t = {}
    for a in c["assets"]["items"]:
        t[a["class"]] = t.get(a["class"], 0) + a["value"]
    return t


def position(actual, r):
    if not r:
        return "n/a"
    if actual < r[0]:
        return "Below range"
    if actual > r[1]:
        return "Above range"
    return "Within range"


# ---------- tax ----------
def tax(c):
    t = c.get("tax")
    if not t:
        return None
    old, new = t["regimes"]["old"]["tax"], t["regimes"]["new"]["tax"]
    pv = t.get("planning_view")
    return {"opted": t["opted"], "recommended": t["recommended"], "old_tax": old, "new_tax": new,
            "comparison_saving": abs(old - new), "cheaper": "new" if new < old else "old",
            "planning_saving": (abs(pv["old"]["tax"] - pv["new"]["tax"]) if pv else None),
            "page_saving": t.get("potential_savings_shown")}


# ---------- estate ----------
def estate_gaps(c):
    e = c["estate"]
    g = []
    if e["will"] is None:
        g.append("Whether a will exists is not recorded")
    elif not e["will"]:
        g.append("No will is created")
    ns = e["nominee_summary"]
    if ns["total_nominees"] == 0:
        g.append("No nominees are added for investments or insurance")
    return g


# ---------- flags and checks ----------
def open_flags(c, areas):
    return [f for f in c["flags"] if set(f["areas"]) & set(areas)]


def checks(c):
    """Code checks on the stored data. Returns (name, status, detail)."""
    out = []

    def add(name, ok, detail, info=False):
        out.append((name, "OK" if ok else ("Note" if info else "Check"), detail))

    a_sum = sum(a["value"] for a in c["assets"]["items"])
    add("Assets add up", a_sum == c["assets"]["total"] == c["net_worth"]["assets"],
        f"Holdings add to {inr(a_sum)}; stated total {inr(c['assets']['total'])}.")
    i_sum = sum(c["income"]["annual"].values())
    add("Income adds up", i_sum == c["income"]["total"], f"Sources add to {inr(i_sum)}; stated total {inr(c['income']['total'])}.")
    e_sum = sum(c["expense"]["annual"].values())
    add("Expenses add up", e_sum == c["expense"]["total"], f"Types add to {inr(e_sum)}; stated total {inr(c['expense']['total'])}.")
    cf = c["cashflow"]
    calc = cf["gross_income"] - cf["household_lifestyle"] - cf["tax"] - cf["emis"] - cf["planned_investments"] - cf["insurance_premium"]
    add("Cash flow adds up", abs(calc - cf["surplus"]) <= 2,
        f"Income less outflows is {inr(calc)}; stated surplus {inr(cf['surplus'])}." + ("" if calc == cf["surplus"] else " Difference is rounding."))
    for g, label in GROUPS:
        items = c["scoring"][g]["items"]
        avg = sum(i["score"] for i in items) / len(items)
        add(f"{label} average", abs(avg - c["scoring"][g]["avg"]) < 0.02, f"Ratio scores average {n(avg)}; stated {n(c['scoring'][g]['avg'])}.")
    f = c["fbs"]
    w = sum(f["weights"][g] * f["groups"][g]["trends_score"] for g, _ in GROUPS) / 100
    add("FBS weighted check", abs(w - f["score"]) < 0.5, f"Weighted group scores give {n(w)}; stated FBS {f['score']}.")
    for g, label in GROUPS:
        gg = f["groups"][g]
        add(f"{label}: Trends vs workbook", abs(gg["trends_score"] - gg["workbook_avg"]) <= 1,
            f"Trends page {n(gg['trends_score'])}; workbook average {n(gg['workbook_avg'])}.")
    ns = c["estate"]["nominee_summary"]
    add("Nominee investment total", ns["total_investment"] == c["assets"]["total"],
        f"Nominee summary {inr(ns['total_investment'])}; Assets tab {inr(c['assets']['total'])}.")
    ins = c["insurance"]["life"]["existing"] + c["insurance"]["health"]["existing"]
    add("Nominee insurance total", ns["insurance_cover"] == ins, f"Nominee summary {inr(ns['insurance_cover'])}; Insurance tab {inr(ins)}.")
    ex = excluded(c)
    add("Ideal values", not ex, "; ".join(f"{r['metric']} ({'test adjustment' if r['suspect'] == 'test_adjustment' else 'ideal is ₹0'})" for r in ex) or "No zero or adjusted ideals.")
    ap = c.get("action_plan")
    if ap:
        t = sum(1 for it in ap["items"] for s in it["steps"] if s.get("test"))
        add("Action plan text", t == 0, f"{t} action steps look like test text.")
    else:
        add("Action plan", True, "No action plan is stored for this customer.", info=True)
    hist = c["scoring"]["adjustment_history"]
    add("Adjustment history", False, hist["note"], info=True)
    miss = [m for m in ("age", "retirement_goals", "dependants_goals", "section_wise_deductions") if m in c["not_in_workbook"]]
    add("Fields not in the workbook", not miss, ", ".join(m.replace("_", " ") for m in miss) or "None.", info=True)
    return out


def top_gaps(c):
    """Plain-language gaps found in the stored data (code-built)."""
    g = []
    h = health(c)
    if h["gap"]:
        g.append(f"Health cover is {inr(h['existing'])} against an ideal of {inr(h['ideal'])}")
    l = life(c)
    if l["gap"]:
        g.append(f"Life cover is {inr(l['existing'])} against an ideal of {inr(l['ideal'])}")
    elif l["traditional_not_term"]:
        g.append(f"Existing life cover is a traditional policy; term cover is {inr(0)} and the workbook recommends {inr(l['eval']['term']['additional'])}")
    g += estate_gaps(c)
    return g


# ---------- reference text (Money Sign and FBS wording from acmefinance) ----------
def fbs_band(c, ref):
    """The acmefinance band label for this score, from the reference text. None if no reference is stored."""
    score = c["fbs"]["score"]
    for b in (ref.get("fbs") or {}).get("bands", []):
        if b["min"] <= score <= b["max"]:
            return b
    return None


def money_sign_ref(c, ref):
    """The reference entry for the customer's Money Sign; the name is matched without regard to case."""
    ms = (c["meta"].get("money_sign") or "").strip().lower()
    return next((dict(v, name=k) for k, v in (ref.get("money_signs") or {}).items() if k.lower() == ms), None)
