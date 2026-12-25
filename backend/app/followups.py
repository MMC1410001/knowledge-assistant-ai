"""Follow-up questions after an answer: two or three, relevant to the answer, never one already
asked or already offered in this chat.

With the Claude API, the model picks them: from the library prompts that can run for this
customer (so a click runs that prompt), or as a new question the stored data can answer.
Without it, or if the call fails, they come from the library in order of relevance.
"""
import asyncio
import json
import re

from . import config, llm
from . import prompts as P

MIN, MAX = 2, 3


def _norm(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def _candidates(c, customers, pid, alts, seen_ids, seen_txt, mode=None):
    """Library prompts that can run now and have not been asked or offered, most relevant first."""
    meta = P.BY_ID.get(pid) or {}
    first = list(meta.get("follow") or []) + list(alts or [])
    same = [m["id"] for m in P.META if meta and m["id"] not in first and (m["sub"] == meta.get("sub") and m["tab"] == meta.get("tab"))]
    rest = [m["id"] for m in P.META if m["id"] not in first and m["id"] not in same]
    if not c and len(first) >= MIN:          # no customer: stay with the prompts named as relevant
        same, rest = [], []
    out = []
    for i in first + same + rest:
        m = P.BY_ID[i]
        if i == pid or i in seen_ids or (m["cust"] and not c) or (not m["cust"] and c and i not in first):
            continue
        q = P.fill(m["q"], c)
        if _norm(q) in seen_txt:
            continue
        try:
            a = P.run(i, c if m["cust"] else None, {"customers": customers, "history": [{"title": "x"}], "text": ""})
        except Exception:
            continue
        if a.status in ("ready", "partial", "input"):
            out.append({"id": i, "title": P.fill(m["title"], c), "q": q})
        if len(out) >= 12:
            break
    return out


async def _ask_model(c, question, answer, cands, seen_q):
    fn = c["meta"]["name"].split()[0] if c else None
    ids = [x["id"] for x in cands]
    schema = {"type": "object", "additionalProperties": False, "required": ["followups"],
              "properties": {"followups": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["question", "prompt_id"],
                                                                      "properties": {"question": {"type": "string"},
                                                                                     "prompt_id": {"anyOf": [{"type": "string", "enum": ids}, {"type": "null"}] if ids else {"type": "null"}}}}}}}
    sysmsg = ("You suggest the next questions a SEBI-registered investment adviser (RIA) could ask an assistant after reading an answer about a customer. "
              "Give exactly three short questions (under 15 words each), each a natural next step from this answer, each about a different topic, "
              "and none repeating or rephrasing a question already asked or offered. Prefer a library prompt when one fits and give its prompt_id; "
              "otherwise write a new question the customer's stored financial data could answer and give prompt_id null. "
              "Refer to the customer by first name. No product names.")
    user = (f"CUSTOMER FIRST NAME: {fn or 'none (general question)'}\nQUESTION ASKED: {question}\nANSWER GIVEN: {(answer or '')[:1500]}\n"
            f"LIBRARY PROMPTS AVAILABLE (prompt_id: question):\n" + "\n".join(f"- {x['id']}: {x['q']}" for x in cands) +
            "\nALREADY ASKED OR OFFERED IN THIS CHAT (do not repeat):\n" + ("\n".join(f"- {q}" for q in seen_q[-30:]) or "- none"))
    r = await llm.client().messages.create(model=config.MODEL, max_tokens=1500, system=sysmsg, messages=[{"role": "user", "content": user}],
                                           output_config={"format": {"type": "json_schema", "schema": schema}, "effort": "low"})
    txt = next((b.text for b in r.content if getattr(b, "type", "") == "text"), "{}")
    return json.loads(txt).get("followups") or []


async def suggest(c, customers, question, answer, pid=None, alts=None, seen=None, mode=None):
    """Returns 2 or 3 items {id, title, q}; id 'typed' means a free question routed like typed text."""
    seen = seen or {}
    seen_ids = set(seen.get("ids") or []) | ({pid} if pid else set())
    seen_q = [q for q in (seen.get("texts") or []) if q] + ([question] if question else [])
    seen_txt = {_norm(q) for q in seen_q}
    cands = _candidates(c, customers, pid, alts, seen_ids, seen_txt, mode)
    out = []

    def take(item):
        k = _norm(item["q"])
        if not k or k in seen_txt or any(_norm(x["q"]) == k for x in out) or (item["id"] != "typed" and any(x["id"] == item["id"] for x in out)):
            return
        out.append(item)

    if llm.available() and (c or cands):
        try:
            got = await asyncio.wait_for(_ask_model(c, question, answer, cands, seen_q), timeout=15)
            by = {x["id"]: x for x in cands}
            for g in got:
                q = (g.get("question") or "").strip()
                if not q or len(q) > 160:
                    continue
                pid_ = g.get("prompt_id")
                if pid_ in by:
                    take({"id": pid_, "title": by[pid_]["title"], "q": q})
                elif c:
                    take({"id": "typed", "title": q, "q": q})
                if len(out) == MAX:
                    break
        except Exception:
            out = []
    target = MAX if not out else MIN      # fill from the library: three when the model gave none, else up to two
    for x in cands:
        if len(out) >= target:
            break
        take(x)
    return out[:MAX]
