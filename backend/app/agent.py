"""Open analyst: answers any typed question that no ready-made prompt answers exactly.

A tool-use loop on the Messages API. Tools are read-only: the customer's stored sections, the
ready-made analyses (whose tables are shown with the answer) and a calculator. All arithmetic
goes through the calculator so every number can be traced.
"""
import ast
import json
import operator

from . import config, llm, verify

BASE_TOOLS = [
    {"name": "list_sections", "description": "List the sections stored for this customer, with a one-line description of each.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "get_section", "description": "Read one section of the customer's stored data as JSON. Use list_sections first if unsure of the name.",
     "input_schema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}},
    {"name": "get_flags", "description": "Read the data checks and flags raised when this customer's workbook was extracted.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "calculate", "description": "Evaluate an arithmetic expression (numbers, + - * / ** and brackets). Use this for ALL arithmetic; never calculate yourself.",
     "input_schema": {"type": "object", "properties": {"expression": {"type": "string"}}, "required": ["expression"]}},
]

SYSTEM = """You are an analyst inside acmefinance's EOS for SEBI-registered investment advisers (RIAs). The reader is the RIA, who reviews everything before it reaches a customer.

How you work
- Answer exactly the question asked, about this customer, from the customer's stored data. Do not guess stored values; read them with the tools, and read only what you need.
- run_prompt runs one of the ready-made analyses and returns its computed figures; its tables are shown to the RIA under your answer. Use it when one covers part of the question, then go beyond it as the question needs (for example per month instead of per year, or a comparison it does not make).
- Do every piece of arithmetic with calculate. Never work numbers out in your head.
- Use only the stored data and tool results. Do not recommend specific products, funds or insurers. Respect data checks quietly; do not add warnings or caveats about data quality, test data or sources.
- If the stored data cannot answer the question, say so plainly and say what would be needed.
- Write no answer text until you have the figures you need.

Format (plain text: no markdown, bold, tables or # headings)
- First, 2 to 4 bullet points (no more than 70 words in total), each on its own line starting with "- ": the direct answer with the key figures, then what the RIA must notice or raise.
- Then, after one blank line, the line "Working:" and up to 5 bullet points, each a labelled figure or one step of the calculation.
- Write nothing else. Indian number format (₹4.11 L, ₹1.25 Cr, ₹44,087). Refer to the customer by first name.

Writing rules (ASD-STE100 Simplified Technical English)
- Write each sentence with no more than 20 words. Put one idea in each sentence.
- Use the active voice. Use the simple present, simple past and simple future tenses only.
- Use common, simple words. Use one word for one meaning, and use the same term each time.
- Do not use phrasal verbs (write "continue", not "carry on"). Do not use the -ing form of a verb as a noun or an adjective.
- Do not put more than three nouns together. Use "the" and "a" where English needs them.
- Write numbers as figures."""

SECTION_HELP = {
    "profile": "tags, dependents, age and city if known", "fbs": "FBS score, groups, weights, history", "net_worth": "assets, liabilities, net worth",
    "assets": "holdings, class, value, SIP", "liabilities": "loans, EMI, credit score, suggested ranges", "insurance": "life and health cover, policy evaluation",
    "income": "annual income by source", "expense": "annual expenses by type", "scoring": "the 14 ratio scores with ideal values and actuals",
    "tax": "old vs new regime figures and recommendation", "mutual_funds": "fund holdings, expense ratio, overlap", "commission_loss": "commission lost on insurance or funds",
    "credit_card": "credit card evaluation", "estate": "will and nominees", "cashflow": "next three months cash flow", "action_plan": "stored action plan",
    "next_consultation": "next meeting date and agenda", "fwp": "FWP report status", "flags": "data flags", "not_in_workbook": "what is not stored",
    "meta": "source, money sign, dates",
    "one_view": "the 1 View totals as shown in EOS", "credit_cards": "names of the cards held", "meeting_history": "past meetings and their financial impact",
    "data_quality": "which values were rounded on screen (approximate)", "source_record": "the original EOS extract, values as displayed",
    "schema_version": "format version of this record",
    "fwp_history": "every financial wellness plan by date: FBS, totals, the 14 parameters with ideal ranges and colours, holdings, advice, next meeting",
    "reference": "acmefinance wording: this customer's Money Sign (traits, description, biases) and what MoneySign is, the FBS band for the score, what the FBS is and what moves it"}

_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.Pow: operator.pow, ast.USub: operator.neg, ast.UAdd: operator.pos}


def safe_calc(expr):
    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Pow) and abs(b) > 10:
                raise ValueError("exponent too large")
            return _OPS[type(n.op)](a, b)
        if isinstance(n, ast.UnaryOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.operand))
        raise ValueError("only numbers and + - * / ** are allowed")
    return ev(ast.parse(expr.replace(",", "").replace("₹", "").strip(), mode="eval"))


def snapshot_view(c):
    from .store import store
    from . import analysis as an
    v = {k: x for k, x in c.items() if not k.startswith("_")}
    ref = store.reference
    v["reference"] = {"money_sign": an.money_sign_ref(c, ref), "money_sign_background": ref.get("money_sign"), "fbs_band": an.fbs_band(c, ref),
                      "fbs_guide": ref.get("fbs")}
    return v


SECTION_NAME = {"profile": "the profile", "fbs": "the Financial Behaviour Score", "net_worth": "net worth", "assets": "the assets", "liabilities": "the loans",
                "insurance": "insurance cover", "income": "income", "expense": "expenses", "scoring": "the financial ratios", "tax": "the tax position",
                "mutual_funds": "the mutual funds", "commission_loss": "commission costs", "credit_card": "the credit card", "credit_cards": "the credit cards",
                "estate": "the will and nominees", "cashflow": "the cash flow", "action_plan": "the action plan", "next_consultation": "the next meeting",
                "fwp": "the financial plan", "flags": "the data checks", "not_in_workbook": "what is not on record", "meta": "the record details",
                "reference": "the Money Sign and FBS guide", "one_view": "the 1 View summary", "meeting_history": "past meetings",
                "data_quality": "notes on the data", "source_record": "the original workbook", "schema_version": "the record format",
                "fwp_history": "the earlier financial plans"}


def _num(v):
    if isinstance(v, float) and not v.is_integer():
        return f"{v:,.2f}"
    return f"{int(round(v)):,}"


def _prompt_list():
    from . import prompts as P
    return [m for m in P.META if m["cust"] and not m["id"].startswith("sc_") and m["id"] not in ("followup", "calllog", "sayit", "cview", "toolkit")]


def _run_prompt(c, pid, customers, shown):
    from . import prompts as P
    if pid not in {m["id"] for m in _prompt_list()}:
        return json.dumps({"error": f"unknown prompt {pid}"}), "Skipped an analysis that is not available"
    a = P.run(pid, c, {"customers": customers or {}, "history": [], "text": ""})
    title = P.fill(P.BY_ID[pid]["title"], c)
    if a.status in ("blocked", "na"):
        return json.dumps({"status": a.status, "reason": a.reason, "needed": a.gaps}, default=str), f"Checked {title}: not available"
    if pid not in shown:
        shown[pid] = [b for b in a.blocks if b.get("kind") != "flag" and b.get("type") != "form"]
    return json.dumps({"status": a.status, "analysis": title, "figures": a.facts, "not_available": a.gaps}, ensure_ascii=False, default=str), f"Ran the analysis: {title}"


def run_tool(c, name, inp, allowed, customers=None, shown=None):
    """Returns (result_text, step_label). shown collects the tables of analyses run with run_prompt."""
    if name == "run_prompt":
        out, label = _run_prompt(c, str(inp.get("prompt_id", "")), customers, shown if shown is not None else {})
        allowed |= verify.collect(json.loads(out))
        return out, label
    view = snapshot_view(c)
    if name == "list_sections":
        return json.dumps({k: SECTION_HELP.get(k, "") for k in view}), "Checking what is on record"
    if name == "get_section":
        sec = inp.get("name", "")
        if sec not in view:
            return json.dumps({"error": f"unknown section {sec}", "sections": list(view)}), "Looking for information that is not on record"
        return json.dumps(view[sec], ensure_ascii=False), f"Looking at {SECTION_NAME.get(sec, sec.replace('_', ' '))}"
    if name == "get_flags":
        return json.dumps(view["flags"], ensure_ascii=False), "Looking at the data checks"
    if name == "calculate":
        try:
            v = safe_calc(inp.get("expression", ""))
            allowed.add(float(v))
            return json.dumps({"result": v}), f"Worked out {inp.get('expression', '').strip()} = {_num(v)}"
        except Exception as e:
            return json.dumps({"error": str(e)}), "A calculation could not be done"
    return json.dumps({"error": "unknown tool"}), "Skipped a step that is not available"


def tools():
    lst_ = _prompt_list()
    from . import prompts as P
    return BASE_TOOLS + [{"name": "run_prompt",
                          "description": "Run a ready-made analysis for this customer and get its computed figures. Its tables are shown to the RIA with your answer. Available:\n"
                                         + "\n".join(f"- {m['id']}: {P.fill(m['title'], None)} ({m['desc'] or m['q']})" for m in lst_),
                          "input_schema": {"type": "object", "properties": {"prompt_id": {"type": "string", "enum": [m["id"] for m in lst_]}}, "required": ["prompt_id"]}}]


async def run(c, question, client=None, customers=None):
    """Yields ("step", label, detail) | ("thinking", delta, id) | ("text", delta) | ("blocks", list) | ("done", allowed_numbers, usage)."""
    cl = client or llm.client()
    allowed = verify.collect(snapshot_view(c))
    system = SYSTEM
    first = c["meta"]["name"].split()[0]
    msgs = [{"role": "user", "content": f"CUSTOMER: {c['meta']['name']} (first name {first})\nQUESTION: {question}"}]
    shown = {}
    tl = tools()
    usage = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}
    for turn in range(max(10, config.MAX_AGENT_TURNS)):
        p = llm.params(system=system, tools=tl, messages=msgs)
        wrote = False
        try:
            async with cl.messages.stream(**p) as s:
                async for ev in s:
                    et = getattr(ev, "type", "")
                    if et == "thinking" and getattr(ev, "thinking", ""):
                        yield ("thinking", ev.thinking, f"r-agent-{turn}")
                    elif et == "text":
                        wrote = True
                        yield ("text", ev.text)
                final = await s.get_final_message()
        except Exception as e:
            if "thinking" in p and llm._thinking_rejected(e):
                llm.THINK.clear()
                llm.THINK.update(type="adaptive")
                continue
            if "output_config" in p and llm._effort_rejected(e):
                config.EFFORT = ""
                continue
            raise
        u = final.usage
        usage["input"] += u.input_tokens
        usage["output"] += u.output_tokens
        usage["cache_read"] += getattr(u, "cache_read_input_tokens", 0) or 0
        if final.stop_reason != "tool_use":
            if shown:
                yield ("blocks", [b for bl in list(shown.values())[:3] for b in bl])
            yield ("done", allowed, usage)
            return
        if wrote:
            yield ("reset",)                  # text written before more tool calls is a draft; the final turn rewrites it
        msgs.append({"role": "assistant", "content": final.content})
        results = []
        for b in final.content:
            if getattr(b, "type", "") == "tool_use":
                out, label = run_tool(c, b.name, b.input or {}, allowed, customers, shown)
                yield ("step", label, "")
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": out})
        msgs.append({"role": "user", "content": results})
    yield ("step", "Stopped after several steps", "")
    if shown:
        yield ("blocks", [b for bl in list(shown.values())[:3] for b in bl])
    yield ("done", allowed, usage)
