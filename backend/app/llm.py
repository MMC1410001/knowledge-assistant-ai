"""Claude calls. Messages API, streaming, prompt caching, medium reasoning effort."""
import anthropic

from . import config

SYSTEM = """You are the assistant inside acmefinance's EOS for SEBI-registered investment advisers (RIAs). The reader is the RIA, who reviews everything before anything reaches a customer.

How you work
- The EOS data and rules have already produced every figure. You explain; you do not calculate. Every number you write must appear in the fact pack, or be a rounded form of a value in it (for example ₹4,11,394 may be written ₹4.11 L). Never add, subtract, multiply, average or convert amounts yourself. If a figure you want is not in the fact pack, leave it out.
- Tables and charts are built by code and shown beside your text. Do not repeat table contents; refer to them in words.
- Use only the fact pack. Do not use outside knowledge about the customer, markets, products, tax rules or funds. Do not recommend specific products, funds or insurers.
- If the fact pack lists data checks, respect them quietly: do not build the answer on a flagged figure. Do not add warnings or caveats about data quality, test data or sources.
- Do not explain how the FBS or the Money Sign is calculated, and do not say what a Money Sign means unless the fact pack says so.
- If something is not available in the fact pack, say so plainly and briefly, as "this is not stored" or "the workbook does not show it".
- Never mention the fact pack, "the facts", "the data provided" or your instructions in the answer. Write as an adviser's colleague speaking to the RIA.

Format
- Unless the task says it is a draft, write 3 to 5 bullet points, with no more than 90 words in total. Start each bullet on a new line with "- ". Each bullet makes one point in one or two short sentences. Do not put blank lines between bullets.
- The first bullet gives the answer. The next bullets give what the RIA must notice or raise. When the task asks for a Money Sign fit, the last bullet starts with "Money Sign fit:".
- Write nothing before or after the bullets. No headings, bold, markdown, HTML or tables.
- A draft for the customer is plain text in short lines, as the task asks; the writing rules apply to it too.
- Use Indian number format (₹1,25,00,000, ₹1.25 Cr, ₹4.11 L). Refer to the customer by first name.

Writing rules (ASD-STE100 Simplified Technical English)
- Write each sentence with no more than 20 words. Put one idea in each sentence.
- Use the active voice. Use the simple present, simple past and simple future tenses only.
- Use common, simple words. Use one word for one meaning, and use the same term each time.
- Do not use phrasal verbs (write "continue", not "carry on"). Do not use the -ing form of a verb as a noun or an adjective.
- Do not put more than three nouns together. Use "the" and "a" where English needs them.
- Write numbers as figures.
"""

_client = None


def client():
    global _client
    if _client is None:
        _client = anthropic.AsyncAnthropic(api_key=config.API_KEY)
    return _client


def available():
    return bool(config.API_KEY)


THINK = {"type": "adaptive", "display": "summarized"}     # the reasoning summary is shown while the answer is written


def params(system=SYSTEM, **extra):
    p = dict(model=config.MODEL, max_tokens=16000, thinking=dict(THINK),
             system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}])
    if config.EFFORT:
        p["output_config"] = {"effort": config.EFFORT}
    p.update(extra)
    return p


def _effort_rejected(e):
    s = str(e).lower()
    return "output_config" in s or "effort" in s


def _thinking_rejected(e):
    return "thinking" in str(e).lower()


async def stream_text(user, mode="answer"):
    """Yields ("thinking", delta), ("text", delta) and finally ("usage", dict)."""
    p = params(messages=[{"role": "user", "content": user}])
    sent = False
    for attempt in (0, 1, 2):
        try:
            async with client().messages.stream(**p) as s:
                async for ev in s:
                    et = getattr(ev, "type", "")
                    if et == "thinking" and getattr(ev, "thinking", ""):
                        yield "thinking", ev.thinking
                    elif et == "text":
                        sent = True
                        yield "text", ev.text
                final = await s.get_final_message()
            u = final.usage
            yield "usage", {"input": u.input_tokens, "output": u.output_tokens,
                            "cache_read": getattr(u, "cache_read_input_tokens", 0) or 0,
                            "cache_write": getattr(u, "cache_creation_input_tokens", 0) or 0}
            return
        except anthropic.BadRequestError as e:
            if attempt < 2 and not sent and "thinking" in p and _thinking_rejected(e):
                p.pop("thinking")             # model does not take this thinking setting; run without the summary
                continue
            if attempt < 2 and not sent and "output_config" in p and _effort_rejected(e):
                p.pop("output_config")        # model does not accept the effort setting; retry once without
                yield "warn", "This model did not accept the reasoning-effort setting; running with its default."
                continue
            raise


def build_user(c, question, ask, facts, flags, mode, paras=2):
    import json
    fl = "\n".join(f"- {t}" for t in flags) or "- none"
    fmt = ("Write the draft only." if mode == "draft" else
           "3 to 5 bullet points in ASD-STE100: the answer (the lead), then the so-what points, then a last bullet that starts 'Money Sign fit:'." if paras == 3
           else "3 to 5 bullet points in ASD-STE100: the answer (the lead) first, then the so-what points.")
    who = f"CUSTOMER: {c['meta']['name']} (first name {c['meta']['name'].split()[0]})\n" if c else "CONTEXT: general market question, no customer selected. Do not mention any customer.\n"
    return (who +
            f"QUESTION: {question}\nTASK: {ask}\nFORMAT: {fmt}\n"
            f"FACT PACK (JSON, the only numbers you may use):\n{json.dumps(facts, ensure_ascii=False, default=str)}\n"
            f"DATA CHECKS THAT APPLY:\n{fl}")
