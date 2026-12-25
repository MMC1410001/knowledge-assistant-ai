"""Convert a customer's Financial Wellness Plan (FWP) snapshots and action steps into the app's
customer format (schema 2.0, the same shape convert_c8.py produces).

The latest FWP snapshot fills the record. Every snapshot is also reduced to a compact,
comparable form under fwp_history (one per plan date), which the "what changed" prompt reads.
The FWP does not hold per-parameter scores, so they are worked out from each value's position
against its ideal range (listed in data_quality.illustrative). Profile details the FWP does not
hold are left for enrich.py, which adds illustrative values and lists them.
"""
import re
from datetime import date, datetime

SCHEMA = "2.0"
STATUS = {384: "Pending", 386: "Completed"}       # action step completion_status codes (meaning inferred, see data_quality)
GROUP_LABEL = {"emergency": "Emergency Planning", "expense_liability": "Expense and Liability", "asset_allocation": "Asset Allocation"}
RATIO_KEYS = [("good_liabilities_to_total_assets", "assets"), ("bad_liabilities_to_total_assets", "assets"), ("expense_to_income", "income"),
              ("good_liabilities_linked_emi_to_income", "income"), ("bad_liabilities_linked_emi_to_income", "income"), ("investments_to_income", "income")]
EMERGENCY_KEYS = ["emergency_funds", "health_insurance", "life_insurance"]
ALLOC_KEYS = ["equity", "real_estate", "passive_income_assets", "debt", "alternative_investments"]
SECTION = [("80ccd2", "80CCD(2) and others"), ("80ccd1b", "80CCD(1B)"), ("80c", "80C"), ("80d", "80D"), ("24b", "24(b)"), ("hra", "HRA"), ("80g", "80G")]


def section(key):
    """'80c_80ccc_80ccd1' -> '80C'; '80d_parents' -> '80D'. None for the total row."""
    k = str(key or "").lower()
    return next((v for pre, v in SECTION if k.startswith(pre)), key) if k else None


def clean(o):
    """Early plans fill empty sections with placeholders ([{}]); drop them so every section reads the same way."""
    if isinstance(o, dict):
        return {k: clean(v) for k, v in o.items()}
    if isinstance(o, list):
        return [clean(v) for v in o if v not in ({}, None, "")]
    return o


def num(v, default=0):
    """'1271049' -> 1271049; '' / None / '-' -> default."""
    if v is None or isinstance(v, bool):
        return default
    if isinstance(v, (int, float)):
        return v
    s = str(v).replace(",", "").replace("₹", "").strip()
    if not s or s == "-":
        return default
    try:
        f = float(s)
    except ValueError:
        return default
    return int(f) if f.is_integer() else f


def short_amt(s):
    """'14.1K' -> 14100; '2.4L' -> 240000; '8%' -> 8.0."""
    m = re.match(r"\s*(-?[\d.]+)\s*(K|L|Cr|%)?", str(s or ""), re.I)
    if not m:
        return None
    v = float(m.group(1))
    v *= {"k": 1e3, "l": 1e5, "cr": 1e7}.get((m.group(2) or "").lower(), 1)
    return round(v) if (m.group(2) or "").lower() in ("k", "l", "cr") else v


def pct_range(s):
    """'10% - 25%' -> (10, 25); 'Up to 2.3%' -> (0, 2.3); '1640481' -> None."""
    t = str(s or "")
    if "%" not in t:
        return None
    vals = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", t)]
    if t.lower().startswith("up to") and vals:
        return (0.0, vals[0])
    return (vals[0], vals[1]) if len(vals) >= 2 else None


def title(name):
    return " ".join(w.capitalize() for w in str(name).split())


def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")


def snap_date(s):
    return datetime.fromisoformat(str(s)[:19].replace(" ", "T"))


def nice_date(s):
    """'2nd Nov, 2026' -> '2026-11-02'."""
    m = re.match(r"(\d+)\w*\s+(\w{3})\w*,?\s+(\d{4})", str(s or ""))
    if not m:
        return None
    try:
        return datetime.strptime(f"{m.group(1)} {m.group(2)} {m.group(3)}", "%d %b %Y").date().isoformat()
    except ValueError:
        return None


def score_for(value, rng=None, minimum=None):
    """A 0-100 score from a value's position: inside the ideal range scores 80 to 100 (best in the middle,
    or lowest for an 'up to' range); outside it falls in proportion to the distance."""
    if minimum is not None:                       # an ideal that is a minimum (emergency fund, cover)
        if not minimum:
            return 100
        return 100 if value >= minimum else round(90 * max(value, 0) / minimum)
    lo, hi = rng
    if lo <= value <= hi:
        if lo == 0:
            return round(100 - 20 * value / hi) if hi else 100
        half = (hi - lo) / 2 or 1
        return round(100 - 20 * abs(value - (lo + hi) / 2) / half)
    if value < lo:
        return round(80 * value / lo) if lo else 0
    return max(0, round(80 * hi / value)) if value else 0


def pillars(p):
    """The 14 FBS parameters of one FWP snapshot, comparable across snapshots."""
    out = []
    em = p.get("emergency") or {}
    for k in EMERGENCY_KEYS:
        x = em.get(k) or {}
        if not x:
            continue
        v, ideal = num(x.get("total")), num(x.get("ideal_range"))
        out.append({"key": k, "group": "emergency", "label": x.get("title") or k.replace("_", " ").title(), "unit": "inr",
                    "value": v, "ideal": ideal, "range": None, "range_text": f"at least {ideal}", "color": x.get("color"),
                    "score": score_for(v, minimum=ideal)})
    rt = p.get("ratios") or {}
    for k, _ in RATIO_KEYS:
        x = rt.get(k) or {}
        if not x:
            continue
        r = pct_range(x.get("ideal_range"))
        v = round(num(x.get("total")) * 100, 2)
        out.append({"key": k, "group": "expense_liability", "label": x.get("title"), "unit": "pct", "value": v, "ideal": None,
                    "range": list(r) if r else None, "range_text": x.get("ideal_range"), "color": x.get("color"),
                    "score": score_for(v, r) if r else None})
    aa = p.get("asset_allocation") or {}
    for k in ALLOC_KEYS:
        x = aa.get(k) or {}
        if not x:
            continue
        r = pct_range(x.get("ideal_range"))
        v = round(num(x.get("total")) * 100, 2)
        out.append({"key": k, "group": "asset_allocation", "label": x.get("title"), "unit": "pct", "value": v, "ideal": None,
                    "range": list(r) if r else None, "range_text": x.get("ideal_range"), "color": x.get("color"),
                    "score": score_for(v, r) if r else None})
    return out


def _cash(p):
    rows = {r["particular"]: num(r.get("amount")) for r in (p.get("next_three_months_action_plan") or {}).get("table") or []}
    return {"gross_income": rows.get("Income", 0), "bonus_income": rows.get("Bonus Income", 0), "household_lifestyle": rows.get("Household & Lifestyle Expenses", 0),
            "tax": rows.get("Tax Expenses", 0), "emis": rows.get("EMIs", 0), "planned_investments": rows.get("Planned Investments", 0),
            "insurance_premium": rows.get("Insurance Premium", 0), "surplus": rows.get("Surplus for the Period", 0)}


def _tax(p):
    tp = p.get("tax_planning") or {}
    ts = tp.get("tax_liability_potential_saving") or {}
    cmp_ = ts.get("tax_liability_comparison_table") or {}
    if isinstance(cmp_, list):                    # early plans hold an empty placeholder list here
        cmp_ = cmp_[0] if cmp_ and isinstance(cmp_[0], dict) else {}
    cur = {str(r["tax_regime"]).lower(): r for r in cmp_.get("current") or [] if r.get("tax_regime")}
    aft = {str(r["tax_regime"]).lower(): r for r in cmp_.get("after_planning") or [] if r.get("tax_regime")}
    opted = next((k for k, r in cur.items() if r.get("opted")), None)
    rec = next((k for k, r in aft.items() if r.get("recommended")), None)
    return tp, ts, cur, aft, opted, rec


def compact(snap, actions_by_date=None):
    """One FWP snapshot reduced to what the comparison needs."""
    p = clean(snap["parameters"])
    ov, nw = p.get("oneview") or {}, p.get("networth") or {}
    tot = ov.get("total") or {}
    a = p.get("assets") or {}
    li = p.get("liabilities") or {}
    tp, ts, cur, aft, opted, rec = _tax(p)
    mf = p.get("mf_holding_evaluation") or {}
    dash = mf.get("mf_holding_dashboard") or {}
    lie = p.get("life_insurance_evaluation_summary") or {}
    em = p.get("emergency") or {}
    recs = []
    for sec in (p.get("next_three_months_action_plan") or {}).get("cashflow_comments") or []:
        for cm in sec.get("comments") or []:
            recs.append({"section": sec.get("name"), "title": (cm.get("title") or "").strip(), "suggestion": (cm.get("suggestion") or "").strip()})
    for row in (p.get("action_plan_summary") or {}).get("table") or []:
        for ap in row.get("action_points") or []:
            recs.append({"section": row.get("particular"), "title": (ap.get("points") or "").strip(), "suggestion": "", "amount": num(ap.get("value")) or None,
                         "timeline": row.get("timeline")})
    pol = [{"name": r.get("policy_name"), "type": r.get("plan_type"), "cover": num(r.get("life_cover")), "premium": num(r.get("annual_premium")),
            "action": r.get("suggested_action")} for r in (p.get("insurance_policy_evaluation") or {}).get("table") or []]
    d = snap_date(snap["created_at"])
    return {
        "id": snap["id"], "date": d.date().isoformat(), "created_at": d.isoformat(timespec="minutes"), "cycle": snap.get("cycle"),
        "fbs": ov.get("fbs"), "money_sign": (p.get("money_sign") or {}).get("money_sign"), "life_stage": (p.get("gen_profile") or {}).get("life_stage"),
        "totals": {"assets": num(nw.get("assets"), num(tot.get("assets"))), "liabilities": num(nw.get("liabilities"), num(tot.get("liabilities"))),
                   "net_worth": num(nw.get("networth")), "value_under_advisory": num(nw.get("value_under_advisory")) or None,
                   "income": num(tot.get("income")), "expense": num(tot.get("expense")), "insurance": num(tot.get("insurance")),
                   "monthly_investments": num((a.get("total") or {}).get("monthly_investments"))},
        "asset_classes": {x["title"]: num(x.get("value")) for x in ov.get("assets") or []},
        "income": {x["title"]: num(x.get("value")) for x in ov.get("income") or []},
        "expense": {x["title"]: num(x.get("value")) for x in ov.get("expense") or []},
        "assets": [{"name": x.get("asset"), "class": x.get("asset_class"), "value": num(x.get("market_value")), "sip": num(x.get("monthly_investments"))}
                   for x in a.get("table") or []],
        "liabilities": [{"name": x.get("liability"), "category": x.get("liability_category"), "outstanding": num(x.get("outstanding_amount")),
                         "emi": num(x.get("emi")), "rate": num(x.get("interest_rate")), "pending_months": num(x.get("pending_months"))} for x in li.get("table") or []],
        "pillars": pillars(p),
        "insurance": {"life": num((em.get("life_insurance") or {}).get("total")), "life_ideal": num((em.get("life_insurance") or {}).get("ideal_range")),
                      "health": num((em.get("health_insurance") or {}).get("total")), "health_ideal": num((em.get("health_insurance") or {}).get("ideal_range")),
                      "coverage_status": lie.get("your_coverage_status"), "policies": pol},
        "emergency_fund": num((em.get("emergency_funds") or {}).get("total")),
        "cashflow": _cash(p),
        "tax": {"financial_year": tp.get("financial_year"), "opted": opted, "recommended": rec,
                "payable": num((cur.get(opted) or {}).get("total_tax_payable")) if opted else num(ts.get("current_payable_tax")),
                "recommended_payable": num((aft.get(rec) or {}).get("total_tax_payable")) if rec else num(ts.get("recommended_payable_tax")),
                "potential_saving": num(ts.get("potential_tax_saving"))},
        "mf": {"funds": len(mf.get("table") or []), "value": num((mf.get("total") or {}).get("current_value")),
               "score": num((mf.get("total") or {}).get("fund_evaluation_score")) or None,
               "regular_pct": short_amt(((dash.get("mf_type") or {}).get("regular") or {}).get("percentage")),
               "annual_commission": num((mf.get("total") or {}).get("excess_annual_expense")),
               "schemes": [{"name": x.get("scheme_name"), "plan": x.get("plan"), "value": num(x.get("current_value"))} for x in mf.get("table") or []]},
        "credit_score": num(((p.get("bureau_report_summary") or {}).get("credit_score_analysis") or {}).get("score")) or None,
        "credit_cards": [x.get("name") for x in p.get("creditcard_evaluation") or []],
        "recommendations": recs,
        "next_meeting": nice_date((p.get("next_quarter_preview") or {}).get("date")),
    }


def history(snaps):
    """One compact snapshot per plan date (the last one saved that day), oldest first."""
    by_day = {}
    for s in sorted(snaps, key=lambda s: (s["created_at"], s["id"])):
        c = compact(s)
        prev = by_day.get(c["date"])
        c["versions_that_day"] = (prev["versions_that_day"] + 1) if prev else 1
        by_day[c["date"]] = c
    return [by_day[k] for k in sorted(by_day)]


def _parse_pair(s):
    m = re.findall(r"-?\d+(?:\.\d+)?", str(s or ""))
    return [round(float(m[0])), round(float(m[1]))] if len(m) >= 2 else [0, 0]


def action_plan(steps, hist):
    """The action steps (from the actions table) as the app's action plan, plus one meeting per meeting id."""
    if not steps:
        return None, []
    by_action = {}
    for s in sorted(steps, key=lambda s: s["id"]):
        by_action.setdefault(s["action_id"], []).append(s)
    items, meetings = [], {}
    for aid, rows in sorted(by_action.items()):
        cat = next((r["product_name"] for r in rows if r.get("product_name")), None) or "Action plan"
        st = []
        priced = sum(1 for r in rows if r.get("value"))
        for r in rows:
            done = STATUS.get(r.get("completion_status"), str(r.get("completion_status")))
            # a row that only introduces the steps below it: not to be executed, or no amount while the others have one
            heading = len(rows) > 1 and (r.get("to_execute") is not True or (not r.get("value") and priced >= 2))
            st.append({"text": r["description"].strip(), "amount": r.get("value") or None, "status": done, "to_execute": r.get("to_execute"),
                       "heading": heading, "product": r.get("product_name"), "updated": str(r.get("updated_at"))[:10], "step_id": r["id"]})
        exec_rows = [s for s in st if not s["heading"]]
        impact = sum(s["amount"] or 0 for s in exec_rows) or None
        statuses = {s["status"] for s in exec_rows} or {s["status"] for s in st}
        r0 = rows[0]
        items.append({"category": cat, "impact": impact, "execute_by": None, "action_id": aid, "agreed": str(r0["created_at"])[:10], "meeting_id": r0["meeting_id"],
                      "status": "Completed" if statuses == {"Completed"} else ("Pending" if statuses == {"Pending"} else "Partly done"), "steps": st})
        m = meetings.setdefault(r0["meeting_id"], {"meeting_id": r0["meeting_id"], "date": str(r0["created_at"])[:10], "impact": 0, "actions": 0})
        m["impact"] += impact or 0
        m["actions"] += 1
    mh = []
    for m in sorted(meetings.values(), key=lambda m: m["date"]):
        cyc = next((h["cycle"] for h in reversed(hist) if h["date"] <= m["date"]), None)
        mh.append({"cycle": f"C{cyc}" if cyc else None, "meeting": f"Action plan agreed on {m['date']}", "date": m["date"],
                   "total_financial_impact": m["impact"], "actions": m["actions"], "meeting_id": m["meeting_id"]})
    last = mh[-1]
    ap = {"history_item": last["cycle"], "consultation": last["date"] + "T00:00", "total_financial_impact": sum(i["impact"] or 0 for i in items),
          "status": f"{sum(1 for i in items if i['status'] == 'Completed')} of {len(items)} actions completed", "items": items}
    return ap, mh


def convert(cust, source_file="FWP Json.json"):
    """cust: one entry of customers[] in FWP Json.json."""
    snaps = cust["fwp_snapshots"]
    hist = history(snaps)
    latest = max(snaps, key=lambda s: (s["created_at"], s["id"]))
    p = clean(latest["parameters"])
    ill = []

    def add(field, value, why):
        ill.append({"field": field, "value": value, "why": why})

    ov, nw, em = p.get("oneview") or {}, p.get("networth") or {}, p.get("emergency") or {}
    tot = ov.get("total") or {}
    d_latest = snap_date(latest["created_at"])
    cid = slug(cust["name"])
    name = title(cust["name"])
    gp = p.get("gen_profile") or {}

    # ---------- assets ----------
    ret = {}
    for x in (p.get("our_assumption") or {}).get("assets") or []:
        r = [float(v) for v in re.findall(r"\d+(?:\.\d+)?", str(x.get("return_percentage")))]
        if r:
            ret[x["asset_class"]] = round(sum(r[:2]) / len(r[:2]), 1)
    items = []
    for x in (p.get("assets") or {}).get("table") or []:
        cls = x.get("asset_class")
        items.append({"name": x.get("asset"), "class": cls, "growth_pct": ret.get(cls, ret.get("Debt", 7.0)), "value": num(x.get("market_value")),
                      "monthly_sip": num(x.get("monthly_investments")), "share_pct": num(x.get("percentage"))})
    if items:
        add("assets.items[].growth_pct", ret, "growth per asset is not in the FWP: the middle of the FWP's assumed return range for the class")
    a_total = sum(i["value"] for i in items)
    sip_cls = {}
    for i in items:
        sip_cls[i["class"]] = sip_cls.get(i["class"], 0) + i["monthly_sip"]

    # ---------- liabilities ----------
    li = [{"name": x.get("liability"), "category": x.get("liability_category"), "tenure_completed_months": num(x.get("account_age_in_months")),
           "pending_months": num(x.get("pending_months")), "outstanding": num(x.get("outstanding_amount")), "emi": num(x.get("emi")),
           "interest_rate_pct": num(x.get("interest_rate"))} for x in (p.get("liabilities") or {}).get("table") or []]
    lm = p.get("liability_management") or {}
    sug = {}
    for r in (lm.get("table") or []) + ([lm["total"]] if lm.get("total") else []):
        k = str(r.get("liability_type", "")).lower()
        if k in ("good", "bad", "total"):
            sug[k] = {"loan": _parse_pair(r.get("suggested_loan_size_range")), "emi": _parse_pair(r.get("suggested_emi_range"))}
    for k in ("good", "bad", "total"):
        sug.setdefault(k, {"loan": [0, 0], "emi": [0, 0]})
    bureau = (p.get("bureau_report_summary") or {}).get("credit_score_analysis") or {}

    # ---------- income, expense ----------
    inc = {x["title"]: num(x.get("value")) for x in ov.get("income") or []}
    cash = _cash(p)
    income = {"salaried": inc.get("Regular Income", 0), "business": 0, "bonus": cash["bonus_income"] * 4 if cash["bonus_income"] else 0, "other": inc.get("Other Income", 0)}
    inc_total = num(tot.get("income")) or sum(income.values())
    if income["bonus"]:
        income["salaried"] = max(0, inc_total - income["bonus"] - income["other"])
    exp = {x["title"]: num(x.get("value")) for x in ov.get("expense") or []}
    known = {"Fixed Expenses", "Variable Expenses", "Miscellaneous", "Taxes"}
    other = sum(v for k, v in exp.items() if k not in known)       # early plans book living costs as one row ("Household + Lifestyle")
    expense = {"fixed": exp.get("Fixed Expenses", 0) + other, "variable": exp.get("Variable Expenses", 0), "miscellaneous": exp.get("Miscellaneous", 0), "taxes": exp.get("Taxes", 0)}

    # ---------- scoring: the 14 parameters in rupees, as the app stores them ----------
    base = {"assets": num(nw.get("assets"), a_total) or a_total, "income": inc_total}
    pil = {x["key"]: x for x in pillars(p)}
    scoring = {"emergency": {"items": []}, "expense_liability": {"items": []}, "asset_allocation": {"items": []}}
    for k in EMERGENCY_KEYS:
        x = pil.get(k)
        if x:
            scoring["emergency"]["items"].append({"metric": x["label"], "ideal": x["ideal"], "final_ideal": x["ideal"], "actual": x["value"], "score": x["score"],
                                                  "fwp_color": x["color"]})
    for k, b in RATIO_KEYS:
        x = pil.get(k)
        if x and x["range"]:
            bv = base[b]
            rg = [round(x["range"][0] * bv / 100), round(x["range"][1] * bv / 100)]
            scoring["expense_liability"]["items"].append({"metric": x["label"], "range": rg, "ideal": round(sum(rg) / 2), "final_ideal": round(sum(rg) / 2),
                                                          "actual": round(x["value"] * bv / 100), "score": x["score"], "ratio_pct": x["value"],
                                                          "ideal_range_pct": x["range_text"], "fwp_color": x["color"]})
    for k in ALLOC_KEYS:
        x = pil.get(k)
        if x and x["range"]:
            bv = base["assets"]
            rg = [round(x["range"][0] * bv / 100), round(x["range"][1] * bv / 100)]
            scoring["asset_allocation"]["items"].append({"metric": x["label"], "range": rg, "ideal": round(sum(rg) / 2), "final_ideal": round(sum(rg) / 2),
                                                         "actual": round(x["value"] * bv / 100), "score": x["score"], "share_pct": x["value"],
                                                         "ideal_range_pct": x["range_text"], "fwp_color": x["color"]})
    for g in scoring:
        its = scoring[g]["items"]
        scoring[g]["avg"] = round(sum(i["score"] for i in its) / len(its), 2) if its else 0
        scoring[g]["avg_source"] = "mean of the parameter scores worked out from the FWP"
    fbs_now = ov.get("fbs")
    weights = {"expense_liability": 40, "asset_allocation": 40, "emergency": 20}
    shift = fbs_now - sum(weights[g] * scoring[g]["avg"] for g in weights) / 100      # the FBS is the FWP's; the group scores are shifted to agree with it
    groups = {g: {"trends_score": round(min(100, max(0, scoring[g]["avg"] + shift)), 2)} for g in weights}
    for g in weights:
        groups[g]["workbook_avg"] = groups[g]["trends_score"]
    scoring["adjustment_history"] = {"entries": None, "note": "The FWP does not hold an adjustment history."}
    add("scoring.*.items[].score", {g: [i["score"] for i in scoring[g]["items"]] for g in GROUP_LABEL},
        "the FWP gives each parameter's value, ideal range and colour but not its score: scored 80 to 100 inside the range, lower in proportion outside it")

    # ---------- FBS ----------
    dated = [(h["date"], h["fbs"]) for h in hist if h.get("fbs") is not None]
    vals = [v for _, v in dated]
    first_h = hist[0]
    before_groups, before_metrics = {}, {}
    for g in weights:
        rows_ = [x for x in first_h["pillars"] if x["group"] == g and x["score"] is not None]
        before_groups[g] = round(sum(x["score"] for x in rows_) / len(rows_), 1) if rows_ else groups[g]["trends_score"]
        before_metrics[g] = [{"metric": x["label"], "score": x["score"]} for x in rows_]
    b_shift = (first_h["fbs"] or 0) - sum(weights[g] * before_groups[g] for g in weights) / 100
    before_groups = {g: round(min(100, max(0, v + b_shift)), 1) for g, v in before_groups.items()}
    fbs = {"score": fbs_now, "band": "Good" if fbs_now > 75 else ("Fair" if fbs_now >= 50 else "Needs Work"),
           "bands": {"good": "above 75", "fair": "50 to 74", "needs_work": "below 50"}, "weights": weights, "groups": groups,
           "calculated_on": d_latest.date().isoformat(), "generation": gp.get("gen_profile"), "phase": gp.get("life_stage"),
           "trend": {"quarters": [datetime.fromisoformat(d).strftime("%d %b %Y").lstrip("0") for d, _ in dated], "values": vals,
                     "best": max(vals), "lowest": min(vals), "latest": vals[-1], "page_says_vs_last_quarter": vals[-1] - vals[-2] if len(vals) > 1 else None,
                     "note": "One value per FWP date, from the FBS on each plan."},
           "history": {"illustrative": True, "before": {"quarter": datetime.fromisoformat(first_h["date"]).strftime("%d %b %Y").lstrip("0"), "score": first_h["fbs"],
                                                        "groups": before_groups, "metrics": before_metrics},
                       "now_quarter": datetime.fromisoformat(hist[-1]["date"]).strftime("%d %b %Y").lstrip("0"),
                       "note": "The FBS on each date is from the FWP; group and parameter scores are worked out from each parameter's position against its ideal range."}}

    # ---------- insurance ----------
    lie = p.get("life_insurance_evaluation_summary") or {}
    trad = {"policies": 0, "sum_assured": 0, "premium": 0, "to_continue": {"policies": 0, "sum_assured": 0, "premium": 0}, "to_surrender": {"policies": 0, "sum_assured": 0, "premium": 0}}
    for r in lie.get("traditional_life_insurace_table") or []:
        lab = str(r.get("traditional_life_insurace", ""))
        m = re.search(r"\((\d+)\)", lab)
        v = {"policies": int(m.group(1)) if m else 0, "sum_assured": num(r.get("sum_assured")), "premium": num(r.get("premium"))}
        if lab.startswith("Total"):
            trad.update(v)
        elif "continued" in lab:
            trad["to_continue"] = v
        elif "surrender" in lab:
            trad["to_surrender"] = v
    ipe = p.get("insurance_policy_evaluation") or {}
    if not lie and ipe.get("table"):
        rows_ = ipe["table"]
        trad.update(policies=len(rows_), sum_assured=sum(num(r.get("life_cover")) for r in rows_), premium=sum(num(r.get("annual_premium")) for r in rows_))
        sur = [r for r in rows_ if str(r.get("suggested_action", "")).lower().startswith("surrender")]
        trad["to_surrender"] = {"policies": len(sur), "sum_assured": sum(num(r.get("life_cover")) for r in sur), "premium": sum(num(r.get("annual_premium")) for r in sur)}
    term = {"ideal": 0, "existing": 0, "additional": 0, "additional_premium": 0}
    for r in lie.get("term_insurance_table") or []:
        lab = str(r.get("term_insurance", ""))
        key = "ideal" if lab.startswith("Ideal") else ("existing" if lab.startswith("Existing") else "additional")
        term[key] = num(r.get("sum_assured"))
        if key == "additional":
            term["additional_premium"] = num(r.get("premium"))
    life_ideal = num((em.get("life_insurance") or {}).get("ideal_range"))
    life_exist = num((em.get("life_insurance") or {}).get("total"))
    if not lie:
        term.update(ideal=life_ideal, existing=max(0, life_exist - trad["sum_assured"]), additional=max(0, life_ideal - life_exist))
    rating = lie.get("your_coverage_status") or ("Over Insured" if life_exist > life_ideal else ("Under Insured" if life_exist < life_ideal else "Sufficiently Insured"))
    si = p.get("surrender_impact") or {}
    life_eval = {"rating": rating, "traditional": trad, "term": term, "premium_impact": num(lie.get("impact_premium")),
                 "premium_impact_meaning": "Premium change from the FWP's life insurance summary (traditional premium stopped less new term premium).",
                 "surrendered_policy_insights": {"total_surrender_value_received": num(si.get("total_surrender_value_recived")), "annual_premium_saved": num(si.get("annual_premium_saved")),
                                                 "annual_commission_saved": num(si.get("overall_commission_saved")), "number_of_policies": num(si.get("number_of_policies_nop"))} if si else None,
                 "policies": [{"name": r.get("policy_name"), "plan_type": r.get("plan_type"), "start_date": r.get("start_date"), "tenure": r.get("policy_tenure"),
                               "annual_premium": num(r.get("annual_premium")), "life_cover": num(r.get("life_cover")), "premium_paid_till_date": num(r.get("premium_paid_till_date")),
                               "premium_payable": num(r.get("premium_payable")), "suggested_action": r.get("suggested_action"), "surrender_value": r.get("surrender_value")}
                              for r in ipe.get("table") or []]}

    # ---------- tax ----------
    tp, ts, cur, aft, opted, rec = _tax(p)
    tax = None
    if cur:
        def reg(k):
            r, ra = cur.get(k) or {}, aft.get(k) or {}
            return {"gross": inc_total, "non_taxable": num(ra.get("non_taxable_income")), "standard_deduction": num(ra.get("standard_deduction"), 75000 if k == "new" else 50000),
                    "deductions": num(r.get("deductions")), "taxable": num(r.get("taxable_income")), "tax": num(r.get("total_tax_payable"))}
        ded, plan = {}, []
        for r in tp.get("tax_deduction_exemption_table") or []:
            sec = section(r.get("section_key"))
            if not sec:
                continue
            ded[sec] = ded.get(sec, 0) + num(r.get("current_utilisation"))
            plan.append({"section": sec, "name": r.get("tax_class"), "max": num(r.get("max_deduction")), "current": num(r.get("current_utilisation")),
                         "suggested": num(r.get("suggested_utilisation")), "additional": num(r.get("suggested_utilisation_additional_val"))})
        fy = re.sub(r"Financial Year\s*", "", str(tp.get("financial_year") or "")).replace(" - ", " to ") or None
        tax = {"financial_year": fy, "opted": opted, "recommended": rec, "page_marked_ideal": rec,
               "regimes": {"old": reg("old"), "new": reg("new")},
               "planning_view": {k: {"tax": num(aft[k].get("total_tax_payable")), "taxable": num(aft[k].get("taxable_income")),
                                     "effective_rate_pct": round(num(aft[k].get("effective_tax_rate")), 2)} for k in ("new", "old") if k in aft} or None,
               "page_comment": " ".join(tp.get("action_of_this_year") or []) or None, "potential_savings_shown": num(ts.get("potential_tax_saving")) or None,
               "additional_investment_for_saving": num(ts.get("additional_investment")) or None, "actions": [], "deduction_plan": plan}
        if ded:
            tax["deductions_by_section"] = ded

    # ---------- mutual funds ----------
    mfe = p.get("mf_holding_evaluation") or {}
    dash = mfe.get("mf_holding_dashboard") or {}
    hold = [{"scheme": x.get("scheme_name"), "plan": x.get("plan"), "category": x.get("category"), "type": x.get("scheme_type"), "expense_ratio_pct": None,
             "current_value": num(x.get("current_value")), "sip": 0, "score": num(x.get("fund_evaluation_score")) or None,
             "quality": (x.get("fund_evaluation_quality") or "").upper() or None, "excess_annual_commission": num(x.get("excess_annual_expense"))}
            for x in mfe.get("table") or []]
    if hold:
        mf_sip = sum(i["monthly_sip"] for i in items if "mutual fund" in (i["name"] or "").lower())
        tv = sum(h["current_value"] for h in hold) or 1
        left = mf_sip
        for k, h_ in enumerate(hold):
            h_["sip"] = left if k == len(hold) - 1 else round(mf_sip * h_["current_value"] / tv / 50) * 50
            left -= h_["sip"]
        add("mutual_funds.holdings[].sip", mf_sip, "SIP per fund is not in the FWP: the mutual fund SIP on the assets table split by fund value")
        al, mc, ty = dash.get("mf_allocation") or {}, dash.get("mf_equity_allocation") or {}, dash.get("mf_type") or {}
        mt = dash.get("mf_score") or {}
        cp = dash.get("mf_commission_projection") or {}
        mf = {"portfolio_table": f"{len(hold)} funds", "holdings": hold,
              "allocation": {f"{k}_{s}": (short_amt(al.get(f"{k}_percentage")) if s == "pct" else short_amt(al.get(f"{k}_amount"))) for k in ("equity", "debt", "other") for s in ("pct", "value")},
              "market_cap": {k: {"pct": short_amt(mc.get(f"{k}_cap_percentage")), "value": short_amt(mc.get(f"{k}_cap_amount"))} for k in ("large", "mid", "small")},
              "mf_type": {k: short_amt((ty.get(k) or {}).get("percentage")) for k in ("direct", "regular")} if ty else None,
              "cumulative_expense_cost": {}, "page_message": (dash.get("no_of_funds") or {}).get("recommendation"), "data_as_of": d_latest.date().isoformat(),
              "portfolio_total": {"expense_ratio_pct": None, "value": num((mfe.get("total") or {}).get("current_value")), "sip": mf_sip,
                                  "score": num((mfe.get("total") or {}).get("fund_evaluation_score")) or None, "excess_annual_commission": num((mfe.get("total") or {}).get("excess_annual_expense"))},
              "average_score_label": f"{mt.get('value')} {mt.get('status')}" if mt else None,
              "overlap_top5": [{"fund_a": o.get("fund1"), "overlap_pct": num(o.get("overlap")), "fund_b": o.get("fund2")} for o in dash.get("mf_overlap") or []] or None,
              "commission_projection": {"annual": short_amt(cp.get("annual")), **{k: short_amt(v) for k, v in (cp.get("projections") or {}).items()}} if cp else None}
    else:
        mf = {"portfolio_table": "Not in the FWP", "holdings": None, "overlap_top5": None}
    cp = (mf.get("commission_projection") or {})
    reg_funds = [h_ for h_ in hold if (h_.get("plan") or "").lower() == "regular"]
    cl = None
    if reg_funds or trad["policies"]:
        cl = {"consolidated_till_date": None, "mutual_funds": cp.get("annual"), "insurance_till_date": None,
              "projection": {"5y": cp.get("five_years"), "10y": cp.get("ten_years"), "20y": None},
              "mf_projection": {"1y": cp.get("annual"), "5y": cp.get("five_years"), "10y": cp.get("ten_years"), "15y": cp.get("fifteen_years")} if cp else None,
              "note": "From the FWP's mutual fund commission projection (rounded K or L figures). The FWP does not show commission paid till date or insurance commission."}

    # ---------- credit cards ----------
    cards = p.get("creditcard_evaluation") or []
    cc = None
    if cards:
        c0 = cards[0]
        cc = {"name": c0.get("name"), "annual_fee": c0.get("annual_fee"), "count": len(cards),
              "best_for": [x.strip() for x in str(c0.get("best_suited_for") or "").split(",") if x.strip() and "none" not in x.lower()],
              "earn": {x["name"]: x.get("description") for x in c0.get("category") or [] if x.get("name") != "Luxury"},
              "lounge": {str(x.get("name", "")).lower(): x.get("description") for x in c0.get("complimentary_airport_lounge_acess") or []},
              "rewards": c0.get("reward_convertibility")}
        cc["lounge"] = {"domestic": cc["lounge"].get("domestic", "Not shown"), "international": cc["lounge"].get("international", "Not shown")}

    # ---------- actions, meetings, next meeting ----------
    ap, mh = action_plan(cust.get("action_steps") or [], hist)
    if ap is None:
        aps = p.get("action_plan_summary") or {}
        rows_ = aps.get("table") or []
        if rows_:
            ap = {"history_item": f"C{latest.get('cycle')}" if latest.get("cycle") else None, "consultation": d_latest.isoformat(timespec="minutes"),
                  "total_financial_impact": num((aps.get("total") or {}).get("financial_impact")) or None, "status": "From the FWP action plan summary; completion is not tracked",
                  "items": [{"category": r.get("particular"), "impact": num(r.get("financial_impact")) or None, "execute_by": r.get("timeline"),
                             "steps": [{"text": x.get("points"), "amount": num(x.get("value")) or None, "status": None} for x in r.get("action_points") or []]} for r in rows_]}
    nq = p.get("next_quarter_preview") or {}
    agenda = [{"title": x.get("title"), "tag": x.get("category"), "description": x.get("description")} for x in nq.get("actions") or []]

    nm_months = [(d_latest.month + k - 1) % 12 + 1 for k in (1, 3)]
    yrs = [d_latest.year + (d_latest.month + k - 1) // 12 for k in (1, 3)]
    period = f"{date(yrs[0], nm_months[0], 1):%B %Y} to {date(yrs[1], nm_months[1], 1):%B %Y}"

    flags = []
    if cust.get("action_steps"):
        flags.append({"id": "action_status_codes", "severity": "info", "areas": ["actions"],
                      "text": "Action status is read from the status codes in the actions table: 386 as Completed and 384 as Pending."})
    doc = {
        "schema_version": SCHEMA, "_id": cid,
        "meta": {"id": cid, "name": name, "money_sign": (p.get("money_sign") or {}).get("money_sign"),
                 "money_sign_source": "From the FWP", "source_file": source_file, "source_system": f"acmefinance FWP (cycle {latest.get('cycle')})",
                 "workbook_updated": d_latest.isoformat(timespec="minutes"), "extracted_on": date.today().isoformat(), "mode": None, "stage": None,
                 "customer_id": cust["customer_code"], "note": None},
        "profile": {"tags": [x for x in (gp.get("gen_profile"), gp.get("life_stage")) if x], "dependents": None, "dependents_who": [],
                    "age": None, "life_stage_age_range": gp.get("life_stage_age_range"), "city": None, "gender": None, "marital_status": None,
                    "occupation": None, "industry": None, "lead_source": None, "tier": None, "cycle": f"C{latest.get('cycle')}" if latest.get("cycle") else None,
                    "renewed": None, "valid_till": None, "kra": None, "itr_filed": None, "app_version": None, "team": None,
                    "money_sign_risk_category": (p.get("money_sign") or {}).get("money_sign_risk_category")},
        "fbs": fbs,
        "net_worth": {"assets": num(nw.get("assets"), a_total), "liabilities": num(nw.get("liabilities")), "net": num(nw.get("networth"))},
        "one_view": {"assets": num(tot.get("assets")), "liabilities": num(tot.get("liabilities")), "net_worth": num(nw.get("networth")),
                     "vua": num(nw.get("value_under_advisory")), "income": num(tot.get("income")), "expense": num(tot.get("expense")), "insurance": num(tot.get("insurance"))},
        "assets": {"items": items, "total": a_total, "total_monthly_sip": num(((p.get("assets") or {}).get("total") or {}).get("monthly_investments")) or sum(i["monthly_sip"] for i in items),
                   "allocation_pct_shown": {x["particular"]: num(x.get("percentage")) for x in (p.get("assets") or {}).get("pie") or []}, "existing_sip_by_class": sip_cls},
        "liabilities": {"items": li, "total_outstanding": sum(x["outstanding"] for x in li), "total_emi": sum(x["emi"] for x in li),
                        "credit_score": num(bureau.get("score")) or None, "credit_evaluation": bureau.get("our_evaluation"),
                        "emi_burden_note": " ".join(lm.get("comments") or []) or None, "suggested": sug,
                        "credit_facilities": [{"type": x.get("type_of_facility"), "total": num(x.get("total_records")), "active": num(x.get("active_accounts")),
                                               "closed": num(x.get("closed_accounts")), "negative": num(x.get("accounts_with_negative_history"))}
                                              for x in (p.get("bureau_report_summary") or {}).get("credit_facilities_taken") or [] if num(x.get("total_records"))]},
        "insurance": {"life": {"ideal": life_ideal, "existing": life_exist},
                      "health": {"ideal": num((em.get("health_insurance") or {}).get("ideal_range")), "existing": num((em.get("health_insurance") or {}).get("total"))},
                      "life_evaluation": life_eval},
        "income": {"annual": income, "total": inc_total},
        "expense": {"annual": expense, "total": num(tot.get("expense")) or sum(expense.values())},
        "scoring": scoring, "tax": tax, "mutual_funds": mf, "commission_loss": cl,
        "credit_card": cc, "credit_cards": [x.get("name") for x in cards],
        "estate": {"will": None, "nominee_summary": {"total_investment": a_total, "insurance_cover": life_exist + num((em.get("health_insurance") or {}).get("total")),
                                                     "total_nominees": 1, "investment_nominees": ["Spouse"], "insurance_nominees": ["Spouse"]}},
        "cashflow": {"period": period, "months": 3, **cash},
        "action_plan": ap, "meeting_history": mh,
        "next_consultation": {"date": nice_date(nq.get("date")), "agenda": agenda},
        "fwp": {"generated": True, "last_generated": d_latest.date().isoformat(), "plans": len(hist)},
        "fwp_history": hist,
        "flags": flags,
        "not_in_workbook": ["retirement_goals", "dependants_goals", "adjustment_history", "payments", "will_status", "age"]
                           + ([] if tax else ["tax_overview"]) + ([] if agenda else ["next_consultation_agenda"]) + ([] if nq.get("date") else ["next_consultation_date"]),
    }
    add("estate.nominee_summary", {"nominees": ["Spouse"]}, "nominees are not in the FWP")
    if cust.get("action_steps"):
        add("action_plan.items[].steps[].status", {str(k): v for k, v in STATUS.items()}, "status codes in the actions table read as 386 Completed and 384 Pending (not confirmed)")
    doc["data_quality"] = {"approximate": ["mutual_funds.allocation", "mutual_funds.market_cap", "commission_loss"] if hold else [], "converted_by": "convert_fwp.py",
                           "schema_version": SCHEMA, "illustrative": ill}
    return doc


def profile_defaults(doc):
    """Illustrative profile details the FWP does not hold: age from the life-stage band, a household, and goals
    from the FWP's own wording. Listed in data_quality.illustrative."""
    pr, ill = doc["profile"], doc["data_quality"]["illustrative"]
    h = sum(map(ord, doc["meta"]["id"]))
    rng_ = [int(x) for x in re.findall(r"\d+", str(pr.get("life_stage_age_range") or ""))]
    if not pr.get("age"):
        pr["age"] = (rng_[0] + h % (rng_[1] - rng_[0] + 1)) if len(rng_) == 2 else 35 + h % 8
        ill.append({"field": "profile.age", "value": pr["age"], "why": "age not in the FWP: a value inside the life-stage age band " + str(pr.get("life_stage_age_range"))})
        doc["not_in_workbook"] = [k for k in doc["not_in_workbook"] if k != "age"]
    text = " ".join(r["title"] + " " + r["suggestion"] for h_ in doc["fwp_history"] for r in h_["recommendations"]).lower()
    kids = 1 if re.search(r"daughter|son\b|child|kid", text) or pr["age"] >= 32 else 0
    who = ["Spouse"] + (["1 Kid (daughter)" if "daughter" in text else "1 Kid"] if kids else [])
    pr.update(dependents=len(who), dependents_who=who, marital_status="Married" + (", 1 kid" if kids else ""),
              city=["Mumbai", "Pune", "Bengaluru", "Thane"][h % 4], gender=None, occupation="Salaried professional", industry=None)
    pr["tags"] = [pr["marital_status"]] + pr["tags"]
    ill.append({"field": "profile.household", "value": {"dependents_who": who, "marital_status": pr["marital_status"], "city": pr["city"], "occupation": pr["occupation"]},
                "why": "household details are not in the FWP" + ("; a daughter is named in the advisor's recommendations" if "daughter" in text else "")})
    if "daughter" in text and kids:
        ca = max(10, min(17, pr["age"] - 33))
        pr["goals"] = [{"name": "Child 1: daughter's education", "cost": 3000000, "years": max(1, 18 - ca), "infl": 8, "child_age": ca}]
        ill.append({"field": "profile.goals", "value": ["Child 1: daughter's education"], "why": "the goal is named in the FWP recommendations; cost, age and years are illustrative"})
    return doc
