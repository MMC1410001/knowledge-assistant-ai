"""Which way a typed question goes: a ready-made prompt only when the question asks exactly what that
prompt answers; otherwise the open analyst (or the what-if analyst for what-if questions).

Claude decides when the API is available. Without it, the keyword matcher in prompts.match is used.
"""
import asyncio
import json

from . import config, llm
from . import prompts as P


def _catalogue(c):
    return [m for m in P.META if (m["cust"] or not c)]


async def route(text, c, mode=None):
    """Returns (prompt_id or None, is_what_if, how). how is 'model' or 'keywords'."""
    pid, _ = P.match(text)
    if not llm.available() or not c:
        return pid, P.is_whatif(text), "keywords"
    cat = _catalogue(c)
    ids = [m["id"] for m in cat]
    schema = {"type": "object", "additionalProperties": False, "required": ["prompt_id", "what_if"],
              "properties": {"prompt_id": {"anyOf": [{"type": "string", "enum": ids}, {"type": "null"}]}, "what_if": {"type": "boolean"}}}
    sysmsg = ("You route a question from a SEBI-registered investment adviser (RIA) about one customer. "
              "Return prompt_id only when the question asks exactly what that ready-made prompt answers: the same topic, the same scope and the same time frame. "
              "Return null when the question is narrower, broader, combines topics, asks for a different period (for example monthly instead of yearly), "
              "a specific figure or calculation the prompt does not give, a comparison, or anything else the prompt would only partly answer. "
              "Set what_if true when the question asks about a hypothetical change (what if, suppose, can they afford, impact of)."
              + (" The RIA chose the planning focus: " + mode + "." if mode and mode != "Ask" else ""))
    user = "PROMPTS (prompt_id: question | what it answers):\n" + "\n".join(f"- {m['id']}: {P.fill(m['q'], c)} | {P.fill(m['desc'] or m['title'], c)}" for m in cat) + f"\n\nQUESTION: {text}"
    try:
        r = await asyncio.wait_for(llm.client().messages.create(
            model=config.MODEL, max_tokens=1000, system=sysmsg, messages=[{"role": "user", "content": user}],
            output_config={"format": {"type": "json_schema", "schema": schema}, "effort": "low"}), timeout=20)
        out = json.loads(next((b.text for b in r.content if getattr(b, "type", "") == "text"), "{}"))
        return out.get("prompt_id"), bool(out.get("what_if")), "model"
    except Exception:
        return pid, P.is_whatif(text), "keywords"
