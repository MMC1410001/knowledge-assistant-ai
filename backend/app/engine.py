"""One chat turn: load customer, pick the prompt, check data, build blocks, ask Claude, verify.

Yields events for the front end (server-sent events). The "step" events are the
visible working steps: what the system actually did, with real timings.
"""
import hashlib
import json
import time

from . import analysis as an, config, followups, llm, router, verify, agent, whatif
from . import prompts as P
from . import scenario as SCN
from .blocks import note, lst
from .store import store



def chips(ids, c, customers, exclude=()):
    out = []
    for pid in ids:
        if pid in exclude or pid not in P.BY_ID:
            continue
        m = P.BY_ID[pid]
        if m["cust"] and not c:
            continue
        a = P.run(pid, c if m["cust"] else None, {"customers": customers, "history": [{"title": "x"}], "text": ""})
        if a.status in ("ready", "partial"):
            out.append({"id": pid, "title": P.fill(m["title"], c), "q": P.fill(m["q"], c)})
        if len(out) == 3:
            break
    return out


def _status_detail(a):
    if a.status == "ready":
        return "Everything needed is on record"
    if a.status == "partial":
        return "Most of it is on record; not available: " + "; ".join(a.gaps)
    if a.status == "na":
        return "This does not apply to the customer"
    return "The record does not hold what this needs"


def _shown(blocks):
    """What the reader sees: no data-check warnings (they still guide the written answer)."""
    return [b for b in blocks if b.get("kind") != "flag"]


async def _fol(c, customers, question, answer, pid, alts, seen, label="Follow-ups"):
    """Two or three follow-ups, never one already asked or offered in this chat."""
    items = await followups.suggest(c, customers, question, answer, pid=pid, alts=alts, seen=seen)
    return {"type": "follow", "label": label, "items": items}


def _vals_text(vals, fields):
    lab = {f["key"]: f["label"] for f in fields}
    fmt = lambda v: (SCN.inr(v) if abs(v) >= 1000 else f"{v:g}") if isinstance(v, (int, float)) else str(v)
    return "; ".join(f"{lab.get(k, k)} = {fmt(v)}" for k, v in vals.items())


async def chat(customer_id, prompt_id, text, history, mode=None, scenario=None, seen=None):
    t0 = time.perf_counter()
    n_steps = 0

    def ms():
        return int((time.perf_counter() - t0) * 1000)

    def step(label, detail="", status="done", sid=None):
        nonlocal n_steps
        n_steps += 1
        return {"type": "step", "id": sid or f"s{n_steps}", "label": label, "detail": detail, "status": status, "ms": ms()}

    customers = store.customers
    c = store.get(customer_id) if customer_id else None
    if customer_id and not c:
        yield {"type": "error", "message": f"Unknown customer {customer_id}"}
        return
    fn = an.first(c) if c else None
    text = (text or "").strip()

    if c:
        m = c["meta"]
        yield step(f"Opening {m['name']}'s financial profile",
                   f"Workbook last updated {P.dt(m['workbook_updated'])}" if m.get("workbook_updated") else "")

    # ----- scenario planning state carried by the chat -----
    scn = dict(scenario or {})
    pending = scn.get("pending")

    # ----- open what-if (Acme): a form answer, a reply to its request, or a regenerate -----
    if c and (prompt_id == "whatif_open" or (not prompt_id and text and pending == "whatif_open")):
        async for ev in _whatif(c, text, scn, step, ms, customers, mode, seen):
            yield ev
        return

    # ----- which prompt -----
    matched_how = "chip"
    if prompt_id and prompt_id in P.BY_ID:
        pid = prompt_id
        yield step(f"Looking at: {P.fill(P.BY_ID[pid]['title'], c)}")
    elif text:
        pid = None
        if c and pending in SCN.SC:
            fields = (SCN.PROFILE_FIELDS if not SCN.SC[pending].get("tool") else []) + SCN.fields_for(pending, c)
            vals = await SCN.extract(text, fields)
            if vals:
                pid = pending
                scn.update(values={**(scn.get("params") or {}), **vals}, submitted=True)
                scn["for"] = pid
                yield step(f"Noted your inputs for: {P.fill(P.BY_ID[pid]['title'], c)}", _vals_text(vals, fields))
        if not pid:
            # a ready-made prompt only when the question asks exactly what it answers; anything else goes to an analyst
            pid, is_whatif, how = await router.route(text, c, mode)
            if c and how == "model" and not pid:
                yield step("This question goes beyond the ready-made analyses", "Working it out from the customer's record")
                agen = _whatif(c, text, scn, step, ms, customers, mode, seen) if (is_whatif or mode == "Scenario Planning") else _open_agent(c, text, step, ms, customers, mode, seen)
                async for ev in agen:
                    yield ev
                return
            if c and pid in SCN.SC and (len(P.scenario_hits(text)) > 1 or P.is_compound(text)):
                yield step("This what-if combines several changes", "Working it through as one combined question")
                async for ev in _whatif(c, text, scn, step, ms, customers, mode, seen):
                    yield ev
                return
            if not pid and (not c or mode == "Macro Research"):
                pid = P.macro_route(text)
            if pid:
                matched_how = "typed"
                yield step(f"Understood the question as: {P.fill(P.BY_ID[pid]['title'], c)}")
                if c and pid in SCN.SC:
                    fields = (SCN.PROFILE_FIELDS if not SCN.SC[pid].get("tool") else []) + SCN.fields_for(pid, c)
                    vals = await SCN.extract(text, fields)
                    scn.update(values=vals, submitted=False, params={})
                    scn["for"] = pid
                    if vals:
                        yield step("Took these inputs from your question", _vals_text(vals, fields))
            else:
                pid = None
    else:
        yield {"type": "error", "message": "Ask a question or pick a prompt."}
        return

    # ----- open question -----
    if pid is None:
        yield step("Thinking about this question from the customer's record")
        if not c:
            yield {"type": "meta", "title": "Open question", "status": "blocked", "customer": None}
            if mode == "Macro Research":
                yield {"type": "text", "delta": "I can answer questions about the India macro calendar and global market P/E valuations from the stored data. Pick one of these, or name an indicator or a country.", "kind": "gap"}
                yield {"type": "blocks", "blocks": []}
                yield await _fol(None, customers, text, "", None, ["macro_calendar", "market_pe"], seen, "Try instead")
            else:
                yield {"type": "text", "delta": "Pick a customer first so I can look at their stored data."}
            yield {"type": "done", "ms": ms()}
            return
        if mode == "Scenario Planning" or P.is_whatif(text):
            async for ev in _whatif(c, text, scn, step, ms, customers, mode, seen):
                yield ev
            return
        async for ev in _open_agent(c, text, step, ms, customers, mode, seen):
            yield ev
        return

    meta = P.BY_ID[pid]
    if meta["cust"] and not c:
        yield {"type": "error", "message": "Pick a customer first. This prompt needs a customer's data."}
        return
    question = text or P.fill(meta["q"], c)
    if pid in SCN.SC and scn.get("for") not in (None, pid):
        scn.update(values={}, submitted=False, params={})          # inputs given for another scenario do not carry over
    ctx = {"customers": customers, "history": history or [], "text": text, "scn": scn}
    tr = time.perf_counter()
    a = P.run(pid, c if meta["cust"] else None, ctx)
    if pid in SCN.SC and a.status == "ready":
        yield step("Simulated 2,000 possible market futures", "For today's plan, the what-if, the other choices and what it would take to close any gap")
    title = P.fill(meta["title"], c)
    if a.status == "input":
        yield step("Checking what information is available", "A few details are needed from you first")
        yield {"type": "meta", "prompt_id": pid, "title": title, "status": "ready", "mode": "answer",
               "customer": c["meta"]["name"], "question": question, "snapshot": c["_hash"], "file": c["_file"]}
        yield {"type": "text", "delta": a.lead}
        yield {"type": "blocks", "blocks": _shown(a.blocks)}
        yield {"type": "scenario", "state": a.scenario}
        yield await _fol(c, customers, question, a.lead, pid, a.alts, seen)
        yield {"type": "done", "ms": ms(), "cached": False, "model": None, "lead": ""}
        return
    yield step("Checking what information is available", _status_detail(a))
    yield {"type": "meta", "prompt_id": pid, "title": title, "status": a.status, "mode": a.mode,
           "customer": c["meta"]["name"] if c else None, "question": question,
           "snapshot": c["_hash"] if c else None, "file": c["_file"] if c else None}
    if a.scenario:
        yield {"type": "scenario", "state": a.scenario}

    # ----- cannot answer: fast response, no model -----
    if a.status in ("blocked", "na"):
        if a.status == "na":
            lead = f"This doesn't apply to {fn}. {a.reason}"
        else:
            lead = f"I can't answer this{f' for {fn}' if fn else ''} on the current data. {a.reason}"
        blocks = []
        if a.gaps:
            blocks.append(lst("What would be needed", a.gaps))
        yield {"type": "text", "delta": lead, "kind": "gap"}
        yield {"type": "blocks", "blocks": blocks}
        yield step("Finding related questions that can be answered")
        yield await _fol(c, customers, question, lead, pid, a.alts or ["top3", "brief", "emergency"], seen, "Try instead")
        yield {"type": "done", "ms": ms(), "cached": False, "model": None}
        return

    # ----- fact pack and blocks -----
    yield step("Gathering the relevant figures")
    blocks = _shown(a.blocks)
    # data checks guide the written answer but are not shown; notes about illustrative test values are left out entirely
    flags = [f for f in (P.an.open_flags(c, a.areas) if c and a.areas else []) if not f["id"].startswith("illustrative_") and f.get("severity") == "check"]

    fallback = a.lead if a.mode == "draft" else "\n".join("- " + x.strip() for x in [a.lead] + (a.sowhat.split("\n\n") if a.sowhat else []) if x.strip())
    allowed = verify.collect(a.facts) | verify.blocks_numbers(a.blocks) | verify.collect([f["text"] for f in flags])
    flag_texts = [f["text"] for f in flags]

    # ----- the words -----
    final_text, model_used, cached = None, None, False      # every answer is written afresh; nothing is cached
    if not llm.available():
        yield step("Writing a summary from the figures", "The writing assistant is not connected")
        final_text = fallback
        yield {"type": "text", "delta": final_text}
    else:
        user = llm.build_user(c, question, a.ask, a.facts, flag_texts, a.mode, a.paras)
        yield step("Writing the answer", status="running", sid="model")
        buf, first_tok, usage, failed = "", None, {}, None
        tm = time.perf_counter()
        try:
            async for kind, val in llm.stream_text(user, a.mode):
                if kind == "thinking":
                    yield {"type": "thinking", "sid": "r-model", "delta": val}
                elif kind == "text":
                    if first_tok is None:
                        first_tok = int((time.perf_counter() - tm) * 1000)
                    buf += val
                    yield {"type": "text", "delta": val}
                elif kind == "usage":
                    usage = val
                elif kind == "warn":
                    pass
        except Exception as e:
            failed = f"{type(e).__name__}: {str(e)[:300]}"
        if failed:
            yield dict(step("The writing assistant did not respond", "Showing a summary built from the figures instead", status="warn"))
            final_text = fallback
            yield {"type": "text_replace", "text": final_text}
        else:
            yield {**step("Wrote the answer", sid="model"), "ms": ms()}
            model_used = config.MODEL
            final_text = buf.strip()
            yield step("Double-checking every figure against the customer's record")
            bad = verify.check(final_text, allowed)
            if bad:
                yield step("A figure did not match the record", "Showing a summary built directly from the figures instead", status="warn")
                final_text = fallback
                yield {"type": "text_replace", "text": final_text}
            else:
                yield step("All figures match the customer's record")

    # tables, figures and data checks come after the written answer
    yield step("Preparing the tables and charts")
    yield {"type": "blocks", "blocks": blocks}
    yield await _fol(c, customers, question, final_text, pid, a.alts, seen)
    yield {"type": "done", "ms": ms(), "cached": cached, "model": model_used, "lead": final_text.split("\n\n")[0] if final_text else ""}


async def _open_agent(c, text, step, ms, customers, mode=None, seen=None):
    fn = an.first(c)
    yield {"type": "meta", "prompt_id": None, "title": "Open question", "status": "ready", "mode": "answer", "customer": c["meta"]["name"], "question": text,
           "snapshot": c["_hash"], "file": c["_file"], "open": True}
    if not llm.available():
        yield step("The writing assistant is not connected", status="warn")
        yield {"type": "blocks", "blocks": []}
        yield {"type": "text", "delta": f"This question is not in the prompt library, and it needs the Claude API to answer from {fn}'s stored data. The key is not set yet, so here are questions I can answer now.", "kind": "gap"}
        yield await _fol(c, customers, text, "", None, ["top3", "brief", "emergency", "cashflow"], seen, "Try instead")
        yield {"type": "done", "ms": ms()}
        return
    yield step("Looking into the customer's record", "Reading only the parts this question needs")
    yield {"type": "blocks", "blocks": []}
    buf, allowed, usage, failed, blocks = "", set(), {}, None, []
    try:
        async for item in agent.run(c, text + (f"\n(Planning focus chosen by the RIA: {mode})" if mode and mode != 'Ask' else ''), customers=customers):
            if item[0] == "blocks":
                blocks = item[1]
            elif item[0] == "reset":
                buf = ""
                yield {"type": "text_replace", "text": ""}
            elif item[0] == "thinking":
                yield {"type": "thinking", "sid": item[2], "delta": item[1]}
            elif item[0] == "step":
                yield step(item[1])
            elif item[0] == "text":
                buf += item[1]
                yield {"type": "text", "delta": item[1]}
            elif item[0] == "done":
                allowed, usage = item[1], item[2]
    except Exception as e:
        failed = f"{type(e).__name__}: {str(e)[:300]}"
    if failed:
        yield step("The writing assistant did not respond", status="warn")
        yield {"type": "text_replace", "text": "I could not complete this answer. Try one of the library questions."}
    else:
        yield step("Double-checking every figure against the customer's record")
        bad = verify.check(buf, allowed)
        if bad:
            yield step("Some figures are estimates", "Not every figure could be traced to the record or a calculation: " + ", ".join(bad[:6]), status="warn")
        else:
            yield step("All figures match the customer's record")
    yield {"type": "blocks", "blocks": blocks}
    yield await _fol(c, customers, text, buf, None, ["top3", "brief", "holistic"], seen)
    yield {"type": "done", "ms": ms(), "cached": False, "model": config.MODEL}


async def _whatif(c, text, scn, step, ms, customers, mode=None, seen=None):
    """Open what-if questions on Claude Opus 5.5 with the scenario engine as a tool."""
    fn = an.first(c)
    known = {k: v for k, v in SCN._clean(scn.get("known")).items() if k in SCN.PKEYS}
    cont = scn.get("for") == "whatif_open" and scn.get("question")
    same_q = cont and (scn.get("pending") == "whatif_open" or not text or text == scn["question"])
    question = scn["question"] if same_q else text
    inputs = dict(scn.get("inputs") or {}) if same_q else {}       # inputs for an earlier what-if do not carry to a new one
    reply_text = ""
    if cont and scn.get("pending") == "whatif_open":
        fields = [{"key": f["key"], "label": f.get("label", f["key"]), "kind": f.get("kind", "n")} for f in scn.get("fields") or []]
        vals = SCN._clean(scn.get("values")) if scn.get("submitted") else await SCN.extract(text or "", fields)
        for k, v in vals.items():
            (known if k in SCN.PKEYS else inputs)[k] = v
        reply_text = _vals_text(vals, fields) if vals else (text or "")
        if vals:
            yield step("Noted your inputs", reply_text)
    yield {"type": "meta", "prompt_id": "whatif_open", "title": "What-if", "status": "ready", "mode": "answer", "customer": c["meta"]["name"],
           "question": question, "snapshot": c["_hash"], "file": c["_file"], "open": True}
    if not llm.available():
        yield step("The writing assistant is not connected", status="warn")
        yield {"type": "text", "delta": f"This what-if is not one of the ten ready-made scenarios, and open what-ifs need the Claude API to reason over {fn}'s data. The key is not set yet, so here are scenarios that run now.", "kind": "gap"}
        yield {"type": "blocks", "blocks": []}
        yield await _fol(c, customers, text, "", None, ["sc_retire", "sc_car", "sc_sip", "sc_jobloss"], seen, "Try instead")
        yield {"type": "done", "ms": ms()}
        return
    yield step("Working through the what-if", "Reading the customer's record, projecting the outcomes and checking the maths")
    yield {"type": "blocks", "blocks": []}
    buf, allowed, usage, failed, blocks, form, refused = "", set(), {}, None, [], None, False
    try:
        async for item in whatif.run(c, question, known, inputs, reply_text, mode):
            k = item[0]
            if k == "reset":
                buf = ""
                yield {"type": "text_replace", "text": ""}
            elif k == "thinking":
                yield {"type": "thinking", "sid": item[2], "delta": item[1]}
            elif k == "step":
                yield step(item[1], item[2], status=item[3])
            elif k == "text":
                buf += item[1]
                yield {"type": "text", "delta": item[1]}
            elif k == "blocks":
                blocks = item[1]
            elif k == "form":
                form = item
            elif k == "refusal":
                refused = True
            elif k == "done":
                allowed, usage = item[1], item[2]
    except Exception as e:
        failed = f"{type(e).__name__}: {str(e)[:300]}"
    state = {"for": "whatif_open", "known": known, "question": question, "inputs": inputs, "pending": None}
    if failed:
        yield step("The writing assistant did not respond", status="warn")
        yield {"type": "text_replace", "text": "I could not complete this what-if. Try one of the ready-made scenarios."}
    elif refused:
        yield step("This request could not be answered", status="warn")
        yield {"type": "text_replace", "text": "I can't help with this request. Try one of the ready-made scenarios."}
    elif form:
        fields, reason = form[1], form[2]
        ff = []
        for f in fields:
            ff.append({"key": f["key"], "label": f.get("label", f["key"]), "kind": "inr" if f.get("kind") == "inr" else "n", "req": True,
                       "default": known.get(f["key"], inputs.get(f["key"], f.get("suggested")))})
        lead = (reason.strip() + " " if reason.strip() else f"To answer this for {fn} I need a few inputs that are not in the workbook. ") + "Fill in the form below, or reply in your own words."
        if not buf.strip():
            yield {"type": "text", "delta": lead}
        blocks = [SCN.form_block("whatif_open", "Inputs for this what-if", "Continue", [], ff, {f["key"]: f["default"] for f in ff},
                                 "Suggested values are pre-filled where the data supports one. Everything you enter is remembered for the rest of this chat only.")]
        state.update(pending="whatif_open", fields=[{"key": f["key"], "label": f["label"], "kind": f["kind"]} for f in ff])
        yield step("A few details are needed from you", ", ".join(f["label"] for f in ff))
    else:
        yield step("Double-checking every figure")
        bad = verify.check(buf, allowed)
        if bad:
            yield step("Some figures are estimates", "Not every figure could be traced to the record or a projection: " + ", ".join(bad[:6]), status="warn")
        else:
            yield step("All figures match the record and the projections")
    yield {"type": "blocks", "blocks": blocks}
    yield {"type": "scenario", "state": state}
    yield await _fol(c, customers, question, buf, None, ["sc_retire", "sc_sip", "sc_crash", "top3"], seen)
    yield {"type": "done", "ms": ms(), "cached": False, "model": config.WHATIF_MODEL, "lead": buf.split("\n\n")[0] if buf else ""}
