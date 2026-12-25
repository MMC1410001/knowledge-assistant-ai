"""Short FWP: a 5-page review of what changed between two of a customer's Financial Wellness Plans,
in the same design as the full FWP (16:9 pages, League Spartan / Inter / Prata, cream pages).

render() builds the pages as HTML; pdf() prints them with Microsoft Edge or Chrome in headless mode
and keeps the file, so a second request for the same plans and data is served from disk.
Every figure comes from the stored plans and actions.
"""
import base64
import hashlib
import html
import re
import shutil
import subprocess
from datetime import date
from pathlib import Path

from . import config
from . import fwp_diff as FD

ASSETS = Path(__file__).resolve().parents[1] / "fwp_assets"
CACHE = config.DATA_DIR / "reports"
e = html.escape
SECTION_ORDER = ["Emergency Planning", "Expense and Liability Management", "Asset Allocation", "Investment Planning"]


# ---------- formatting, as on the full FWP ----------
def rs(v, d=1):
    """₹ 3.4Cr, ₹ 17.5L, ₹ 56.9K, ₹ 747"""
    if v is None:
        return "–"
    a, s = abs(v), "-" if v < 0 else ""
    if a >= 1e7:
        return f"₹ {s}{a / 1e7:.{d}f}Cr"
    if a >= 1e5:
        return f"₹ {s}{a / 1e5:.{d}f}L"
    if a >= 1e3:
        return f"₹ {s}{a / 1e3:.{d}f}K"
    return f"₹ {s}{round(a):,}"


def rs_full(v):
    s = str(int(round(abs(v))))
    head, tail = s[:-3], s[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    return "₹ " + ("-" if v < 0 else "") + ",".join(([head] if head else []) + parts + [tail]) if len(s) > 3 else "₹ " + ("-" if v < 0 else "") + s


def signed(v, unit="rs"):
    if v == 0:
        return "no change"
    t = rs(abs(v)) if unit == "rs" else f"{abs(v):g}{unit}"
    return ("+ " if v > 0 else "− ") + t


def day(d):
    x = date.fromisoformat(d) if isinstance(d, str) else d
    suf = "th" if 11 <= x.day <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(x.day % 10, "th")
    return f"{x.day}<sup>{suf}</sup> {x:%b}, {x.year}"


def day_plain(d):
    return re.sub(r"</?sup>", "", day(d))


def img(name):
    return "data:image/png;base64," + base64.b64encode((ASSETS / name).read_bytes()).decode()


def clean_text(s):
    s = re.sub(r"[\u2022•]\s*", "", s or "")
    parts = [x.strip() for x in s.splitlines()]                 # one fund per line in the source
    return re.sub(r"\s+", " ", " · ".join(x for x in parts if x)).strip()


# ---------- shared page parts ----------
def page(inner, n, cls="cream", disclaimer=True):
    foot = '<div class="disc">Disclaimer: Numbers may not add up due to rounding.</div>' if disclaimer else ""
    return f'<section class="pg {cls}"><div class="mark"></div>{inner}{foot}<div class="pno">{n}</div></section>'


def title(t, tag=None):
    return f'<div class="hd"><h1>{t}</h1>{f"<div class=tagbox>{tag}</div>" if tag else ""}</div>'


# ---------- page 1: cover ----------
def cover(c, a, b):
    return f'''<section class="pg cover">
  <div class="cv-l">
    <img class="logo" src="{img('logo_white.png')}" alt="acmefinance">
    <div class="cv-t">Financial<br>Wellness Plan</div>
    <div class="cv-s">Review since your last plan</div>
    <div class="cv-n"><div class="bar"></div><div><div class="nm">{e(c["meta"]["name"])}</div><div class="dt">{day(b["date"])}</div>
      <div class="since">Compared with your plan of {day(a["date"])}</div></div></div>
  </div>
  <div class="cv-r"><img src="{img('cover_turtle.png')}" alt=""></div>
</section>'''


# ---------- page 2: since your last plan ----------
def fbs_card(c, a, b, ps):
    pts = [p for p in ps if p.get("fbs") is not None]
    w, h, pad = 300, 70, 14
    lo, hi = min(p["fbs"] for p in pts) - 3, max(p["fbs"] for p in pts) + 3
    xs = [pad + (w - 2 * pad) * i / max(1, len(pts) - 1) for i in range(len(pts))]
    ys = [h - 12 - (h - 26) * (p["fbs"] - lo) / max(1, hi - lo) for p in pts]
    line = " ".join(f"{'M' if i == 0 else 'L'}{x:.1f},{y:.1f}" for i, (x, y) in enumerate(zip(xs, ys)))
    dots = "".join(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{5 if p["date"] in (a["date"], b["date"]) else 3.2}" class="{"on" if p["date"] == b["date"] else "pt"}"/>'
                   f'<text x="{x:.1f}" y="{y - 9:.1f}" text-anchor="middle">{p["fbs"]}</text>' for p, x, y in zip(pts, xs, ys))
    labs = "".join(f'<text x="{x:.1f}" y="{h + 12}" text-anchor="middle" class="d">{date.fromisoformat(p["date"]):%b %y}</text>' for p, x in zip(pts, xs))
    d = b["fbs"] - a["fbs"]
    pos = max(0, min(100, b["fbs"]))
    on = min(4, int(b["fbs"] // 20))              # five bands; the one holding the score is raised
    bands = "".join(f'<span class="b{k}{" on" if k == on else ""}"></span>' for k in range(5))
    return f'''<div class="card fbs">
  <div class="ct">Financial Behaviour Score</div>
  <div class="fbs-row"><div class="big prata">{a["fbs"]}<span class="arr">→</span>{b["fbs"]}</div><span class="pill {'g' if d > 0 else 'r' if d < 0 else 'n'}">{signed(d, '') if d else 'no change'}</span></div>
  <div class="scale">{bands}<i style="left:{pos}%"></i></div>
  <div class="scale-l"><span>0</span><span>100</span></div>
  <div class="ct2">Your score at each plan</div>
  <svg class="spark" viewBox="0 0 {w} {h + 16}"><path d="{line}"/>{dots}{labs}</svg>
</div>'''


def kpi(label, x, y, good_up=True):
    d = y - x
    tone = "n" if d == 0 else ("g" if (d > 0) == good_up else "r")
    pct = f" ({'+' if d > 0 else '−'}{abs(d) / abs(x) * 100:.0f}%)" if x and d else ""
    return f'''<div class="card kpi"><div class="ct">{label}</div><div class="kv">{rs(y)}</div>
  <div class="kb">was {rs(x)}</div><span class="pill {tone}">{signed(d)}{pct}</span></div>'''


def moved_table(r):
    keep = ["Annual expenses (with tax)", "Monthly investments", "Emergency fund", "Next 3 months surplus",
            "Tax payable (opted regime)", "Mutual fund value", "Life cover", "Health cover", "Credit score"]
    rows = [x for x in r["headline"] if x["label"] in keep]
    rows.sort(key=lambda x: keep.index(x["label"]))
    body = ""
    for x in rows:
        cs = x["label"] == "Credit score"
        before, after = (str(x["from"]), str(x["to"])) if cs else (rs(x["from"]), rs(x["to"]))
        ch = signed(x["delta"], "") if cs else signed(x["delta"])
        t = {"good": "g", "bad": "r"}.get(x["tone"], "n")
        body += f'<tr><td>{e(x["label"].replace(" (with tax)", " (incl. tax)").replace(" (opted regime)", ""))}</td><td class="r mute">{before}</td><td class="r"><b>{after}</b></td><td class="r"><span class="pill {t}">{ch}</span></td></tr>'
    if not body:
        body = '<tr><td colspan="4" class="mute">None of these figures moved by 2% and ₹10,000 or more between the two plans.</td></tr>'
    return f'''<div class="card tbl"><div class="ct">What moved since your last plan</div>
  <table><thead><tr><th></th><th class="r">Last plan</th><th class="r">This plan</th><th class="r">Change</th></tr></thead><tbody>{body}</tbody></table></div>'''


def alloc_card(a, b):
    ca, cb = a["asset_classes"], b["asset_classes"]
    # gold moved from Alternative Investments to Commodity: compare the two together, and say so
    names = ["Equity", "Real Estate", "Debt", "Gold and alternatives"]
    def val(m, k):
        if k == "Gold and alternatives":
            return sum(v for kk, v in m.items() if kk not in ("Equity", "Real Estate", "Debt"))
        return m.get(k, 0)
    ta, tb = sum(ca.values()) or 1, sum(cb.values()) or 1
    mx = max(max(val(ca, k), val(cb, k)) for k in names) or 1
    rows = ""
    for k in names:
        x, y = val(ca, k), val(cb, k)
        rows += f'''<div class="al"><div class="al-l">{k}<small>{x / ta * 100:.0f}% → {y / tb * 100:.0f}% of assets</small></div>
  <div class="al-b"><i class="o" style="width:{x / mx * 100:.1f}%"></i><i class="n" style="width:{y / mx * 100:.1f}%"></i></div>
  <div class="al-v">{rs(x)} → <b>{rs(y)}</b></div></div>'''
    return f'''<div class="card alloc"><div class="ct">Where your assets sit</div>
  <div class="lg"><span><i class="o"></i>Last plan</span><span><i class="n"></i>This plan</span></div>{rows}
  <div class="fn">Gold (bonds, ETFs and gold funds) is shown as Commodity from this plan; earlier it was under Alternative Investments. Both are combined here.</div></div>'''


def since_page(c, a, b, r, ps):
    ta, tb = a["totals"], b["totals"]
    top = (fbs_card(c, a, b, ps) + '<div class="kpis">' + kpi("Net Worth", ta["net_worth"], tb["net_worth"]) + kpi("Total Assets", ta["assets"], tb["assets"])
           + kpi("Liabilities", ta["liabilities"], tb["liabilities"], good_up=False) + kpi("Annual Income", ta["income"], tb["income"]) + "</div>")
    inner = title("Since Your Last Plan", f"{day_plain(a['date'])} → {day_plain(b['date'])}") + f'''
<div class="p2">
  <div class="p2-l">{top}</div>
  <div class="p2-r">{moved_table(r)}{alloc_card(a, b)}</div>
</div>'''
    return page(inner, 2)


# ---------- page 3: the 14 parameters ----------
def param_row(x):
    col = {"green": "g", "red": "r"}
    at = lambda v: f"calc(8px + (100% - 16px) * {v / 100})"
    zones = "".join(f'<i class="z {z["kind"]}" style="left:{z["from"]}%;width:{z["to"] - z["from"]}%"></i>' for z in x["zones"])
    has = x["pos_before"] is not None
    same = not has or abs(x["pos_after"] - x["pos_before"]) < 3
    trk = f'<span class="zw">{zones}</span>'
    if not same:
        lo = min(x["pos_before"], x["pos_after"])
        trk += f'<i class="ln {x["toward"]}" style="left:{at(lo)};width:calc((100% - 16px) * {abs(x["pos_after"] - x["pos_before"]) / 100})"></i>'
        trk += f'<i class="mk o {col.get(x["before_color"], "n")}" style="left:{at(x["pos_before"])}"></i>'
    trk += f'<i class="mk f {col.get(x["after_color"], "n")}" style="left:{at(x["pos_after"])}"></i>'
    status = "Within range" if x["after_color"] == "green" else "Outside range"
    flip = x["before_color"] != x["after_color"] and x["before_color"]
    rng = x["range_text"].replace("at least ", "Ideal: at least ").replace(" - ", " – ")
    rng = rng if rng.startswith("Ideal") else "Ideal: " + rng
    note = f'<em>updated from {e(x["before_range_text"].replace("at least ", ""))}</em>' if x["range_moved"] else ""
    return f'''<div class="pr{' flip' if flip else ''}"><div class="pl"><b>{e(x["label"].replace(" (was Passive Income Assets)", ""))}</b><small>{e(rng)}{note}</small></div>
  <div class="pt">{trk}</div>
  <div class="pv"><span class="mute">{e(x["before_text"])}</span> → <b>{e(x["after_text"])}</b></div>
  <div class="ps"><span class="chip {col.get(x["after_color"], "n")}{' solid' if flip else ''}">{('Now ' + status.lower()) if flip else status}</span></div></div>'''


def params_page(a, b, r):
    g = {x["group"]: x for x in r["parameters"]}
    allp = [x for grp in r["parameters"] for x in grp["rows"]]
    in_a = sum(1 for x in allp if x["before_color"] == "green")
    in_b = sum(1 for x in allp if x["after_color"] == "green")
    better = [x for x in allp if x["toward"] == "better"]
    worse = [x for x in allp if x["toward"] == "worse"]
    col = lambda grp: f'<div class="pg-h">{grp["name"]}</div>' + "".join(param_row(x) for x in grp["rows"])
    clean = lambda s: s.replace(" (was Passive Income Assets)", "")
    summ = f'''<div class="psum">
  <div class="sc"><b>{in_a} → {in_b}</b><small>of 14 parameters within the ideal range</small></div>
  <div class="sc sg"><b>{len(better)}</b><small>moved closer to ideal: {e(", ".join(clean(x["label"]) for x in better)) or "none"}</small></div>
  <div class="sc sr"><b>{len(worse)}</b><small>moved further away: {e(", ".join(clean(x["label"]) for x in worse)) or "none"}</small></div>
</div>
<div class="plg"><span><i class="z below"></i>Below ideal</span><span><i class="z in"></i>Ideal range</span><span><i class="z above"></i>Above ideal</span>
  <span><i class="dot o"></i>{day_plain(a["date"])}</span><span><i class="dot f"></i>{day_plain(b["date"])}</span></div>
<div class="pnote">Each bar uses the same scale: below the ideal range, within it, above it. Both values are placed on this plan's ideal range. Ideal ranges are reviewed at every plan as your life stage and income change; {len(r["ranges_moved"])} were updated this time.</div>'''
    inner = title("Your Financial Analysis", "What changed") + f'''
<div class="p3">
  <div class="p3-l card">{col(g["emergency"])}{col(g["expense_liability"])}</div>
  <div class="p3-r"><div class="card">{col(g["asset_allocation"])}</div>{summ}</div>
</div>'''
    return page(inner, 3, disclaimer=False) .replace('<div class="pno">3</div>', '<div class="disc">Disclaimer: Green shows a value within the suggested range for a metric, red a value outside it, as evaluated in each plan.</div><div class="pno">3</div>')


# ---------- page 4: actions and advice ----------
def seen_in(c, title_):
    k = FD._key(title_)
    return [p for p in FD.plans(c) if any(FD._key(x["title"]) == k for x in p["recommendations"])]


def actions_page(c, a, b, r):
    acts = r["actions"]
    done = [x for x in acts if x["status"] == "Completed"]
    tot = sum(x["amount"] or 0 for x in acts)
    rows = ""
    for x in acts:
        m = re.match(r"Sell (.+?)(?: Regular Fund)?\s*-\s*Park (?:the same )?in (.+)$", x["text"])
        what = (f'<b>Sell</b> {e(m.group(1))}<br><span class="mute">into</span> {e(m.group(2))}' if m else e(x["text"]))
        st = "g" if x["status"] == "Completed" else "a"
        rows += f'<tr><td>{what}</td><td class="r">{rs_full(x["amount"]) if x["amount"] else "–"}</td><td class="r"><span class="pill {st}">{e(x["status"] or "–")}</span></td></tr>'
    still = []
    for x in acts:
        m = re.match(r"Sell (.+?)(?: Regular Fund)?\s*-", x["text"])
        if m and any(m.group(1).lower() in s["name"].lower() for s in b["mf"]["schemes"]):
            still.append(m.group(1))
    agreed = acts[0]["agreed"] if acts else None
    pct = len(done) / len(acts) * 100 if acts else 0
    left = f'''<div class="card act">
  <div class="ct">Actions agreed on {day(agreed)}</div>
  <div class="prog"><div class="pb"><i style="width:{max(pct, 1.5):.0f}%"></i></div><div class="pn"><b>{len(done)} of {len(acts)}</b> completed · {rs(tot)} in agreed actions</div></div>
  <table><thead><tr><th>Action</th><th class="r">Amount</th><th class="r">Status</th></tr></thead><tbody>{rows}</tbody></table>
  {f'<div class="fn">These {len(still)} funds were still held on {day_plain(b["date"])}, so the switches are still open. Switching to Direct plans also lowers the commission you pay (about {rs(b["mf"]["annual_commission"])} a year on Regular plans today).</div>' if still else ''}
</div>''' if acts else '<div class="card act"><div class="ct">Actions</div><p class="mute">No actions were recorded between these plans.</p></div>'
    action_titles = {FD._key(x["text"]) for x in acts}
    new = [x for x in r["new"] if FD._key(x["title"]) not in action_titles and not x["title"].lower().startswith("sell following")]
    def item(x, tag=""):
        sug = clean_text(x.get("suggestion"))
        return f'<li><div class="it"><b>{e(clean_text(x["title"]))}</b>{tag}</div>{f"<small>{e(sug[:150])}</small>" if sug else ""}</li>'
    def more(xs, n):                              # lists are capped so the page never overflows
        return f'<li class="mute more">and {len(xs) - n} more in the full plan</li>' if len(xs) > n else ""
    kept = ""
    for x in r["kept"][:5]:
        n_ = len(seen_in(c, x["title"]))
        first_ = seen_in(c, x["title"])[0]["date"]
        kept += item(x, f'<span class="tag">in {n_} plans since {date.fromisoformat(first_):%b %Y}</span>')
    cap_d = 3 if r["kept"] else 6
    right = f'''<div class="card adv">
  <div class="ct">New in this plan</div><ul>{''.join(item(x, '<span class="tag new">New</span>') for x in new[:4]) + more(new, 4) or '<li class="mute">No new recommendations.</li>'}</ul>
  <div class="ct sp">Carried forward from earlier plans</div><ul>{(kept + more(r["kept"], 5)) or '<li class="mute">None.</li>'}</ul>
  {('<div class="ct sp">No longer in the plan</div><ul>' + ''.join(item(x) for x in r["dropped"][:cap_d]) + more(r["dropped"], cap_d) + '</ul>') if r["dropped"] else ''}
  <div class="fn">Recommendations carried forward are worth confirming in the meeting: are they done, still planned, or no longer needed?</div>
</div>'''
    inner = title("Progress on Your Plan") + f'<div class="p4">{left}{right}</div>'
    return page(inner, 4)


# ---------- page 5: next 3 months ----------
def next_page(c, b, r, acts):
    cf = b["cashflow"]
    rows = [("Income", cf["gross_income"]), ("Bonus Income", cf["bonus_income"]), ("Household &amp; Lifestyle Expenses", cf["household_lifestyle"]),
            ("Tax Expenses", cf["tax"]), ("EMIs", cf["emis"]), ("Planned Investments", cf["planned_investments"]), ("Insurance Premium", cf["insurance_premium"])]
    trs = "".join(f'<tr><td>{k}</td><td class="r">{rs(v)}</td></tr>' for k, v in rows if v or k != "Bonus Income")
    trs += f'<tr class="tot"><td>Surplus for the Period</td><td class="r">{rs(cf["surplus"])}</td></tr>'
    open_acts = [x for x in acts if x["status"] != "Completed"]
    act_keys = {FD._key(x["text"]) for x in acts}
    secs = {}
    for x in b["recommendations"]:
        if FD._key(x["title"]) in act_keys or x["title"].lower().startswith("sell following"):
            continue                     # agreed actions are listed once, as pending actions
        secs.setdefault(x["section"], []).append(x)
    blocks = ""
    if open_acts:
        short_ = lambda s: s if len(s) <= 95 else s[:92].rsplit(" ", 1)[0] + "…"
        steps = "".join(f'<small>{e(short_(x["text"]))}{" · " + rs(x["amount"]) if x["amount"] else ""}</small>' for x in open_acts[:3])
        steps += f'<small>and {len(open_acts) - 3} more</small>' if len(open_acts) > 3 else ""
        blocks += (f'<div class="sec"><div class="sh">Pending actions</div><ul><li><b>Complete the {len(open_acts)} pending '
                   f'action{"s" if len(open_acts) != 1 else ""} agreed on {day_plain(open_acts[0]["agreed"])}</b>{steps}</li></ul></div>')
    def li(x):
        sug = clean_text(x.get("suggestion"))
        sug = sug if len(sug) <= 120 else sug[:117].rsplit(" ", 1)[0] + "…"
        return f'<li><b>{e(clean_text(x["title"]))}</b>' + (f'<small>{e(sug)}</small>' if sug else "") + "</li>"
    for s in sorted(secs, key=lambda s: SECTION_ORDER.index(s) if s in SECTION_ORDER else 9):
        xs = secs[s]
        blocks += (f'<div class="sec"><div class="sh">{e(s)}</div><ul>' + "".join(li(x) for x in xs[:3])
                   + (f'<li class="more"><small>and {len(xs) - 3} more in the full plan</small></li>' if len(xs) > 3 else "") + "</ul></div>")
    nc = c.get("next_consultation") or {}
    agenda = "".join(f'<li><b>{e(x["title"])}</b></li>' for x in nc.get("agenda") or [])
    inner = title("Next 3 Months Action Plan") + f'''
<div class="banner"><span class="ic">i</span><span>Consult your <b>Financial Advisor</b> before executing any transactions involving existing financial products for long-term and short-term tax implications</span></div>
<div class="p5">
  <div class="p5-l"><table class="cf"><thead><tr><th>Next 3 Months Cashflows</th><th class="r">Amount</th></tr></thead><tbody>{trs}</tbody></table>
    <div class="card nxt"><div class="ct">Next consultation</div><div class="nd">{day(nc["date"]) if nc.get("date") else "To be scheduled"}</div><ul>{agenda}</ul></div></div>
  <div class="p5-r">{blocks}</div>
</div>
<div class="legal">This review should be read with your full Financial Wellness Plan dated {day_plain(b["date"])} and its disclaimer. Investment in securities market are subject to market risks. Read all the related documents carefully before investing.
Numbers may not add up due to rounding. SEBI RIA Registration No: INA000017523 · BSE Enlistment No: 1936</div>'''
    return page(inner, 5, disclaimer=False)


CSS = """
@page{size:1440px 810px;margin:0}
*{box-sizing:border-box;-webkit-print-color-adjust:exact;print-color-adjust:exact}
html,body{margin:0;padding:0;background:#777}
body{font-family:Inter,system-ui,sans-serif;color:#1c1c1c}
.pg{width:1440px;height:810px;position:relative;overflow:hidden;page-break-after:always;break-after:page;background:#FBF7EC}
.pg:last-child{page-break-after:auto;break-after:auto}
.mark{position:absolute;left:0;top:60px;width:12px;height:64px;background:#000}
.hd{position:absolute;left:92px;right:76px;top:58px;display:flex;align-items:center;justify-content:space-between}
h1{font-family:'League Spartan',sans-serif;font-weight:600;font-size:46px;margin:0;letter-spacing:-.3px;line-height:1.3}
.tagbox{background:#000;color:#fff;font-family:'League Spartan',sans-serif;font-weight:600;font-size:21px;padding:16px 22px 13px}
.pno{position:absolute;right:26px;bottom:18px;font-size:20px;font-family:Arial,sans-serif}
.disc{position:absolute;left:0;right:0;bottom:18px;text-align:center;font-size:11.5px;color:#222}
.prata{font-family:Prata,serif}
.card{background:#fff;border:1px solid #eee9dc;padding:18px 22px}
.ct{font-family:'League Spartan',sans-serif;font-weight:600;font-size:19px;margin-bottom:10px}
.ct2{font-size:12px;color:#777;margin:14px 0 2px}
.mute{color:#777}
.r{text-align:right}
.pill{display:inline-block;font-size:12.5px;font-weight:600;padding:4px 9px;white-space:nowrap}
.pill.g{background:#d4f6e6;color:#0c7a4c}.pill.r{background:#ffe3dc;color:#b8371f}.pill.n{background:#eef0f3;color:#555}.pill.a{background:#ffefc9;color:#8a5a00}
/* cover */
.cover{background:#000;display:flex}
.cv-l{width:850px;position:relative;color:#fff}
.cv-l .logo{position:absolute;left:90px;top:58px;width:76px}
.cv-t{position:absolute;left:94px;top:266px;font-family:'League Spartan',sans-serif;font-weight:600;font-size:78px;line-height:1.66}
.cv-s{position:absolute;left:96px;top:520px;font-family:'League Spartan',sans-serif;font-size:28px;color:#8fb3f0;font-weight:500}
.cv-n{position:absolute;left:0;top:608px;display:flex;gap:80px}
.cv-n .bar{width:16px;height:148px;background:#6699E8}
.nm{font-family:'League Spartan',sans-serif;font-size:50px;font-weight:400;margin-top:12px}
.dt{font-family:'League Spartan',sans-serif;font-size:38px;color:#a9c4f0;font-weight:300;margin-top:6px}
.dt sup,.nd sup{font-size:.55em}
.since{font-size:15px;color:#cfd9ea;margin-top:8px}
.cv-r{flex:1;background:#6699E8;position:relative}
.cv-r img{position:absolute;left:-2px;top:142px;width:560px;filter:brightness(0)}
/* page 2 */
.p2{position:absolute;left:92px;right:76px;top:156px;bottom:56px;display:grid;grid-template-columns:430px 1fr;gap:24px}
.p2-l{display:flex;flex-direction:column;gap:14px}
.fbs .fbs-row{display:flex;align-items:center;gap:16px}
.big{font-size:54px;line-height:1}
.big .arr{font-family:Inter;font-size:30px;color:#999;margin:0 12px;vertical-align:middle}
.scale{position:relative;margin-top:18px;display:flex;gap:3px;height:34px}
.scale span{flex:1}
.scale span:first-child{border-radius:8px 0 0 8px}.scale span:nth-child(5){border-radius:0 8px 8px 0}
.scale .b0{background:linear-gradient(90deg,#ff9277,#ffa25c)}.scale .b1{background:linear-gradient(90deg,#ffa448,#f6bb52)}
.scale .b2{background:linear-gradient(90deg,#f3c45f,#e2d272)}.scale .b3{background:linear-gradient(90deg,#c9d77f,#a9da85)}
.scale .b4{background:linear-gradient(90deg,#8bdc8f,#6dd8a0)}
.scale span.on{transform:scaleY(1.3)}
.scale i{position:absolute;top:-12px;bottom:-12px;width:4px;background:#000;transform:translateX(-50%)}
.scale-l{display:flex;justify-content:space-between;font-size:12px;color:#888;margin-top:4px}
.spark{width:100%;height:92px;overflow:visible}
.spark path{fill:none;stroke:#6699E8;stroke-width:2.5}
.spark circle.pt{fill:#fff;stroke:#6699E8;stroke-width:2}.spark circle.on{fill:#000}
.spark text{font-size:12px;font-weight:600;fill:#333}.spark text.d{font-weight:400;fill:#888;font-size:11px}
.kpis{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.kpi{padding:14px 18px}
.kpi .ct{font-size:15px;margin-bottom:4px;color:#444}
.kv{font-family:'League Spartan',sans-serif;font-weight:600;font-size:30px}
.kb{font-size:12.5px;color:#888;margin:2px 0 8px}
.p2-r{display:grid;grid-template-rows:auto 1fr;gap:14px;min-height:0}
.tbl table,.act table{width:100%;border-collapse:collapse;font-size:13.5px}
.tbl th,.act th{font-weight:600;font-size:12px;color:#666;padding:4px 10px 8px;text-align:left}
.tbl th.r,.act th.r{text-align:right}
.tbl td{padding:5px 10px;border-top:1px solid #f0ece2}
.p2-r .card{padding:14px 22px}.p2-r .ct{margin-bottom:6px}
.tbl tbody tr:nth-child(odd) td{background:#f4f6f9}
.alloc{display:flex;flex-direction:column}
.lg{display:flex;gap:18px;font-size:12px;color:#666;margin:-4px 0 6px}
.lg i{display:inline-block;width:14px;height:8px;margin-right:6px;vertical-align:middle}
.lg i.o,.al-b i.o{background:#d6cdfb}.lg i.n,.al-b i.n{background:#7b61f0}
.al{display:grid;grid-template-columns:250px 1fr 170px;align-items:center;gap:14px;padding:3px 0}
.al-l{font-size:13.5px;font-weight:600}
.al-l small{font-weight:400;color:#888;font-size:11.5px;margin-left:8px}
.al-b{display:flex;flex-direction:column;gap:3px}.al-b i{display:block;height:9px}
.al-v{text-align:right;font-size:13px}
.fn{font-size:11.5px;color:#777;margin-top:auto;padding-top:8px;line-height:1.45}
/* page 3 */
.p3{position:absolute;left:92px;right:76px;top:150px;bottom:48px;display:grid;grid-template-columns:1fr 1fr;gap:22px}
.p3 .card{padding:10px 18px}
.p3-r{display:flex;flex-direction:column;gap:12px}
.pg-h{font-family:'League Spartan',sans-serif;font-weight:600;font-size:13px;letter-spacing:.06em;text-transform:uppercase;color:#666;margin:6px 0 2px;padding-bottom:4px;border-bottom:1px solid #eee}
.pr{display:grid;grid-template-columns:190px 1fr 128px 104px;gap:12px;align-items:center;padding:6px 0;border-bottom:1px solid #f3f0e8;font-size:12.5px}
.pr:last-child{border-bottom:0}
.pl{display:flex;flex-direction:column}.pl b{font-weight:600;font-size:13px}.pl small{color:#888;font-size:10.5px}.pl em{font-style:normal;color:#a66b00;display:block}
.pt{position:relative;height:14px}
.pt .zw{position:absolute;inset:0;border-radius:7px;overflow:hidden}
.pt i.z,.plg i.z{position:absolute;top:0;bottom:0}
i.z.below{background:#ffe1d9}i.z.in{background:#d6f5e6}i.z.above{background:#fff0cc}
.pt .ln{position:absolute;top:50%;height:3px;margin-top:-1.5px;background:#999;z-index:1}
.pt .ln.better{background:#1fa971}.pt .ln.worse{background:#e5533d}
.pt .mk{position:absolute;top:50%;width:13px;height:13px;border-radius:50%;transform:translate(-50%,-50%);z-index:2}
.pt .mk.f{background:#888;box-shadow:0 0 0 2px #fff}.pt .mk.f.g{background:#1fa971}.pt .mk.f.r{background:#e5533d}
.pt .mk.o{background:#fff;border:2px solid #888}.pt .mk.o.g{border-color:#1fa971}.pt .mk.o.r{border-color:#e5533d}
.pv{text-align:right;white-space:nowrap}
.chip{font-size:11px;font-weight:600;padding:3px 8px;white-space:nowrap}
.chip.g{background:#d6f5e6;color:#0c7a4c}.chip.r{background:#ffe1d9;color:#b8371f}
.chip.solid.g{background:#1fa971;color:#fff}.chip.solid.r{background:#e5533d;color:#fff}
.pr.flip .pl b{font-weight:700}
.psum{display:grid;grid-template-columns:1fr 1fr 1fr;gap:10px}
.sc{background:#fff;border:1px solid #eee9dc;padding:12px 14px;display:flex;flex-direction:column;gap:3px}
.sc b{font-family:'League Spartan',sans-serif;font-size:28px;font-weight:600}.sc small{font-size:11.5px;color:#666;line-height:1.35}
.sc.sg b{color:#0c7a4c}.sc.sr b{color:#b8371f}
.plg{display:flex;flex-wrap:wrap;gap:6px 16px;font-size:12px;color:#555}
.plg span{display:inline-flex;align-items:center;gap:6px}
.plg i.z{position:static;display:inline-block;width:18px;height:9px}
.plg i.dot{display:inline-block;width:11px;height:11px;border-radius:50%}.plg i.dot.o{border:2px solid #888}.plg i.dot.f{background:#888}
.pnote{font-size:11.5px;color:#777;line-height:1.45}
/* page 4 */
.p4{position:absolute;left:92px;right:76px;top:156px;bottom:56px;display:grid;grid-template-columns:1fr 1fr;gap:24px}
.prog{display:flex;align-items:center;gap:16px;margin-bottom:14px}
.pb{flex:0 0 220px;height:12px;background:#eee;position:relative}.pb i{position:absolute;left:0;top:0;bottom:0;background:#1fa971}
.pn{font-size:14px}.pn b{font-family:'League Spartan',sans-serif;font-size:22px}
.act td{padding:9px 10px;border-top:1px solid #f0ece2;vertical-align:middle;line-height:1.4}
.act td.r{white-space:nowrap}
.sec li.more::before{display:none}
.adv li.more{border-left-color:transparent;font-size:12px}
.act tbody tr:nth-child(odd) td{background:#f4f6f9}
.act,.adv{display:flex;flex-direction:column}
.adv ul{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:9px}
.adv li{border-left:3px solid #6699E8;padding:2px 0 2px 12px}
.adv .it{display:flex;justify-content:space-between;gap:12px;align-items:flex-start;font-size:13.5px;line-height:1.4}
.adv .it b{font-weight:600}
.adv small{display:block;color:#777;font-size:12px;margin-top:2px}
.tag{flex:none;font-size:11px;font-weight:600;background:#ffefc9;color:#8a5a00;padding:2px 8px;white-space:nowrap}
.tag.new{background:#dcebff;color:#2456a8}
.ct.sp{margin-top:18px}
/* page 5 */
.banner{position:absolute;left:90px;right:74px;top:154px;background:#DCEBFF;padding:22px 30px;font-size:18px;display:flex;align-items:center;gap:22px;line-height:1.45}
.banner .ic{flex:none;width:34px;height:34px;border-radius:50%;background:#6699E8;color:#fff;font-weight:700;display:grid;place-items:center;font-family:Georgia,serif}
.p5{position:absolute;left:90px;right:74px;top:262px;bottom:92px;display:grid;grid-template-columns:392px 1fr;gap:44px}
.p5-l{display:flex;flex-direction:column;gap:14px}
.cf{width:100%;border-collapse:collapse;background:#fff;font-size:15px;border:1px solid #e7e3d8}
.cf th{text-align:left;padding:13px 16px;font-weight:600;border-bottom:1px solid #e7e3d8}
.cf th.r{text-align:right}
.cf td{padding:11px 16px;border-top:1px solid #edf0f4}
.cf tbody tr:nth-child(odd) td{background:#f1f4f8}
.cf tr.tot td{font-weight:700;background:#f1f4f8;border-top:2px solid #d9dde3}
.nxt{padding:14px 18px}.nxt .ct{margin-bottom:2px;font-size:16px;color:#555}
.nd{font-family:'League Spartan',sans-serif;font-weight:600;font-size:30px}
.nxt ul{margin:6px 0 0;padding-left:18px;font-size:13px}.nxt li{margin:2px 0}
.p5-r{display:flex;flex-direction:column;gap:8px}
.sec{border-bottom:1px solid #d8d4c8;padding-bottom:7px}
.sec:last-child{border-bottom:0}
.sh{font-weight:700;font-size:16.5px;margin-bottom:4px}
.sec ul{margin:0;padding:0;list-style:none;display:flex;flex-direction:column;gap:5px}
.sec li{position:relative;padding-left:20px;font-size:13.5px;line-height:1.35}
.sec li::before{content:"";position:absolute;left:2px;top:6px;width:8px;height:8px;background:#1c1c1c}
.sec li b{font-weight:600}
.sec li small{display:block;color:#666;font-size:11.5px;font-weight:400;margin-top:1px}
.legal{position:absolute;left:90px;right:120px;bottom:22px;font-size:11px;color:#555;line-height:1.5}
"""


def plans_for(c, d_from=None, d_to=None):
    """The two plans to compare: the dates given, or the last two. ValueError when there are not two."""
    if len(FD.plans(c)) < 2:
        raise ValueError(f"{c['meta']['name']} has fewer than two plans on record")
    scn = {"for": "fwp_changes", "values": {"from": d_from, "to": d_to}} if d_from and d_to else None
    a, b, _ = FD.pick(c, "", scn)
    return a, b


def file_name(c, b):
    return f"Short FWP - {c['meta']['name']} - {date.fromisoformat(b['date']):%d %b %Y}"


def render(c, a, b):
    """The five pages as one HTML document."""
    r = FD.compare(c, a, b)
    pages = [cover(c, a, b), since_page(c, a, b, r, FD.plans(c)), params_page(a, b, r), actions_page(c, a, b, r), next_page(c, b, r, r["actions"])]
    fonts = "https://fonts.googleapis.com/css2?family=League+Spartan:wght@300;400;500;600;700&family=Inter:wght@400;500;600;700&family=Prata&display=block"
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{e(file_name(c, b))}</title>'
            f'<link rel="stylesheet" href="{fonts}"><style>{CSS}</style></head><body>{"".join(pages)}</body></html>')


def browser():
    """Edge or Chrome, which print the pages to PDF. None when neither is installed."""
    for b in (shutil.which("msedge"), r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
              shutil.which("chrome"), shutil.which("google-chrome"), shutil.which("chromium"), shutil.which("chromium-browser"),
              r"C:\Program Files\Google\Chrome\Application\chrome.exe"):
        if b and Path(b).exists():
            return b
    return None


def pdf(c, a, b):
    """The PDF for these two plans, made once per version of the customer's data."""
    exe = browser()
    if not exe:
        raise RuntimeError("PDF printing needs Microsoft Edge or Chrome on the server")
    CACHE.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(f"{c['meta']['id']}|{a['date']}|{b['date']}|{c.get('_hash')}|{len(CSS)}".encode()).hexdigest()[:16]
    out = CACHE / f"{c['meta']['id']}-{a['date']}-{b['date']}-{key}.pdf"
    if out.exists() and out.stat().st_size:
        return out
    src = out.with_suffix(".html")
    src.write_text(render(c, a, b), encoding="utf-8")
    tmp = out.with_suffix(".part.pdf")
    subprocess.run([exe, "--headless=new", "--disable-gpu", "--no-pdf-header-footer", "--virtual-time-budget=15000",
                    f"--print-to-pdf={tmp}", src.as_uri()], check=True, capture_output=True, timeout=120)
    tmp.replace(out)
    src.unlink(missing_ok=True)
    return out
