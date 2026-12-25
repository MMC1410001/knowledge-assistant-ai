"""Open what-if questions: Claude Opus 5.5 (medium effort, adaptive thinking) reasons over the
customer's stored data and runs the scenario engine as a tool.

Same read-only tools as the open agent, plus run_projection (the Monte Carlo engine) and
request_inputs, which ends the turn and shows the RIA a form for anything not in the data.
"""
import json

import anthropic

from . import agent, config, llm, msfit, scenario as S, verify

CHANGE_DOC = """Each change is an object with "type" and its fields (amounts in today's rupees unless noted):
- purchase: name, price, funding ("cash"|"loan"), start (years from now), ltv (% financed), rate (%), tenure (years), fees (% of price, upfront), running (₹ a month), run_years, resale (% of price at the end)
- lump: name, dir ("out"|"in"), amount, year (years from now)
- recurring: name, dir ("out"|"in"), amount, freq ("month"|"year"), start (years from now), years
- retire: years (change in retirement age, negative is earlier)
- longevity: plan_age
- crash: drop (% equity fall), mode ("beforeret"|"fromnow"), when (years)
- returns: shift (percentage points added to all returns, negative is lower)
- inflation: shift (percentage points added to inflation)
- health: shift (extra healthcare inflation, percentage points)
- expense: pct (change in retirement spending, %)
- sippause: from (month), months
- sipchange: delta (₹ a month, negative is a cut), from (years from now), years (0 = until retirement)
- salary: growth (% a year that the SIP grows instead of the step-up), years
- jobloss: from (month), months, benefit (₹ a month still coming in)
- concentrated: holding (₹ value of one stock or asset inside the investments), drop (% fall now), job_months (months of lost income too, 0 if none)
- goal: name, cost, years (due in), infl (% a year), fx (% a year rupee depreciation, for foreign costs)
Down payments, EMIs, running costs and bills are paid from investments; only the SIP is added from income."""

TOOLS = agent.BASE_TOOLS + [
    {"name": "run_projection",
     "description": "Run the scenario engine: 2,000 Monte Carlo market paths for today's plan and for the plan with the changes, on the same random draws. "
                    "Returns the chance the plan works (of 100 futures), typical and tough-market savings at retirement, how long the money lasts, goal success, "
                    "and the funding gap if below the 85 of 100 aim. Profile inputs not given here come from the stored data and the RIA's inputs in this chat.\n" + CHANGE_DOC,
     "input_schema": {"type": "object", "properties": {
         "label": {"type": "string", "description": "Short name of this what-if, e.g. 'Buys a ₹12 L car on a loan'"},
         "changes": {"type": "array", "items": {"type": "object", "properties": {"type": {"type": "string", "enum": S.CHANGE_TYPES}}, "required": ["type"]}},
         "profile": {"type": "object", "description": "Optional overrides: age, retire_age, retire_spend (₹ a month in retirement, today's ₹), plan_age, step_up (%), pension (₹ a month), corpus (investable ₹), sip (fund and ETF SIPs, ₹ a month), other_contrib (EPF, PPF, NPS, ESOP, gold, ₹ a month), eq_pre (% equity before retirement)"},
         "market": {"type": "object", "description": "Optional overrides in % a year: eq_mean, eq_vol, debt_mean, infl"}},
         "required": ["label", "changes"]}},
    {"name": "request_inputs",
     "description": "Ask the RIA for inputs that are essential, not in the stored data and not given in the chat (for example age, retirement age, retirement spending, or a price the question leaves open). "
                    "This ends your turn: the RIA sees a short form and the conversation resumes with the answers. Ask for as few fields as possible, and suggest a value where the data supports one.",
     "input_schema": {"type": "object", "properties": {
         "reason": {"type": "string", "description": "One sentence to the RIA on why these are needed"},
         "fields": {"type": "array", "items": {"type": "object", "properties": {
             "key": {"type": "string", "description": "Use age, retire_age, retire_spend, plan_age, step_up or pension for profile inputs; any short snake_case key otherwise"},
             "label": {"type": "string"}, "kind": {"type": "string", "enum": ["n", "inr"]}, "suggested": {"type": "number"}},
             "required": ["key", "label", "kind"]}}},
         "required": ["reason", "fields"]}},
]

SYSTEM = """You are the what-if analyst inside acmefinance's EOS for SEBI-registered investment advisers (RIAs). The reader is the RIA, who reviews everything before it reaches a customer.

How you work
- Read the customer's stored data with the tools. Do not guess stored values.
- Turn the what-if into the scenario engine's changes and call run_projection. Use it for anything about retirement, goals, affordability or long-term wealth. You may run it more than once to compare options, at most four times.
- Do every other piece of arithmetic with calculate. Never work numbers out in your head.
- If an input that decides the answer is not in the data or the chat, call request_inputs rather than assuming it. Do not ask for what the data already holds.
- If the question cannot be modelled with the engine, give a reasoned estimate with calculate, state each assumption plainly and call it an estimate.
- Use only the stored data, tool results and the RIA's inputs. Do not recommend specific products, funds or insurers. Respect the data flags quietly; do not add warnings about data quality, test data or sources.
- Write no answer text until you have the figures you need.

Format (plain text: no markdown, bold, tables or # headings)
- First, 2 to 4 bullet points (no more than 70 words in total), each on its own line starting with "- ": the estimate with the key figures, then what drives it.
- Then, after one blank line, the line "How this was worked out:" and up to 4 bullet points (inputs, what was simulated, assumptions).
- Then, only if something needs confirming, the line "To confirm with the customer:" and up to 3 bullet points.
- Last, after one blank line, the line "Recommendations:" and one bullet for each option you worked out (2 to 5), each with its key figure. Do not put the Money Sign in the first bullets.
- Then the line "Best fit for the Money Sign:" and one bullet that names the option that suits the customer's Money Sign best and says why. Use only the Money Sign traits, description and biases given. Do not invent traits.
- Separate these parts with one blank line. Indian number format (₹4.11 L, ₹1.25 Cr). Refer to the customer by first name. Say simulated results are illustrations under stated assumptions, not a promise.

Writing rules (ASD-STE100 Simplified Technical English)
- Write each sentence with no more than 20 words. Put one idea in each sentence.
- Use the active voice. Use the simple present, simple past and simple future tenses only.
- Use common, simple words. Use one word for one meaning, and use the same term each time.
- Do not use phrasal verbs (write "continue", not "carry on"). Do not use the -ing form of a verb as a noun or an adjective.
- Do not put more than three nouns together. Use "the" and "a" where English needs them.
- Write numbers as figures."""


def _user(c, question, known, inputs, reply, mode):
    d = S.data_profile(c)
    lines = [f"CUSTOMER: {c['meta']['name']} (first name {c['meta']['name'].split()[0]})", f"QUESTION: {question}"]
    if mode and mode not in ("Ask", "Scenario Planning"):
        lines.append(f"PLANNING FOCUS CHOSEN BY THE RIA: {mode}")
    lines.append("ALREADY TAKEN FROM THE WORKBOOK FOR THE ENGINE: " + json.dumps({k: d[k] for k in ("corpus", "liquid", "sip", "other_contrib", "living", "cur_expense", "emi", "income_month", "eq_pre", "networth")}))
    lines.append("INPUTS THE RIA GAVE IN THIS CHAT: " + (json.dumps({**known, **inputs}) if (known or inputs) else "none yet"))
    if reply:
        lines.append(f"THE RIA'S REPLY TO YOUR REQUEST FOR INPUTS: {reply}")
    lines.append("ENGINE DEFAULT ASSUMPTIONS (% a year): " + json.dumps(S.MARKET) + f"; aim {round(S.TARGET * 100)} of 100 futures")
    ms = msfit.sign(c)
    lines.append("MONEY SIGN (acmefinance wording): " + (json.dumps(ms, ensure_ascii=False) if ms else "not stored; leave out the Best fit for the Money Sign part"))
    return "\n".join(lines)


def _params(msgs, fallback=True):
    p = dict(model=config.WHATIF_MODEL, max_tokens=16000, tools=TOOLS, messages=msgs,
             system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
             thinking={"type": "adaptive", "display": "summarized"}, output_config={"effort": config.WHATIF_EFFORT})
    if fallback:
        p.update(betas=["server-side-fallback-2026-07-01"], fallbacks="default")
    return p


async def run(c, question, known, inputs=None, reply="", mode=None, client=None):
    """Yields ("step", label, detail, status) | ("text", delta) | ("blocks", list) | ("form", block, fields, reason) | ("refusal",) | ("done", allowed, usage)."""
    cl = client or llm.client()
    inputs = inputs or {}
    allowed = verify.collect(agent.snapshot_view(c)) | verify.collect([question, reply, known, inputs, S.MARKET, S.data_profile(c)])
    msgs = [{"role": "user", "content": _user(c, question, known, inputs, reply, mode)}]
    usage = {"input": 0, "output": 0, "cache_read": 0}
    fallback, runs, shown = True, 0, None
    for turn in range(max(8, config.MAX_AGENT_TURNS)):
        think, wrote = "", False
        try:
            async with cl.beta.messages.stream(**_params(msgs, fallback)) as s:
                async for ev in s:
                    et = getattr(ev, "type", "")
                    if et == "text":
                        wrote = True
                        yield ("text", ev.text)
                    elif et == "thinking" and getattr(ev, "thinking", ""):
                        think += ev.thinking
                        yield ("thinking", ev.thinking, f"r-whatif-{turn}")
                final = await s.get_final_message()
        except anthropic.BadRequestError as e:
            if fallback and "fallback" in str(e).lower():
                fallback = False                    # not offered on this platform; run without the server-side fallback
                continue
            raise
        u = final.usage
        usage["input"] += u.input_tokens
        usage["output"] += u.output_tokens
        usage["cache_read"] += getattr(u, "cache_read_input_tokens", 0) or 0
        if final.stop_reason == "refusal":
            yield ("refusal",)
            yield ("done", allowed, usage)
            return
        if final.stop_reason != "tool_use":
            if shown:
                yield ("blocks", shown)
            yield ("done", allowed, usage)
            return
        if wrote and final.stop_reason == "tool_use":
            yield ("reset",)
        msgs.append({"role": "assistant", "content": final.content})
        results, ask = [], None
        for b in final.content:
            if getattr(b, "type", "") != "tool_use":
                continue
            inp = b.input if isinstance(b.input, dict) else {}
            if b.name == "request_inputs":
                ask = inp
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": "Form shown to the RIA."})
            elif b.name == "run_projection":
                runs += 1
                if runs > 4:
                    out, label = {"error": "projection limit reached; answer with the runs you have"}, "Enough projections run"
                else:
                    ch = inp.get("changes") if isinstance(inp.get("changes"), list) else []
                    try:
                        res, pair = S.project(c, known, {**inputs, **(inp.get("profile") or {})}, [x for x in ch if isinstance(x, dict)], inp.get("market"))
                    except Exception as e:  # a malformed change should not end the answer
                        res, pair = {"error": f"{type(e).__name__}: {e}"}, None
                    out = res
                    lbl = str(inp.get("label") or "what-if")[:80]
                    if pair:
                        allowed |= verify.collect(res)
                        shown = S.projection_blocks(lbl, *pair)
                        allowed |= verify.blocks_numbers(shown)
                        label = f"Projected: {lbl}"
                        detail = f"the plan works in {res['today']['works_in_100']} of 100 futures today and {res['with_change']['works_in_100']} of 100 with the change"
                    else:
                        label, detail = "That projection could not be run", "missing details" if res.get("missing") else ""
                    yield ("step", label, detail if pair else detail, "done" if pair else "warn")
                    results.append({"type": "tool_result", "tool_use_id": b.id, "content": json.dumps(out, default=str)})
                    continue
                yield ("step", label, "", "warn")
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": json.dumps(out)})
            else:
                out, label = agent.run_tool(c, b.name, inp, allowed)
                yield ("step", label, "", "done")
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": out})
        if ask is not None:
            fields = [f for f in (ask.get("fields") or []) if isinstance(f, dict) and f.get("key")][:8]
            yield ("form", fields, str(ask.get("reason") or ""))
            yield ("done", allowed, usage)
            return
        msgs.append({"role": "user", "content": results})
    yield ("step", "Stopped after several steps", "", "warn")
    if shown:
        yield ("blocks", shown)
    yield ("done", allowed, usage)
