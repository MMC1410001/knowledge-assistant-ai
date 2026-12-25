"""Compare two of a customer's Financial Wellness Plans (fwp_history in the record).

Everything here is worked out in code from the stored plans: which plans to compare, what moved
and by how much, which of the 14 FBS parameters crossed their ideal range, which advice is new,
carried over or dropped, and which agreed actions were completed in between.
"""
import re
from datetime import date, datetime

from .fmt import inr, short, pct

MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
GROUPS = [("emergency", "Emergency Planning"), ("expense_liability", "Expense and Liability"), ("asset_allocation", "Asset Allocation")]

# headline figures: (label, getter, a rise is good: True / False / None for neutral)
HEADLINE = [
    ("Total assets", lambda h: h["totals"]["assets"], True),
    ("Liabilities", lambda h: h["totals"]["liabilities"], False),
    ("Net worth", lambda h: h["totals"]["net_worth"], True),
    ("Annual income", lambda h: h["totals"]["income"], True),
    ("Annual expenses (with tax)", lambda h: h["totals"]["expense"], False),
    ("Monthly investments", lambda h: h["totals"]["monthly_investments"], True),
    ("Emergency fund", lambda h: h["emergency_fund"], True),
    ("Life cover", lambda h: h["insurance"]["life"], None),
    ("Health cover", lambda h: h["insurance"]["health"], None),
    ("Next 3 months surplus", lambda h: h["cashflow"]["surplus"], True),
    ("Tax payable (opted regime)", lambda h: h["tax"]["payable"], False),
    ("Mutual fund value", lambda h: h["mf"]["value"], True),
    ("Excess MF commission a year", lambda h: h["mf"]["annual_commission"], False),
]


def plans(c):
    return c.get("fwp_history") or []


def label(d):
    x = datetime.fromisoformat(d) if isinstance(d, str) else d
    return f"{x.day} {x:%b %Y}"


def _dates_in(text):
    """Dates written in the question, as (year, month, day or None), in the order written."""
    t = (text or "").lower()
    out = []
    for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", t):
        out.append((m.start(), int(m.group(1)), int(m.group(2)), int(m.group(3))))
    for m in re.finditer(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b", t):
        out.append((m.start(), int(m.group(3)), int(m.group(2)), int(m.group(1))))
    for m in re.finditer(r"\b(?:(\d{1,2})(?:st|nd|rd|th)?\s+)?(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?\s+'?(\d{4}|\d{2})\b", t):
        y = int(m.group(3))
        out.append((m.start(), y + 2000 if y < 100 else y, MONTHS[m.group(2)], int(m.group(1)) if m.group(1) else None))
    seen, res = set(), []
    for _, y, mo, d in sorted(out):
        if (y, mo, d) not in seen:
            seen.add((y, mo, d))
            res.append((y, mo, d))
    return res


def _nearest(ps, y, mo, d):
    """The plan on that date, or the plan in that month, or the closest plan."""
    if d:
        try:
            want = date(y, mo, d)
        except ValueError:
            want = date(y, mo, 1)
    else:
        same = [p for p in ps if p["date"][:7] == f"{y:04d}-{mo:02d}"]
        if same:
            return same[-1]
        want = date(y, mo, 15)
    return min(ps, key=lambda p: abs((date.fromisoformat(p["date"]) - want).days))


def pick(c, text="", scn=None):
    """(earlier plan, later plan, how they were chosen). None when fewer than two plans are stored."""
    ps = plans(c)
    if len(ps) < 2:
        return None
    by_date = {p["date"]: p for p in ps}
    vals = (scn or {}).get("values") or {}
    if (scn or {}).get("for") == "fwp_changes" and vals.get("from") in by_date and vals.get("to") in by_date and vals["from"] != vals["to"]:
        a, b = sorted([by_date[vals["from"]], by_date[vals["to"]]], key=lambda p: p["date"])
        return a, b, "chosen"
    ds = _dates_in(text)
    if len(ds) >= 2:
        a, b = _nearest(ps, *ds[0]), _nearest(ps, *ds[1])
        if a["date"] != b["date"]:
            a, b = sorted([a, b], key=lambda p: p["date"])
            return a, b, "asked"
    if len(ds) == 1:
        a = _nearest(ps, *ds[0])
        if a["date"] != ps[-1]["date"]:
            return a, ps[-1], "asked"
        return ps[-2], ps[-1], "asked"
    return ps[-2], ps[-1], "latest"


def _sign_inr(v):
    return ("+" if v > 0 else "−" if v < 0 else "") + short(round(abs(v)))


def _sign(v, unit=""):
    s = f"{abs(v):.1f}".rstrip("0").rstrip(".")
    return ("+" if v > 0 else "−" if v < 0 else "±") + s + unit


def _material(a, b):
    if a == b:
        return False
    if not a or not b:
        return True
    return abs(b - a) >= 10000 and abs(b - a) / abs(a) >= 0.02


def _tone(d, up_good):
    if up_good is None or d == 0:
        return "neutral"
    return "good" if (d > 0) == up_good else "bad"


def headline(a, b):
    rows, same = [], []
    for lab, get, up in HEADLINE:
        x, y = get(a) or 0, get(b) or 0
        if _material(x, y):
            d = y - x
            ch = _sign_inr(d) + (f" ({_sign(d / abs(x) * 100, '%')})" if x else "")
            rows.append({"label": lab, "before": short(round(x)), "after": short(round(y)), "change": ch, "tone": _tone(d, up), "delta": d, "from": x, "to": y})
        else:
            same.append(lab)
    cs_a, cs_b = a.get("credit_score"), b.get("credit_score")
    if cs_a and cs_b and cs_a != cs_b:
        rows.append({"label": "Credit score", "before": str(cs_a), "after": str(cs_b), "change": _sign(cs_b - cs_a), "tone": _tone(cs_b - cs_a, True),
                     "delta": cs_b - cs_a, "from": cs_a, "to": cs_b})
    return rows, same


def _fmt_p(p, v):
    return short(v) if p["unit"] == "inr" else pct(v, 1)


STATUS_TEXT = {"below": "Below ideal", "in": "In range", "above": "Above ideal"}


def _zones(lo, hi):
    """Where Below, Ideal and Above sit on a 0-100 gauge. Every parameter uses the same layout for its kind of range."""
    if hi is None:                               # an ideal that is a minimum (fund, cover): at or above it is in range
        return [("below", 0, 40), ("in", 40, 100)]
    if not lo:                                   # 'up to' a limit
        return [("in", 0, 60), ("above", 60, 100)]
    return [("below", 0, 30), ("in", 30, 70), ("above", 70, 100)]


def _status(v, lo, hi):
    if v is None:
        return None
    if lo and v < lo:
        return "below"
    if hi is not None and v > hi:
        return "above"
    return "in"


def _pos(v, lo, hi):
    """The value placed on the gauge of _zones(lo, hi), so the ideal band is the same width on every row."""
    if v is None:
        return None
    z = {k: (a_, b_) for k, a_, b_ in _zones(lo, hi)}
    st = _status(v, lo, hi)
    a_, b_ = z[st]
    if st == "below":
        f = v / lo if lo else 0
    elif st == "above":
        f = min(1.0, (v - hi) / (hi or 1))            # up to twice the limit fills the zone
    elif hi is None:
        f = min(1.0, (v - lo) / (lo or 1) / 2)        # up to three times the minimum fills the zone
    else:
        f = (v - lo) / (hi - lo) if hi > lo else 0.5
    return round(a_ + (b_ - a_) * max(0.0, min(1.0, f)), 1)


def _gap(v, lo, hi):
    """How far outside the ideal range a value is, as a share of the nearest edge (0 inside)."""
    st = _status(v, lo, hi)
    if st == "below":
        return (lo - v) / lo
    if st == "above":
        return (v - hi) / (hi or 1)
    return 0.0


def parameters(a, b):
    """The 14 FBS parameters on both dates: value, colour, ideal range, and whether the range itself moved."""
    pa = {p["key"]: p for p in a["pillars"]}
    out = []
    for g, glabel in GROUPS:
        rows = []
        for p in [x for x in b["pillars"] if x["group"] == g]:
            q = pa.get(p["key"])
            bv, av = (q["value"] if q else None), p["value"]
            moved = q is not None and q.get("range_text") != p.get("range_text")
            flip = q is not None and q.get("color") != p.get("color")
            d = None if bv is None else av - bv
            if p["unit"] == "inr":
                lo, hi = p["ideal"], None
                ch = "–" if d is None else _sign_inr(d)
            else:
                lo, hi = (p["range"] or [None, None])
                ch = "–" if d is None else _sign(d, " pts")
            rows.append({"key": p["key"], "label": p["label"] + (f" (was {q['label']})" if q and q["label"] != p["label"] else ""), "unit": p["unit"],
                         "before": bv, "after": av, "before_text": "–" if bv is None else _fmt_p(p, bv), "after_text": _fmt_p(p, av),
                         "before_color": q.get("color") if q else None, "after_color": p.get("color"), "lo": lo, "hi": hi,
                         "before_lo": (q["ideal"] if p["unit"] == "inr" else (q["range"] or [None])[0]) if q else None,
                         "before_hi": (None if p["unit"] == "inr" else (q["range"] or [None, None])[1]) if q else None,
                         "range_text": p["range_text"] if p["unit"] == "pct" else "at least " + short(p["ideal"]),
                         "before_range_text": (q["range_text"] if p["unit"] == "pct" else "at least " + short(q["ideal"])) if q else None,
                         "range_moved": moved, "flip": flip, "change": ch, "delta": d,
                         "score_before": q.get("score") if q else None, "score_after": p.get("score")})
            r = rows[-1]
            blo, bhi = r["before_lo"], r["before_hi"]
            sb, sa = _status(bv, blo, bhi) if q else None, _status(av, lo, hi)
            gb, ga = (_gap(bv, lo, hi) if q else None), _gap(av, lo, hi)      # direction on one range, so a moved range does not count as progress
            r.update(zones=[{"kind": k, "from": f_, "to": t_} for k, f_, t_ in _zones(lo, hi)],
                     pos_before=_pos(bv, lo, hi), pos_after=_pos(av, lo, hi),      # both on the later plan's range, so they compare
                     status_before=sb, status_after=sa, status_text=STATUS_TEXT[sa],
                     toward=None if gb is None else ("better" if ga < gb - 1e-6 else "worse" if ga > gb + 1e-6 else "same"),
                     fwp_differs=(p.get("color") == "green") != (sa == "in") if p.get("color") in ("green", "red") else False)
        out.append({"group": g, "name": glabel, "rows": rows})
    return out


def _key(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def recommendations(a, b):
    ka = {_key(r["title"]): r for r in a["recommendations"] if r["title"]}
    kb = {_key(r["title"]): r for r in b["recommendations"] if r["title"]}
    return ([kb[k] for k in kb if k not in ka], [kb[k] for k in kb if k in ka], [ka[k] for k in ka if k not in kb])


def holdings(a, b):
    """Asset rows, loans, funds and policies that were added, closed or moved materially."""
    def agg(rows, key, val):
        out = {}
        for r in rows:
            k = key(r)
            out[k] = out.get(k, 0) + (r.get(val) or 0)
        return out
    rows = []
    aa, ab = agg(a["assets"], lambda r: (r["name"], r["class"]), "value"), agg(b["assets"], lambda r: (r["name"], r["class"]), "value")
    for k in sorted(set(aa) | set(ab), key=lambda k: -abs(ab.get(k, 0) - aa.get(k, 0))):
        x, y = aa.get(k), ab.get(k)
        if x is None:
            rows.append(["Asset", f"{k[0]} ({k[1]})", "–", short(y), "New"])
        elif y is None:
            rows.append(["Asset", f"{k[0]} ({k[1]})", short(x), "–", "No longer held"])
        elif _material(x, y):
            rows.append(["Asset", f"{k[0]} ({k[1]})", short(x), short(y), _sign_inr(y - x)])
    la, lb = {l["name"]: l for l in a["liabilities"]}, {l["name"]: l for l in b["liabilities"]}
    for k in sorted(set(la) | set(lb)):
        x, y = la.get(k), lb.get(k)
        if x is None:
            rows.append(["Loan", k, "–", short(y["outstanding"]), f"New, EMI {inr(y['emi'])}"])
        elif y is None:
            rows.append(["Loan", k, short(x["outstanding"]), "–", "Closed"])
        elif _material(x["outstanding"], y["outstanding"]):
            rows.append(["Loan", k, short(x["outstanding"]), short(y["outstanding"]), _sign_inr(y["outstanding"] - x["outstanding"])])
    fa = {(s["name"], s["plan"]): s for s in a["mf"]["schemes"]}
    fb = {(s["name"], s["plan"]): s for s in b["mf"]["schemes"]}
    for k in sorted(set(fb) - set(fa)):
        rows.append(["Mutual fund", f"{k[0]} ({k[1]})", "–", short(fb[k]["value"]), "New"])
    for k in sorted(set(fa) - set(fb)):
        rows.append(["Mutual fund", f"{k[0]} ({k[1]})", short(fa[k]["value"]), "–", "Exited"])
    pa = {p["name"]: p for p in a["insurance"]["policies"]}
    pb = {p["name"]: p for p in b["insurance"]["policies"]}
    for k in sorted(set(pa) | set(pb)):
        x, y = pa.get(k), pb.get(k)
        if x is None:
            rows.append(["Policy", f"{k} ({y['type']})", "–", short(y["cover"]), "New"])
        elif y is None:
            rows.append(["Policy", f"{k} ({x['type']})", short(x["cover"]), "–", "No longer listed"])
        elif x.get("action") != y.get("action"):
            rows.append(["Policy", f"{k} ({y['type']})", x.get("action") or "–", y.get("action") or "–", "Advice changed"])
    return rows


def actions(c, a, b):
    """Agreed action steps between the two plans; when the later plan is the latest, those agreed after it too."""
    ap = c.get("action_plan") or {}
    latest = plans(c)[-1]["date"] == b["date"]
    out = []
    for it in ap.get("items") or []:
        when = it.get("agreed")
        if not when:
            continue
        inside = a["date"] < when <= b["date"]
        after = latest and when > b["date"]
        if inside or after:
            for s in it["steps"]:
                if s.get("heading"):
                    continue               # a row that only introduces the steps below it
                out.append({"agreed": when, "category": it["category"], "text": s["text"], "amount": s.get("amount"), "status": s.get("status"),
                            "updated": s.get("updated"), "window": "between the plans" if inside else "after the later plan"})
    return out


def compare(c, a, b):
    hl, same = headline(a, b)
    prm = parameters(a, b)
    new, kept, dropped = recommendations(a, b)
    acts = actions(c, a, b)
    days = (date.fromisoformat(b["date"]) - date.fromisoformat(a["date"])).days
    flips = [r for g in prm for r in g["rows"] if r["flip"]]
    moved = [r for g in prm for r in g["rows"] if r["range_moved"]]
    return {"a": a, "b": b, "days": days, "headline": hl, "unchanged": same, "parameters": prm, "flips": flips, "ranges_moved": moved,
            "new": new, "kept": kept, "dropped": dropped, "holdings": holdings(a, b), "actions": acts}
