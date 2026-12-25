"""Which option suits a customer's Money Sign: used to end what-if answers with a short note.

The Money Sign's traits come from the acmefinance reference text. Signs whose traits are about
stability (risk-averse, systematic, disciplined, consistent, patient, wise, composed, resilient)
are pointed to the gradual, certain options; signs whose traits are about drive (bold, calculated,
ambitious, competitive, driven, opportunistic, visionary, strategic) to the decisive ones.
"""
from . import analysis as an
from .store import store

CAUTIOUS = {"risk-averse", "systematic", "disciplined", "consistent", "patient", "wise", "composed", "resilient"}
BOLD = {"bold", "calculated", "ambitious", "competitive", "driven", "opportunistic", "visionary", "strategic"}
ORDER = {"cautious": ["certain", "gradual", "delay", "cut", "lump", "growth"], "bold": ["growth", "lump", "gradual", "delay", "cut", "certain"]}
WHY = {
    ("cautious", "certain"): "it gives a sure result rather than one that depends on markets",
    ("cautious", "gradual"): "it closes the gap a little at a time, without one large decision",
    ("cautious", "delay"): "it keeps today's lifestyle and investments as they are and simply allows more time",
    ("cautious", "cut"): "it keeps the plan steady by asking for less, not by taking more risk",
    ("cautious", "lump"): "it settles the matter once, with a clear and known amount",
    ("cautious", "growth"): "it is the option that most needs comfort with market swings, so confirm that comfort first",
    ("bold", "growth"): "it puts the money to work for a higher expected outcome",
    ("bold", "lump"): "it closes the gap in one decisive move",
    ("bold", "gradual"): "it keeps the plan moving forward while leaving room for opportunities",
    ("bold", "delay"): "it buys time to keep building wealth before drawing on it",
    ("bold", "cut"): "it frees money to deploy elsewhere",
    ("bold", "certain"): "it is the safest route, though it leaves upside on the table",
}


def sign(c):
    r = an.money_sign_ref(c, store.reference)
    if not r:
        return None
    return {"name": r["name"], "traits": r.get("traits") or [], "description": r.get("description") or "", "biases": [b["name"] for b in r.get("biases") or []]}


def temperament(s):
    t = {x.lower() for x in s["traits"]}
    return "bold" if len(t & BOLD) > len(t & CAUTIOUS) else "cautious"


def fit(c, options):
    """options: [{"label": str, "kind": certain|gradual|delay|cut|lump|growth}]. Returns facts and a sentence, or None."""
    s = sign(c)
    opts = [o for o in options if o.get("label")]
    if not s or not opts:
        return None
    tm = temperament(s)
    best = min(opts, key=lambda o: ORDER[tm].index(o["kind"]) if o["kind"] in ORDER[tm] else 99)
    fn = c["meta"]["name"].split()[0]
    traits = " and ".join(t.lower() for t in s["traits"])
    text = (f"Money Sign fit: as a {s['name']} ({traits}), {fn} is likely to be most comfortable with {best['label'][0].lower() + best['label'][1:]}, "
            f"because {WHY[(tm, best['kind'])]}.")
    if s["biases"]:
        text += f" Watch for {s['biases'][0]} when presenting it."
    facts = {"money_sign": s["name"], "traits": s["traits"], "description": s["description"], "biases": s["biases"] or "none listed",
             "temperament": "prefers steady, certain options" if tm == "cautious" else "comfortable with decisive, higher-return options",
             "options": [o["label"] for o in opts], "suggested_option": best["label"]}
    return facts, text


def kind_of(label):
    """A best guess at the kind of an option from its wording."""
    l = label.lower()
    if any(w in l for w in ("wait", "later", "delay", "retire at")):
        return "delay"
    if any(w in l for w in ("cheaper", "indian", "mixed", "smaller", "less", "cut", "pause", "half")):
        return "cut"
    if "loan" in l or "invest" in l:
        return "growth"
    if any(w in l for w in ("cash", "lump", "now")):
        return "lump"
    if "prepay" in l:
        return "certain"
    return "gradual"
