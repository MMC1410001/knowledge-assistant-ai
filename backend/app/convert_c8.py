"""Convert a customer from the C8 EOS extract (values as displayed, INR strings) into the
app's customer format (schema 2.0: the 1.0 fields with numbers, plus the C8-only fields).

Every amount is parsed and checked. Rounded figures ("₹ 45.4K approx") are kept as numbers
but listed in data_quality.approximate. What the extract does not hold becomes None and is
listed in not_in_workbook; mismatches become data flags. The original record is kept,
unchanged, under source_record.
"""
import math
import re
from datetime import datetime

from .fmt import inr

SCHEMA = "2.0"
_MUL = {"k": 1e3, "l": 1e5, "cr": 1e7}
_EMPTY = {"", "-", "–", "n/a", "na", "no data", "no data available", "none added", "not displayed"}


class Parser:
    def __init__(self):
        self.approx = []          # paths of values that were rounded on screen

    def money(self, s, path=""):
        """'₹ 1,06,41,888' -> 10641888; '₹ 45.4K approx' -> 45400 (approximate); '-' -> None."""
        if s is None:
            return None
        if isinstance(s, (int, float)):
            return s
        t = str(s).strip()
        low = t.lower()
        if low in _EMPTY or "not displayed" in low or "not captured" in low or "loading" in low:
            return None
        neg = "-" in t.split("₹")[0] or t.replace("₹", "").strip().startswith("-")
        m = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*(K|L|Cr)?\b", t, re.I)
        if not m:
            return None
        v = float(m.group(1).replace(",", ""))
        unit = (m.group(2) or "").lower()
        if unit:
            v *= _MUL[unit]
        if unit or "approx" in low:
            self.approx.append(path)
        v = -v if neg else v
        return int(round(v)) if abs(v - round(v)) < 0.005 or unit else round(v, 2)

    @staticmethod
    def pct(s):
        if s is None:
            return None
        if isinstance(s, (int, float)):
            return float(s)
        m = re.search(r"-?\d+(?:\.\d+)?", str(s))
        return float(m.group()) if m else None

    def range(self, s, path=""):
        if not s or str(s).strip() in _EMPTY:
            return None
        parts = re.split(r"\s+(?:-|to)\s+|\s*-\s*(?=₹)", str(s))
        if len(parts) != 2:
            return None
        a, b = self.money(parts[0], path), self.money(parts[1], path)
        return None if a is None or b is None else [a, b]


def _date(s, fmts):
    for f in fmts:
        try:
            return datetime.strptime(str(s).strip(), f)
        except (ValueError, TypeError):
            continue
    return None


def _title(name):
    return " ".join(w.capitalize() for w in str(name).split())


def _months_period(p):
    ms = [x.strip() for x in str(p or "").split("|") if x.strip()]
    return (f"{ms[0]} to {ms[-1]}" if len(ms) > 1 else (ms[0] if ms else None)), (len(ms) or 3)


def _agenda(items):
    out = []
    for a in items or []:
        m = re.match(r"^(.*?)\s*\(([^)]*)\)\s*$", str(a))
        out.append({"title": m.group(1) if m else str(a), "tag": m.group(2) if m else None, "description": None})
    return out


def _pv(emi, rate_pct, months):
    r = rate_pct / 1200
    return emi * months if r == 0 else emi * (1 - (1 + r) ** -months) / r


def convert(rec, meta_src):
    """rec: one entry of customers[] from the C8 file. meta_src: {'file','source','cycle','extracted_on'}."""
    P = Parser()
    pr, wb = rec["profile"], rec["workbook"]
    pd_, ov = pr.get("personal_details") or {}, pr.get("one_view") or {}
    hd = wb.get("header") or {}
    flags, missing = [], []

    def flag(fid, areas, text, severity="check"):
        flags.append({"id": fid, "severity": severity, "areas": areas, "text": text})

    cid = rec["customer_id"]
    name = _title(rec["name"])
    upd = _date(wb.get("updated"), ["%d %b %y, %I:%M%p", "%d %b %Y, %I:%M%p"])

    # ---------- assets ----------
    items = []
    for i, a in enumerate(wb.get("assets") or []):
        items.append({"name": a["asset"], "class": a["class"], "growth_pct": P.pct(a.get("growth")),
                      "value": P.money(a.get("market_value"), f"assets[{i}].market_value") or 0,
                      "monthly_sip": P.money(a.get("monthly_investment"), f"assets[{i}].monthly_investment") or 0,
                      "share_pct": P.pct(a.get("pct"))})
    at = wb.get("assets_total") or {}
    a_total = P.money(at.get("market_value"), "assets_total") or sum(x["value"] for x in items)
    a_sum = sum(x["value"] for x in items)
    if a_sum != a_total:
        flag("asset_rows_total", ["assets"], f"The asset rows add to {inr(a_sum)} but the Assets tab total shows {inr(a_total)}.")
    alloc = {k: P.pct(v) for k, v in (wb.get("asset_allocation_pct") or {}).items()}

    # ---------- liabilities ----------
    li, lflags = [], []
    for i, l in enumerate(wb.get("liabilities") or []):
        it = {"name": l["name"], "category": l.get("category"), "tenure_completed_months": l.get("tenure_completed_months"),
              "pending_months": l.get("pending_months"), "outstanding": P.money(l.get("outstanding"), f"liabilities[{i}].outstanding") or 0,
              "emi": P.money(l.get("emi"), f"liabilities[{i}].emi") or 0, "interest_rate_pct": P.pct(l.get("interest_rate"))}
        if it["emi"] and it["pending_months"] and it["interest_rate_pct"] is not None:
            pv = _pv(it["emi"], it["interest_rate_pct"], it["pending_months"])
            if it["outstanding"] and abs(pv - it["outstanding"]) / it["outstanding"] > 0.25:
                it["suspect"] = "tenure_inconsistent"
                lflags.append(f"{l['name']}: {it['pending_months']} months left at a {inr(it['emi'])} EMI and {it['interest_rate_pct']:g}% would repay about {inr(round(pv))}, not the {inr(it['outstanding'])} outstanding, so the tenure is unreliable.")
        li.append(it)
    for t in lflags:
        flag("loan_tenure", ["liabilities"], t)
    lt = wb.get("liabilities_total") or {}
    l_total = P.money(lt.get("outstanding"), "liabilities_total.outstanding") if lt else 0
    l_total = l_total if l_total is not None else sum(x["outstanding"] for x in li)
    emi_total = (P.money(lt.get("emi"), "liabilities_total.emi") if lt else 0) or sum(x["emi"] for x in li)

    fa = wb.get("financial_analysis") or {}
    sug = {}
    for row in fa.get("liability_distribution") or []:
        k = str(row.get("type", "")).lower()
        if k in ("good", "bad", "total"):
            sug[k] = {"loan": P.range(row.get("suggested_loan_size")) or [0, 0], "emi": P.range(row.get("suggested_emi")) or [0, 0]}
    for k in ("good", "bad", "total"):
        sug.setdefault(k, {"loan": [0, 0], "emi": [0, 0]})

    # ---------- net worth (as on the 1 View) ----------
    nw_assets = P.money(ov.get("assets"), "one_view.assets")
    nw_liab = P.money(ov.get("liabilities"), "one_view.liabilities") or 0
    nw_net = P.money(ov.get("net_worth"), "one_view.net_worth")
    if nw_assets is None:
        nw_assets = a_total
    if nw_net is None:
        nw_net = nw_assets - nw_liab
    if abs(nw_assets - a_total) >= 1:
        flag("one_view_assets", ["assets", "estate"], f"The 1 View shows assets of {inr(nw_assets)} but the Assets tab totals {inr(a_total)}.")
    if l_total and abs(nw_liab - l_total) >= 1:
        flag("one_view_liabilities", ["liabilities"], f"The 1 View shows liabilities of {inr(nw_liab)} but the loan rows total {inr(l_total)}.")

    # ---------- income and expense ----------
    inc = wb.get("income") or {}
    income = {k: P.money(inc.get(k), f"income.{k}") or 0 for k in ("salaried", "business", "bonus", "other")}
    inc_total = P.money(inc.get("total"), "income.total") or sum(income.values())
    ex = wb.get("expense") or {}
    expense = {k: P.money(ex.get(k), f"expense.{k}") or 0 for k in ("fixed", "variable", "miscellaneous", "taxes")}
    ex_total = P.money(ex.get("total"), "expense.total") or sum(expense.values())
    expense_out = {"annual": expense, "total": ex_total}
    if expense["fixed"] == 0 and expense["variable"] == 0 and expense["miscellaneous"] > 0:
        expense_out["note"] = "All living costs are booked as Miscellaneous; there is no fixed or variable split."

    # ---------- insurance ----------
    it_ = wb.get("insurance_tab") or {}
    ideal, exist = it_.get("ideal_cover") or {}, it_.get("existing") or {}
    life_ideal = P.money(ideal.get("life"), "insurance_tab.ideal_cover.life")
    life_exist = P.money(exist.get("life"), "insurance_tab.existing.life")
    hl_ideal = P.money(ideal.get("health"), "insurance_tab.ideal_cover.health")
    hl_exist = P.money(exist.get("health"), "insurance_tab.existing.health")
    em_rows = {r["metric"]: r for r in (fa.get("emergency_planning") or {}).get("scoring_metrics") or []}
    if life_ideal is None and "Life Insurance" in em_rows:
        life_ideal = P.money(em_rows["Life Insurance"].get("ideal"))
    if hl_ideal is None and "Health Insurance" in em_rows:
        hl_ideal = P.money(em_rows["Health Insurance"].get("ideal"))
    lie = wb.get("life_insurance_evaluation") or {}
    tr = lie.get("traditional") or {}

    def pol(d, p):
        d = d or {}
        return {"policies": d.get("count") or 0, "sum_assured": P.money(d.get("sum_assured"), p + ".sum_assured") or 0, "premium": P.money(d.get("premium"), p + ".premium") or 0}
    tot_pol = pol(tr.get("total_policies"), "traditional.total")
    trad = dict(tot_pol, to_continue=pol(tr.get("to_continue"), "traditional.to_continue"), to_surrender=pol(tr.get("to_surrender"), "traditional.to_surrender"))
    term = lie.get("term") or {}
    add_txt = str(term.get("additional_cover_recommended") or "-")
    add_cover = 0 if add_txt.strip() in _EMPTY else (P.money(add_txt.split("(")[0], "term.additional") or 0)
    m = re.search(r"premium\s*₹\s*([\d,]+)", add_txt)
    add_prem = int(m.group(1).replace(",", "")) if m else 0
    term_out = {"ideal": P.money(term.get("ideal_cover"), "term.ideal") or 0, "existing": P.money(term.get("existing_cover"), "term.existing") or 0,
                "additional": add_cover, "additional_premium": add_prem}
    life_eval = {"rating": lie.get("status"), "traditional": trad, "term": term_out,
                 "premium_impact": P.money(lie.get("premium_impact_approx"), "premium_impact") or 0,
                 "premium_impact_meaning": "Approximate premium change from the workbook's advice." + (" " + lie["comments"] if lie.get("comments") else ""),
                 "surrendered_policy_insights": {k: P.money(v, "surrendered." + k) if k != "number_of_policies" else v
                                                 for k, v in (lie.get("surrendered_policy_insights") or {}).items()} or None}

    # ---------- scoring ----------
    def rows(sec, mkey):
        out = []
        for i, r in enumerate((fa.get(sec) or {}).get("scoring_metrics") or []):
            ideal_v = P.money(r.get("ideal_value", r.get("ideal")), f"{sec}[{i}].ideal")
            rg = P.range(r.get("ideal_range"), f"{sec}[{i}].range")
            row = {"metric": r.get(mkey) or r.get("metric"), "ideal": ideal_v, "final_ideal": ideal_v,
                   "actual": P.money(r.get("actual_value", r.get("actual")), f"{sec}[{i}].actual") or 0,
                   "score": r.get("financial_score", r.get("score"))}
            if rg is not None:
                row["range"] = rg
            if ideal_v == 0 and rg and rg[1] > 0:
                row["suspect"] = "zero_ideal"
            out.append(row)
        return out
    scoring = {}
    for g, sec, mkey in (("emergency", "emergency_planning", "metric"), ("expense_liability", "expense_and_liability_management", "metric"),
                         ("asset_allocation", "asset_allocation", "asset_class")):
        rs = rows(sec, mkey)
        avg = (fa.get(sec) or {}).get("avg_score")
        if avg is None and rs:
            avg = round(sum(r["score"] for r in rs) / len(rs), 2)
        scoring[g] = {"avg": avg if avg is not None else 0, "items": rs, "avg_source": (fa.get(sec) or {}).get("avg_score_note") or "read from the screen"}
        if not rs:
            missing.append(f"scoring_{g}")
    scoring["adjustment_history"] = {"entries": None, "note": "The adjustment history is not part of the C8 extract."}
    zero = [r["metric"] for g in ("expense_liability", "asset_allocation") for r in scoring[g]["items"] if r.get("suspect")]
    if zero:
        flag("zero_ideals", ["scoring", "assets"], "Ideal value is ₹0 although the ideal range is not, for: " + ", ".join(zero) + ". Scores for these are not reliable.")
    computed = [lab for g, lab in (("expense_liability", "Expense and Liability"), ("asset_allocation", "Asset Allocation"))
                if "computed" in scoring[g]["avg_source"]]
    if computed:
        flag("computed_averages", ["fbs", "scoring"], f"Group averages for {' and '.join(computed)} were not shown on screen; they are the mean of the ratio scores.", "info")

    # ---------- FBS ----------
    fbs_score = (pr.get("financial_behaviour_score") or {}).get("score", hd.get("fbs"))
    band = "Good" if fbs_score > 75 else ("Fair" if fbs_score >= 50 else "Needs Work")
    weights = {"expense_liability": 40, "asset_allocation": 40, "emergency": 20}
    groups = {g: {"trends_score": scoring[g]["avg"], "workbook_avg": scoring[g]["avg"]} for g in weights}
    flag("fbs_trends_not_captured", ["fbs"], "The Trends page was not captured, so the group scores shown are the workbook averages and there is no score history.", "info")
    fbs = {"score": fbs_score, "band": band, "bands": {"good": "above 75", "fair": "50 to 74", "needs_work": "below 50"}, "weights": weights,
           "groups": groups, "calculated_on": upd.date().isoformat() if upd else None,
           "generation": (pr.get("financial_behaviour_score") or {}).get("generation"), "phase": (pr.get("financial_behaviour_score") or {}).get("phase"),
           "trend": {"quarters": [], "best": fbs_score, "lowest": fbs_score, "latest": fbs_score, "page_says_vs_last_quarter": None,
                     "note": "Score history was not captured in the C8 extract."}}

    # ---------- tax ----------
    to = wb.get("tax_overview")
    tax = None
    if isinstance(to, dict) and isinstance(to.get("comparison"), dict):
        cmp_ = to["comparison"]

        def reg(d, p):
            return {"gross": P.money(d.get("gross"), p) or 0, "non_taxable": P.money(d.get("non_taxable"), p) or 0,
                    "standard_deduction": P.money(d.get("standard_deduction"), p) or 0, "deductions": P.money(d.get("deductions"), p) or 0,
                    "taxable": P.money(d.get("taxable_income"), p) or 0, "tax": P.money(d.get("tax_liability"), p) or 0}
        old = next((v for k, v in cmp_.items() if k.startswith("old")), {})
        new = next((v for k, v in cmp_.items() if k.startswith("new")), {})
        opted = "new" if any(k.startswith("new") and "opted" in k for k in cmp_) else ("old" if any(k.startswith("old") and "opted" in k for k in cmp_) else None)
        ideal_k = next((k for k in cmp_ if "ideal" in k), "")
        tp = to.get("tax_planning_FY_2026_27")
        tp = tp if isinstance(tp, dict) else None
        rec_txt = (tp or {}).get("recommended") or to.get("actions") or ""
        recd = "new" if re.search(r"\bnew regime\b", str(rec_txt), re.I) else ("old" if re.search(r"\bold regime\b", str(rec_txt), re.I) else None)
        pv = None
        if tp and isinstance(tp.get("new_regime"), dict) and isinstance(tp.get("old_regime"), dict):
            pv = {k: {"tax": P.money(tp[f"{k}_regime"].get("tax"), "planning") or 0, "taxable": P.money(tp[f"{k}_regime"].get("taxable_income"), "planning") or 0,
                      "effective_rate_pct": P.pct(tp[f"{k}_regime"].get("effective_rate"))} for k in ("new", "old")}
        tax = {"financial_year": "April 2026 to March 2027" if tp else None, "opted": opted, "recommended": recd,
               "page_marked_ideal": "old" if ideal_k.startswith("old") else ("new" if ideal_k.startswith("new") else None),
               "regimes": {"old": reg(old, "tax.old"), "new": reg(new, "tax.new")}, "planning_view": pv,
               "page_comment": (tp or {}).get("actions") if (tp or {}).get("actions") not in (None, "No Data") else to.get("actions"),
               "potential_savings_shown": P.money((tp or {}).get("potential_savings"), "tax.potential_savings") or None,
               "additional_investment_for_saving": P.money((tp or {}).get("on_additional_investment"), "tax.additional_investment"),
               "actions": []}
        ti = to.get("income") or {}
        g1, g2 = P.money(ti.get("gross")), inc_total
        if g1 and g2 and g1 != g2:
            flag("tax_gross_differs", ["tax", "income_expense"], f"The Tax Overview shows gross income of {inr(g1)} but the Income tab shows {inr(g2)}.")
    else:
        missing.append("tax_overview")

    # ---------- mutual funds ----------
    mf_in = wb.get("mf_holdings_evaluation") or {}
    if mf_in.get("portfolio"):
        hold = []
        for i, h in enumerate(mf_in["portfolio"]):
            sc = h.get("score")
            hold.append({"scheme": h["scheme"], "plan": h.get("plan"), "category": h.get("category"), "type": h.get("type"),
                         "expense_ratio_pct": P.pct(h.get("ber")), "current_value": P.money(h.get("value"), f"mf[{i}].value") or 0,
                         "sip": P.money(h.get("sip"), f"mf[{i}].sip") or 0, "score": sc if isinstance(sc, (int, float)) else None,
                         "quality": h.get("quality") if h.get("quality") not in ("-", None) else None,
                         "excess_annual_commission": P.money(h.get("excess_annual_commission"), f"mf[{i}].excess_commission")})

        def pv_(s, p):
            m_ = re.match(r"\s*([\d.]+)%\s*(.*)$", str(s or ""))
            return (float(m_.group(1)), P.money(m_.group(2), p)) if m_ else (None, None)
        al = {}
        for k, key in (("Equity", "equity"), ("Debt", "debt"), ("Other", "other")):
            p_, v_ = pv_((mf_in.get("allocation") or {}).get(k), f"mf.allocation.{k}")
            al[f"{key}_pct"], al[f"{key}_value"] = p_, v_
        mc = {}
        for k in ("Large", "Mid", "Small"):
            p_, v_ = pv_((mf_in.get("market_cap_domestic") or {}).get(k), f"mf.market_cap.{k}")
            mc[k.lower()] = {"pct": p_, "value": v_}
        pt = mf_in.get("portfolio_total") or {}
        mf = {"portfolio_table": f"{len(hold)} funds", "holdings": hold, "allocation": al, "market_cap": mc,
              "mf_type": {k.lower(): pv_(v, "mf.type")[0] for k, v in (mf_in.get("mf_type") or {}).items()} or None,
              "cumulative_expense_cost": {k: P.money(v, f"mf.ber.{k}") for k, v in (mf_in.get("existing_BER") or {}).items()},
              "page_message": mf_in.get("advice"), "data_as_of": mf_in.get("portfolio_updated"),
              "portfolio_total": {"expense_ratio_pct": P.pct(pt.get("ber")), "value": P.money(pt.get("value"), "mf.total"), "sip": P.money(pt.get("sip"), "mf.total.sip"),
                                  "score": pt.get("score"), "excess_annual_commission": P.money(pt.get("excess_annual_commission"), "mf.total.excess")},
              "average_score_label": mf_in.get("avg_portfolio_score"),
              "overlap_top5": [{"fund_a": o["fund_a"], "overlap_pct": P.pct(o.get("overlap")), "fund_b": o["fund_b"]} for o in mf_in.get("overlap_top5") or []] or None}
        dupe = [o for o in mf["overlap_top5"] or [] if o["fund_a"] == o["fund_b"]]
        if dupe:
            flag("mf_overlap_same_name", ["mf"], f"The overlap table pairs {dupe[0]['fund_a']} with itself ({dupe[0]['overlap_pct']:g}%); it is probably the Regular and Direct plans of the same fund.", "info")
    else:
        mf = {"portfolio_table": "Not captured", "holdings": None, "overlap_top5": None, "status": mf_in.get("status")}
        missing.append("mf_holdings")
        if mf_in.get("status"):
            flag("mf_holdings", ["mf", "assets"], "Mutual fund holdings were not captured: " + mf_in["status"] + ".")

    # ---------- commission loss ----------
    cl_in = wb.get("commission_loss")
    cl = None
    if isinstance(cl_in, dict):
        ins = cl_in.get("insurance") if isinstance(cl_in.get("insurance"), dict) else {}
        mfl = cl_in.get("mutual_funds") if isinstance(cl_in.get("mutual_funds"), dict) else {}
        ip, mp = ins.get("projection") or {}, mfl.get("projection") or {}
        cl = {"consolidated_till_date": P.money(cl_in.get("consolidated_till_date"), "commission.till_date"),
              "mutual_funds": P.money(mfl.get("till_date"), "commission.mf") if mfl else None,
              "insurance_till_date": P.money(ins.get("till_date"), "commission.insurance") if ins else None,
              "projection": {"5y": P.money(ip.get("5Y"), "commission.5y"), "10y": P.money(ip.get("10Y"), "commission.10y"), "20y": P.money(ip.get("20Y"), "commission.20y")},
              "mf_projection": {k.lower(): P.money(v, "commission.mf." + k) for k, v in mp.items()} or None,
              "note": "Figures are approximate (shown as K or L on the page). The projection is for insurance; the mutual fund projection is listed separately."}
    else:
        missing.append("commission_loss")

    # ---------- estate, cash flow, plans ----------
    we = wb.get("will_and_estate") or {}
    names = lambda v: [] if not v or str(v).strip().lower() in _EMPTY else [x.strip() for x in str(v).split(",")]
    estate = {"will": None, "nominee_summary": {"total_investment": P.money(we.get("total_investment"), "estate.investment") or 0,
                                                "insurance_cover": P.money(we.get("insurance_cover"), "estate.insurance") or 0,
                                                "total_nominees": we.get("total_nominee") or 0, "investment_nominees": names(we.get("investment_nominees")),
                                                "insurance_nominees": names(we.get("insurance_nominees"))}}
    missing.append("will_status")
    cf_in = wb.get("next_3_months_cashflow") or {}
    period, months = _months_period(cf_in.get("period"))
    cf = {"period": period, "months": months}
    for k, src in (("gross_income", "gross_income"), ("household_lifestyle", "household_lifestyle_expenses"), ("tax", "tax_expenses"), ("emis", "emis"),
                   ("planned_investments", "planned_investments"), ("insurance_premium", "insurance_premium"), ("surplus", "surplus"), ("bonus_income", "bonus_income")):
        cf[k] = P.money(cf_in.get(src), "cashflow." + k) or 0

    ap_in = wb.get("action_plan")
    ap, meetings = None, []
    if isinstance(ap_in, dict):
        meetings = ap_in.get("meeting_history") or []
        hist = ap_in.get("history")
        if isinstance(hist, list) and hist:
            h0 = hist[0]
            md = re.search(r"(\d{1,2} \w{3} \d{4}, \d{1,2}:\d{2} [AP]M)", str(h0.get("meeting", "")))
            mdt = _date(md.group(1), ["%d %b %Y, %I:%M %p"]) if md else None
            ap = {"history_item": h0.get("cycle"), "consultation": mdt.isoformat(timespec="minutes") if mdt else None,
                  "total_financial_impact": P.money(h0.get("total_financial_impact"), "action_plan.impact") or 0,
                  "status": h0.get("approval"), "goal": h0.get("goal"),
                  "items": [{"category": h0.get("goal") or "Action plan", "impact": P.money(a.get("suggested_amount"), "action_plan.amount"), "execute_by": a.get("to_execute"),
                             "steps": [{"text": a["action"], "amount": P.money(a.get("suggested_amount")), "status": a.get("status")}]} for a in h0.get("actions") or []]}
    elif isinstance(ap_in, list) and ap_in:
        its = []
        for sec in ap_in:
            steps = [{"text": t, "amount": None} for t in sec.get("items") or []]
            if sec.get("title"):
                steps.insert(0, {"text": sec["title"] + (": " + sec["detail"] if sec.get("detail") else ""), "amount": None})
            if steps:
                its.append({"category": sec.get("section") or "Action plan", "impact": None, "execute_by": None, "steps": steps})
        if its:
            ap = {"history_item": None, "consultation": None, "total_financial_impact": None, "status": "Stored in the workbook", "items": its}
    agenda = _agenda(wb.get("next_consultation_agenda"))
    fwp_d = _date((wb.get("fwp") or {}).get("last_generated"), ["%d %B, %Y"])

    dep = hd.get("dependents") or {}
    rn = _date(pr.get("renewed"), ["%d/%m/%Y"])
    vt = _date(pr.get("valid_till"), ["%d/%m/%Y"])
    tags = [x for x in (hd.get("marital") or pd_.get("marital_status"), hd.get("generation"), hd.get("phase")) if x]
    not_in = ["retirement_goals", "dependants_goals", "section_wise_deductions", "fbs_trend_history", "adjustment_history",
              "meaning_of_money_sign", "yields", "payments", "credit_card_evaluation"] + missing
    doc = {
        "schema_version": SCHEMA, "_id": cid,
        "meta": {"id": cid, "name": name, "money_sign": pr.get("alias"), "money_sign_source": "Alias shown in EOS; meaning text is not stored.",
                 "source_file": meta_src.get("file"), "source_system": f"{meta_src.get('source')} ({meta_src.get('cycle')} extract)",
                 "workbook_updated": upd.isoformat(timespec="minutes") if upd else None, "extracted_on": meta_src.get("extracted_on"),
                 "mode": None, "stage": pr.get("consultation_status"), "customer_id": cid, "note": rec.get("note")},
        "profile": {"tags": tags, "dependents": dep.get("count") or 0, "dependents_who": [x.strip() for x in str(dep.get("who") or "").split(",") if x.strip()],
                    "age": pd_.get("age"), "city": pd_.get("location"), "gender": pd_.get("gender"), "marital_status": pd_.get("marital_status"),
                    "occupation": pd_.get("occupation"), "industry": pd_.get("industry"), "lead_source": pd_.get("source"),
                    "tier": pr.get("tier"), "cycle": pr.get("cycle"), "renewed": rn.date().isoformat() if rn else None, "valid_till": vt.date().isoformat() if vt else None,
                    "kra": pr.get("kra"), "itr_filed": pr.get("itr_filed"), "app_version": pr.get("app_version"), "team": pr.get("team")},
        "fbs": fbs,
        "net_worth": {"assets": nw_assets, "liabilities": nw_liab, "net": nw_net},
        "one_view": {k: P.money(v, "one_view." + k) for k, v in ov.items()},
        "assets": {"items": items, "total": a_total, "total_monthly_sip": P.money(at.get("monthly_investment"), "assets_total.sip") or sum(x["monthly_sip"] for x in items),
                   "allocation_pct_shown": alloc,
                   "existing_sip_by_class": {k: P.money(v, "advised.sip." + k) for k, v in ((wb.get("advised_assets_panel") or {}).get("existing_sip") or {}).items()}},
        "liabilities": {"items": li, "total_outstanding": l_total or 0, "total_emi": emi_total or 0, "credit_score": fa.get("credit_score"),
                        "emi_burden_note": fa.get("comments"), "suggested": sug},
        "insurance": {"life": {"ideal": life_ideal or 0, "existing": life_exist or 0}, "health": {"ideal": hl_ideal or 0, "existing": hl_exist or 0},
                      "life_evaluation": life_eval},
        "income": {"annual": income, "total": inc_total}, "expense": expense_out, "scoring": scoring, "tax": tax, "mutual_funds": mf,
        "commission_loss": cl, "credit_card": None, "credit_cards": list(wb.get("credit_cards") or []), "estate": estate, "cashflow": cf,
        "action_plan": ap, "meeting_history": [{"cycle": m_.get("cycle"), "meeting": m_.get("meeting"), "total_financial_impact": P.money(m_.get("total_financial_impact"))} for m_ in meetings],
        "next_consultation": {"date": None, "agenda": agenda},
        "fwp": {"generated": bool(fwp_d), "last_generated": fwp_d.date().isoformat() if fwp_d else None},
        "flags": flags, "not_in_workbook": not_in,
    }
    if not agenda:
        doc["not_in_workbook"].append("next_consultation_agenda")
    doc["not_in_workbook"].append("next_consultation_date")
    # checks a reader should see straight away
    s_inc = sum(income.values())
    if s_inc != inc_total:
        flag("income_sum", ["income_expense"], f"Income sources add to {inr(s_inc)} but the stated total is {inr(inc_total)}.")
    calc = cf["gross_income"] - cf["household_lifestyle"] - cf["tax"] - cf["emis"] - cf["planned_investments"] - cf["insurance_premium"]
    if abs(calc - cf["surplus"]) > 2:
        flag("cashflow_sum", ["cashflow"], f"Cash flow: income less outflows is {inr(calc)} but the stated surplus is {inr(cf['surplus'])}.")
    if cf["surplus"] < 0:
        flag("cashflow_negative", ["cashflow", "emergency"], f"The next three months show a deficit of {inr(-cf['surplus'])}: planned outflows exceed income.", "info")
    doc["data_quality"] = {"approximate": sorted(set(P.approx)), "converted_by": "convert_c8.py", "schema_version": SCHEMA}
    doc["source_record"] = rec
    return doc


def convert_file(d, file_name):
    meta_src = {"file": file_name, "source": d.get("source"), "cycle": d.get("cycle"), "extracted_on": d.get("extracted_on")}
    return [convert(r, meta_src) for r in d.get("customers") or []]
