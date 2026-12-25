"""The prompt library: 55 prompts (36 from the library, a monthly cash flow view, 6 the workbooks support, 2 India macro research prompts and 10 scenario planning what-ifs). Each handler builds the answer from stored values.

Handlers return code-built blocks (tables, KPIs, bars) plus a fact pack. The model
only writes the lead and the "so what" around them. When the stored data cannot
support a prompt, the handler says so (status blocked or na) and no model call is made.
"""
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import analysis as an
from . import fwp_diff as FD
from . import short_fwp as SF
from .analysis import first, n, tone, UNRELIABLE
from .blocks import kpis, table, bars, lst, note, delta, params, timeline, pick_form, document
from .fmt import inr, short, pct, rng
from .store import store

META = json.loads((Path(__file__).parent / "prompt_meta.json").read_text(encoding="utf-8"))


@dataclass
class Answer:
    status: str = "ready"          # ready | partial | blocked | na
    blocks: list = field(default_factory=list)
    facts: dict = field(default_factory=dict)
    lead: str = ""                 # code-written fallback lead
    sowhat: str = ""               # code-written fallback so-what
    ask: str = ""                  # what the model should write
    reason: str = ""               # why blocked or n/a
    gaps: list = field(default_factory=list)
    alts: list = field(default_factory=list)
    mode: str = "answer"           # answer | draft
    areas: list = field(default_factory=list)   # data areas, used to attach data-check flags
    cacheable: bool = True
    scenario: dict = None          # scenario planning: chat state (inputs given, pending form)
    paras: int = 2                 # paragraphs the model writes (3 when a Money Sign fit note ends the answer)


HANDLERS = {}


def h(pid):
    def deco(fn):
        HANDLERS[pid] = fn
        return fn
    return deco


def dt(s):
    d = datetime.fromisoformat(s)
    return f"{d.day} {d.strftime('%b %Y')}"


def fill(s, c):
    if not s:
        return s
    if c:
        name, fn = c["meta"]["name"], first(c)
        return s.replace("{name}", name).replace("{first}", fn).replace("{First}", fn)
    return s.replace("{name}", "the customer").replace("{first}", "the customer").replace("{First}", "The customer")


def poss(fn):
    return fn + "'s"


def next_meeting(c):
    """'5 Dec 2026: Building an emergency fund; ...' with whatever is stored."""
    nc = c.get("next_consultation") or {}
    titles = "; ".join(a["title"] for a in nc.get("agenda") or [])
    when = dt(nc["date"]) if nc.get("date") else "Date not stored"
    return f"{when}: {titles}" if titles else f"{when}; no agenda stored"


# ======================================================================
# ASSESS
# ======================================================================
@h("fbs")
def fbs(c, ctx):
    f, fn = c["fbs"], first(c)
    ref = store.reference.get("fbs") or {}
    band = an.fbs_band(c, store.reference)
    gs = an.group_scores(c)
    rows = [[label, f"{w}%", n(ts), n(wa), n(round(ts * w / 100, 1))] for label, g, w, ts, wa in gs]
    low = sorted(an.ratios(c), key=lambda r: (r["score"], r["gi"]))[:5]
    wk = an.weakest_group(c)
    band_text = f"{band['label']} ({band['min']} to {band['max']})" if band else f["band"] + " band"
    blocks = [kpis([("Financial Behaviour Score", n(f["score"]), band["label"] if band else f["band"] + " band"),
                    ("Money Sign", c["meta"]["money_sign"], ""),
                    ("Calculated", dt(f["calculated_on"]), "")])]
    if ref.get("bands"):
        blocks.append(table("How to read the score", ["Band", "Score range", f"{fn}"],
                            [[b["label"], f"{b['min']} to {b['max']}", f"{n(f['score'])}  ← here" if band and b["label"] == band["label"] else ""] for b in ref["bands"]],
                            f"The workbook labels {fn}'s band \"{f['band']}\". The labels above are acmefinance's wording for the same score."))
    blocks += [
        table("Score groups", ["Group", "Weight", "Trends page", "Workbook average", "Weighted points"], rows,
              "Weighted points are the Trends score times the weight. They add up to the FBS."),
        bars("Lowest ratio scores (out of 100)",
             [(r["metric"] + ("  (ideal value unreliable)" if r["suspect"] in UNRELIABLE else ""), r["score"], 100,
               f"{n(r['score'])} / 100", tone(r["score"])) for r in low]),
    ]
    if ref.get("themes"):
        blocks.append(lst("What moves the FBS", [f"{t['name']}: {t['text']}" for t in ref["themes"]],
                          "These five themes are from the customer-facing FBS page. The workbook scores three groups (above); the assistant does not map one to the other."))
        blocks.append(note("info", "How to improve it", " ".join(ref["how_to_improve"])))
    facts = {"fbs": f["score"], "workbook_band": f["band"], "workbook_bands": f["bands"],
             "band_label": band["label"] if band else None, "band_range": [band["min"], band["max"]] if band else None,
             "bands": ref.get("bands"), "what_the_fbs_is": ref.get("what_it_is"),
             "themes_on_the_customer_page": ref.get("themes"), "how_to_improve": ref.get("how_to_improve"),
             "groups": [{"name": l, "weight_pct": w, "trends_score": ts, "workbook_average": wa,
                         "weighted_points": round(ts * w / 100, 1)} for l, g, w, ts, wa in gs],
             "lowest_ratios": [{"metric": r["metric"], "score": r["score"], "ideal_unreliable": r["suspect"] in UNRELIABLE} for r in low],
             "weakest_group": {"name": wk[0], "score": wk[3]}, "score_history": f["trend"]}
    return Answer(blocks=blocks, facts=facts, areas=["fbs", "scoring"],
                  lead=f"{poss(fn)} Financial Behaviour Score is {n(f['score'])}, which is {band_text}.",
                  sowhat=f"The weakest group is {wk[0]} at {n(wk[3])}. The lowest single ratios are {low[0]['metric']} ({n(low[0]['score'])}) and {low[1]['metric']} ({n(low[1]['score'])}). The score moves when the customer acts on the advisor's specific recommendations.",
                  ask="Lead: state the FBS and what it means using the band label and range from the facts (for example 'Financially Coping, 51 to 75'). So what: name the weakest group and the lowest ratios, and say the score only moves when the customer acts on the advisor's specific recommendations. Use the band label from the facts, not the workbook band, and do not call the workbook band by another name. Do not explain how scores are calculated and do not map the five customer-page themes onto the three groups.",
                  alts=["moneysign", "top3", "sayit"])


@h("moneysign")
def moneysign(c, ctx):
    fn = first(c)
    ms = c["meta"]["money_sign"]
    r = an.money_sign_ref(c, store.reference)
    bg = store.reference.get("money_sign") or {}
    band = an.fbs_band(c, store.reference)
    blabel = band["label"] if band else c["fbs"]["band"] + " band"
    if not r:
        blocks = [kpis([("Money Sign", ms, ""), ("FBS", n(c["fbs"]["score"]), blabel)]),
                  note("gap", "Not stored", f"There is no description for the {ms} Money Sign in the reference text, so its traits are not described.")]
        return Answer(status="partial", blocks=blocks, areas=[], facts={"money_sign": ms, "fbs": c["fbs"]["score"], "band": blabel},
                      gaps=[f"The meaning text for {ms} is not stored"],
                      lead=f"{poss(fn)} Money Sign is {ms}.", sowhat="The description of this sign is not stored, so I cannot explain what it means yet.",
                      ask="Lead: state the Money Sign. So what: say plainly that the meaning of the sign is not stored. Do not invent any traits.",
                      alts=["fbs", "top3", "sayit"])
    name, traits, desc, biases = r["name"], r.get("traits") or [], r.get("description") or "", r.get("biases") or []
    blocks = [kpis([("Money Sign", name, " · ".join(traits)), ("FBS", n(c["fbs"]["score"]), blabel)]),
              note("info", f"{name}: {' and '.join(t.lower() for t in traits)}", desc)]
    if biases:
        blocks.append(table(f"Behavioural biases linked to {name}", ["Bias", "What it means"], [[b["name"], b["text"]] for b in biases],
                            "Wording from acmefinance. These are tendencies linked to the Money Sign, not findings from the customer's numbers."))
    if bg.get("how_it_helps"):
        blocks.append(table("How knowing the Money Sign helps", ["", "What it does"], [[h["name"], h["text"]] for h in bg["how_it_helps"]], bg.get("how_it_helps_intro", "")))
    if bg.get("ocean"):
        blocks.append(table("How MoneySign® is assessed: the OCEAN traits", ["Trait", "What it reflects", "With money"],
                            [[f"{o['letter']} · {o['name']}", o.get("trait") or "Not supplied", o.get("money") or "Not supplied"] for o in bg["ocean"]],
                            bg.get("how_assessed", "")))
    if bg.get("what_it_is"):
        blocks.append(note("info", "What MoneySign® is", bg["what_it_is"] + (" It " + "; ".join(x[0].lower() + x[1:] for x in bg.get("what_it_does", [])) + "." if bg.get("what_it_does") else "")))
    blocks.append(note("info", "Using it in the conversation", f"Use the traits to shape how you present options to {fn}: they describe tendencies to look out for, not facts about {fn}'s data."))
    facts = {"money_sign": name, "traits": traits, "description": desc, "behavioural_biases": biases or "not supplied for this sign",
             "what_money_sign_is": bg.get("what_it_is"), "how_it_helps": bg.get("how_it_helps"), "fbs": c["fbs"]["score"], "fbs_band": blabel}
    lead = f"{poss(fn)} Money Sign is {name}: {' and '.join(t.lower() for t in traits)}. {desc}"
    if biases:
        names = [b["name"] for b in biases]
        sw = "It is linked to " + ", ".join(names[:-1]) + " and " + names[-1] + ". These are tendencies to watch for in the conversation, not findings from the numbers."
    else:
        sw = "Use these traits to frame options for " + fn + "; they are tendencies to watch for, not findings from the numbers."
    return Answer(blocks=blocks, facts=facts, areas=[], lead=lead, sowhat=sw,
                  ask=("Lead: the Money Sign and its two traits, with the one-line description, using only the wording in the facts. "
                       "So what: how the RIA can use these tendencies (and the linked biases, if listed) when presenting options. "
                       "Say these are tendencies linked to the sign, not findings from the customer's data. Do not add traits beyond the facts."),
                  alts=["fbs", "top3", "sayit"])


@h("dataq")
def dataq(c, ctx):
    fn = first(c)
    ch = an.checks(c)
    to_check = [x for x in ch if x[1] == "Check"]
    flags = c["flags"]
    blocks = [
        kpis([("Checks run", str(len(ch)), "in code on stored values"),
              ("To review", str(len(to_check)), ""),
              ("Data flags", str(len(flags)), "from extraction")]),
        table("Checks on the stored data", ["Check", "Result", "Detail"], [[a, b, d] for a, b, d in ch]),
        lst("Flags from the extraction", [f["text"] for f in flags]),
    ]
    facts = {"checks_run": len(ch), "to_review": len(to_check),
             "failed_checks": [{"check": a, "detail": d} for a, b, d in to_check],
             "flags": [f["text"] for f in flags]}
    return Answer(blocks=blocks, facts=facts, areas=[],
                  lead=f"{len(to_check)} of {len(ch)} checks on {poss(fn)} data need a look before you advise.",
                  sowhat="; ".join(a for a, b, d in to_check[:3]) + "." if to_check else "Everything checked matches.",
                  ask="Lead: how many checks need review. So what: the two or three most important problems to fix before advising, using only the failed checks and flags.",
                  alts=["top3", "brief", "cashflow"], cacheable=True)


@h("sayit")
def sayit(c, ctx):
    f, fn = c["fbs"], first(c)
    wk = an.weakest_group(c)
    band = an.fbs_band(c, store.reference)
    blabel = band["label"] if band else f["band"] + " band"
    blocks = [kpis([("FBS", n(f["score"]), blabel), ("Weakest group", wk[0], n(wk[3]))]),
              note("info", "For the customer", "The draft below is plain wording for the customer. It uses the same data as the FBS answer and no scoring logic.")]
    facts = {"customer_first_name": fn, "fbs": f["score"], "band": blabel, "band_range": [band["min"], band["max"]] if band else None,
             "groups": [{"name": l, "score": ts} for l, g, w, ts, wa in an.group_scores(c)],
             "weakest_group": {"name": wk[0], "score": wk[3]}}
    text = (f"{fn}, your Financial Behaviour Score is {n(f['score'])}, which means you are {blabel.lower()}. "
            f"It looks at three things: how you manage expenses and loans, how your money is spread across assets, and your safety net for emergencies. "
            f"Your safety net, {wk[0]}, is the area with the most room to improve at {n(wk[3])}.")
    return Answer(mode="draft", blocks=blocks, facts=facts, lead=text, areas=["fbs"],
                  ask="Write 3 to 5 short sentences addressed to the customer by first name, in plain words with no jargon: what the score is, which band it is in, what the three groups are, and which group has most room to improve. Do not explain how scores are calculated.",
                  alts=["fbs", "followup", "holistic"])


@h("brief")
def brief(c, ctx):
    fn = first(c)
    f, em, lf, hl, tx = c["fbs"], an.emergency(c), an.life(c), an.health(c), an.tax(c)
    cf = c["cashflow"]
    flags = len(c["flags"])
    liab = c["liabilities"]
    rows = [
        ["Profile", f"{', '.join(c['profile']['tags'])}; {c['profile']['dependents']} dependents; Money Sign {c['meta']['money_sign']}"],
        ["FBS", f"{n(f['score'])} ({f['band']} band)"],
        ["Net worth", f"{short(c['net_worth']['net'])} (assets {short(c['net_worth']['assets'])}, liabilities {short(c['net_worth']['liabilities'])})"],
        ["Emergency fund", f"{inr(em['actual'])} against an ideal of {inr(em['ideal'])}"],
        ["Insurance", f"Life {short(lf['existing'])} (ideal {short(lf['ideal'])}); health {short(hl['existing'])} (ideal {short(hl['ideal'])})"],
        ["Loans", f"{inr(liab['total_outstanding'])} outstanding, EMI {inr(liab['total_emi'])}" if liab["items"] else "No liabilities"],
        ["Tax", (f"On the {tx['opted']} regime; workbook recommends the {tx['recommended']} regime" if tx['recommended'] else f"On the {tx['opted']} regime; the workbook's recommendation is not stored") if tx else "Tax section not stored"],
        ["Cash flow", f"Surplus {inr(cf['surplus'])} over {cf['period']}"],
        ["Will and nominees", "; ".join(an.estate_gaps(c)) or "In place"],
        ["Next meeting", next_meeting(c)],
        ["Data", f"{flags} data flags to review"],
    ]
    blocks = [table("One-page brief", ["Area", "What the data shows"], rows)]
    wk = an.weakest_group(c)
    facts = {"rows": {a: b for a, b in rows}, "weakest_group": {"name": wk[0], "score": wk[3]}}
    return Answer(blocks=blocks, facts=facts, areas=["fbs", "estate"],
                  lead=f"{fn} is in the {f['band']} band with an FBS of {n(f['score'])} and a net worth of {short(c['net_worth']['net'])}.",
                  sowhat=f"{wk[0]} is the weakest group at {n(wk[3])}, and {len(an.top_gaps(c))} cover or estate gaps stand out.",
                  ask="Lead: who the customer is, FBS and net worth. So what: what stands out across the rows (weakest area, cover gaps, estate gaps, data flags).",
                  alts=["top3", "dataq", "networth"])


@h("top3")
def top3(c, ctx):
    fn = first(c)
    rk = an.ranked(c)[:3]
    ex = an.excluded(c)
    rows = [[str(i + 1), r["metric"], r["glabel"], n(r["score"]), an.why(r)] for i, r in enumerate(rk)]
    blocks = [table("Raise these first", ["#", "Topic", "Group", "Score", "Actual vs ideal"], rows,
                    "Ranked by lowest ratio score. Ratios whose ideal value is ₹0 or a test adjustment are left out of the ranking."),
              lst("Other gaps", an.top_gaps(c)),
              note("info", "Next meeting agenda", next_meeting(c))]
    if ex:
        blocks.append(note("flag", "Not ranked", "; ".join(r["metric"] for r in ex) + ": the ideal value is unreliable, so these were not ranked."))
    facts = {"top3": [{"rank": i + 1, "topic": r["metric"], "group": r["glabel"], "score": r["score"], "actual": r["actual"], "ideal": r["ideal"], "range": r["range"]} for i, r in enumerate(rk)],
             "other_gaps": an.top_gaps(c), "not_ranked": [r["metric"] for r in ex],
             "next_agenda": [a["title"] for a in (c["next_consultation"].get("agenda") or [])],
             "next_meeting_date": dt(c["next_consultation"]["date"]) if c["next_consultation"].get("date") else "not stored"}
    return Answer(blocks=blocks, facts=facts, areas=["scoring"],
                  lead=f"For {fn}, open with {rk[0]['metric']}, {rk[1]['metric']} and {rk[2]['metric']}.",
                  sowhat=f"They have the lowest ratio scores ({n(rk[0]['score'])}, {n(rk[1]['score'])} and {n(rk[2]['score'])}).",
                  ask="Lead: the three topics to open with, in order. So what: why each is first, using the scores and the actual vs ideal values.",
                  alts=["emergency", "life", "taxregime"])


@h("fbs_value")
def fbs_value(c, ctx):
    fn, f = first(c), c["fbs"]
    hs = an.fbs_history(c)
    b, now = hs["before"], f["score"]
    d = now - b["score"]
    sign = lambda x: f"+{n(x)}" if x > 0 else (f"−{n(-x)}" if x < 0 else "0")
    grows, gfx = [], []
    for g, label in an.GROUPS:
        w, g0, g1 = f["weights"][g], b["groups"][g], f["groups"][g]["trends_score"]
        pts = round(w * (g1 - g0) / 100, 1)
        grows.append([label, f"{w}%", n(g0), n(g1), sign(round(g1 - g0, 1)), sign(pts)])
        gfx.append({"group": label, "weight_pct": w, "before": g0, "now": g1, "fbs_points": pts})
    moves = []
    for g, label in an.GROUPS:
        before = {m["metric"]: m["score"] for m in b["metrics"].get(g, [])}
        for x in c["scoring"][g]["items"]:
            if x.get("score") is None or x["metric"] not in before:
                continue
            ch = x["score"] - before[x["metric"]]
            moves.append({"parameter": x["metric"], "group": label, "before": before[x["metric"]], "now": x["score"], "change": ch,
                          "weighted": round(ch * f["weights"][g] / 100 / max(1, len(c["scoring"][g]["items"])), 2)})
    moves.sort(key=lambda m: -abs(m["weighted"]))
    top = [m for m in moves if m["change"]][:6]
    gfx.sort(key=lambda x: -abs(x["fbs_points"]))
    up = d >= 0
    blocks = [kpis([(f"FBS before ({b['quarter']})", n(b["score"]), an.band_of(b["score"])), (f"FBS now ({hs['now_quarter']})", n(now), an.band_of(now)),
                    ("Change", sign(d) + " pts", "since advisory began"), ("Biggest driver", gfx[0]["group"], f"{sign(gfx[0]['fbs_points'])} FBS pts")]),
              table("What moved the score", ["Group", "Weight", "Before", "Now", "Change", "FBS points"], grows,
                    "FBS points = weight × change in the group score ÷ 100. They add up to the change in the FBS (small differences are rounding)."),
              table("Parameters that moved the most", ["Parameter", "Group", "Before", "Now", "Change"],
                    [[m["parameter"], m["group"], n(m["before"]), n(m["now"]), sign(m["change"])] for m in top] or [["No parameter changed", "", "", "", ""]],
                    "Scores out of 100. Ordered by the effect on the FBS.")]
    if hs.get("illustrative"):
        blocks.append(note("flag", "Illustrative history", hs["note"]))
    facts = {"fbs_before": b["score"], "before_quarter": b["quarter"], "fbs_now": now, "now_quarter": hs["now_quarter"], "change_pts": d,
             "band_before": an.band_of(b["score"]), "band_now": an.band_of(now), "groups_by_effect": gfx, "parameters_that_moved_most": top}
    g0 = gfx[0]
    lead = f"{poss(fn)} FBS {'rose' if d > 0 else 'fell' if d < 0 else 'stayed'} from {n(b['score'])} to {n(now)} ({sign(d)} points) " + \
        (f"since advisory began ({hs['now_quarter']})." if b["quarter"] == "Before advisory" else f"between {b['quarter']} and {hs['now_quarter']}.")
    sow = (f"{g0['group']} moved it most ({sign(g0['fbs_points'])} FBS points)" + (f", led by {top[0]['parameter']} ({sign(top[0]['change'])})" if top else "") + ".")
    return Answer(blocks=blocks, facts=facts, areas=["fbs"], lead=lead, sowhat=sow,
                  ask=("Bullet 1: the FBS before and now, and the change in points. Bullet 2: the group that moved the score most, with its FBS points. "
                       "Bullet 3: the two or three parameters that moved most, with their change. Bullet 4: what the RIA can say to the customer about the value of the advice"
                       + (" so far." if up else ", and which parameter to work on first to recover.") + " Use only the fact pack."),
                  alts=["fbs", "top3", "brief"])


@h("changed")
def changed(c, ctx):
    fn, t = first(c), c["fbs"]["trend"]
    if len(FD.plans(c)) >= 2:                  # plans on record: compare the last two in full
        return fwp_changes(c, ctx)
    if len(t["quarters"]) < 2:
        return Answer(status="blocked", areas=["fbs"],
                      reason="Only one quarter of FBS history is stored and there is no earlier snapshot of any other value, so there is nothing to compare.",
                      gaps=["A previous meeting snapshot", "FBS history over more quarters"], alts=["fbs", "top3", "brief"])
    blocks = [kpis([("Best", n(t["best"]), "earlier quarter"), ("Latest", n(t["latest"]), t["quarters"][-1]), ("Change", n(t["latest"] - t["best"]), "latest minus best")]),
              note("gap", "Only the score has history", "Other values (cover, tax, net worth) have no earlier snapshot, so only the FBS can be compared.")]
    return Answer(status="partial", blocks=blocks, areas=["fbs"],
                  facts={"fbs_best": t["best"], "fbs_latest": t["latest"], "fbs_lowest": t["lowest"], "quarters": t["quarters"],
                         "change_from_best": t["latest"] - t["best"], "page_says_vs_last_quarter": t["page_says_vs_last_quarter"]},
                  gaps=["Earlier snapshots of other values"],
                  lead=f"{poss(fn)} FBS fell from a best of {n(t['best'])} to {n(t['latest'])}.",
                  sowhat="Only the score has history; nothing else can be compared with the last meeting.",
                  ask="Lead: how the FBS moved (best vs latest). So what: say that only the score has history and the page's own +0 label disagrees with best 67 vs latest 51, so the quarter detail needs checking.",
                  alts=["fbs", "top3", "brief"])


def _plan_timeline(c, on=()):
    items = [{"date": p["date"], "label": FD.label(p["date"]), "sub": (f"C{p['cycle']} · " if p.get("cycle") else "") + f"FBS {n(p['fbs'])}",
              "kind": "plan", "on": p["date"] in on} for p in FD.plans(c)]
    items += [{"date": m["date"], "label": FD.label(m["date"]), "sub": f"{m['actions']} action{'s' if m['actions'] != 1 else ''} agreed", "kind": "meeting", "on": False}
              for m in c.get("meeting_history") or [] if m.get("date")]
    nd = (c.get("next_consultation") or {}).get("date")
    if nd:
        items.append({"date": nd, "label": FD.label(nd), "sub": "Next meeting", "kind": "next", "on": False})
    return sorted(items, key=lambda x: (x["date"], x["kind"]))


def _date_form(c, a=None, b=None, title="Compare two plan dates"):
    ps = FD.plans(c)
    opts = [(p["date"], FD.label(p["date"]) + (f" (C{p['cycle']})" if p.get("cycle") else "")) for p in ps]
    return pick_form("fwp_changes", title, "Compare", [("from", "Earlier plan", opts, (a or ps[-2])["date"]), ("to", "Later plan", opts, (b or ps[-1])["date"])],
                     "Pick any two dates. The comparison always reads from the earlier to the later plan.")


@h("fwp_changes")
def fwp_changes(c, ctx):
    fn = first(c)
    got = FD.pick(c, ctx.get("text", ""), ctx.get("scn"))
    if not got:
        k = len(FD.plans(c))
        return Answer(status="blocked", areas=["fbs"],
                      reason=f"{'Only one financial wellness plan is' if k == 1 else 'No financial wellness plan history is'} stored for {fn}, so there are no two plans to compare.",
                      gaps=["At least two FWP snapshots for this customer"], alts=["fbs_value", "brief", "top3"])
    a, b, how = got
    r = FD.compare(c, a, b)
    la, lb = FD.label(a["date"]), FD.label(b["date"])
    fa, fb = a["fbs"], b["fbs"]
    sg = lambda x: f"+{n(x)}" if x > 0 else (f"−{n(-x)}" if x < 0 else "no change")
    nw_a, nw_b = a["totals"]["net_worth"], b["totals"]["net_worth"]
    acts = r["actions"]
    done = [x for x in acts if x["status"] == "Completed"]
    cyc = lambda p: f"C{p['cycle']}" if p.get("cycle") else "no cycle"
    k = [("Plans compared", f"{la} → {lb}", f"{cyc(a)} → {cyc(b)}, {r['days']} days apart"),
         ("FBS", f"{n(fa)} → {n(fb)}", f"{sg(fb - fa)} pts · {an.band_of(fb)} band"),
         ("Net worth", f"{short(nw_a)} → {short(nw_b)}", FD._sign_inr(nw_b - nw_a))]
    k.append(("Agreed actions done", f"{len(done)} of {len(acts)}", "from the actions table") if acts else
             ("Parameters that changed colour", str(len(r["flips"])), "of 14"))
    blocks = [kpis(k), timeline("Plans and meetings", _plan_timeline(c, (a["date"], b["date"])),
                                "Highlighted: the two plans compared. Plan dates are when each FWP was generated; action meetings are when actions were agreed.")]
    unchanged = ", ".join(r["unchanged"]) if r["unchanged"] else "none"
    blocks.append(delta("What moved in the numbers", la, lb, r["headline"],
                        f"Listed when the change is at least 2% and ₹10,000. Little or no change: {unchanged}.") if r["headline"] else
                  note("info", "What moved in the numbers", f"No headline figure moved by 2% and ₹10,000 or more between {la} and {lb}."))
    pg = [{"name": g["name"], "rows": [{k_: x[k_] for k_ in ("label", "unit", "before_text", "after_text", "range_text", "before_range_text", "range_moved", "change",
                                                          "zones", "pos_before", "pos_after", "status_before", "status_after", "status_text", "toward", "fwp_differs")}
                                       for x in g["rows"]]} for g in r["parameters"]]
    allp = [x for g in r["parameters"] for x in g["rows"]]
    in_b = sum(1 for x in allp if x["status_before"] == "in")
    in_a = sum(1 for x in allp if x["status_after"] == "in")
    better, worse = sum(1 for x in allp if x["toward"] == "better"), sum(1 for x in allp if x["toward"] == "worse")
    blocks.append(params("The 14 FBS parameters against their ideal range", la, lb, pg,
                         [("In the ideal range", f"{in_b} → {in_a} of {len(allp)}", "good" if in_a > in_b else "bad" if in_a < in_b else "neutral"),
                          ("Moved closer to ideal", str(better), "good" if better else "neutral"), ("Moved further away", str(worse), "bad" if worse else "neutral"),
                          ("Ideal range changed", str(len(r["ranges_moved"])), "warn" if r["ranges_moved"] else "neutral")],
                         "Every row uses the same scale: below the ideal range, inside it, above it. The arrow runs from the earlier plan to the later plan, both placed on the later plan's range. "
                         "Status is worked out from each value and its range; where the FWP's own colour differs, the row says so."))
    if r["ranges_moved"]:
        blocks.append(note("flag", "The ideal range itself changed",
                           "; ".join(f"{x['label']}: {x['before_range_text']} → {x['range_text']}" for x in r["ranges_moved"][:6])
                           + f". A colour change in these rows can come from the new range, not from anything {fn} did."))
    if r["holdings"]:
        blocks.append(table("Holdings, loans, funds and policies that changed", ["Type", "Item", la, lb, "Change"], r["holdings"][:20],
                            "Asset and loan rows are listed when they moved by at least 2% and ₹10,000."))
    cut = lambda s: s if len(s) <= 180 else s[:177].rstrip() + "…"
    if r["new"] or r["kept"] or r["dropped"]:
        blocks.append(lst(f"New advice in the {lb} plan", [cut(f"{x['section']}: {x['title']}") for x in r["new"]]))
        if r["kept"]:
            blocks.append(lst("Advice repeated from the earlier plan", [cut(f"{x['section']}: {x['title']}") for x in r["kept"]],
                              "The same advice appears in both plans. Check with the customer whether it was done."))
        if r["dropped"]:
            blocks.append(lst(f"Advice in the {la} plan that is no longer listed", [cut(f"{x['section']}: {x['title']}") for x in r["dropped"]]))
    if acts:
        blocks.append(table("Agreed actions", ["Agreed on", "Area", "Step", "Amount", "Status"],
                            [[FD.label(x["agreed"]), x["category"], cut(x["text"]), inr(x["amount"]) if x["amount"] else "–", x["status"] or "–"] for x in acts],
                            "From the actions table. " + ("Actions agreed after the later plan are included because it is the latest plan." if any(x["window"] != "between the plans" for x in acts) else "")))
    blocks.append(_date_form(c, a, b, "Compare other plan dates"))
    blocks.append(document("Short FWP", SF.file_name(c, b) + ".pdf", f"5 pages · {la} → {lb} · same design as the full plan",
                           f"/api/short-fwp/{c['meta']['id']}?from={a['date']}&to={b['date']}", SF.browser() is not None))
    facts = {"earlier_plan": la, "later_plan": lb, "days_apart": r["days"], "cycles": [a.get("cycle"), b.get("cycle")], "chosen_how": how,
             "fbs_before": fa, "fbs_after": fb, "fbs_change": fb - fa, "band_before": an.band_of(fa), "band_after": an.band_of(fb),
             "headline_changes": [{k_: x[k_] for k_ in ("label", "before", "after", "change")} for x in r["headline"]], "little_or_no_change": r["unchanged"],
             "parameters_changed_colour": [{"parameter": x["label"], "before": x["before_text"], "after": x["after_text"], "colour_before": x["before_color"], "colour_after": x["after_color"]} for x in r["flips"]],
             "parameters": [{"parameter": x["label"], "before": x["before_text"], "after": x["after_text"], "ideal": x["range_text"], "colour": x["after_color"]} for g in r["parameters"] for x in g["rows"]],
             "ideal_ranges_changed": [{"parameter": x["label"], "before": x["before_range_text"], "after": x["range_text"]} for x in r["ranges_moved"]],
             "holdings_changed": [{"type": x[0], "item": x[1], "before": x[2], "after": x[3], "change": x[4]} for x in r["holdings"][:20]],
             "new_advice": [cut(x["title"]) for x in r["new"]], "repeated_advice": [cut(x["title"]) for x in r["kept"]], "dropped_advice": [cut(x["title"]) for x in r["dropped"]],
             "agreed_actions": [{"agreed": x["agreed"], "step": cut(x["text"]), "amount": x["amount"], "status": x["status"]} for x in acts],
             "actions_completed": len(done), "actions_total": len(acts),
             "action_tracking": "agreed actions are stored" if acts else "no agreed actions are stored for this period, so completion cannot be shown"}
    big = sorted(r["headline"], key=lambda x: -abs(x["delta"]))[:2]
    pts = "no change" if fb == fa else f"{sg(fb - fa)} point{'s' if abs(fb - fa) != 1 else ''}"
    lead = (f"Between the {la} and {lb} plans, {poss(fn)} FBS went from {n(fa)} to {n(fb)} ({pts})"
            + (", and " + " and ".join(f"{x['label'].lower()} moved from {x['before']} to {x['after']}" for x in big) if big else "") + ".")
    sw = []
    if r["flips"]:
        sw.append(f"{len(r['flips'])} parameter{'s' if len(r['flips']) != 1 else ''} changed colour: " + ", ".join(f"{x['label']} ({x['before_color']} to {x['after_color']})" for x in r["flips"][:4]) + ".")
    if r["kept"]:
        sw.append(f"{len(r['kept'])} piece{'s' if len(r['kept']) != 1 else ''} of advice repeat from the earlier plan.")
    if acts:
        sw.append(f"{len(done)} of {len(acts)} agreed action steps are completed.")
    return Answer(blocks=blocks, facts=facts, areas=["fbs", "actions"], lead=lead, sowhat=" ".join(sw) or "Little changed between the two plans.",
                  ask=("Bullet 1: the two plan dates and how the FBS moved. Bullet 2: the two or three biggest changes in the figures, before and after. "
                       "Bullet 3: the parameters that changed colour; if an ideal range itself changed, say so. "
                       "Bullet 4: the advice: what is new, what repeats from the earlier plan, and how many agreed actions are completed (if none are stored, say that action completion is not tracked for this period). Use only the fact pack."),
                  alts=["fwp_dates", "fbs_value", "actions"], cacheable=False)


@h("fwp_dates")
def fwp_dates(c, ctx):
    fn, ps = first(c), FD.plans(c)
    if not ps:
        return Answer(status="blocked", areas=["actions"], reason=f"No financial wellness plan history is stored for {fn}, so the plan dates are not known.",
                      gaps=["FWP snapshots for this customer"], alts=["brief", "renewal", "actions"])
    mh = [m for m in c.get("meeting_history") or [] if m.get("date")]
    nd = (c.get("next_consultation") or {}).get("date")
    rows = [[FD.label(p["date"]), f"C{p['cycle']}" if p.get("cycle") else "–", n(p["fbs"]), short(p["totals"]["net_worth"]),
             str(p.get("versions_that_day", 1)), FD.label(p["next_meeting"]) if p.get("next_meeting") else "–"] for p in reversed(ps)]
    blocks = [kpis([("Plans on record", str(len(ps)), f"{FD.label(ps[0]['date'])} to {FD.label(ps[-1]['date'])}"),
                    ("Latest plan", FD.label(ps[-1]["date"]), f"FBS {n(ps[-1]['fbs'])}"),
                    ("Next meeting", FD.label(nd) if nd else "Not stored", "")]),
              timeline("Plans and meetings", _plan_timeline(c)),
              table("Financial wellness plans", ["Plan date", "Cycle", "FBS", "Net worth", "Versions saved that day", "Next meeting set in the plan"], rows,
                    "Each row is one FWP. When a plan was saved more than once on a day, the last version is used.")]
    if mh:
        blocks.append(table("Meetings where actions were agreed", ["Date", "Cycle", "Actions", "Financial impact"],
                            [[FD.label(m["date"]), m.get("cycle") or "–", str(m["actions"]), inr(m["total_financial_impact"])] for m in mh]))
    if len(ps) >= 2:
        blocks.append(_date_form(c))
    facts = {"plans": [{"date": FD.label(p["date"]), "cycle": p.get("cycle"), "fbs": p["fbs"], "net_worth": p["totals"]["net_worth"]} for p in ps],
             "action_meetings": [{"date": FD.label(m["date"]), "actions": m["actions"], "financial_impact": m["total_financial_impact"]} for m in mh],
             "next_meeting": FD.label(nd) if nd else None}
    return Answer(blocks=blocks, facts=facts, areas=["actions"],
                  lead=f"{fn} has {len(ps)} financial wellness plan{'s' if len(ps) != 1 else ''} on record, from {FD.label(ps[0]['date'])} to {FD.label(ps[-1]['date'])}.",
                  sowhat=("Actions were agreed on " + ", ".join(FD.label(m["date"]) for m in mh) + ". " if mh else "") + "Pick two dates below to see what changed between them.",
                  ask="Lead: how many plans are on record and the date range. So what: the plan dates in order with the FBS on each, the dates when actions were agreed, and the next meeting. Use only the fact pack.",
                  alts=["fwp_changes", "fbs_value", "brief"], cacheable=False)


# ======================================================================
# ADVISE: EMERGENCY PLANNING
# ======================================================================
@h("emergency")
def emergency(c, ctx):
    fn, e = first(c), an.emergency(c)
    when = f"{e['days']} days" if e["days"] is not None else f"{n(e['months'])} months"
    blocks = [
        kpis([("Cover", when, "of living costs"), ("Emergency fund", inr(e["actual"]), "liquid savings"),
              ("Ideal", inr(e["ideal"]), ""), ("Gap", inr(e["gap"]), "")]),
        table("How it is worked out", ["Item", "Value"], [
            ["Emergency fund (workbook)", inr(e["actual"])],
            ["Monthly living costs", inr(e["monthly_living"])],
            ["Months covered", n(e["months"])],
            ["Ideal emergency fund", inr(e["ideal"])],
            ["Gap to ideal", inr(e["gap"])],
            ["Workbook score", f"{n(e['score'])} / 100"]]),
        note("calc", "Calculated from stored values",
             "Months covered = emergency fund ÷ monthly living costs. Monthly living costs = annual fixed + variable + miscellaneous expenses ÷ 12; taxes are not counted."
             + (" The ideal shown is the original engine value, not the test adjustment." if e["suspect"] == "test_adjustment" else "")),
    ]
    facts = dict(e, cover_text=when)
    return Answer(blocks=blocks, facts=facts, areas=["emergency", "scoring"],
                  lead=f"{poss(fn)} emergency fund of {inr(e['actual'])} covers about {when} of living costs.",
                  sowhat=(f"The ideal is {inr(e['ideal'])}, so the gap is {inr(e['gap'])}." if e["gap"] else f"That is above the ideal of {inr(e['ideal'])}, so there is no gap."),
                  ask="Lead: how long the emergency fund would last (use cover_text). So what: the ideal and the gap, and that the calculation is from stored values.",
                  alts=["emfund_plan", "cashflow", "health"])


@h("life")
def life(c, ctx):
    fn, l = first(c), an.life(c)
    ev = l["eval"]
    t = ev["term"]
    rows = [["Traditional policies", f"{ev['traditional']['policies']} ({inr(ev['traditional']['sum_assured'])} cover, premium {inr(ev['traditional']['premium'])})"],
            ["To surrender or stop", f"{ev['traditional']['to_surrender']['policies']} ({inr(ev['traditional']['to_surrender']['sum_assured'])})"],
            ["Ideal term cover", inr(t["ideal"])], ["Existing term cover", inr(t["existing"])],
            ["Additional term cover recommended", inr(t["additional"])],
            ["Estimated premium for the additional cover", "about " + inr(t["additional_premium"])],
            ["Premium impact", f"about {inr(ev['premium_impact'])}: {ev['premium_impact_meaning']}"]]
    k4 = ("Gap", inr(l["gap"]), "") if l["gap"] else ("Above ideal by", inr(l["excess"]), "traditional policy")
    blocks = [kpis([("Ideal life cover", inr(l["ideal"]), ""), ("Existing cover", inr(l["existing"]), ""), k4, ("Workbook rating", ev["rating"], "")]),
              table("Life insurance evaluation", ["Item", "Value"], rows)]
    if l["traditional_not_term"]:
        blocks.append(note("info", "Traditional policy, not term", f"The existing {inr(l['existing'])} cover is a traditional policy recommended for surrender. Existing term cover is {inr(0)}."))
    facts = {"ideal": l["ideal"], "existing": l["existing"], "gap": l["gap"], "above_ideal_by": l["excess"], "rating": ev["rating"],
             "traditional": ev["traditional"], "term": t, "premium_impact": ev["premium_impact"], "premium_impact_meaning": ev["premium_impact_meaning"],
             "existing_cover_is_traditional_not_term": l["traditional_not_term"]}
    if l["gap"]:
        lead = f"{fn} has {inr(l['existing'])} of life cover against an ideal of {inr(l['ideal'])}, a gap of {inr(l['gap'])}."
        sw = f"The workbook recommends {inr(t['additional'])} of term cover at about {inr(t['additional_premium'])} a year."
    else:
        lead = f"{poss(fn)} existing life cover of {inr(l['existing'])} is above the ideal of {inr(l['ideal'])}, but the workbook rates {fn} {ev['rating']} because it is a traditional policy and term cover is {inr(0)}."
        sw = f"The workbook recommends surrendering the policy and adding {inr(t['additional'])} of term cover at about {inr(t['additional_premium'])} a year, saving about {inr(ev['premium_impact'])} in premium."
    return Answer(blocks=blocks, facts=facts, areas=["insurance"], lead=lead, sowhat=sw,
                  ask="Lead: is life cover enough, using existing vs ideal and the workbook rating. So what: what the workbook recommends (term cover, surrender if any) and the premium impact. Do not recommend any product.",
                  alts=["life_whatif", "health", "top3"])


@h("health")
def health(c, ctx):
    fn, hl = first(c), an.health(c)
    blocks = [kpis([("Ideal health cover", inr(hl["ideal"]), ""), ("Existing cover", inr(hl["existing"]), ""), ("Gap", inr(hl["gap"]), "")]),
              note("gap", "Not stored", "Policy schedules, family members covered and parents' cover are not in the workbook.")]
    return Answer(blocks=blocks, facts=hl, areas=["insurance"], gaps=["Policy schedules for family and parents"],
                  lead=f"{fn} has {inr(hl['existing'])} of health cover against an ideal of {inr(hl['ideal'])}.",
                  sowhat=f"The gap is {inr(hl['gap'])}. Family or parents' cover is not stored, so it is not counted.",
                  ask="Lead: is health cover enough (existing vs ideal). So what: the gap, and that policy schedules and family cover are not stored.",
                  alts=["life", "emergency", "taxregime"])


@h("emfund_plan")
def emfund_plan(c, ctx):
    fn, e = first(c), an.emergency(c)
    ms = round(an.monthly_surplus(c))
    months = round(e["gap"] / ms, 1) if ms > 0 else None
    cf = c["cashflow"]
    blocks = [kpis([("Gap to fill", inr(e["gap"]), ""), ("Surplus a month", inr(ms), cf["period"]), ("Months to fill", n(months), "from surplus alone")]),
              table("Filling the gap from surplus", ["Item", "Value"], [
                  ["Emergency fund now", inr(e["actual"])], ["Ideal emergency fund", inr(e["ideal"])], ["Gap", inr(e["gap"])],
                  [f"Surplus over {cf['period']}", inr(cf["surplus"])], ["Surplus a month", inr(ms)],
                  ["Planned investments in the period", inr(cf["planned_investments"])], ["Months to fill the gap", n(months)]]),
              note("calc", "Calculated from stored values", "Months to fill = gap ÷ monthly surplus (three-month surplus ÷ 3). Insurance premiums and other needs also draw on the same surplus.")]
    facts = {"gap": e["gap"], "monthly_surplus": ms, "months_to_fill": months, "three_month_surplus": cf["surplus"],
             "period": cf["period"], "planned_investments": cf["planned_investments"], "ideal": e["ideal"], "actual": e["actual"]}
    if not e["gap"]:
        lead = f"{poss(fn)} emergency fund of {inr(e['actual'])} already meets the ideal of {inr(e['ideal'])}, so there is no gap to fill."
    elif months is None:
        lead = f"The {inr(e['gap'])} emergency-fund gap cannot be filled from surplus: the next three months show a deficit of {inr(-cf['surplus'])}."
    else:
        lead = f"The {inr(e['gap'])} emergency-fund gap could be filled from about {n(months)} months of {poss(fn)} surplus ({inr(ms)} a month)."
    return Answer(blocks=blocks, facts=facts, areas=["emergency", "cashflow", "scoring"],
                  lead=lead,
                  sowhat=(f"Planned investments in the period are {inr(cf['planned_investments'])}, so the surplus is mostly uncommitted." if cf["surplus"] > 0 and cf["planned_investments"] < cf["surplus"]
                          else f"Over {cf['period']} the cash flow shows {'a deficit of ' + inr(-cf['surplus']) if cf['surplus'] < 0 else 'a surplus of ' + inr(cf['surplus'])}, with {inr(cf['planned_investments'])} planned for investments."),
                  ask="Lead: how the gap can be filled from the monthly surplus and how many months it takes. So what: that the same surplus also has to cover insurance premiums and other needs, and what is already planned.",
                  alts=["cashflow", "life", "health"])


@h("life_whatif")
def life_whatif(c, ctx):
    fn, l = first(c), an.life(c)
    add = 50_000_000
    after = l["existing"] + add
    t = l["eval"]["term"]
    blocks = [table("Life cover before and after", ["", "Before", "After +₹5 Cr term"],
                    [["Existing life cover", inr(l["existing"]), inr(after)], ["Ideal life cover", inr(l["ideal"]), inr(l["ideal"])],
                     ["Gap or excess", (inr(l["gap"]) + " gap") if l["gap"] else (inr(l["excess"]) + " above ideal"),
                      (inr(max(l["ideal"] - after, 0)) + " gap") if after < l["ideal"] else (inr(after - l["ideal"]) + " above ideal")]]),
              note("gap", "Premium not available",
                   f"The engine gives a premium only for its own recommended cover ({inr(t['additional'])} at about {inr(t['additional_premium'])} a year). It cannot price ₹5 Cr, so no premium is shown.")]
    facts = {"before_existing": l["existing"], "added_cover": add, "after_existing": after, "ideal": l["ideal"],
             "gap_before": l["gap"], "excess_after": max(after - l["ideal"], 0), "recommended_additional": t["additional"],
             "recommended_premium": t["additional_premium"]}
    return Answer(status="partial", blocks=blocks, facts=facts, areas=["insurance"],
                  gaps=["Premium for a cover other than the engine's recommended cover"],
                  lead=f"Adding ₹5 Cr of term cover takes {poss(fn)} life cover from {inr(l['existing'])} to {inr(after)}, against an ideal of {inr(l['ideal'])}.",
                  sowhat="That is far above the ideal, and the premium for it cannot be given from the stored data.",
                  ask="Lead: the cover before and after adding ₹5 Cr (use added_cover) against the ideal. So what: how far above ideal it goes, and that a premium cannot be given.",
                  alts=["life", "health", "emergency"])


# ======================================================================
# ADVISE: EXPENSE AND LIABILITY
# ======================================================================
@h("cashflow")
def cashflow(c, ctx):
    fn, inc, ex = first(c), c["income"]["total"], c["expense"]
    cf = c["cashflow"]
    left = inc - ex["total"]
    share = round(ex["total"] / inc * 100, 1)
    labels = {"fixed": "Fixed expenses", "variable": "Variable expenses", "miscellaneous": "Miscellaneous", "taxes": "Taxes"}
    rows = [[labels[k], inr(v), pct(round(v / inc * 100, 1))] for k, v in ex["annual"].items()]
    blocks = [kpis([("Income a year", inr(inc), ""), ("Expenses a year", inr(ex["total"]), pct(share) + " of income"),
                    ("Left after expenses", inr(left), "income less expenses"), ("Monthly SIP", inr(an.monthly_investments(c)[0]), "mutual funds and ETFs"),
                    ("Other monthly contributions", inr(an.monthly_investments(c)[1]), "EPF, PPF, NPS, ESOP, gold and others")]),
              bars("Where the year's income goes", [(labels[k], v, inc, f"{inr(v)} ({pct(round(v / inc * 100, 1))})") for k, v in ex["annual"].items() if v]),
              table(f"Next three months ({cf['period']})", ["Particulars", "Amount"], [
                  ["Gross income", inr(cf["gross_income"])], ["Household and lifestyle expenses", inr(cf["household_lifestyle"])], ["Tax expenses", inr(cf["tax"])],
                  ["EMIs", inr(cf["emis"])], ["Planned investments", inr(cf["planned_investments"])], ["Insurance premium", inr(cf["insurance_premium"])],
                  ["Surplus for the period", inr(cf["surplus"])]])]
    if ex.get("note"):
        blocks.append(note("info", "Expense detail", ex["note"]))
    blocks.append(note("calc", "Calculated from stored values", "Left after expenses = annual income less the workbook's total expenses. It is not the same as the three-month surplus above."))
    facts = {"income": inc, "expenses": ex["annual"], "expenses_total": ex["total"], "expense_share_of_income_pct": share,
             "left_after_expenses": left, "monthly_sip": an.monthly_investments(c)[0], "other_monthly_contributions": an.monthly_investments(c)[1], "three_month_cashflow": cf, "expense_note": ex.get("note")}
    return Answer(blocks=blocks, facts=facts, areas=["cashflow", "income_expense"],
                  lead=f"{fn} earns {inr(inc)} a year and the workbook shows expenses of {inr(ex['total'])}, {pct(share)} of income.",
                  sowhat=f"Over {cf['period']} the surplus is {inr(cf['surplus'])}, with {inr(cf['planned_investments'])} planned for investments.",
                  ask="Lead: income, expenses and the share of income. So what: the three-month surplus and how little is planned for investment. Mention the expense note if present.",
                  alts=["emergency", "emfund_plan", "taxregime"])


@h("cashflow_month")
def cashflow_month(c, ctx):
    fn = first(c)
    inc = c["income"]["annual"]
    ex = c["expense"]["annual"]
    cf = c["cashflow"]
    m = lambda v: round(v / 12)
    income = m(c["income"]["total"])
    tax = m(ex["taxes"])
    living = {"Fixed expenses": m(ex["fixed"]), "Variable expenses": m(ex["variable"]), "Miscellaneous": m(ex["miscellaneous"])}
    emi = round(c["liabilities"]["total_emi"])
    sip, other = an.monthly_investments(c)
    months = cf.get("months") or 3
    premium = round(cf["insurance_premium"] / months)
    out = {"Tax": tax, **{k: v for k, v in living.items() if v}, "EMIs": emi, "SIP (funds and ETFs)": sip,
           "Other contributions (EPF, PPF, NPS, ESOP, gold)": other, "Insurance premiums": premium}
    left = income - sum(out.values())
    signed = lambda v: ("−" if v < 0 else "") + inr(abs(v))
    rows = [["Money in: income", inr(income), ""]] + [[f"Out: {k}", inr(v), pct(round(v / income * 100, 1)) if income else "–"] for k, v in out.items() if v] + \
           [["Surplus at the end of the month" if left >= 0 else "Deficit at the end of the month", signed(left), pct(round(abs(left) / income * 100, 1)) if income else "–"]]
    src = [[k.title(), inr(m(v))] for k, v in inc.items() if v]
    plan = [["Gross income", inr(round(cf["gross_income"] / months))], ["Household and lifestyle", inr(round(cf["household_lifestyle"] / months))],
            ["Tax", inr(round(cf["tax"] / months))], ["EMIs", inr(round(cf["emis"] / months))], ["Planned investments", inr(round(cf["planned_investments"] / months))],
            ["Insurance premium", inr(round(cf["insurance_premium"] / months))], ["Surplus" if cf["surplus"] >= 0 else "Deficit", inr(abs(round(cf["surplus"] / months)))]]
    blocks = [kpis([("Income a month", inr(income), "gross"), ("Spent and invested", inr(sum(out.values())), "tax, living, EMIs, investments"),
                    ("Surplus a month" if left >= 0 else "Deficit a month", inr(abs(left)), "after tax, spending and investing"), ("Invested a month", inr(sip + other), f"SIP {inr(sip)} + other {inr(other)}")]),
              table(f"{poss(fn)} typical month", ["", "Amount", "Share of income"], rows,
                    "From the yearly income and expense figures divided by 12, with EMIs, monthly investments and the average premium from the next three months."),
              bars("Where a month's income goes", [(k, v, income, f"{inr(v)} ({pct(round(v / income * 100, 1))})", "neutral") for k, v in out.items() if v and income]),
              table(f"The workbook's plan for {cf['period']}, per month", ["Particulars", "Average month"], plan,
                    f"The three-month figures divided by {months}.")]
    if len(src) > 1:
        blocks.insert(2, table("Income by source, a month", ["Source", "Amount"], src))
    facts = {"income_a_month": income, "income_by_source_a_month": {k: m(v) for k, v in inc.items() if v}, "tax_a_month": tax, "living_a_month": living,
             "emis_a_month": emi, "sip_a_month": sip, "other_contributions_a_month": other, "insurance_premium_a_month": premium,
             "spent_and_invested_a_month": sum(out.values()), "surplus_a_month": left if left >= 0 else 0, "deficit_a_month": -left if left < 0 else 0, "left_share_of_income_pct": round(left / income * 100, 1) if income else None,
             "plan_period": cf["period"], "plan_average_month": {r[0]: r[1] for r in plan}}
    lead = (f"In a typical month {fn} earns {inr(income)} and pays out {inr(sum(out.values()))} in tax, living costs, EMIs, investments and premiums, "
            + (f"leaving {inr(left)}." if left >= 0 else f"which is {inr(-left)} more than comes in."))
    if left < 0:
        sw = f"That is a deficit of {inr(-left)} a month: monthly investments of {inr(sip + other)} are more than what remains after tax and spending."
    else:
        sw = f"About {pct(round(left / income * 100, 1))} of income is left unallocated each month, which could go to the emergency fund or more investment."
    return Answer(blocks=blocks, facts=facts, areas=["cashflow", "income_expense"], lead=lead, sowhat=sw,
                  ask=("Lead: a typical month's income, what goes out (tax, living, EMIs, investments, premiums) and the surplus or deficit. "
                       "So what: the main reason for the surplus or deficit, in plain words. The typical month is from the yearly figures; the plan period applies only to the plan table. "
                       "Write a deficit as a positive amount described as a deficit, never with a minus sign."),
                  alts=["cashflow", "emfund_plan", "sc_sip"])


def _no_loan(c):
    return not c["liabilities"]["items"]


@h("prepay")
def prepay(c, ctx):
    fn = first(c)
    if _no_loan(c):
        return Answer(status="na", reason=f"{fn} has no loan in the workbook, so prepayment does not apply.", alts=["cashflow", "emergency", "taxregime"])
    ln = max(c["liabilities"]["items"], key=lambda x: x["outstanding"])
    if ln.get("suspect") != "tenure_inconsistent":
        return Answer(status="blocked", areas=["liabilities"], alts=["sc_prepay", "cashflow", "emergency"],
                      reason=f"Prepaying is worked out in the 'Prepay the loan or invest' scenario, which compares the interest saved on the {ln['name'].lower()} with investing the same cash.",
                      gaps=["Cash available to prepay"])
    return Answer(status="blocked", areas=["liabilities"],
                  reason=f"The {ln['name'].lower()} tenure fields ({ln['tenure_completed_months']} months completed, {ln['pending_months']} pending) cannot produce {inr(ln['outstanding'])} outstanding at a {inr(ln['emi'])} EMI, so the interest saved by prepaying cannot be calculated reliably.",
                  gaps=["Remaining tenure that matches the outstanding balance", "Loan statement"], alts=["sc_prepay", "emergency", "cashflow"])


@h("prepay_whatif")
def prepay_whatif(c, ctx):
    a = prepay(c, ctx)
    return a


# ======================================================================
# ADVISE: ASSET ALLOCATION
# ======================================================================
@h("networth")
def networth(c, ctx):
    fn, nw, a = first(c), c["net_worth"], c["assets"]
    tot = a["total"]
    cls = an.class_totals(c)
    blocks = [kpis([("Net worth", inr(nw["net"]), short(nw["net"])), ("Assets", inr(nw["assets"]), ""), ("Liabilities", inr(nw["liabilities"]), "")]),
              table("Assets", ["Asset", "Class", "Value", "Share"], [[i["name"], i["class"], inr(i["value"]), pct(round(i["value"] / tot * 100, 2), 2)] for i in a["items"]]),
              bars("Split by class", [(k, v, tot, f"{inr(v)} ({pct(round(v / tot * 100, 1))})") for k, v in sorted(cls.items(), key=lambda x: -x[1])])]
    if c["liabilities"]["items"]:
        blocks.insert(2, table("Liabilities", ["Loan", "Outstanding", "EMI", "Rate"],
                               [[l["name"], inr(l["outstanding"]), inr(l["emi"]), pct(l["interest_rate_pct"])] for l in c["liabilities"]["items"]]))
    big = max(a["items"], key=lambda i: i["value"])
    facts = {"net_worth": nw["net"], "assets": nw["assets"], "liabilities": nw["liabilities"],
             "holdings": [{"name": i["name"], "class": i["class"], "value": i["value"], "share_pct": round(i["value"] / tot * 100, 2)} for i in a["items"]],
             "class_split": {k: {"value": v, "share_pct": round(v / tot * 100, 1)} for k, v in cls.items()},
             "loans": c["liabilities"]["items"], "largest_holding": big["name"]}
    return Answer(blocks=blocks, facts=facts, areas=["assets"],
                  lead=f"{poss(fn)} net worth is {inr(nw['net'])}: assets of {inr(nw['assets'])} less liabilities of {inr(nw['liabilities'])}.",
                  sowhat=f"The largest holding is {big['name']} at {pct(round(big['value'] / tot * 100, 2), 2)} of assets.",
                  ask="Lead: net worth, assets and liabilities. So what: the class split and the largest holding.",
                  alts=["concentration", "cashflow", "top3"])


@h("concentration")
def concentration(c, ctx):
    fn, a = first(c), c["assets"]
    tot = a["total"]
    big = max(a["items"], key=lambda i: i["value"])
    big_share = round(big["value"] / tot * 100, 2)
    rows, fx = [], []
    for it in c["scoring"]["asset_allocation"]["items"]:
        pos = an.position(it["actual"], it.get("range"))
        rows.append([it["metric"], inr(it["actual"]), rng(it["range"]), pos, n(it["score"])])
        fx.append({"class": it["metric"], "actual": it["actual"], "ideal_range": it["range"], "position": pos, "score": it["score"]})
    above = [x["class"] for x in fx if x["position"] == "Above range"]
    below = [x["class"] for x in fx if x["position"] == "Below range"]
    blocks = [kpis([("Largest holding", big["name"], pct(big_share, 2) + " of assets"), ("Above ideal range", str(len(above)), ", ".join(above) or "none"),
                    ("Below ideal range", str(len(below)), ", ".join(below) or "none")]),
              table("Each class against the engine's ideal range", ["Class", "Actual", "Ideal range", "Position", "Score"], rows,
                    "Position compares the actual with the ideal range. Where the page shows an ideal value of ₹0, the range is the better guide.")]
    facts = {"largest_holding": big["name"], "largest_holding_share_pct": big_share, "classes": fx, "above_range": above, "below_range": below}
    sw = ("Against the engine's ideal ranges, " + (", ".join(above) + " is above range" if above else "no class is above range")
          + " and " + (", ".join(below) + (" are" if len(below) > 1 else " is") + " below range." if below else "no class is below range."))
    return Answer(blocks=blocks, facts=facts, areas=["assets", "scoring"],
                  lead=f"{poss(fn)} largest holding is {big['name']} at {pct(big_share, 2)} of assets.", sowhat=sw,
                  ask="Lead: where the portfolio is bunched (largest holding and its share). So what: which classes are above or below the engine's ideal range.",
                  alts=["networth", "top3", "holistic"])


# ======================================================================
# ADVISE: TAX
# ======================================================================
@h("taxregime")
def taxregime(c, ctx):
    fn, t, tx = first(c), c["tax"], an.tax(c)
    if not tx:
        return Answer(status="blocked", areas=["tax"], reason=f"The tax section is not stored for {fn}; the workbook did not show it.",
                      gaps=["Tax overview for this customer"], alts=["cashflow", "top3", "holistic"])
    o, nw = t["regimes"]["old"], t["regimes"]["new"]
    rows = [["Gross income", inr(o["gross"]), inr(nw["gross"])], ["Non-taxable component", inr(o["non_taxable"]), inr(nw["non_taxable"])],
            ["Standard deduction", inr(o["standard_deduction"]), inr(nw["standard_deduction"])], ["Deductions", inr(o["deductions"]), inr(nw["deductions"])],
            ["Taxable income", inr(o["taxable"]), inr(nw["taxable"])], ["Tax liability", inr(o["tax"]), inr(nw["tax"])]]
    blocks = [kpis([("Opted", (tx["opted"] or "not stored").title() + (" regime" if tx["opted"] else ""), ""),
                    ("Workbook recommends", (tx["recommended"].title() + " regime") if tx["recommended"] else "Not stored", ""),
                    ("Old regime tax", inr(tx["old_tax"]), ""), ("New regime tax", inr(tx["new_tax"]), "")]),
              table("Tax under each regime" + (f" ({t['financial_year']})" if t["financial_year"] else ""), ["", "Old regime", "New regime"], rows)]
    srows = [["Comparison table: old tax less new tax", inr(tx["comparison_saving"])]]
    if tx["planning_saving"] is not None:
        srows.append(["Tax planning view: old tax less new tax", inr(tx["planning_saving"])])
    if tx["page_saving"]:
        srows.append(["Page 'Potential tax savings'", inr(tx["page_saving"])])
    blocks.append(table("Saving figures shown", ["Source", "Amount"], srows, "These are not calculated here; each comes from the workbook."))
    facts = {"opted": tx["opted"], "recommended": tx["recommended"], "old_tax": tx["old_tax"], "new_tax": tx["new_tax"],
             "cheaper_regime": tx["cheaper"], "saving_comparison_table": tx["comparison_saving"], "saving_planning_view": tx["planning_saving"],
             "saving_page_potential": tx["page_saving"], "page_comment": t["page_comment"], "regimes": t["regimes"], "planning_view": t["planning_view"]}
    if not tx["recommended"]:
        lead = f"{fn} is on the {tx['opted']} regime; tax is {inr(tx['new_tax'])} on the new regime against {inr(tx['old_tax'])} on the old regime. The workbook's recommendation is not stored."
    elif tx["opted"] == tx["recommended"]:
        lead = f"{fn} is on the {tx['opted']} regime and the workbook recommends staying: tax is {inr(tx['new_tax'])} on the new regime against {inr(tx['old_tax'])} on the old regime."
    else:
        lead = f"{fn} has opted for the {tx['opted']} regime, but the workbook recommends the {tx['recommended']} regime."
    sw = f"On the comparison table the {tx['cheaper']} regime is cheaper by {inr(tx['comparison_saving'])}."
    if tx["page_saving"] and tx["page_saving"] != tx["comparison_saving"]:
        sw += f" The page's own potential saving is {inr(tx['page_saving'])}" + (f" and the planning view gives {inr(tx['planning_saving'])}" if tx["planning_saving"] else "") + ", so the saving needs confirming."
    return Answer(blocks=blocks, facts=facts, areas=["tax"], lead=lead, sowhat=sw,
                  ask="Lead: the regime the customer is on vs what the workbook recommends, with the tax under each. So what: the saving. If the saving figures disagree, say so and do not pick one.",
                  alts=["top3", "cashflow", "holistic"])


DED_LIMITS = {"80C": 150000, "80D": 75000, "80CCD(1B)": 50000, "24(b)": 200000}


def _old_rate(taxable):
    """Marginal rate in the old regime including 4% cess (surcharge left out)."""
    return 0.312 if taxable > 1000000 else 0.208 if taxable > 500000 else 0.052


@h("deductions")
def deductions(c, ctx):
    fn, t = first(c), c.get("tax")
    if not t or "deductions_by_section" not in t:
        return Answer(status="blocked", reason="Only a total deduction figure is stored, not deductions by section (80C, 80D, NPS and others), so missed deductions cannot be found.",
                      gaps=["Deductions by section", "Proof of investments"], alts=["taxregime", "top3", "brief"])
    ds = t["deductions_by_section"]
    rate = _old_rate(t["regimes"]["old"]["taxable"])
    rows, fx, room_total = [], [], 0
    for sec, lim in DED_LIMITS.items():
        if sec == "24(b)" and not any("hous" in l["name"].lower() or "home" in l["name"].lower() for l in c["liabilities"]["items"]):
            continue
        cl = ds.get(sec, 0)
        room = max(0, lim - cl)
        room_total += room
        rows.append([sec, inr(cl), inr(lim), inr(room)])
        fx.append({"section": sec, "claimed": cl, "limit": lim, "room_left": room})
    other = {k: v for k, v in ds.items() if k not in DED_LIMITS}
    for k, v in other.items():
        rows.append([k, inr(v), "–", "–"])
    save = round(room_total * rate)
    blocks = [kpis([("Room left under the limits", inr(room_total), "old regime"), ("Tax it could save", inr(save), f"at {rate * 100:.1f}% in the old regime"),
                    ("Regime opted", (t["opted"] or "not stored").title(), "")]),
              table("Deductions by section", ["Section", "Claimed", "Limit", "Room left"], rows,
                    "Limits for FY 2026-27: 80C ₹1.5 L, 80D up to ₹75,000 with senior-citizen parents, 80CCD(1B) ₹50,000, 24(b) ₹2 L on a self-occupied home loan."),
              note("info", "Regime matters", "These deductions only reduce tax in the old regime. In the new regime only the employer's NPS contribution (80CCD(2)) is deductible.")]
    facts = {"by_section": fx, "other_deductions": other, "room_left_total": room_total, "marginal_rate_pct": round(rate * 100, 1), "tax_saving_old_regime": save,
             "opted": t["opted"], "recommended": t["recommended"]}
    lead = f"{fn} has {inr(room_total)} of room left under the main deduction limits, which could save about {inr(save)} of tax in the old regime."
    sw = (f"{fn} is on the new regime, where these deductions do not apply, so they only matter if the old regime becomes cheaper." if t["opted"] == "new"
          else "On the old regime, using the room left lowers the tax directly.")
    return Answer(blocks=blocks, facts=facts, areas=["tax"], lead=lead, sowhat=sw,
                  ask="Lead: the room left under the deduction limits and the tax it could save in the old regime. So what: whether that matters given the regime opted. Do not recommend products.",
                  alts=["nps_whatif", "taxregime", "top3"])


@h("nps_whatif")
def nps_whatif(c, ctx):
    fn, t = first(c), c.get("tax")
    if not t or "deductions_by_section" not in t:
        return Answer(status="blocked", reason="An NPS what-if needs the deductions by section, and no section-wise deduction data is stored.",
                      gaps=["Current NPS contribution", "Deductions by section"], alts=["taxregime", "top3", "holistic"])
    add = 50000
    own = t["deductions_by_section"].get("80CCD(1B)", 0)
    room = max(0, 50000 - own)
    rate = _old_rate(t["regimes"]["old"]["taxable"])
    save_old = round(min(add, room) * rate)
    blocks = [kpis([("Extra NPS", inr(add), "own contribution"), ("Room left under 80CCD(1B)", inr(room), f"of {inr(50000)}"),
                    ("Tax saved, old regime", inr(save_old), f"at {rate * 100:.1f}%"), ("Tax saved, new regime", inr(0), "own contribution is not deductible")])]
    if t.get("page_comment") and "nps" in t["page_comment"].lower():
        blocks.append(note("info", "Workbook suggestion", t["page_comment"]))
    facts = {"extra_nps": add, "own_80ccd1b_claimed": own, "room_left": room, "tax_saved_old_regime": save_old, "tax_saved_new_regime": 0,
             "marginal_rate_pct": round(rate * 100, 1), "opted": t["opted"], "workbook_comment": t.get("page_comment")}
    lead = (f"Putting {inr(add)} more in NPS would save {fn} about {inr(save_old)} of tax in the old regime and nothing in the new regime." if room
            else f"{fn} already uses the full {inr(50000)} under 80CCD(1B), so {inr(add)} more in NPS saves no extra tax.")
    sw = f"{fn} is on the {t['opted']} regime." + (" In the new regime only the employer's NPS contribution (80CCD(2)) reduces tax." if t["opted"] == "new" else "")
    return Answer(blocks=blocks, facts=facts, areas=["tax"], lead=lead, sowhat=sw,
                  ask="Lead: the tax saved by the extra NPS in each regime. So what: which regime the customer is on and, if the workbook mentions it, the employer NPS option. Do not recommend products.",
                  alts=["deductions", "taxregime", "retire"])


# ======================================================================
# ADVISE: RETIREMENT, GOALS, ESTATE, HOLISTIC
# ======================================================================
@h("retire")
def retire(c, ctx):
    fn = first(c)
    st = SCN.stored(c)
    known = {k: v for k, v in SCN._clean(((ctx.get("scn") or {}).get("known"))).items() if k in SCN.PKEYS}
    if not c["profile"].get("age") and "age" not in known:
        return Answer(status="blocked", reason="Age, retirement age and retirement goals are not in the workbook, so a retirement projection cannot be calculated.",
                      gaps=["Current age", "Planned retirement age", "Monthly expenses in retirement", "Other retirement income"], alts=["sc_retire", "networth", "cashflow"])
    if "retire_age" not in st and "retire_age" not in known:
        return Answer(status="blocked", reason="Retirement age and retirement spending are not in the workbook, so a projection needs them first. The 'Retire earlier or later' scenario asks for them and runs the projection.",
                      gaps=["Planned retirement age", "Monthly expenses in retirement"], alts=["sc_retire", "sc_sip", "networth"])
    P, d = SCN.profile(c, known)
    G = SCN.goal_cards(c)
    r = SCN.run(SCN.build(P, G), 2)
    m = SCN.measures(r)
    tgt = round(SCN.TARGET * 100)
    wp = m["works_in_100"]
    e = SCN.earliest_retire(P, G)
    gap = None
    if r["success"] < SCN.TARGET:
        gs, gl = SCN.gap_sip(P, G), SCN.gap_lump(P, G)
        gap = {"extra_sip_a_month": inr(SCN._r(gs, 500)) if gs is not None else "more than ₹6 L", "lump_sum_now": short(SCN._r(gl, 50000)) if gl is not None else "more than ₹30 Cr"}
    blocks = [kpis([(f"Plan works in, retiring at {P['retire_age']}", f"{wp} of 100", f"aim {tgt} of 100 simulated futures"),
                    ("Typical savings at retirement", m["typical_savings_at_retirement"], "future rupees"),
                    ("Money lasts until, tough markets", m["money_lasts_until_tough_markets"], "worst 1 in 10"),
                    (f"Earliest retirement with {tgt} of 100", "Not reachable" if e is None else f"Age {e}", "")]),
              SCN.chart_one("Savings through life", r, "Future rupees. Shaded: where savings land in 8 of 10 simulated futures.")]
    if m["goals"]:
        blocks.append(table("Goals paid from the same savings", ["Goal", "Due in", "Amount then", "Paid in full (of 100)"],
                            [[g["name"], f"{g['due_in_years']} years", g["amount_then"], str(g["paid_in_full_in_100"])] for g in m["goals"]]))
    if gap:
        blocks.append(kpis([("To reach the aim: add to the SIP", gap["extra_sip_a_month"] + " a month", "rising with the step-up"),
                            ("Or invest now", gap["lump_sum_now"], "as a lump sum"), ("Or retire at", "Not reachable" if e is None else f"Age {e}", "")]))
    blocks.append(lst("Inputs used", [f"Current age {P['age']}", f"Retire at {P['retire_age']}, plan to age {P['plan_age']}",
                                      f"Spending in retirement {inr(P['retire_spend'])} a month in today's rupees", f"Investable assets {inr(d['corpus'])} (property not counted)",
                                      f"SIP {inr(P['sip'])} and other contributions {inr(P['other_contrib'])} a month, rising {P['step_up']:g}% a year"]))
    facts = {"plan": m, "target_out_of_100": tgt, "futures": 100, "earliest_retirement_at_target": e, "funding_gap": gap,
             "inputs": {"age": P["age"], "retire_age": P["retire_age"], "plan_age": P["plan_age"], "retire_spend_today": P["retire_spend"],
                        "investable_assets": d["corpus"], "sip": P["sip"], "other_contributions": P["other_contrib"], "step_up_pct": P["step_up"]},
             "amounts_note": "Amounts are already rounded for writing; copy them exactly as given."}
    lead = f"If {fn} retires at {P['retire_age']} on {inr(P['retire_spend'])} a month in today's rupees, the plan works in {wp} of 100 simulated futures."
    if gap:
        sw = f"That is below the {tgt} of 100 aim; about {gap['extra_sip_a_month']} more in the SIP each month would close it" + (f", or retiring at {e}." if e else ".")
    else:
        sw = f"That meets the {tgt} of 100 aim" + (f", and the earliest age that still does is {e}." if e else ".")
    return Answer(blocks=blocks, facts=facts, areas=["goals", "retirement", "assets"], lead=lead, sowhat=sw, cacheable=False,
                  ask="Lead: whether the customer is on track (works in X of 100 futures against the aim) and typical savings at retirement. So what: the funding gap or the earliest retirement age, and the goals paid from the same savings. Say these are simulations under stated assumptions, not a promise. Use only the fact pack.",
                  alts=["sc_retire", "sc_sip", "edu"])


@h("edu")
def edu(c, ctx):
    fn = first(c)
    goals = [g for g in c["profile"].get("goals") or [] if "child" in g["name"].lower()]
    who = c["profile"].get("dependents_who")
    no_kids = c["profile"]["dependents"] == 0 or (who is not None and not any("kid" in x.lower() or "child" in x.lower() for x in who))
    if not goals:
        if no_kids:
            return Answer(status="na", reason=f"{fn} has no children recorded, so there is no children's education goal to plan.", alts=["sc_edu", "cashflow", "networth"])
        return Answer(status="blocked", reason="Children's ages and education goals are not stored.", gaps=["Children's ages", "Education goals"], alts=["sc_edu", "cashflow", "networth"])
    known = {k: v for k, v in SCN._clean(((ctx.get("scn") or {}).get("known"))).items() if k in SCN.PKEYS}
    miss, probs = SCN.profile_missing(c, known)
    if miss or probs:
        return Answer(status="blocked", reason="The projection needs age, retirement age and retirement spending first.", gaps=[f["label"] for f in miss] + probs, alts=["sc_edu", "retire", "cashflow"])
    P, d = SCN.profile(c, known)
    r = SCN.run(SCN.build(P, SCN.goal_cards(c)), 1)
    rows, fx = [], []
    for g, res in zip(goals, [x for x in r["goals"] if "child" in x["name"].lower()]):
        n_m = g["years"] * 12
        i = 0.10 / 12
        sip = res["amount"] * i / ((1 + i) ** n_m - 1) if n_m > 0 else res["amount"]
        rows.append([g["name"], f"{g['years']} year{'s' if g['years'] != 1 else ''}", inr(g["cost"]), short(res["amount"]), str(round(res["success"] * 100)), inr(SCN._r(sip, 500))])
        fx.append({"goal": g["name"], "child_age": g.get("child_age"), "due_in_years": g["years"], "cost_today": g["cost"], "fee_inflation_pct": g.get("infl"),
                   "amount_then": short(res["amount"]), "paid_in_full_in_100": round(res["success"] * 100), "separate_sip_at_10pct": inr(SCN._r(sip, 500))})
    blocks = [kpis([("Education goals", str(len(goals)), "stored on the record"), ("Whole plan works in", f"{round(r['success'] * 100)} of 100", "retirement and every goal")]),
              table("Each education goal", ["Goal", "Due in", "Cost today", "Cost then", "Paid in full (of 100)", "Separate SIP needed"], rows,
                    "Paid from the same savings as retirement, in 2,000 simulated market paths. The separate SIP is what a fund earning 10% a year would need to build the cost on its own."),
]
    worst = min(fx, key=lambda x: x["paid_in_full_in_100"])
    lead = f"{fn} has {len(goals)} education goal{'s' if len(goals) != 1 else ''} on record; " + "; ".join(f"{x['goal']} ({x['amount_then']} in {x['due_in_years']} year{'s' if x['due_in_years'] != 1 else ''}) is paid in full in {x['paid_in_full_in_100']} of 100 futures" for x in fx) + "."
    sw = f"A separate SIP of about {worst['separate_sip_at_10pct']} a month would build {worst['goal']} on its own."
    return Answer(blocks=blocks, facts={"goals": fx, "whole_plan_works_in_100": round(r["success"] * 100), "futures": 100},
                  areas=["goals"], lead=lead, sowhat=sw, cacheable=False,
                  ask="Lead: each education goal, its cost then and how often it is paid in full. So what: the separate SIP that would fund the hardest goal on its own, and that the goals share savings with retirement. Use only the fact pack.",
                  alts=["sc_edu", "retire", "cashflow"])


@h("estate")
def estate(c, ctx):
    fn, e = first(c), c["estate"]
    ns = e["nominee_summary"]
    rows = [["Will", "Not recorded" if e["will"] is None else ("Created" if e["will"] else "Not created")],
            ["Investment nominees", ", ".join(ns["investment_nominees"]) or "None added"],
            ["Insurance nominees", ", ".join(ns["insurance_nominees"]) or "None added"],
            ["Total investment (nominee summary)", inr(ns["total_investment"])], ["Insurance cover (nominee summary)", inr(ns["insurance_cover"])]]
    blocks = [table("Will and nominee checklist", ["Item", "Status"], rows),
              *([note("gap", "Will status not stored", "The workbook extract does not say whether a will exists. Ask the customer.")] if e["will"] is None else []),
              note("info", "Checklist only", "EOS has no will and estate card today. This is a checklist built from the stored will and nominee fields.")]
    facts = {"will_created": e["will"], "total_nominees": ns["total_nominees"], "investment_covered_by_nominee_summary": ns["total_investment"],
             "insurance_cover_in_nominee_summary": ns["insurance_cover"], "gaps": an.estate_gaps(c)}
    gaps = an.estate_gaps(c)
    return Answer(blocks=blocks, facts=facts, areas=["estate"],
                  lead=(f"For {fn}: " + "; ".join(g[0].lower() + g[1:] for g in gaps) + "." if e["will"] is None else
                        f"{fn} has " + (" and ".join(g.lower().replace("no will is created", "no will").replace("no nominees are added for investments or insurance", "no nominees") for g in gaps) if gaps else "a will and nominees") + " on record."),
                  sowhat=f"The nominee summary shows {inr(ns['total_investment'])} of investments and {inr(ns['insurance_cover'])} of insurance cover with no named beneficiary.",
                  ask="Lead: what is missing for will and nominees. So what: the values that currently have no named beneficiary. Mention the data flag on totals if present.",
                  alts=["holistic", "dataq", "followup"])


@h("holistic")
def holistic(c, ctx):
    fn, tx = first(c), an.tax(c)
    rk = an.ranked(c)[:3]
    order = [f"{r['metric']} ({r['glabel']}): {an.why(r)}" for r in rk]
    if tx and tx["recommended"] and tx["opted"] != tx["recommended"]:
        order.append(f"Tax regime: on the {tx['opted']} regime, workbook recommends the {tx['recommended']} regime")
    order += an.estate_gaps(c)
    nflags = len([f for f in c["flags"] if f["severity"] == "check"])
    if nflags:
        order.append(f"Confirm {nflags} flagged data points before presenting figures")
    gs = an.group_scores(c)
    blocks = [table("Pillar scores", ["Pillar", "Score"], [[l, n(ts)] for l, g, w, ts, wa in gs]),
              lst("Suggested order of attention", [f"{i + 1}. {o}" for i, o in enumerate(order)], "Ordered in code by lowest ratio score, then tax regime, then estate gaps, then data checks.")]
    wk = an.weakest_group(c)
    facts = {"pillars": [{"name": l, "score": ts} for l, g, w, ts, wa in gs], "order": order, "weakest_pillar": wk[0]}
    return Answer(blocks=blocks, facts=facts, areas=["scoring", "fbs"],
                  lead=f"For {fn}, {wk[0]} is the weakest pillar at {n(wk[3])}.",
                  sowhat=f"Start with {order[0]}.",
                  ask="Lead: the weakest pillar and the first thing to do. So what: why this order makes sense, using the listed order only. Do not add actions.",
                  alts=["top3", "emfund_plan", "cview"])


@h("cview")
def cview(c, ctx):
    fn, f = first(c), c["fbs"]
    gs = an.group_scores(c)
    blocks = [kpis([("FBS before", n(f["score"]), f["band"] + " band"), ("FBS after", "–", "needs rule engine")]),
              table("Pillar scores today", ["Pillar", "Score"], [[l, n(ts)] for l, g, w, ts, wa in gs]),
              note("gap", "After score not available", "The 'after' score needs the EOS rule engine to re-score with the advised actions. Only the 'before' score is stored.")]
    return Answer(status="partial", blocks=blocks, areas=["fbs"], gaps=["After-advice FBS from the rule engine"],
                  facts={"fbs_before": f["score"], "band": f["band"], "pillars": [{"name": l, "score": ts} for l, g, w, ts, wa in gs]},
                  lead=f"{poss(fn)} 'before' FBS is {n(f['score'])} in the {f['band']} band.",
                  sowhat="The 'after' score cannot be shown until the rule engine re-scores the advised actions.",
                  ask="Lead: the 'before' FBS and band. So what: the 'after' score is not available because it needs the rule engine.",
                  alts=["sayit", "holistic", "followup"])


@h("toolkit")
def toolkit(c, ctx):
    return Answer(status="blocked", reason="Advisory toolkits are not defined yet (phase 2), so there is nothing to run.", gaps=["Toolkit definitions"], alts=["holistic", "top3", "brief"])


# ======================================================================
# ACT
# ======================================================================
_REQUEST_FOR = {"age": "Your age and the age you plan to retire",
                "retirement_goals": "Your retirement goals and expected monthly expenses in retirement",
                "dependants_goals": "Any goals you have, such as a home, children's education or travel",
                "section_wise_deductions": "Details of tax-saving investments and deductions you claim, by section"}
_REQUEST_FLAG = {"loan_tenure": "Your latest home-loan statement showing the remaining tenure",
                 "mf_holdings": "Your latest mutual fund statement so the holdings can be matched"}


def _requests(c):
    out = [t for k, t in _REQUEST_FOR.items() if k in c["not_in_workbook"]]
    out += [t for k, t in _REQUEST_FLAG.items() if any(f["id"] == k for f in c["flags"])]
    return out


@h("followup")
def followup(c, ctx):
    fn = first(c)
    rk = an.ranked(c)[:3]
    findings = [f"{r['metric']}: {an.why(r)}" for r in rk] + an.top_gaps(c)[:2]
    reqs = _requests(c)
    blocks = [lst("Findings used", findings), lst(f"Data to ask {fn} for", reqs)]
    draft = (f"Hi {fn},\n\nThank you for your time today. From our review, a few points stand out:\n"
             + "\n".join(f"- {x}" for x in findings)
             + "\n\nTo complete your plan, please share:\n" + "\n".join(f"- {x}" for x in reqs) + "\n\nRegards")
    return Answer(mode="draft", blocks=blocks, areas=["scoring"],
                  facts={"customer_first_name": fn, "findings": findings, "data_to_request": reqs}, lead=draft,
                  ask="Write a short, warm follow-up message from the RIA to the customer, addressed by first name. Say thank you, list the findings in plain words (use the figures given), then ask for the listed data. Plain text, short lines starting with '- ' for lists, end with 'Regards'. Do not promise outcomes.",
                  alts=["calllog", "top3", "dataq"])


@h("calllog")
def calllog(c, ctx):
    fn = first(c)
    hist = ctx.get("history") or []
    if not hist:
        return Answer(status="blocked", reason=f"The call note is built from this chat, and no questions have been asked about {fn} yet.",
                      gaps=["Questions answered in this chat"], alts=["top3", "brief", "emergency"], cacheable=False)
    topics = [{"topic": x["title"], "summary": x.get("lead", "")} for x in hist]
    blocks = [lst("Topics discussed in this chat", [x["topic"] for x in topics])]
    draft = f"Call note: {c['meta']['name']}\n\nTopics discussed:\n" + "\n".join(f"- {x['topic']}: {x['summary']}" for x in topics)
    return Answer(mode="draft", blocks=blocks, areas=[], cacheable=False,
                  facts={"customer": c["meta"]["name"], "topics": topics}, lead=draft,
                  ask="Write a concise call note for the RIA's records from the topics below: one line per topic with the key finding, then a line 'Next steps' only if the topics imply one. Use only the figures given.",
                  alts=["followup", "top3", "dataq"])


@h("actions")
def actions(c, ctx):
    fn, ap = first(c), c.get("action_plan")
    if ap:
        rows = [[i["category"], inr(i["impact"]), i["execute_by"] or "–", str(len(i["steps"])), "Yes" if any(s.get("test") for s in i["steps"]) else "No"] for i in ap["items"]]
        blocks = [kpis([("Plan", ap["history_item"] or "Workbook plan", ("consultation " + dt(ap["consultation"])) if ap.get("consultation") else "consultation date not stored"),
                        ("Total financial impact", inr(ap["total_financial_impact"]) if ap.get("total_financial_impact") is not None else "Not stored", ""), ("Status", ap["status"] or "Not stored", "")]),
                  table("Action plan items", ["Category", "Financial impact", "Execute by", "Steps", "Looks like test text"], rows)]
        facts = {"plan": ap["history_item"], "total_impact": ap["total_financial_impact"], "status": ap["status"],
                 "items": [{"category": i["category"], "impact": i["impact"], "execute_by": i["execute_by"], "steps": len(i["steps"])} for i in ap["items"]]}
        test = any(st.get("test") for i in ap["items"] for st in i["steps"])
        if not test:
            blocks.append(lst("Steps", [f"{i['category']}: {st['text']}" + (f" ({inr(st['amount'])})" if st.get("amount") else "") for i in ap["items"] for st in i["steps"]]))
            facts["steps"] = [{"category": i["category"], "text": st["text"], "amount": st.get("amount"), "status": st.get("status")} for i in ap["items"] for st in i["steps"]]
            return Answer(blocks=blocks, facts=facts, areas=["actions"],
                          lead=f"The stored action plan for {fn} has {len(ap['items'])} item{'s' if len(ap['items']) != 1 else ''} with {sum(len(i['steps']) for i in ap['items'])} steps.",
                          sowhat="The steps are listed below as stored in the workbook.",
                          ask="Lead: what the stored action plan contains (count of items and steps, status). So what: the two or three most important steps in plain words, as stored. Do not add actions.",
                          alts=["followup", "top3", "holistic"])
        return Answer(status="partial", blocks=blocks, facts=facts, areas=["actions"], gaps=["The stored action text looks like test entries"],
                      lead=f"Plan {ap['history_item']} lists {len(ap['items'])} action items with a total financial impact of {inr(ap['total_financial_impact'])}, awaiting approval.",
                      sowhat="The step text and amounts look like test entries, so the plan needs rewriting before it is used.",
                      ask="Lead: what the stored action plan contains (count, total impact, status). So what: that the text looks like test entries and the amounts do not match the impacts, so it needs rewriting.",
                      alts=["followup", "top3", "dataq"])
    rk = an.ranked(c)[:3]
    items = [f"{r['metric']}: {an.why(r)}" for r in rk] + an.estate_gaps(c)
    blocks = [note("gap", "No action plan stored", "No action plan has been approved or saved for this customer."),
              lst("Open items found from the data (not an approved plan)", items)]
    return Answer(status="partial", blocks=blocks, areas=["actions"], gaps=["An approved action plan"],
                  facts={"action_plan": None, "open_items_from_findings": items},
                  lead=f"No action plan is stored for {fn}. The data points to {len(items)} open items.",
                  sowhat="These come from the findings, not from an approved plan.",
                  ask="Lead: that no action plan is stored. So what: the open items found from the data, labelled as findings and not an approved plan.",
                  alts=["followup", "top3", "holistic"])


# ======================================================================
# NEXT MEETING / RIA SUPPORT / LEARN
# ======================================================================
@h("renewal")
def renewal(c, ctx):
    fn, pr = first(c), c["profile"]
    if not pr.get("valid_till"):
        return Answer(status="blocked", reason="No renewal date or plan data is stored for this customer.",
                      gaps=["Renewal date", "Plan and fee", "Progress snapshots over time"], alts=["brief", "top3", "cview"])
    vt = datetime.fromisoformat(pr["valid_till"]).date()
    days = (vt - datetime.now().date()).days
    t = c["fbs"]["trend"]
    vals = t.get("values") or []
    mh = c.get("meeting_history") or []
    impact = sum(m["total_financial_impact"] or 0 for m in mh)
    ap = c.get("action_plan")
    steps = sum(len(i["steps"]) for i in ap["items"]) if ap else 0
    pay = (pr.get("payments") or [None])[-1]
    rows = [["Plan", f"{pr.get('tier') or '–'}, cycle {pr.get('cycle') or '–'}"], ["Renewed on", dt(pr["renewed"]) if pr.get("renewed") else "–"],
            ["Valid till", dt(pr["valid_till"])], ["Days to renewal", str(days)],
            ["FBS", f"{n(vals[0])} in {t['quarters'][0]} to {n(vals[-1])} in {t['quarters'][-1]}" if len(vals) > 1 else n(c["fbs"]["score"])],
            ["Past meetings", f"{len(mh)}, total financial impact {inr(impact)}" if mh else "None stored"],
            ["Action plan", f"{steps} steps stored" if ap else "None stored"], ["Last payment", f"{inr(pay['amount'])} on {dt(pay['date'])}" if pay else "Not stored"]]
    blocks = [kpis([("Renewal due", dt(pr["valid_till"]), f"in {days} days" if days >= 0 else f"{-days} days ago"), ("FBS now", n(c["fbs"]["score"]), c["fbs"]["band"] + " band"),
                    ("Financial impact so far", inr(impact), f"{len(mh)} meetings")]),
              table("What to show at renewal", ["Item", "Detail"], rows)]
    facts = {"valid_till": dt(pr["valid_till"]), "days_to_renewal": days, "tier": pr.get("tier"), "fbs_now": c["fbs"]["score"], "fbs_history": dict(zip(t.get("quarters") or [], vals)),
             "meetings": mh, "total_financial_impact": impact, "action_plan_steps": steps, "last_payment": pay}
    lead = f"{poss(fn)} plan is valid till {dt(pr['valid_till'])}, {days} days from today" + (f", and the meetings so far show a financial impact of {inr(impact)}." if impact else ".")
    sw = (f"The FBS moved from {n(vals[0])} to {n(vals[-1])} over the last quarter; open with what has been done and what is still pending." if len(vals) > 1
          else "Open with what has been done and what is still pending.")
    return Answer(blocks=blocks, facts=facts, areas=["fbs", "actions", "payments"], lead=lead, sowhat=sw, cacheable=False,
                  ask="Lead: when the plan renews and the value shown so far (financial impact of meetings). So what: the FBS movement and what to cover in the renewal talk. Use only the fact pack.",
                  alts=["cview", "changed", "actions"])


@h("platform")
def platform(c, ctx):
    return Answer(status="blocked", reason="Help content for using EOS is not loaded, so I cannot give reliable steps.", gaps=["Approved EOS help content"], alts=["learn_aaa", "learn_holistic", "findclients"])


@h("yields")
def yields(c, ctx):
    fn = first(c)
    ov = c.get("one_view") or {}
    items = c["assets"]["items"]
    if not ov.get("vua") or not any(i.get("growth_pct") is not None for i in items):
        return Answer(status="blocked", reason="No yield or VUA (value under advice) data is stored.", gaps=["Portfolio yield", "VUA"], alts=["networth", "concentration", "brief"])
    inv = [i for i in items if i["class"] != "Real Estate"]
    tot_inv = sum(i["value"] for i in inv)
    tot = sum(i["value"] for i in items)
    wy = lambda xs, t_: round(sum(i["value"] * (i["growth_pct"] or 0) for i in xs) / t_, 2) if t_ else 0
    y_all, y_inv = wy(items, tot), wy(inv, tot_inv)
    blocks = [kpis([("Value under advice (VUA)", inr(ov["vua"]), "1 View"), ("Investable assets", inr(tot_inv), "property not counted"),
                    ("Expected yield, investable", pct(y_inv, 2), "a year, workbook growth rates"), ("Expected yield, all assets", pct(y_all, 2), "a year")]),
              table("Expected growth by holding", ["Holding", "Class", "Value", "Growth rate"],
                    [[i["name"], i["class"], inr(i["value"]), pct(i["growth_pct"], 1)] for i in sorted(items, key=lambda x: -x["value"])],
                    "Growth rates are the workbook's assumptions for each asset, not returns earned."),
              note("info", "Not a realised return", "The yield here is the value-weighted growth rate the workbook assumes. Returns actually earned are not stored.")]
    facts = {"vua": ov["vua"], "investable_assets": tot_inv, "all_assets": tot, "expected_yield_investable_pct": y_inv, "expected_yield_all_pct": y_all,
             "one_view": ov}
    return Answer(blocks=blocks, facts=facts, areas=["assets"], cacheable=True,
                  lead=f"{poss(fn)} value under advice is {inr(ov['vua'])}, and the workbook's growth rates give an expected yield of {pct(y_inv, 2)} a year on investable assets.",
                  sowhat="This is the assumed growth rate, not a return earned; realised returns are not stored.",
                  ask="Lead: the VUA and the expected yield on investable assets. So what: that it is the workbook's assumed growth, not a realised return. Use only the fact pack.",
                  alts=["networth", "concentration", "payments"])


@h("payments")
def payments(c, ctx):
    rows, fx = [], []
    today = datetime.now().date()
    for cc in ctx["customers"].values():
        pr = cc["profile"]
        for pmt in pr.get("payments") or []:
            d_ = datetime.fromisoformat(pmt["date"]).date()
            vt = datetime.fromisoformat(pr["valid_till"]).date() if pr.get("valid_till") else None
            fx.append({"client": cc["meta"]["name"], "date": dt(pmt["date"]), "amount": pmt["amount"], "for": pmt["for"], "this_month": (d_.year, d_.month) == (today.year, today.month),
                       "valid_till": dt(pr["valid_till"]) if vt else None, "renews_in_days": (vt - today).days if vt else None})
    if not fx:
        return Answer(status="blocked", reason="No payment data is stored.", gaps=["Client payments and dues"], alts=["findclients", "learn_aaa", "learn_holistic"])
    fx.sort(key=lambda x: x["renews_in_days"] if x["renews_in_days"] is not None else 9999)
    paid = [x for x in fx if x["this_month"]]
    due = [x for x in fx if x["renews_in_days"] is not None and 0 <= x["renews_in_days"] <= 90]
    blocks = [kpis([("Paid this month", str(len(paid)), today.strftime("%B %Y")), ("Renewals in the next 90 days", str(len(due)), ""),
                    ("Clients with payments stored", str(len(fx)), "")]),
              table("Payments and renewals", ["Client", "Last payment", "Amount", "For", "Plan valid till", "Renews in"],
                    [[x["client"], x["date"], inr(x["amount"]), x["for"], x["valid_till"] or "–", f"{x['renews_in_days']} days" if x["renews_in_days"] is not None else "–"] for x in fx],
                    "Only the clients loaded in this build are listed.")]
    lead = (f"{len(paid)} client{'s have' if len(paid) != 1 else ' has'} paid this month: " + ", ".join(x["client"] for x in paid) + "." if paid
            else f"No client has paid this month. The {len(fx)} stored payments are renewal fees from earlier months.")
    sw = ("Renewals due in the next 90 days: " + ", ".join(f"{x['client']} ({x['valid_till']})" for x in due) + "." if due else "No renewal is due in the next 90 days.")
    return Answer(status="partial", blocks=blocks, areas=["payments"], cacheable=False, gaps=["Only the clients loaded in this build"],
                  facts={"payments": fx, "paid_this_month": [x["client"] for x in paid], "renewals_next_90_days": [x["client"] for x in due], "month": today.strftime("%B %Y")},
                  lead=lead, sowhat=sw,
                  ask="Lead: who paid this month (or that nobody did). So what: the renewals due in the next 90 days. Use only the fact pack.",
                  alts=["yields", "findclients", "renewal"])


@h("findclients")
def findclients(c, ctx):
    text = (ctx.get("text") or "").lower()
    m = re.search(r"(?:less than|under|below|<)\s*(\d+(?:\.\d+)?)\s*months?", text)
    limit = float(m.group(1)) if m else None
    rows, fx = [], []
    for cc in ctx["customers"].values():
        e = an.emergency(cc)
        hl = an.health(cc)
        match = (e["months"] is not None and limit is not None and e["months"] < limit)
        fx.append({"name": cc["meta"]["name"], "fbs": cc["fbs"]["score"], "band": cc["fbs"]["band"], "emergency_months": e["months"],
                   "health_cover": hl["existing"], "will": cc["estate"]["will"], "matches_filter": match if limit is not None else None})
        rows.append([cc["meta"]["name"], n(cc["fbs"]["score"]), cc["fbs"]["band"], n(e["months"]) + " months", inr(hl["existing"]), ("Not recorded" if cc["estate"]["will"] is None else "Yes" if cc["estate"]["will"] else "No")] + ([("Yes" if match else "No")] if limit is not None else []))
    cols = ["Client", "FBS", "Band", "Emergency cover", "Health cover", "Will"] + (["Matches"] if limit is not None else [])
    blocks = [table("Clients stored here", cols, rows, (f"Filter: emergency cover under {n(limit)} months. " if limit is not None else "") + "Only the clients loaded in this build are searched.")]
    matched = [x["name"] for x in fx if x["matches_filter"]]
    lead = (f"{len(matched)} of {len(fx)} stored clients have under {n(limit)} months of emergency cover: {', '.join(matched) or 'none'}." if limit is not None
            else f"{len(fx)} clients are stored; here are their key figures.")
    return Answer(status="partial", blocks=blocks, areas=[], cacheable=False, gaps=["Only the two clients loaded in this build"],
                  facts={"clients": fx, "filter_months": limit}, lead=lead, sowhat="Only the clients loaded in this build are searched, not your full client list.",
                  ask="Lead: how many clients match the filter and who they are (or the key figures if there is no filter). So what: that only the stored clients are searched.",
                  alts=["emergency", "top3", "brief"])


def _journey_blocks():
    tabs = {}
    for m in META:
        tabs.setdefault(m["tab"], []).append(m["title"])
    return tabs


@h("learn_aaa")
def learn_aaa(c, ctx):
    tabs = _journey_blocks()
    rows = [["Assess", "Understand the customer: Money Sign, FBS, data check, what changed since last time", ", ".join(t for t in tabs.get("Assess", [])[:4])],
            ["Advise", "Three pillars first (Emergency Planning, Expense and Liability Management, Asset Allocation), then holistic plans", f"{sum(1 for m in META if m['tab'] == 'Advise')} prompts"],
            ["Act", "Turn the advice into follow-ups, a call note and open actions", ", ".join(tabs.get("Act", []))]]
    blocks = [table("The Assess, Advise, Act cycle", ["Step", "What happens", "Where the assistant helps"], [[a, b, fill(d, None)] for a, b, d in rows]),
              note("info", "Journey", "Discovery (no assistant) → Assess → Advise → Act → Next meeting, where the cycle repeats → Renewal.")]
    return Answer(blocks=blocks, areas=[], cacheable=True,
                  facts={"journey": ["Discovery (no assistant)", "Assess", "Advise", "Act", "Next meeting (cycle repeats)", "Renewal"],
                         "pillars": ["Emergency Planning", "Expense and Liability Management", "Asset Allocation"],
                         "steps": [{"step": a, "what": b} for a, b, d in rows]},
                  lead="The cycle is Assess, Advise, Act: understand the customer, advise on the three pillars, then turn advice into actions.",
                  sowhat="At the next meeting the cycle repeats, and renewal closes the journey.",
                  ask="Lead: what the Assess, Advise, Act cycle is in plain words. So what: where it repeats (next meeting) and ends (renewal). Use only the journey and steps given; this is sample wording until approved text is loaded.",
                  alts=["learn_holistic", "findclients", "platform"])


@h("learn_holistic")
def learn_holistic(c, ctx):
    pillars = ["Emergency Planning", "Expense and Liability Management", "Asset Allocation"]
    blocks = [lst("The three pillars", pillars), note("info", "Sample wording", "This explanation is general until approved EOS text is loaded.")]
    facts = {"pillars": pillars, "then": "holistic plans (tax, retirement and goals, will and estate)"}
    if c:
        gs = an.group_scores(c)
        blocks.append(table(f"Example: {first(c)}'s pillar scores", ["Pillar", "Score"], [[l, n(ts)] for l, g, w, ts, wa in gs]))
        facts["example_customer"] = {"first_name": first(c), "pillar_scores": [{"name": l, "score": ts} for l, g, w, ts, wa in gs]}
    return Answer(blocks=blocks, areas=[], facts=facts,
                  lead="Holistic planning looks at the whole financial picture together: first the three pillars, then the plans that sit on top of them.",
                  sowhat="Fix the foundation (emergency cover, expenses and loans, asset allocation) before advising on tax, retirement or estate.",
                  ask="Lead: what holistic planning is, in plain words. So what: why the three pillars come first. If an example customer is given, use their pillar scores as the example. Keep it general; do not describe EOS features beyond the facts.",
                  alts=["learn_aaa", "holistic", "findclients"])


# ======================================================================
# ADDED FROM THE WORKBOOKS: six prompts the data supports
# ======================================================================
@h("life_policy")
def life_policy(c, ctx):
    fn, l = first(c), an.life(c)
    ev = l["eval"]
    tr, t = ev["traditional"], ev["term"]
    if tr["policies"] == 0:
        return Answer(status="na", areas=["insurance"],
                      reason=f"{fn} has no traditional policy in the workbook, so there is nothing to surrender. The advice for {fn} is to add term cover, which the life cover answer covers.",
                      alts=["life", "life_whatif", "health"])
    after_cut = l["excess"]
    rows = [["Cover", inr(tr["sum_assured"]) + " (traditional)", inr(t["ideal"]) + " (term, equal to the ideal)"],
            ["Premium a year", inr(tr["premium"]), "about " + inr(t["additional_premium"])],
            ["Premium impact", "", f"about {inr(ev['premium_impact'])} saved a year"]]
    blocks = [kpis([("Traditional cover", inr(tr["sum_assured"]), f"{tr['policies']} policy, premium {inr(tr['premium'])}"),
                    ("Term cover recommended", inr(t["additional"]), "existing term cover " + inr(t["existing"])),
                    ("Premium saved", inr(ev["premium_impact"]), "a year, about"),
                    ("Workbook rating", ev["rating"], "")]),
              table("Today against the workbook's advice", ["", "Today: keep the traditional policy", "Advice: surrender and add term"], rows,
                    "Premium figures for term cover are the workbook's estimate."),
              note("info", "What changes in cover", f"Cover would fall from {inr(tr['sum_assured'])} to {inr(t['ideal'])}. That is {inr(after_cut)} lower, and it brings cover to the ideal of {inr(l['ideal'])}."),
              note("gap", "Not stored", "Surrender value, surrender charges, maturity benefits, policy term and the health check for new term cover are not in the workbook. They decide whether surrendering makes sense, so the RIA must check them first.")]
    facts = {"traditional": tr, "term": t, "ideal_life_cover": l["ideal"], "premium_impact": ev["premium_impact"], "premium_impact_meaning": ev["premium_impact_meaning"],
             "cover_reduction_if_surrendered": after_cut, "rating": ev["rating"],
             "not_stored": ["surrender value", "surrender charges", "maturity benefits", "policy term", "health check for new term cover"]}
    return Answer(status="partial", blocks=blocks, facts=facts, areas=["insurance"],
                  gaps=["Surrender value and charges", "Policy term and maturity benefits"],
                  lead=f"The workbook advises {fn} to surrender the traditional policy ({inr(tr['sum_assured'])} cover, premium {inr(tr['premium'])}) and add {inr(t['additional'])} of term cover for about {inr(t['additional_premium'])} a year.",
                  sowhat=f"That saves about {inr(ev['premium_impact'])} a year and brings cover down to the ideal of {inr(l['ideal'])}. Surrender value and charges are not stored, so check them before advising.",
                  ask="Lead: what the workbook advises (surrender the traditional policy, add term cover) with the premium figures. So what: the premium saved, that cover falls to the ideal, and that surrender value, charges and maturity benefits are not stored so the RIA must check them. Do not say the surrender is a good or bad idea and do not name products.",
                  alts=["life", "life_whatif", "top3"])


@h("commission")
def commission(c, ctx):
    fn, cl = first(c), c.get("commission_loss")
    if not cl:
        return Answer(status="blocked", areas=["insurance"],
                      reason=f"No commission loss data is stored for {fn}. The workbook does not show it.",
                      gaps=["Commission loss page for this customer"], alts=["life", "concentration", "top3"])
    p = cl["projection"]
    nv = lambda v: inr(v) if v is not None else "Not shown"
    blocks = [kpis([("Loss till date", "about " + inr(cl["consolidated_till_date"]), "all products"),
                    ("From insurance", "about " + inr(cl["insurance_till_date"]), "traditional policy"),
                    ("From mutual funds", nv(cl["mutual_funds"]) if cl["mutual_funds"] is not None else "Not shown", "")]),
              table("Projected commission loss, as shown on the page", ["Horizon", "Amount"],
                    [["5 years", "about " + nv(p["5y"])], ["10 years", "about " + nv(p["10y"])], ["20 years", nv(p["20y"])]],
                    cl["note"])]
    facts = {"till_date": cl["consolidated_till_date"], "insurance_till_date": cl["insurance_till_date"], "mutual_funds": cl["mutual_funds"],
             "projection_5y": p["5y"], "projection_10y": p["10y"], "projection_20y": p["20y"], "note": cl["note"]}
    return Answer(blocks=blocks, facts=facts, areas=["insurance"],
                  lead=f"The workbook shows about {inr(cl['consolidated_till_date'])} of commission loss for {fn} till date, all from the traditional insurance policy.",
                  sowhat=f"The page projects about {inr(p['5y'])} over 5 years and about {inr(p['10y'])} over 10 years. These are rounded figures; there is no 20-year figure.",
                  ask="Lead: the commission loss till date and that all of it is from the traditional insurance policy. So what: the 5-year and 10-year projections as shown, and that the figures are approximate and there is no 20-year figure. Do not explain how commission works or compare products.",
                  alts=["life_policy", "life", "concentration"])


@h("mf_check")
def mf_check(c, ctx):
    fn, mf = first(c), c["mutual_funds"]
    if mf.get("holdings") and len(mf["holdings"]) > 1:
        return _mf_many(c, fn, mf)
    if mf.get("holdings"):
        hd = mf["holdings"][0]
        cc = mf["cumulative_expense_cost"]
        a = mf["allocation"]
        blocks = [kpis([("Fund", hd["scheme"], f"{hd['plan']} plan, {hd['type']}"),
                        ("Expense ratio", pct(hd["expense_ratio_pct"], 2), "a year"),
                        ("Fund score", n(hd["score"]), hd["quality"].title() + " quality")]),
                  table("Expense cost over time (cumulative, as shown on the page)", ["Horizon", "Cost"],
                        [[k.replace("y", " year" if k == "1y" else " years"), inr(v)] for k, v in cc.items()],
                        "The page's growth and SIP assumptions are not stored."),
                  table("Fund holdings", ["Scheme", "Value", "SIP", "Expense ratio"],
                        [[hd["scheme"], inr(hd["current_value"]), inr(hd["sip"]) + " a month", pct(hd["expense_ratio_pct"], 2)]]),
                  bars("Mix of the fund portfolio", [("Equity", a["equity_pct"], 100, pct(a["equity_pct"], 0), "neutral"), ("Debt", a["debt_pct"], 100, pct(a["debt_pct"], 0), "neutral"), ("Other", a["other_pct"], 100, pct(a["other_pct"], 0), "neutral")]),
                  note("gap", "Overlap cannot be checked", f"{fn} holds one fund, so there is no second fund to compare for overlap."),
                  note("info", "Page message", f"The page says: \"{mf['page_message']}\". The fund itself is scored {hd['score']} ({hd['quality'].title()} quality), so read the message with that in mind.")]
        facts = {"holding": hd, "cumulative_expense_cost": cc, "allocation": a, "market_cap": mf["market_cap"], "page_message": mf["page_message"], "data_as_of": mf["data_as_of"], "overlap": "one fund only, no overlap to check"}
        return Answer(status="partial", blocks=blocks, facts=facts, areas=["mf", "assets"], gaps=["Overlap needs at least two funds"],
                      lead=f"{fn} holds one mutual fund, {hd['scheme']} ({hd['plan']} plan), with an expense ratio of {pct(hd['expense_ratio_pct'], 2)} and a fund score of {n(hd['score'])}.",
                      sowhat=f"The page puts the cumulative expense cost at {inr(cc['5y'])} over 5 years and {inr(cc['10y'])} over 10 years. With one fund, overlap cannot be checked.",
                      ask="Lead: the fund held, its expense ratio and score. So what: the cumulative expense cost over 5 and 10 years from the page, and that overlap cannot be checked with one fund. Do not recommend a fund or a switch.",
                      alts=["concentration", "networth", "top3"])
    ov = mf.get("overlap_top5") or []
    if not ov:
        return Answer(status="blocked", areas=["mf"], reason=f"No mutual fund data is stored for {fn}." + (" " + mf["status"] if mf.get("status") else ""), gaps=["Mutual fund portfolio"], alts=["concentration", "networth", "top3"])
    blocks = [kpis([("Highest overlap", pct(max(o["overlap_pct"] for o in ov), 0), "between two funds"), ("Pairs shown", str(len(ov)), "top overlaps on the page")]),
              table("Fund pairs with the most overlap", ["Fund", "Overlaps with", "Overlap"], [[o["fund_a"], o["fund_b"], pct(o["overlap_pct"], 0)] for o in ov],
                    "Overlap is as reported on the page. Holdings and expense ratios of these funds are not stored."),
              note("gap", "Expense cost not available", "The mutual fund portfolio table shows No Data, so expense ratios and the cost over time cannot be shown.")]
    top = max(ov, key=lambda o: o["overlap_pct"])
    facts = {"overlap_pairs": ov, "highest_overlap": top, "portfolio_table": mf["portfolio_table"], "expense_cost": "not available"}
    return Answer(status="partial", blocks=blocks, facts=facts, areas=["mf", "assets"], gaps=["Fund holdings and expense ratios (portfolio table says No Data)"],
                  lead=f"The highest overlap among {poss(fn)} funds is {pct(top['overlap_pct'], 0)}, between {top['fund_a']} and {top['fund_b']}.",
                  sowhat="Expense ratios and the cost over time are not stored, because the portfolio table shows No Data. Only the overlap pairs can be shown.",
                  ask="Lead: the pair with the highest overlap and the percentage. So what: that expense cost over time cannot be shown because the portfolio table has no data, and that only the overlap pairs are available. Do not recommend a fund or a switch.",
                  alts=["concentration", "networth", "top3"])


def _mf_many(c, fn, mf):
    hs = sorted(mf["holdings"], key=lambda h: -h["current_value"])
    tot = mf.get("portfolio_total") or {}
    ov = mf.get("overlap_top5") or []
    top = max(ov, key=lambda o: o["overlap_pct"] or 0) if ov else None
    regular = [h for h in hs if (h.get("plan") or "").lower() == "regular"]
    low = [h for h in hs if (h.get("quality") or "") == "LOW"]
    cc = mf.get("cumulative_expense_cost") or {}
    blocks = [kpis([("Funds held", str(len(hs)), mf.get("page_message") or ""),
                    ("Portfolio expense ratio", pct(tot.get("expense_ratio_pct"), 2) if tot.get("expense_ratio_pct") is not None else "–", "weighted, a year"),
                    ("Portfolio score", n(tot.get("score")), mf.get("average_score_label") or ""),
                    ("Highest overlap", pct(top["overlap_pct"], 0) if top else "–", f"{top['fund_a']} / {top['fund_b']}" if top else "")]),
              table("Fund holdings, largest first", ["Scheme", "Plan", "Type", "Value", "SIP", "Expense ratio", "Score"],
                    [[h["scheme"], h.get("plan") or "–", h.get("type") or "–", inr(h["current_value"]), inr(h["sip"]), pct(h["expense_ratio_pct"], 2) if h["expense_ratio_pct"] is not None else "–",
                      n(h["score"]) if h["score"] is not None else "–"] for h in hs],
                    f"As shown on the page ({mf.get('data_as_of') or 'date not stored'}).")]
    if cc:
        blocks.append(table("Expense cost over time (cumulative, as shown on the page, rounded)", ["Horizon", "Cost"], [[k, inr(v)] for k, v in cc.items() if v is not None]))
    if ov:
        blocks.append(table("Fund pairs with the most overlap", ["Fund", "Overlaps with", "Overlap"], [[o["fund_a"], o["fund_b"], pct(o["overlap_pct"], 0)] for o in ov]))
    if regular:
        blocks.append(note("info", "Regular plans", f"{len(regular)} fund{'s are' if len(regular) > 1 else ' is'} in a Regular plan: " + ", ".join(h["scheme"] for h in regular) + "."))
    facts = {"funds": len(hs), "page_message": mf.get("page_message"), "portfolio_total": tot, "holdings": [{k: h[k] for k in ("scheme", "plan", "type", "current_value", "sip", "expense_ratio_pct", "score", "quality")} for h in hs],
             "highest_overlap": top, "overlap_pairs": ov, "regular_plans": [h["scheme"] for h in regular], "low_quality": [h["scheme"] for h in low],
             "cumulative_expense_cost_rounded": cc, "data_as_of": mf.get("data_as_of")}
    lead = f"{fn} holds {len(hs)} mutual funds worth {inr(tot.get('value') or sum(h['current_value'] for h in hs))}" + (f", with a weighted expense ratio of {pct(tot['expense_ratio_pct'], 2)}" if tot.get("expense_ratio_pct") is not None else "") + "."
    sw = (f"The page advises: {mf['page_message']}. " if mf.get("page_message") else "") + (f"The highest overlap is {pct(top['overlap_pct'], 0)}, between {top['fund_a']} and {top['fund_b']}." if top else "")
    return Answer(blocks=blocks, facts=facts, areas=["mf", "assets"], lead=lead, sowhat=sw.strip(),
                  ask="Lead: how many funds, their total value and the weighted expense ratio. So what: what the page advises (consolidation), the highest overlap, and any Regular plans or low-quality funds. Do not recommend a specific fund or a switch.",
                  alts=["concentration", "commission", "networth"])


@h("good_debt")
def good_debt(c, ctx):
    fn, lb = first(c), c["liabilities"]
    s = lb["suggested"]
    row = lambda lab, k: [lab, f"{inr(s[k]['loan'][0])} to {inr(s[k]['loan'][1])}", f"{inr(s[k]['emi'][0])} to {inr(s[k]['emi'][1])}"]
    blocks = [kpis([("Good debt range", f"{short(s['good']['loan'][0])} to {short(s['good']['loan'][1])}", "suggested loan amount"),
                    ("Matching EMI", f"{inr(s['good']['emi'][0])} to {inr(s['good']['emi'][1])}", ""),
                    ("Credit score", n(lb["credit_score"]), "")]),
              table("Suggested loan ranges (workbook)", ["Type", "Loan amount", "EMI"], [row("Good debt", "good"), row("Bad debt", "bad"), row("Total", "total")],
                    "Good and bad are the workbook's own classification.")]
    existing = lb["items"]
    if existing:
        e = existing[0]
        blocks.append(table("Existing loan", ["Loan", "Outstanding", "EMI"], [[e["name"], inr(e["outstanding"]), inr(e["emi"])]],
                            "The workbook does not say whether the suggested range is on top of this loan or includes it, so it is not netted."))
    else:
        blocks.append(note("info", "Existing loans", f"{fn} has no loan, so the full range is available."))
    facts = {"good": s["good"], "bad": s["bad"], "total": s["total"], "credit_score": lb["credit_score"], "emi_burden_note": lb["emi_burden_note"],
             "existing_loans": [{"name": e["name"], "outstanding": e["outstanding"], "emi": e["emi"]} for e in existing],
             "range_vs_existing_loan": "not stated in the workbook" if existing else "no existing loan"}
    lead = f"The workbook suggests {fn} can take good debt of {inr(s['good']['loan'][0])} to {inr(s['good']['loan'][1])}, with an EMI of {inr(s['good']['emi'][0])} to {inr(s['good']['emi'][1])}."
    if existing:
        return Answer(status="partial", blocks=blocks, facts=facts, areas=["liabilities"], gaps=["Whether the suggested range is on top of the existing loan"],
                      lead=lead, sowhat=f"{fn} already has a loan of {inr(existing[0]['outstanding'])} outstanding. The workbook does not say whether the range includes it, so confirm before using the numbers.",
                      ask="Lead: the good debt loan and EMI range. So what: the existing loan and that the workbook does not say whether the range is on top of it. Do not advise taking or avoiding a loan.",
                      alts=["cashflow", "emergency", "networth"])
    return Answer(blocks=blocks, facts=facts, areas=["liabilities"], lead=lead,
                  sowhat=f"{fn} has no loan today, and a credit score of {n(lb['credit_score'])}. The bad debt range is small, {inr(s['bad']['loan'][0])} to {inr(s['bad']['loan'][1])}.",
                  ask="Lead: the good debt loan and EMI range. So what: that there is no existing loan, the credit score and the small bad debt range. Do not advise taking a loan.",
                  alts=["cashflow", "emergency", "networth"])


@h("card_fit")
def card_fit(c, ctx):
    fn, cc = first(c), c.get("credit_card")
    if not cc and c.get("credit_cards"):
        names = c["credit_cards"]
        return Answer(status="partial", areas=[], gaps=["Card evaluation (fees, rewards, lounge access)", "Spend by category"],
                      blocks=[lst(f"Credit cards on file ({len(names)})", names),
                              note("gap", "Fit cannot be measured", "Only the card names are stored. Fees, rewards and the customer's spend by category are not, so the fit cannot be judged.")],
                      facts={"cards": names, "count": len(names), "card_details": "not stored", "spend_by_category": "not stored"},
                      lead=f"{fn} holds {len(names)} credit card{'s' if len(names) != 1 else ''}: {', '.join(names)}.",
                      sowhat="Only the names are stored, so I cannot say how well the rewards match the spending.",
                      ask="Lead: how many cards and which. So what: that only names are stored, so fit with spending cannot be judged. Do not recommend a card.",
                      alts=["cashflow", "good_debt", "top3"])
    if not cc:
        return Answer(status="blocked", areas=[], reason=f"No credit card is stored for {fn}, and the card evaluation is not in the workbook.",
                      gaps=["Credit card on file", "Card evaluation page"], alts=["cashflow", "good_debt", "top3"])
    exp = c["expense"]
    blocks = [kpis([("Card", cc["name"], ""), ("Annual fee", cc["annual_fee"], ""), ("Reward value", cc["rewards"], "")]),
              table("Rewards by spend type", ["Spend type", "Reward"], [[k, v] for k, v in cc["earn"].items()]),
              table("Lounge access", ["Type", "Access"], [["Domestic", cc["lounge"]["domestic"]], ["International", cc["lounge"]["international"]]]),
              lst("The workbook says this card suits", cc["best_for"]),
              note("gap", "Fit cannot be measured", f"{fn}'s expenses are booked as one Miscellaneous line ({inr(exp['annual']['miscellaneous'])} a year) with no split by spend type, so rewards cannot be matched to how the card is used. Card spend is not stored either.")]
    facts = {"card": cc, "credit_score": c["liabilities"]["credit_score"], "expense_split": exp.get("note"), "miscellaneous_expense_a_year": exp["annual"]["miscellaneous"],
             "card_spend": "not stored"}
    return Answer(status="partial", blocks=blocks, facts=facts, areas=[], gaps=["Spend by category", "Card spend"],
                  lead=f"{fn} holds the {cc['name']}, with an annual fee of {cc['annual_fee']}. The workbook lists it as best for {', '.join(cc['best_for']).lower()}.",
                  sowhat="Expenses are booked as one Miscellaneous line and card spend is not stored, so I cannot say how well the rewards match actual spending.",
                  ask="Lead: the card held, its annual fee and what the workbook says it is best for. So what: that expenses are one Miscellaneous line and card spend is not stored, so the fit with actual spending cannot be measured. Do not recommend another card.",
                  alts=["cashflow", "good_debt", "top3"])


# ======================================================================
# INDIA MACRO RESEARCH (general prompts: no customer needed)
# ======================================================================
from datetime import timedelta
from statistics import median

IMP = {"high": "High", "medium": "Medium", "low": "Low"}
IMP_COLOUR = {"high": "red", "medium": "amber", "low": "green"}


def _today():
    return datetime.now().date()


def _has(alias, t):
    return re.search(r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])", t) is not None


def _dd(s):
    return datetime.fromisoformat(s).date()


def _short_day(d):
    return f"{d.day} {d.strftime('%b')}"


def _long_day(d):
    return f"{d.strftime('%A')}, {d.day} {d.strftime('%B %Y')}"


def _sp(v, d=1):
    return f"{v:+.{d}f}%"


# ---------------- calendar ----------------
def _cal():
    return store.macro.get("calendar", {"events": [], "groups": [], "label": ""})


def _ev_status(e, today):
    d = _dd(e["date"])
    has_actual = bool(e.get("detail", {}).get("actual"))
    if d < today or (d == today and has_actual):
        return "Released"
    if d == today:
        return "Due today"
    return "Upcoming"


def _ev_match(t, cal):
    """Events named in the question. The longest matching name wins, so 'cpi food' beats 'cpi'."""
    cands = []
    for e in cal["events"]:
        for a in e["aliases"]:
            if _has(a, t):
                cands.append((len(a), [e["id"]]))
    for g in cal["groups"]:
        for a in g["aliases"]:
            if _has(a, t):
                cands.append((len(a), list(g["events"])))
    if not cands:
        return []
    top = max(c[0] for c in cands)
    ids = []
    for ln, es in cands:
        if ln == top:
            ids += [i for i in es if i not in ids]
    order = [e["id"] for e in cal["events"]]
    return sorted(ids, key=order.index)


def _cal_filters(t, today):
    f = {"impact": [], "when": None, "day": None, "label": []}
    if "impact" in t or re.search(r"(?<![a-z])(red|amber|green)(?![a-z])", t):
        for k, ws in (("high", ("high", "red")), ("medium", ("medium", "amber", "moderate")), ("low", ("low", "green"))):
            if any(_has(w, t) for w in ws):
                f["impact"].append(k)
    sun = today - timedelta(days=(today.weekday() + 1) % 7)      # the calendar week starts on Sunday
    if _has("today", t):
        f["when"] = ("range", today, today, "today")
    elif "next week" in t:
        f["when"] = ("range", sun + timedelta(days=7), sun + timedelta(days=13), "next week")
    elif "this week" in t:
        f["when"] = ("range", sun, sun + timedelta(days=6), "this week")
    elif re.search(r"what'?s next|what is next|next (release|event|data)", t):
        f["when"] = ("next", None, None, "next release")
    elif re.search(r"\b(upcoming|coming|ahead|remaining|still|yet|left|pending|due|later|rest of)\b", t):
        f["when"] = ("range", today + timedelta(days=1), _dd(_cal()["events"][-1]["date"]) if _cal()["events"] else today, "still to come")
    elif re.search(r"\b(released|already|so far|past|published|latest)\b", t):
        f["when"] = ("range", _dd(_cal()["events"][0]["date"]) if _cal()["events"] else today, today, "already released")
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s*(?:of\s+)?oct(?:ober)?\b", t) or re.search(r"\boct(?:ober)?\s+(\d{1,2})(?:st|nd|rd|th)?\b", t)
    if m and 1 <= int(m.group(1)) <= 31:
        f["day"] = int(m.group(1))
    return f


def _cal_rows(evs, today):
    return [[f"{_short_day(_dd(e['date']))}, {_dd(e['date']).strftime('%a')}", e["name"], IMP[e["impact"]], _ev_status(e, today)] for e in evs]


def _cal_table(title, evs, today):
    return table(title, ["Date", "Indicator", "Impact", "Status"], _cal_rows(evs, today),
                 "Impact colours on the calendar: red is high, amber is medium, green is low.")


def _fmt_val(v, unit):
    if unit == "percent":
        return f"{v:.2f}%"
    if unit == "usd_bn":
        return f"${v:,.1f} bn"
    return f"{v:.1f}"


def _chg(prev, act, unit):
    d = round(act - prev, 4)
    if unit == "percent":
        bps = int(round(d * 100))
        return f"{bps:+d} bps", bps
    if unit == "usd_bn":
        return f"{'+' if d >= 0 else '-'}${abs(d):,.1f} bn", round(d, 1)
    return f"{d:+.1f} pts", round(d, 1)


def _detail_view(e, today):
    """Blocks and a fact entry for one event that has stored figures."""
    d = e["detail"]
    unit = d["unit"]
    dt_ = _dd(e["date"])
    name = d.get("indicator_name") or e["name"]
    prev, act = d["previous"], d["actual"]
    cs, cn = _chg(prev["value"], act["value"], unit)
    blocks = [kpis([("Previous", _fmt_val(prev["value"], unit), prev["period"]),
                    ("Actual", _fmt_val(act["value"], unit), act["period"]),
                    ("Change", cs, "")])]
    rows = [["Indicator", name], ["Release", f"{_long_day(dt_)}, {d['time']}"], ["Category", d["category"]], ["Impact", IMP[e["impact"]]]]
    if d.get("link"):
        rows.append(["Source", d["link"]])
    blocks.append(table(f"{e['name']}: about this release", ["Item", "Detail"], rows))
    if d.get("insight"):
        blocks.append(note("info", "Advisor insight", d["insight"]))
    fact = {"indicator": name, "event": e["name"], "release_date": _long_day(dt_), "time": d["time"], "category": d["category"],
            "impact": IMP[e["impact"]], "previous": {"value": prev["value"], "period": prev["period"]},
            "actual": {"value": act["value"], "period": act["period"]}, "change": cs, "change_number": cn,
            "advisor_insight": d.get("insight", "")}
    return blocks, fact, name, cs, prev, act, unit


@h("macro_calendar")
def macro_calendar(c, ctx):
    cal = _cal()
    evs = cal["events"]
    today = _today()
    t = (ctx.get("text") or "").lower()
    label = cal.get("label", "")
    alts = ["market_pe"]
    if not evs:
        return Answer(status="blocked", reason="The macro calendar is not loaded.", alts=alts)
    other = [m for m in ("january", "february", "march", "april", "june", "july", "august", "september", "november", "december") if _has(m, t)]
    if other and not _has("october", t):
        return Answer(status="blocked", cacheable=False, alts=alts, gaps=[f"Calendar for {other[0].title()}"],
                      reason=f"Only the {label} calendar is stored, so {other[0].title()} releases are not available.")
    total = len(evs)
    cnt = {k: sum(1 for e in evs if e["impact"] == k) for k in IMP}
    rel = [e for e in evs if _ev_status(e, today) == "Released"]
    up = [e for e in evs if _ev_status(e, today) != "Released"]
    nxt_day = min((_dd(e["date"]) for e in up), default=None)
    nxt = [e for e in up if _dd(e["date"]) == nxt_day] if nxt_day else []
    base = {"month": label, "today": f"{today.day} {today.strftime('%B %Y')}", "events_total": total,
            "high_impact": cnt["high"], "medium_impact": cnt["medium"], "low_impact": cnt["low"],
            "released_so_far": len(rel), "still_to_come": len(up)}

    ids = _ev_match(t, cal)
    # ---- one or more named indicators ----
    if ids:
        by = {e["id"]: e for e in evs}
        sel = [by[i] for i in ids]
        blocks = [] if (len(sel) == 1 and sel[0].get("detail") and _ev_status(sel[0], today) == "Released") else [_cal_table(f"Matching releases, {label}", sel, today)]
        gaps, facts_ev = [], []
        lead_bits, shown = [], 0
        for e in sel:
            st = _ev_status(e, today)
            if e.get("detail") and st == "Released":
                if shown < 3:
                    bl, fa, name, cs, prev, act, unit = _detail_view(e, today)
                    blocks += bl
                    facts_ev.append(fa)
                    shown += 1
                    lead_bits.append(f"{name} came in at {_fmt_val(act['value'], unit)} for {act['period']} against {_fmt_val(prev['value'], unit)} for {prev['period']}, a change of {cs}.")
            elif st == "Released":
                gaps.append(f"Actual and previous values for {e['name']}")
                facts_ev.append({"event": e["name"], "release_date": _long_day(_dd(e["date"])), "impact": IMP[e["impact"]], "status": "released, figures not stored"})
            else:
                facts_ev.append({"event": e["name"], "release_date": _long_day(_dd(e["date"])), "impact": IMP[e["impact"]], "status": st.lower()})
        if len(sel) == 1 and not lead_bits:
            e = sel[0]
            st = _ev_status(e, today)
            if st == "Released":
                lead_bits.append(f"{e['name']} was due on {_short_day(_dd(e['date']))} and is rated {IMP[e['impact']].lower()} impact, but its figures are not stored.")
            else:
                lead_bits.append(f"{e['name']} is due on {_short_day(_dd(e['date']))} and is rated {IMP[e['impact']].lower()} impact. The figures are not published yet.")
        if len(sel) > 1 and not lead_bits:
            lead_bits.append(f"{len(sel)} releases match: " + "; ".join(f"{e['name']} on {_short_day(_dd(e['date']))}" for e in sel[:5]) + ".")
        lead = " ".join(lead_bits)
        upc = [e for e in sel if _ev_status(e, today) != "Released"]
        if facts_ev and any("insight" in x or "advisor_insight" in x for x in facts_ev):
            sow = "The advisor insight is shown below the figures; read it as context for the conversation, not as a forecast."
        elif upc:
            sow = f"Nothing to read yet; the release is due on {_short_day(_dd(upc[0]['date']))}."
        else:
            sow = "Only the date and the impact rating are stored for this release."
        facts = {**base, "matched": facts_ev}
        return Answer(status="partial" if gaps else "ready", blocks=blocks, facts=facts, lead=lead, sowhat=sow, cacheable=False,
                      gaps=gaps, alts=alts,
                      ask=("Lead: the latest figure against the previous one and the change, using only the numbers given, for the indicator asked about; if a release is not out yet or its figures are not stored, say so plainly. "
                           "So what: restate the advisor insight in plain words without adding to it, and without predicting anything. If an indicator has no stored insight, say only what is stored. Do not mention any customer."))

    # ---- filters ----
    f = _cal_filters(t, today)
    sel, parts = list(evs), []
    if f["impact"]:
        sel = [e for e in sel if e["impact"] in f["impact"]]
        parts.append("/".join(IMP[k].lower() for k in f["impact"]) + " impact")
    if f["when"]:
        kind, a, b, lab = f["when"]
        if kind == "next":
            sel = [e for e in sel if _dd(e["date"]) == (min((_dd(x["date"]) for x in sel if _ev_status(x, today) != "Released"), default=None))]
        else:
            sel = [e for e in sel if a <= _dd(e["date"]) <= b]
        parts.append(lab)
    if f["day"]:
        sel = [e for e in sel if _dd(e["date"]).day == f["day"]]
        parts.append(f"on {f['day']} Oct")
    if parts:
        facts = {**base, "filter": ", ".join(parts), "matching": len(sel),
                 "events": [{"name": e["name"], "date": _short_day(_dd(e["date"])), "impact": IMP[e["impact"]], "status": _ev_status(e, today)} for e in sel]}
        if not sel:
            return Answer(status="ready", facts=facts, cacheable=False, alts=alts,
                          lead=f"No releases on the {label} calendar match: {', '.join(parts)}.",
                          sowhat="Ask for the whole month, or for a specific indicator.", blocks=[],
                          ask="Say plainly that nothing on the calendar matches the filter and suggest asking for the whole month. Do not mention any customer.")
        names = "; ".join(f"{e['name']} ({_short_day(_dd(e['date']))})" for e in sel[:6]) + (f" and {len(sel) - 6} more" if len(sel) > 6 else "")
        lead = f"{len(sel)} release{'s' if len(sel) != 1 else ''} on the {label} calendar match ({', '.join(parts)}): {names}."
        sow = "Open any of them by name for the figures and the advisor insight where one is stored."
        return Answer(status="ready", facts=facts, blocks=[_cal_table(f"{label} calendar: {', '.join(parts)}", sel, today)],
                      lead=lead, sowhat=sow, cacheable=False, alts=alts,
                      ask="Lead: how many releases match the filter and which they are, in one or two sentences. So what: one sentence on what the RIA can open next. Do not mention any customer.")

    # ---- whole month ----
    high_up = [e for e in up if e["impact"] == "high"]
    facts = {**base, "next_release_date": f"{nxt_day.day} {nxt_day.strftime('%B %Y')}" if nxt_day else None,
             "next_release": [e["name"] for e in nxt],
             "high_impact_still_to_come": [{"name": e["name"], "date": _short_day(_dd(e["date"]))} for e in high_up],
             "released_with_figures": [e["name"] for e in rel if e.get("detail")]}
    blocks = [kpis([("Releases in the month", str(total), label), ("Released so far", str(len(rel)), f"as of {_short_day(today)}"),
                    ("Still to come", str(len(up)), ""), ("High impact still to come", str(len(high_up)), "")]),
              _cal_table(f"India macro calendar, {label}", evs, today)]
    lead = (f"The {label} India macro calendar has {total} releases: {cnt['high']} high impact, {cnt['medium']} medium and {cnt['low']} low. "
            f"{len(rel)} are out and {len(up)} are still to come.")
    if nxt:
        sow = (f"The next release is {', '.join(e['name'] for e in nxt)} on {_short_day(nxt_day)}. "
               + (("High-impact releases still to come: " + "; ".join(f"{e['name']} ({_short_day(_dd(e['date']))})" for e in high_up) + ".") if high_up else "No high-impact releases are left."))
    else:
        sow = "Every release on the calendar is already out."
    return Answer(status="ready", blocks=blocks, facts=facts, lead=lead, sowhat=sow, cacheable=False, alts=alts,
                  ask=("Lead: the number of releases this month, the split by impact, and how many are out against still to come. "
                       "So what: the next release and the high-impact releases still to come, by name and date. Mention that figures and advisor insights are stored only for releases already out where supplied. Do not mention any customer."))


# ---------------- market valuation ----------------
def _mv():
    return store.macro.get("market_valuation", {"markets": []})


def _rank(v, vals, desc=True):
    r = 1 + sum(1 for x in vals if (x > v if desc else x < v))
    return r, sum(1 for x in vals if x == v) > 1


def _rk(v, vals, desc=True):
    r, tied = _rank(v, vals, desc)
    return f"{r}{' (joint)' if tied else ''}"


def _pe_countries(t, mv, raw=""):
    hits = []
    mu = re.search(r"\bUS\b", raw or "")
    if mu:
        hits.append((mu.start(), "United States"))
    for r in mv["markets"]:
        for a in [*r["aliases"], r["country"].lower(), r["index"].lower()]:
            m = re.search(r"(?<![a-z0-9])" + re.escape(a) + r"(?![a-z0-9])", t)
            if m:
                hits.append((m.start(), r["country"]))
                break
    out = []
    for _, cn in sorted(hits):
        if cn not in out:
            out.append(cn)
    return out


_METRICS = {"score": ("valuation score", "score"), "pe": ("current P/E", "pe"), "cape": ("CAPE ratio", "cape"),
            "ytd": ("2026 YTD return", "ytd"), "one_year": ("1-year return", "one_year")}


def _mrow(r):
    return [r["country"], r["index"], r["category"], str(r["score"]), f"{r['pe']:.1f}", f"{r['cape']:.1f}", _sp(r["ytd"]), _sp(r["one_year"])]


_MCOLS = ["Country", "Index", "Category", "Score", "P/E", "CAPE", "2026 YTD", "1-year"]
_TONE = {"Highly Overvalued": "bad", "Overvalued": "warn", "Fairly Valued": "neutral", "Undervalued": "alt", "Highly Undervalued": "alt"}


def _stats(rows):
    return {k: round(median([r[k] for r in rows]), 2) for k in ("score", "pe", "cape", "ytd", "one_year")}


def _vs(v, m):
    return "above" if v > m else "below" if v < m else "in line with"


def macro_route(text):
    """For a typed question that names no library prompt: pick a macro prompt if it clearly is one."""
    t = (text or "").lower()
    if not t.strip():
        return None
    if _ev_match(t, _cal()) or re.search(r"calendar|\bevents?\b|releases?|schedule|impact|this week|next week|today|october|upcoming|what'?s next|what is next|\bdue\b", t):
        return "macro_calendar"
    mv = _mv()
    if _pe_countries(t, mv, text or "") or any(_has(x, t) for x in mv.get("not_covered", [])) or re.search(r"p/e|\bpe\b|valuation|\bcape\b|valued|market returns?|countr|\bmarkets?\b|1[- ]?year|\bytd\b", t):
        return "market_pe"
    return None


@h("market_pe")
def market_pe(c, ctx):
    mv = _mv()
    rows = mv["markets"]
    t = (ctx.get("text") or "").lower()
    alts = ["macro_calendar"]
    if not rows:
        return Answer(status="blocked", reason="The market valuation data is not loaded.", alts=alts)
    N = len(rows)
    med = _stats(rows)
    india = next((r for r in rows if r["country"] == "India"), None)
    ctrs = _pe_countries(t, mv, ctx.get("text") or "")
    ask_tail = (" Do not recommend buying, selling or any allocation, do not forecast, do not explain how the valuation score is calculated, and do not say how recent the data is (the date is not stored). Do not mention any customer.")
    foot = note("info", "About this data", "Valuation data as supplied for 20 markets. The snapshot date is not stored with it.")

    if not ctrs:
        miss = [x for x in mv.get("not_covered", []) if _has(x, t)]
        if miss:
            return Answer(status="blocked", cacheable=False, alts=alts, gaps=[f"Valuation data for {miss[0].title()}"],
                          reason=f"{miss[0].title()} is not one of the {N} markets stored, so I cannot give its P/E or valuation.")

    # ---- one or more countries ----
    if ctrs:
        sel = [r for r in rows if r["country"] in ctrs]
        sel.sort(key=lambda r: -r["score"])
        scores, pes, capes, ytds, ones = ([r[k] for r in rows] for k in ("score", "pe", "cape", "ytd", "one_year"))
        facts = {"markets_covered": N, "medians_of_all_markets": med,
                 "markets": []}
        for r in sel:
            facts["markets"].append({
                "country": r["country"], "index": r["index"], "category": r["category"], "valuation_score": r["score"],
                "score_rank_of_all": _rank(r["score"], scores)[0], "current_pe": r["pe"], "pe_vs_median": _vs(r["pe"], med["pe"]),
                "pe_rank_of_all": _rank(r["pe"], pes)[0], "cape": r["cape"], "cape_vs_median": _vs(r["cape"], med["cape"]),
                "cape_rank_of_all": _rank(r["cape"], capes)[0], "ytd_return_2026": r["ytd"], "one_year_return": r["one_year"],
                "ytd_rank_of_all": _rank(r["ytd"], ytds)[0], "one_year_rank_of_all": _rank(r["one_year"], ones)[0]})
        if len(sel) == 1:
            r = sel[0]
            f1 = facts["markets"][0]
            peers = [x for x in rows if x["category"] == r["category"] and x["country"] != r["country"]]
            f1["same_category"] = [x["country"] for x in peers]
            blocks = [kpis([("Category", r["category"], r["index"]), ("Valuation score", str(r["score"]), f"Rank {_rk(r['score'], scores)} of {N}, 1 = highest"),
                            ("Current P/E", f"{r['pe']:.1f}", f"Median of {N}: {med['pe']:.1f}"), ("CAPE ratio", f"{r['cape']:.1f}", f"Median of {N}: {med['cape']:.1f}"),
                            ("2026 YTD return", _sp(r["ytd"]), f"Median of {N}: {_sp(med['ytd'])}"), ("1-year return", _sp(r["one_year"]), f"Median of {N}: {_sp(med['one_year'])}")]),
                      table(f"{r['country']} against all {N} markets", ["Measure", r["country"], f"Median of {N}", "Rank (1 = highest)"],
                            [["Valuation score", r["score"], f"{med['score']:g}", _rk(r["score"], scores)],
                             ["Current P/E", f"{r['pe']:.1f}", f"{med['pe']:.1f}", _rk(r["pe"], pes)],
                             ["CAPE ratio", f"{r['cape']:.1f}", f"{med['cape']:.1f}", _rk(r["cape"], capes)],
                             ["2026 YTD return", _sp(r["ytd"]), _sp(med["ytd"]), _rk(r["ytd"], ytds)],
                             ["1-year return", _sp(r["one_year"]), _sp(med["one_year"]), _rk(r["one_year"], ones)]])]
            if peers:
                blocks.append(table(f"Other markets rated {r['category']}", _MCOLS, [_mrow(x) for x in peers]))
            blocks.append(foot)
            lead = (f"{r['country']} ({r['index']}) is rated {r['category']} with a valuation score of {r['score']}, rank {_rk(r['score'], scores)} of {N} where 1 is the highest score.")
            sow = (f"Its current P/E of {r['pe']:.1f} is {_vs(r['pe'], med['pe'])} the median of {med['pe']:.1f}, and its CAPE of {r['cape']:.1f} is {_vs(r['cape'], med['cape'])} the median of {med['cape']:.1f}. "
                   f"It has returned {_sp(r['ytd'])} in 2026 so far and {_sp(r['one_year'])} over the last year.")
            return Answer(status="ready", blocks=blocks, facts=facts, lead=lead, sowhat=sow, cacheable=False, alts=alts,
                          ask=("Lead: the category, the valuation score and its rank among all markets. So what: current P/E and CAPE against the medians, then the 2026 and 1-year returns, "
                               "pointing out where the valuation and the recent returns pull in different directions if they do." + ask_tail))
        blocks = [table("Markets compared, highest valuation score first", _MCOLS, [_mrow(r) for r in sel],
                        f"Median of all {N} markets: score {med['score']:g}, P/E {med['pe']:.1f}, CAPE {med['cape']:.1f}, 2026 YTD {_sp(med['ytd'])}, 1-year {_sp(med['one_year'])}."), foot]
        lead = "; ".join(f"{r['country']} is {r['category']} (score {r['score']}, P/E {r['pe']:.1f})" for r in sel[:5]) + "."
        a_, b_ = sel[0], sel[-1]
        sow = (f"{a_['country']} has the highest valuation score of the group at {a_['score']} and {b_['country']} the lowest at {b_['score']}; "
               f"their P/E ratios are {a_['pe']:.1f} and {b_['pe']:.1f}.")
        return Answer(status="ready", blocks=blocks, facts=facts, lead=lead, sowhat=sow, cacheable=False, alts=alts,
                      ask=("Lead: the category and valuation score of each market asked about. So what: where they differ most on P/E, CAPE and returns, comparing only the figures given." + ask_tail))

    # ---- all markets, with optional category or ranking ----
    cats = []
    if "highly overvalued" in t:
        cats = ["Highly Overvalued"]
    elif "highly undervalued" in t:
        cats = ["Highly Undervalued"]
    elif re.search(r"overvalued", t) and not re.search(r"undervalued", t):
        cats = ["Highly Overvalued", "Overvalued"]
    elif re.search(r"undervalued", t) and not re.search(r"overvalued", t):
        cats = ["Undervalued", "Highly Undervalued"]
    elif re.search(r"fairly valued|fair value|fairly priced|fair valued", t):
        cats = ["Fairly Valued"]
    rank_words = re.search(r"\b(highest|lowest|top|bottom|best|worst|most|least|rank|ranking|ranked|cheapest|cheap|costliest|expensive|priciest)\b", t)
    metric = "score"
    if re.search(r"\bcape\b|shiller", t):
        metric = "cape"
    elif re.search(r"\bytd\b|year to date|year-to-date|this year", t):
        metric = "ytd"
    elif re.search(r"1[- ]?year|one[- ]year|12 month|ltm|returns?\b|performing|performance|performers", t):
        metric = "one_year"
    elif re.search(r"p/e|\bpe\b|price[- ]to[- ]earnings", t):
        metric = "pe"
    asc = bool(re.search(r"\b(lowest|bottom|worst|least|cheapest|cheap)\b", t)) or (bool(cats) and all("Under" in x for x in cats))
    mlabel, mk = _METRICS[metric]
    sc = [r["score"] for r in rows]
    inr_ = f"India's {india['index']}" if india else "India"
    base = {"markets_covered": N, "medians_of_all_markets": med}
    if india:
        base["india"] = {"index": india["index"], "category": india["category"], "valuation_score": india["score"], "score_rank_of_all": _rank(india["score"], sc)[0],
                         "current_pe": india["pe"], "cape": india["cape"], "ytd_return_2026": india["ytd"], "one_year_return": india["one_year"]}

    def india_line(key):
        if not india:
            return ""
        vals = [r[key] for r in rows]
        return f" {inr_} is at {_sp(india[key]) if key in ('ytd', 'one_year') else (str(india[key]) if key == 'score' else format(india[key], '.1f'))} on this measure, rank {_rk(india[key], vals)} of {N}."

    if cats and not rank_words:
        sel = [r for r in rows if r["category"] in cats]
        sel.sort(key=lambda r: -r["score"] if not asc else r["score"])
        facts = {**base, "categories_shown": cats, "matching_markets": [{"country": r["country"], "category": r["category"], "valuation_score": r["score"], "current_pe": r["pe"]} for r in sel]}
        label = " and ".join(cats)
        names = ", ".join(f"{r['country']} ({r['score']})" for r in sel[:6]) + (f" and {len(sel) - 6} more" if len(sel) > 6 else "")
        lead = f"{len(sel)} of {N} markets are rated {label}: {names}."
        sow = ((f"India is among them at a score of {india['score']}." if india in sel else f"India is rated {india['category']} at a score of {india['score']}.") if india else "")
        blocks = [table(f"Markets rated {label}", _MCOLS, [_mrow(r) for r in sel]), foot]
        return Answer(status="ready", blocks=blocks, facts=facts, lead=lead, sowhat=sow, cacheable=False, alts=alts,
                      ask="Lead: how many markets are in this group and which. So what: where India stands relative to the group, using its category and score." + ask_tail)

    if rank_words:
        m_ = re.search(r"\b(?:top|bottom)\s*(\d{1,2})\b", t)
        k = min(N, int(m_.group(1))) if m_ else 5
        pool = [r for r in rows if r["category"] in cats] if cats else rows
        srt = sorted(pool, key=lambda r: r[mk], reverse=not asc)[:max(1, k)]
        word = "lowest" if asc else "highest"
        unit = "%" if mk in ("ytd", "one_year") else ""
        facts = {**base, "ranked_by": mlabel, "direction": word, "ranking": [{"country": r["country"], "category": r["category"], mk: r[mk]} for r in srt]}
        vtxt = lambda r: _sp(r[mk]) if unit else (f"{r[mk]}" if mk == "score" else f"{r[mk]:.1f}")
        lead = f"By {mlabel}, the {k} {word} are " + ", ".join(f"{r['country']} ({vtxt(r)})" for r in srt) + "."
        blocks = [table(f"Top {len(srt)} markets by {mlabel}, {word} first", _MCOLS, [_mrow(r) for r in srt],
                        f"Median of all {N} markets for {mlabel}: " + (_sp(med[mk]) if unit else (f"{med[mk]:g}" if mk == "score" else f"{med[mk]:.1f}")) + "."), foot]
        return Answer(status="ready", blocks=blocks, facts=facts, lead=lead, sowhat=india_line(mk).strip(), cacheable=False, alts=alts,
                      ask=f"Lead: the markets with the {word} {mlabel}, named with their figures. So what: where India stands on the same measure." + ask_tail)

    # default: all markets
    srt = sorted(rows, key=lambda r: -r["score"])
    cat_counts = {cn: sum(1 for r in rows if r["category"] == cn) for cn in mv["order"]}
    lo, hi = srt[-1], srt[0]
    facts = {**base, "category_counts": cat_counts, "highest_valuation_score": {"country": hi["country"], "score": hi["score"], "category": hi["category"]},
             "lowest_valuation_score": {"country": lo["country"], "score": lo["score"], "category": lo["category"]}}
    blocks = [kpis([("Markets covered", str(N), ""), ("Highest score", f"{hi['country']} {hi['score']}", hi["category"]),
                    ("Lowest score", f"{lo['country']} {lo['score']}", lo["category"]),
                    ("India", f"{india['score']} · {india['category']}" if india else "n/a", f"P/E {india['pe']:.1f}, CAPE {india['cape']:.1f}" if india else "")]),
              bars("Valuation score by market", [(r["country"], r["score"], 100, str(r["score"]), _TONE.get(r["category"], "neutral")) for r in srt]),
              table(f"Global market valuation, {N} markets, highest score first", _MCOLS, [_mrow(r) for r in srt],
                    f"Median of all {N} markets: score {med['score']:g}, P/E {med['pe']:.1f}, CAPE {med['cape']:.1f}, 2026 YTD {_sp(med['ytd'])}, 1-year {_sp(med['one_year'])}."), foot]
    lead = (f"Of the {N} markets stored, {cat_counts.get('Highly Overvalued', 0) + cat_counts.get('Overvalued', 0)} are rated overvalued or highly overvalued, "
            f"{cat_counts.get('Fairly Valued', 0)} fairly valued and {cat_counts.get('Undervalued', 0) + cat_counts.get('Highly Undervalued', 0)} undervalued or highly undervalued. "
            f"{hi['country']} scores highest at {hi['score']} and {lo['country']} lowest at {lo['score']}.")
    sow = (f"India is rated {india['category']} at a score of {india['score']}, with a current P/E of {india['pe']:.1f} against a median of {med['pe']:.1f} and 2026 YTD return of {_sp(india['ytd'])}." if india else "")
    return Answer(status="ready", blocks=blocks, facts=facts, lead=lead, sowhat=sow, cacheable=False, alts=alts,
                  ask="Lead: how the markets split across the valuation categories and which are at the two ends. So what: where India sits, with its P/E against the median and its 2026 return." + ask_tail)


# ======================================================================
# WHAT-IF SCENARIOS: run on the scenario engine (scenario.py)
# ======================================================================
from . import scenario as SCN

_SC_ALTS = {m["id"]: m["follow"] for m in META if m.get("scenario")}


def _scenario_handler(pid):
    def fn(c, ctx):
        kw = SCN.result(pid, c, ctx, first(c))
        kw.setdefault("alts", _SC_ALTS[pid])
        return Answer(**kw)
    return fn


for _pid in SCN.SC:
    HANDLERS[_pid] = _scenario_handler(_pid)


# ======================================================================
# REGISTRY
# ======================================================================
ORDER = [m["id"] for m in META]
BY_ID = {m["id"]: m for m in META}
assert set(HANDLERS) == set(ORDER), set(ORDER) ^ set(HANDLERS)


def run(pid, c, ctx=None):
    ctx = ctx or {}
    a = HANDLERS[pid](c, ctx)
    if c is not None and BY_ID[pid]["sub"] == "Asset Allocation" and a.status in ("ready", "partial"):
        _with_ideal_mix(c, a)
    return a


def _with_ideal_mix(c, a):
    """Asset Allocation answers end with the ideal mix for the customer's age band."""
    ia = an.ideal_allocation(c)
    if ia is None:
        a.blocks.append(note("gap", "Ideal asset allocation", f"{poss(first(c))} age is not stored, so the age band and its ideal mix cannot be shown."))
        return
    sign = lambda v: ("+" if v > 0 else "−" if v < 0 else "") + inr(abs(v))
    a.blocks.append(table(f"Ideal asset allocation for {first(c)}: age {ia['age']} ({ia['band'].lower()})",
                          ["Asset class", "Ideal", "Current", "Ideal value", "To reach ideal"],
                          [[r["class"], pct(r["ideal_pct"], 0), pct(r["current_pct"], 1), inr(r["ideal_value"]), sign(r["move"])] for r in ia["rows"]],
                          f"acmefinance recommended mix for this age band, on total assets of {inr(ia['total'])} (property included). Gold and other commodities count as Alternative Investments. "
                          "'To reach ideal' is the amount to add (+) or reduce (−) in each class."))
    a.facts = dict(a.facts or {}, ideal_allocation_for_age={"age": ia["age"], "band": ia["band"],
                                                            "rows": [{k: r[k] for k in ("class", "ideal_pct", "current_pct")} for r in ia["rows"]]})


def listing(c, customers):
    """Library with a per-customer status. c may be None."""
    out = []
    for m in META:
        item = {"id": m["id"], "tab": m["tab"], "tag": m["tag"], "art": m["art"], "sub": m["sub"],
                "title": fill(m["title"], c), "desc": fill(m["desc"], c), "q": fill(m["q"], c), "cust": m["cust"]}
        if c is not None or not m["cust"]:
            a = run(m["id"], c, {"customers": customers, "history": [], "text": ""})
            item["status"] = a.status
            item["note"] = a.reason or (a.gaps[0] if a.gaps else "")
            if m["id"] == "calllog":          # depends on the chat, not the data
                item["status"], item["note"] = "ready", "Built from the questions asked in this chat"
            if a.status == "input":           # asks in the chat for what the workbook does not hold
                item["status"], item["note"] = "ready", "Asks for the inputs the workbook does not hold"
        else:
            item["status"] = "pick"
            item["note"] = "Pick a customer first"
        out.append(item)
    return out


# ---------- typed-question matching ----------
_WHATIF = re.compile(r"\bwhat if\b|\bwhat happens if\b|\bwhat would happen\b|\bsuppose\b|\bcan (?:he|she|they|i|we) afford\b|\bimpact of\b")


def is_whatif(text):
    return bool(_WHATIF.search((text or "").lower()))


_ACTS = re.compile(r"\b(buy|buys|bought|spend|spends|take|takes|lose|loses|pay|pays|retire|retires|start|starts|stop|stops|move|moves|marry|marries|wedding|"
                   r"invest|invests|sell|sells|quit|quits|raise|raises|cut|cuts|support|supports|fund|funds|prepay|prepays|borrow|borrows|crash|crashes|falls?|sabbatical|break)\b")


def is_compound(text):
    """A what-if with two or more actions joined together ("takes a break and then buys a house")."""
    t = (text or "").lower()
    return len(set(_ACTS.findall(t))) >= 2 and bool(re.search(r"\band\b|\bthen\b|\bplus\b|,|\bwhile\b|\bas well\b", t))


def scenario_hits(text):
    """Scenario prompts the text names with a strong keyword. Two or more means a compound what-if."""
    t = (text or "").lower()
    hit = lambda k: re.search(k[3:], t) if k.startswith("re:") else (k.startswith("!") and k[1:] in t)
    return [m["id"] for m in META if m.get("scenario") and any(hit(k) for k in m["kw"])]


def match(text):
    t = text.lower()
    best, bid = 0, None
    for m in META:
        s = 0
        for k in m["kw"]:
            if k.startswith("re:"):                     # word-boundary pattern, counts as a strong keyword
                s += 3 if re.search(k[3:], t) else 0
                continue
            strong = k.startswith("!")
            kk = k[1:] if strong else k
            if kk and kk in t:
                s += 3 if strong else 1
        if m.get("scenario") and s >= 3:                # a scenario names a decision: prefer it on a tie, and more so for "what if" wording
            s += 1 + (2 if _WHATIF.search(t) else 0)
        if s > best:
            best, bid = s, m["id"]
    return (bid, best) if best >= 3 else (None, best)
