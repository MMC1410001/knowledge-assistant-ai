"""Fill gaps in a customer record with illustrative values, and make figures that do not agree
consistent, so every prompt can run on it. Works on the original records (schema 1.0) and on
converted C8 records (schema 2.0). Only what is missing or inconsistent is touched.

Nothing added here is real customer data. Every value added is listed in data_quality.illustrative,
every value changed in data_quality.adjusted (with the value before), and an info flag per area
tells the reader which figures are illustrative.
"""
import math
import re
from datetime import date, timedelta

from .fmt import inr

TODAY = date(2026, 10, 10)
FEE_BY_TIER = {"PRIORITY": 29500}          # illustrative plan fee


def _pv(emi, rate_pct, months):
    r = rate_pct / 1200
    return emi * months if r == 0 else emi * (1 - (1 + r) ** -months) / r


def _months_for(outstanding, emi, rate_pct):
    r = rate_pct / 1200
    if r == 0:
        return math.ceil(outstanding / emi)
    x = 1 - r * outstanding / emi
    return None if x <= 0 else math.ceil(-math.log(x) / math.log(1 + r))


def enrich(doc, index=0):
    dq = doc.setdefault("data_quality", {})
    dq.setdefault("approximate", [])
    ill, adj = dq.setdefault("illustrative", []), dq.setdefault("adjusted", [])
    areas = {}

    def add(field, value, why, area):
        ill.append({"field": field, "value": value, "why": why})
        areas.setdefault(area, set()).add("illustrative")

    def change(field, old, new, why, area):
        adj.append({"field": field, "from": old, "to": new, "why": why})
        areas.setdefault(area, set()).add("adjusted")

    def drop_flags(*ids):
        doc["flags"] = [f for f in doc["flags"] if f["id"] not in ids]

    def not_missing(*keys):
        doc["not_in_workbook"] = [k for k in doc["not_in_workbook"] if k not in keys]

    pr, a, li, nw = doc["profile"], doc["assets"], doc["liabilities"], doc["net_worth"]
    living = round((doc["expense"]["annual"]["fixed"] + doc["expense"]["annual"]["variable"] + doc["expense"]["annual"]["miscellaneous"]) / 12, -3)

    # ---------- profile basics ----------
    if not pr.get("age"):
        pr["age"] = 28 + sum(map(ord, doc["meta"]["id"])) % 8
        add("profile.age", pr["age"], "age not in the workbook", "profile")
        not_missing("age")
    if not pr.get("valid_till"):
        rn = TODAY - timedelta(days=150 + 25 * index)
        pr.update(tier=pr.get("tier") or "PRIORITY", renewed=rn.isoformat(), valid_till=(rn + timedelta(days=364)).isoformat(), cycle=pr.get("cycle") or "C8")
        add("profile.renewal", {"tier": pr["tier"], "renewed": pr["renewed"], "valid_till": pr["valid_till"]}, "plan dates not in the workbook", "payments")
        not_missing("renewal_date")
    if not doc.get("one_view"):
        doc["one_view"] = {"assets": nw["assets"], "liabilities": nw["liabilities"], "net_worth": nw["net"], "vua": a["total"],
                           "income": doc["income"]["total"], "expense": doc["expense"]["total"],
                           "insurance": doc["insurance"]["life"]["existing"] + doc["insurance"]["health"]["existing"]}
        add("one_view", "totals", "1 View not in the workbook: built from the stored totals, VUA taken as all assets", "assets")
        not_missing("yields")
    if not doc.get("credit_cards"):
        cc = doc.get("credit_card")
        doc["credit_cards"] = [cc["name"]] if cc else ["Illustrative rewards credit card"]
        if not cc:
            add("credit_cards", doc["credit_cards"], "no card on file", "profile")

    # ---------- loans: a tenure that fits the EMI ----------
    for i, l in enumerate(li["items"]):
        if l.get("suspect") != "tenure_inconsistent":
            continue
        if l["pending_months"] < 3:
            pv = round(_pv(l["emi"], l["interest_rate_pct"], l["pending_months"]))
            change(f"liabilities.items[{i}].outstanding", l["outstanding"], pv,
                   f"{l['pending_months']} EMIs of {inr(l['emi'])} at {l['interest_rate_pct']:g}% repay {inr(pv)}; the cash flow also shows {l['pending_months']} EMIs left", "liabilities")
            l["outstanding"] = pv
        else:
            nm = _months_for(l["outstanding"], l["emi"], l["interest_rate_pct"])
            if nm:
                change(f"liabilities.items[{i}].pending_months", l["pending_months"], nm,
                       f"{inr(l['outstanding'])} at {l['interest_rate_pct']:g}% with a {inr(l['emi'])} EMI takes {nm} months to repay", "liabilities")
                l["pending_months"] = nm
        l.pop("suspect")
    drop_flags("loan_tenure")
    loans = sum(l["outstanding"] for l in li["items"])
    if li["total_outstanding"] != loans:
        change("liabilities.total_outstanding", li["total_outstanding"], loans, "sum of the loan rows", "liabilities")
        li["total_outstanding"] = loans

    # ---------- assets and net worth: one set of totals ----------
    rows = sum(x["value"] for x in a["items"])
    if a["total"] != rows:
        change("assets.total", a["total"], rows, "sum of the asset rows", "assets")
        a["total"] = rows
    for k, v in (("assets", rows), ("liabilities", loans), ("net", rows - loans)):
        if nw[k] != v:
            change(f"net_worth.{k}", nw[k], v, "asset rows less loan rows (the 1 View figure is kept under one_view)", "assets")
            nw[k] = v
    ns = doc["estate"]["nominee_summary"]
    ins = doc["insurance"]["life"]["existing"] + doc["insurance"]["health"]["existing"]
    if ns["total_investment"] != rows:
        change("estate.nominee_summary.total_investment", ns["total_investment"], rows, "matches the assets total", "estate")
        ns["total_investment"] = rows
    if ns["insurance_cover"] != ins:
        change("estate.nominee_summary.insurance_cover", ns["insurance_cover"], ins, "life plus health cover on the insurance tab", "estate")
        ns["insurance_cover"] = ins
    if any(f["id"] == "asset_total_mismatch" for f in doc["flags"]):
        cls = {}
        for x in a["items"]:
            cls[x["class"]] = cls.get(x["class"], 0) + x["value"]
        for i, it in enumerate(doc["scoring"]["asset_allocation"]["items"]):
            v = cls.get(it["metric"], 0)
            if it["actual"] != v:
                change(f"scoring.asset_allocation.items[{i}].actual", it["actual"], v, "matches the assets tab for that class", "assets")
                it["actual"] = v
    drop_flags("asset_rows_total", "one_view_assets", "one_view_liabilities", "asset_total_mismatch", "nominee_total", "insurance_cover_mismatch")

    # ---------- ratio scores: ideals that can be used ----------
    unreliable = {}                       # rows whose score came from a ₹0 ideal, by group
    for g in ("emergency", "expense_liability", "asset_allocation"):
        for i, it in enumerate(doc["scoring"][g]["items"]):
            path = f"scoring.{g}.items[{i}]"
            if it.get("suspect") == "test_adjustment" and it.get("ideal"):
                change(path + ".final_ideal", it["final_ideal"], it["ideal"], "a test adjustment had replaced the ideal; the original ideal is restored", "scoring")
                it["final_ideal"] = it["ideal"]
                it.pop("suspect")
            elif it.get("suspect") == "zero_ideal" and it.get("range"):
                unreliable.setdefault(g, []).append(i)
                mid = round(sum(it["range"]) / 2)
                change(path + ".final_ideal", it.get("final_ideal"), mid, "the ideal showed ₹0; the middle of the ideal range is used", "scoring")
                it["ideal"] = it["final_ideal"] = mid
                it.pop("suspect")
            elif it.get("suspect") == "actual_is_four_emis":
                v = li["total_emi"] * 12
                change(path + ".actual", it["actual"], v, "the actual counted four EMIs; a full year is twelve", "scoring")
                it["actual"] = v
                it.pop("suspect")
            if it.get("ideal") is None and it.get("final_ideal") is not None:
                it["ideal"] = it["final_ideal"]
            it.pop("note", None) if it.get("note", "").startswith("The Ideal Value cell is blank") else None
    drop_flags("emergency_test_adjustment", "zero_ideals", "emi_actual", "blank_ideal")

    # ---------- test entries replaced ----------
    hist = doc["scoring"].get("adjustment_history") or {}
    if "test" in (hist.get("note") or "").lower():
        doc["scoring"]["adjustment_history"] = {"entries": 0, "note": "Earlier adjustment entries were test data and have been cleared."}
        change("scoring.adjustment_history", "test entries", "cleared", "the entries were made by test users", "scoring")
    t = doc.get("tax")
    if t and any(x.get("test") for x in t.get("actions") or []):
        change("tax.actions", [x["text"] for x in t["actions"]], [], "the actions were test text", "tax")
        t["actions"] = []
    ap = doc.get("action_plan")
    if ap and any(s.get("test") for it in ap["items"] for s in it["steps"]):
        em = next(x for x in doc["scoring"]["emergency"]["items"] if x["metric"] == "Emergency Funds")
        life, hl = doc["insurance"]["life"], doc["insurance"]["health"]
        items = []
        if em["final_ideal"] > em["actual"]:
            gap = em["final_ideal"] - em["actual"]
            items.append({"category": "Emergency Planning", "impact": gap, "execute_by": "Dec 2026",
                          "steps": [{"text": f"Build the emergency fund to {inr(em['final_ideal'])} by setting aside part of the monthly surplus in a liquid fund.", "amount": gap}]})
        if hl["ideal"] > hl["existing"]:
            items.append({"category": "Insurance", "impact": hl["ideal"] - hl["existing"], "execute_by": "Nov 2026",
                          "steps": [{"text": f"Buy health cover of {inr(hl['ideal'])} for the household.", "amount": hl["ideal"] - hl["existing"]}]})
        if life["ideal"] > life["existing"]:
            items.append({"category": "Insurance", "impact": life["ideal"] - life["existing"], "execute_by": "Nov 2026",
                          "steps": [{"text": f"Add term life cover to reach {inr(life['ideal'])}.", "amount": life["ideal"] - life["existing"]}]})
        items.append({"category": "Estate Planning", "impact": None, "execute_by": "Jan 2027",
                      "steps": [{"text": "Add nominees to every investment and policy, and draft a will.", "amount": None}]})
        doc["action_plan"] = {"history_item": ap.get("history_item"), "consultation": ap.get("consultation"),
                              "total_financial_impact": sum(i["impact"] or 0 for i in items), "status": "Illustrative plan", "items": items}
        add("action_plan", [i["category"] for i in items], "the stored plan was test text: rebuilt from the gaps in the data", "actions")
    drop_flags("test_data", "action_amounts", "loan_prepay_text", "test_data_tax_actions")

    # ---------- FBS: group scores that add up, and a history ----------
    f = doc["fbs"]
    w = f["weights"]
    for g, idx in unreliable.items():      # the Trends score stands; rows scored against a ₹0 ideal take up the difference
        items = doc["scoring"][g]["items"]
        need = round(f["groups"][g]["trends_score"] * len(items) - sum(x["score"] for x in items))
        if abs(need) <= len(items):
            continue
        before = {i: items[i]["score"] for i in idx}
        step = 1 if need > 0 else -1
        while need:                       # one point at a time to the rows that still have room
            moved = False
            for i in idx:
                if need and 0 <= items[i]["score"] + step <= 100:
                    items[i]["score"] += step
                    need -= step
                    moved = True
            if not moved:
                break
        for i in idx:
            if items[i]["score"] != before[i]:
                change(f"scoring.{g}.items[{i}].score", before[i], items[i]["score"], "scored against a ₹0 ideal; changed so the group average matches the Trends page", "scoring")
        avg = round(sum(x["score"] for x in items) / len(items), 2)
        change(f"scoring.{g}.avg", doc["scoring"][g]["avg"], avg, "average of the row scores", "scoring")
        doc["scoring"][g]["avg"] = f["groups"][g]["workbook_avg"] = avg
    drop_flags("trends_vs_workbook")
    weighted = sum(w[g] * f["groups"][g]["trends_score"] for g in w) / 100
    if abs(weighted - f["score"]) >= 0.5:
        shift = f["score"] - weighted
        for g in w:
            f["groups"][g]["trends_score"] = round(min(100, max(0, f["groups"][g]["trends_score"] + shift)), 2)
        add("fbs.groups.*.trends_score", {g: f["groups"][g]["trends_score"] for g in w},
            "Trends page not captured: group scores shifted equally so the weighted groups give the FBS", "fbs")
    tr = f["trend"]
    if len(tr.get("quarters") or []) < 2:
        step = [3, 2, 5, 4, 2, 6, 3, 4, 2][index % 9]
        prev = max(0, f["score"] - step) if index < 6 else min(100, f["score"] + step)   # the first six C8 records improved; the rest fell
        f["trend"] = {"quarters": ["Q1 2026-27", "Q2 2026-27"], "values": [prev, f["score"]], "best": max(prev, f["score"]), "lowest": min(prev, f["score"]), "latest": f["score"],
                      "page_says_vs_last_quarter": f["score"] - prev, "note": "Illustrative: the previous quarter's score was not captured."}
        add("fbs.trend", f["trend"]["values"], "score history not captured", "fbs")
    elif not tr.get("values"):
        tr["values"] = [tr["best"], tr["latest"]]
        add("fbs.trend.values", tr["values"], "the page gives best and latest only; read as the earlier and the latest quarter", "fbs")
    if not f.get("history"):
        from .analysis import fbs_history
        f["history"] = fbs_history(doc)
        add("fbs.history", f["history"]["before"]["score"], "earlier group and parameter scores not captured: split so the weighted groups give the earlier FBS", "fbs")
    drop_flags("fbs_trends_not_captured", "computed_averages", "trends_labels")
    not_missing("fbs_trend_history")

    # ---------- will and next meeting ----------
    if doc["estate"].get("will") is None:
        doc["estate"]["will"] = pr.get("age", 0) >= 50
        add("estate.will", doc["estate"]["will"], "will status not captured", "estate")
    not_missing("will_status")
    nc = doc["next_consultation"]
    if not nc.get("date"):
        nc["date"] = (TODAY + timedelta(days=10 + 3 * index)).isoformat()
        add("next_consultation.date", nc["date"], "meeting date not captured", "actions")
    if not nc.get("agenda"):
        nc["agenda"] = [{"title": "Reviewing your investment portfolio", "tag": "Investments", "description": None}]
        add("next_consultation.agenda", ["Reviewing your investment portfolio"], "no agenda on the workbook", "actions")
    not_missing("next_consultation_date", "next_consultation_agenda")

    # ---------- tax ----------
    gross = doc["income"]["total"]
    if not t:
        new_tax = doc["expense"]["annual"]["taxes"]
        t = doc["tax"] = {
            "financial_year": "April 2026 to March 2027", "opted": "new", "recommended": "new", "page_marked_ideal": "new",
            "regimes": {"new": {"gross": gross, "non_taxable": 0, "standard_deduction": 75000, "deductions": 0, "taxable": gross - 75000, "tax": new_tax},
                        "old": {"gross": gross, "non_taxable": 0, "standard_deduction": 50000, "deductions": 200000, "taxable": gross - 250000, "tax": round(new_tax * 1.05)}},
            "planning_view": None, "page_comment": "Illustrative tax figures: the tax section was not shown on this workbook.",
            "potential_savings_shown": None, "additional_investment_for_saving": None, "actions": []}
        add("tax", "both regimes", "tax section not shown: new-regime tax is the tax in the expense tab, old regime 5% higher", "tax")
        not_missing("tax_overview")
    if not t.get("recommended"):
        t["recommended"] = "new" if t["regimes"]["new"]["tax"] <= t["regimes"]["old"]["tax"] else "old"
        add("tax.recommended", t["recommended"], "recommendation not shown: the cheaper regime", "tax")
    if "deductions_by_section" not in t:
        left = t["regimes"]["old"]["deductions"]
        has_home = any("hous" in l["name"].lower() or "home" in l["name"].lower() for l in li["items"])
        split = {}
        for sec, cap in (("80C", 150000), ("80D", 75000), ("80CCD(1B)", 50000), ("24(b)", 200000 if has_home else 0), ("80CCD(2) and others", None)):
            v = left if cap is None else min(left, cap)
            if v > 0:
                split[sec] = v
                left -= v
        t["deductions_by_section"] = split
        add("tax.deductions_by_section", split, "only the total was shown: filled section by section up to each limit", "tax")
    not_missing("section_wise_deductions")

    # ---------- mutual funds ----------
    mf = doc["mutual_funds"]
    if not mf.get("holdings"):
        eq = next((x for x in a["items"] if "mutual fund" in x["name"].lower() or x["name"].lower() == "equity funds"), None)
        val, sip = (eq["value"], eq["monthly_sip"]) if eq else (0, 0)
        if val:
            named = []
            for o in mf.get("overlap_top5") or []:
                for nm in (o["fund_a"], o["fund_b"]):
                    if nm not in named:
                        named.append(nm)
            if named:
                plan = [(nm, "Equity fund", round(1 / len(named[:6]), 4), 0.55, 75, "MEDIUM") for nm in named[:6]]
            else:
                plan = [("Illustrative Nifty 50 Index Fund", "Index Funds", 0.35, 0.20, 84, "HIGH"), ("Illustrative Flexi Cap Fund", "Flexi Cap Fund", 0.30, 0.60, 80, "HIGH"),
                        ("Illustrative Large & Mid Cap Fund", "Large & Mid Cap", 0.20, 0.65, 72, "MEDIUM"), ("Illustrative Midcap 150 Index Fund", "Index Funds", 0.15, 0.25, 82, "HIGH")]
            hold = []
            for k, (nm, ty, share, ber, sc, q) in enumerate(plan):
                last = k == len(plan) - 1
                v = val - sum(h["current_value"] for h in hold) if last else round(val * share)
                s_ = sip - sum(h["sip"] for h in hold) if last else round(sip * share / 50) * 50
                hold.append({"scheme": nm, "plan": "Direct", "category": "Equity", "type": ty, "expense_ratio_pct": ber,
                             "current_value": v, "sip": s_, "score": sc, "quality": q, "excess_annual_commission": 0})
            ber = round(sum(h["expense_ratio_pct"] * h["current_value"] for h in hold) / val, 2)
            yearly = val * ber / 100
            if not mf.get("overlap_top5"):
                mf["overlap_top5"] = [{"fund_a": hold[0]["scheme"], "overlap_pct": 55.0, "fund_b": hold[2]["scheme"]},
                                      {"fund_a": hold[1]["scheme"], "overlap_pct": 38.0, "fund_b": hold[0]["scheme"]}]
            mf.update({"portfolio_table": f"{len(hold)} funds (illustrative values)", "holdings": hold,
                       "allocation": {"equity_pct": 100.0, "equity_value": val, "debt_pct": 0.0, "debt_value": 0, "other_pct": 0.0, "other_value": 0},
                       "cumulative_expense_cost": {k_: round(yearly * yrs) for k_, yrs in (("1y", 1), ("3y", 3), ("5y", 5), ("10y", 10), ("15y", 15))},
                       "page_message": "Excellent! You have an optimum portfolio" if len(hold) <= 6 else "Consolidate! Keep count to 6 or less",
                       "data_as_of": TODAY.isoformat(),
                       "portfolio_total": {"expense_ratio_pct": ber, "value": val, "sip": sip, "score": 76, "excess_annual_commission": 0}})
            mf.pop("status", None)
            add("mutual_funds.holdings", [h["scheme"] for h in hold],
                f"fund holdings not captured: {inr(val)} of equity funds split across " + ("the funds named in the overlap table" if named else "four illustrative funds"), "mf")
    drop_flags("mf_holdings")
    not_missing("mf_holdings", "mf_allocation", "detailed_mf_insights")

    # ---------- commission loss: none when every fund is Direct and there is no traditional policy ----------
    if doc.get("commission_loss") is None:
        reg = [h for h in mf.get("holdings") or [] if (h.get("plan") or "").lower() == "regular"]
        if not reg and not doc["insurance"]["life_evaluation"]["traditional"]["policies"]:
            doc["commission_loss"] = {"consolidated_till_date": 0, "mutual_funds": 0, "insurance_till_date": 0, "projection": {"5y": 0, "10y": 0, "20y": 0},
                                      "mf_projection": None, "note": "Worked out, not shown on the page: every fund is a Direct plan and there is no traditional policy, so no commission is paid."}
            add("commission_loss", 0, "not shown; nil because all funds are Direct and there is no traditional policy", "insurance")
    not_missing("commission_loss")

    # ---------- goals: retirement and children's education ----------
    age = pr["age"]
    if not pr.get("retirement"):
        pr["retirement"] = {"retire_age": max(60, age + 5), "monthly_spend_today": int(living)}
        add("profile.retirement", pr["retirement"], "retirement goal not captured: retire at 60 on today's living costs", "goals")
    if "goals" not in pr:
        txt = " ".join(pr.get("dependents_who") or []) + " " + (pr.get("marital_status") or "") + " " + " ".join(pr.get("tags") or [])
        m = re.search(r"(\d+)\s*kid", txt, re.I)
        kids = int(m.group(1)) if m else 0
        goals = []
        for k in range(kids):
            ca = max(2, age - 30) - 3 * k
            goals.append({"name": f"Child {k + 1}: graduation", "cost": 2500000, "years": 18 - ca, "infl": 8, "child_age": ca} if ca < 18 else
                         {"name": f"Child {k + 1}: post-graduation", "cost": 2000000, "years": 1 + 2 * k, "infl": 8, "child_age": ca})
        pr["goals"] = goals
        if goals:
            add("profile.goals", [g["name"] for g in goals], "children's goals not captured: ₹25 L graduation at 18 (₹20 L post-graduation if older), 8% fee inflation", "goals")
    not_missing("retirement_goals", "dependants_goals")

    # ---------- payments ----------
    if pr.get("renewed") and not pr.get("payments"):
        pr["payments"] = [{"date": pr["renewed"], "amount": FEE_BY_TIER.get(pr.get("tier"), 19500), "for": "Plan renewal"}]
        add("profile.payments", pr["payments"], "payments not captured: the plan fee on the renewal date", "payments")
    not_missing("payments", "action_plan")

    # ---------- one note per area, so answers say which figures are illustrative ----------
    labels = {"fbs": "FBS group scores and history", "estate": "will status and nominee totals", "actions": "action plan and next meeting",
              "tax": "tax figures by section", "mf": "fund holdings", "goals": "retirement and education goals", "payments": "plan dates and payments",
              "liabilities": "loan figures", "assets": "asset and net worth totals", "insurance": "commission loss", "scoring": "ratio ideals",
              "profile": "age and cards"}
    fa = {"goals": ["goals", "retirement"], "scoring": ["scoring", "emergency"], "profile": ["profile"], "insurance": ["insurance"]}
    doc["flags"] = [x for x in doc["flags"] if not x["id"].startswith("illustrative_")]
    for ar, kinds in areas.items():
        what = " and ".join(sorted(("illustrative values added" if k == "illustrative" else "adjusted so the figures agree") for k in kinds))
        doc["flags"].append({"id": f"illustrative_{ar}", "severity": "info", "areas": fa.get(ar, [ar]),
                             "text": f"Test data: {labels.get(ar, ar)} for this customer are {what}; see data_quality."})
    dq["note"] = "Illustrative values were added so that every prompt can run on this test record. They are not customer data."
    return doc
