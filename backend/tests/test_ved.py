import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["VED_STORAGE"] = "files"          # tests read the local JSON files, never the shared database

import pytest
from app import agent, analysis as an, config, engine, followups, llm, verify
from app import prompts as P
from app.store import store

CIDS = list(store.customers)


def run(coro_gen):
    async def go():
        return [e async for e in coro_gen]
    return asyncio.run(go())


@pytest.fixture(autouse=True)
def nokey(monkeypatch):
    monkeypatch.setattr(config, "USE_ANSWER_CACHE", False)
    monkeypatch.setattr(llm, "available", lambda: False)


def test_data_adds_up():
    for c in store.customers.values():
        assert all(r[1] != "Check" or r[0] in {x[0] for x in an.checks(c)} for r in an.checks(c))
        assert sum(a["value"] for a in c["assets"]["items"]) == c["assets"]["total"]
        assert sum(c["expense"]["annual"].values()) == c["expense"]["total"]
        for g, _ in an.GROUPS:
            items = c["scoring"][g]["items"]
            assert abs(sum(i["score"] for i in items) / len(items) - c["scoring"][g]["avg"]) < 0.02


@pytest.mark.parametrize("cid", CIDS)
def test_every_prompt_runs(cid):
    for m in P.META:
        evs = run(engine.chat(cid, m["id"], None, [{"prompt_id": "fbs", "title": "FBS score explained", "lead": "x"}]))
        types = [e["type"] for e in evs]
        assert "error" not in types, (cid, m["id"], evs)
        assert types[-1] == "done"
        assert any(e["type"] == "text" for e in evs), (cid, m["id"])
        assert any(e["type"] == "step" for e in evs)


def test_blocked_is_fast_and_suggests_followups():
    evs = run(engine.chat("customer-c", "retire", None, []))
    text = "".join(e.get("delta", "") for e in evs if e["type"] == "text")
    assert "can't answer" in text and "retirement" in text
    follow = [e for e in evs if e["type"] == "follow"][0]
    assert follow["items"] and all(i["id"] != "retire" for i in follow["items"])
    assert evs[-1]["ms"] < 500


def test_na_prepay_customer():
    evs = run(engine.chat("customer-b", "prepay", None, []))
    text = "".join(e.get("delta", "") for e in evs if e["type"] == "text")
    assert "doesn't apply" in text and "no loan" in text


def test_typed_question_routes_to_library():
    evs = run(engine.chat("customer-b", None, "should he switch tax regime?", []))
    meta = [e for e in evs if e["type"] == "meta"][0]
    assert meta["prompt_id"] == "taxregime"
    evs = run(engine.chat("customer-c", None, "am i on track to retire", []))
    assert [e for e in evs if e["type"] == "meta"][0]["prompt_id"] == "retire"


def test_open_question_without_key():
    evs = run(engine.chat("customer-b", None, "what is the weather like on mars", []))
    assert any(e["type"] == "follow" for e in evs)
    assert "not in the prompt library" in "".join(e.get("delta", "") for e in evs if e["type"] == "text")


def test_numbers_values():
    n = store.get("customer-b")
    e = an.emergency(n)
    assert e["actual"] == 44087 and e["monthly_living"] == 22000 and e["months"] == 2.0 and e["gap"] == 87913
    o = store.get("customer-c")
    e = an.emergency(o)
    assert e["ideal"] == 517134 and e["days"] == 4
    assert an.tax(n)["comparison_saving"] == 136812
    assert an.tax(o)["comparison_saving"] == 197012 and an.tax(o)["planning_saving"] == 144240


def test_top3_skips_unreliable_ideals():
    n = [r["metric"] for r in an.ranked(store.get("customer-b"))[:3]]
    assert n == ["Health Insurance", "Life Insurance", "Emergency Funds"]
    o = [r["metric"] for r in an.ranked(store.get("customer-c"))]
    assert "Emergency Funds" not in o


def test_verifier():
    allowed = verify.collect({"a": 411394, "b": 12500000, "c": 59.75, "d": "cover is ₹5 Cr", "m": 0.1})
    assert verify.check("Net worth is ₹4,11,394 or ₹4.11 L, cover ₹1.25 Cr, 60% in funds, ₹5 Cr added, 0.1 months", allowed) == []
    assert verify.check("It will be ₹9,99,999 by 2030", allowed) == ["₹9,99,999"]
    assert verify.check("grew 12.5%", allowed) == ["12.5%"]
    assert verify.check("Calculated 6 Oct 2026 at 4:52 pm, 3 months", allowed) == []


@pytest.mark.parametrize("cid", CIDS)
def test_fallback_text_passes_verifier(cid):
    c = store.get(cid)
    for m in P.META:
        a = P.run(m["id"], c if m["cust"] else None, {"customers": store.customers, "history": [{"title": "t", "lead": "l"}], "text": ""})
        if a.status in ("blocked", "na"):
            continue
        allowed = verify.collect(a.facts) | verify.blocks_numbers(a.blocks)
        assert verify.check(a.lead + " " + a.sowhat, allowed) == [], (cid, m["id"])


def fake_stream(text):
    async def gen(user, mode="answer"):
        yield "text", text[: len(text) // 2]
        yield "text", text[len(text) // 2:]
        yield "usage", {"input": 100, "output": 20, "cache_read": 50, "cache_write": 0}
    return gen


def test_model_text_verified(monkeypatch):
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "stream_text", fake_stream("Customer's emergency fund of ₹44,087 covers about 2.0 months.\n\nThe gap to the ideal is ₹87,913."))
    evs = run(engine.chat("customer-b", "emergency", None, []))
    assert any(e["type"] == "step" and e["label"] == "All figures match the customer's record" for e in evs)
    assert not any(e["type"] == "text_replace" for e in evs)


def test_model_wrong_number_is_replaced(monkeypatch):
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "stream_text", fake_stream("Customer's emergency fund covers about 7.5 months.\n\nThe gap is ₹3,00,000."))
    evs = run(engine.chat("customer-b", "emergency", None, []))
    rep = [e for e in evs if e["type"] == "text_replace"]
    assert rep and "₹44,087" in rep[0]["text"]
    assert any(e["type"] == "step" and e["label"] == "A figure did not match the record" for e in evs)


def test_model_error_falls_back(monkeypatch):
    monkeypatch.setattr(llm, "available", lambda: True)

    async def boom(user, mode="answer"):
        raise RuntimeError("network down")
        yield
    monkeypatch.setattr(llm, "stream_text", boom)
    evs = run(engine.chat("customer-b", "fbs", None, []))
    assert any(e["type"] == "text_replace" for e in evs)
    assert evs[-1]["type"] == "done"


def test_safe_calc():
    assert agent.safe_calc("44087/22000") == pytest.approx(2.0040, abs=1e-3)
    with pytest.raises(Exception):
        agent.safe_calc("__import__('os').system('x')")


class FakeStream:
    def __init__(self, text, content, stop):
        self._t, self._c, self._s = text, content, stop

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def __aiter__(self):
        async def g():
            yield SimpleNamespace(type="thinking", thinking="Reading the stored data first. ")
            if self._t:
                yield SimpleNamespace(type="text", text=self._t)
        return g()

    @property
    def text_stream(self):
        async def g():
            if self._t:
                yield self._t
        return g()

    async def get_final_message(self):
        return SimpleNamespace(stop_reason=self._s, content=self._c, usage=SimpleNamespace(input_tokens=10, output_tokens=5, cache_read_input_tokens=0))


class FakeClient:
    def __init__(self, turns):
        self.turns = list(turns)
        self.messages = SimpleNamespace(stream=lambda **kw: self.turns.pop(0))


def test_agent_loop_with_tools():
    c = store.get("customer-b")
    tu = SimpleNamespace(type="tool_use", id="t1", name="get_section", input={"name": "insurance"})
    tc = SimpleNamespace(type="tool_use", id="t2", name="calculate", input={"expression": "12500000 - 0"})
    client = FakeClient([FakeStream("", [tu], "tool_use"), FakeStream("", [tc], "tool_use"),
                         FakeStream("Life cover is ₹0 against ₹1.25 Cr.\n\nThe gap is ₹1,25,00,000.", [SimpleNamespace(type="text")], "end_turn")])

    async def go():
        return [x async for x in agent.run(c, "how much life cover is missing?", client=client)]
    out = asyncio.run(go())
    kinds = [x[0] for x in out]
    assert kinds.count("step") == 2 and out[-1][0] == "done"
    text = "".join(x[1] for x in out if x[0] == "text")
    assert verify.check(text, out[-1][1]) == []


def test_new_workbook_prompts():
    NEW = ["life_policy", "commission", "mf_check", "good_debt", "card_fit"]
    assert all(p in P.BY_ID for p in NEW) and len(P.META) == 85
    st = lambda cid, pid: P.run(pid, store.customers[cid], {"customers": store.customers, "history": [], "text": ""})
    # Customer: policy, commission, funds, debt, card answer; FBS history is one quarter so it is blocked
    assert [st("customer-c", p).status for p in NEW] == ["partial", "ready", "partial", "partial", "partial"]
    # Customer: no policy to surrender (n/a), no commission or card data (blocked), overlap only, debt ready, FBS fall partial
    assert [st("customer-b", p).status for p in NEW] == ["na", "blocked", "partial", "ready", "blocked"]
    a = st("customer-c", "life_policy")
    assert a.facts["premium_impact"] == 98788 - 6455 and a.facts["cover_reduction_if_surrendered"] == 9879989 - 5000000
    for cid in CIDS:                      # code-written text passes the number checker
        for p in NEW:
            a = st(cid, p)
            if a.status in ("ready", "partial"):
                allowed = verify.collect(a.facts) | verify.blocks_numbers(a.blocks)
                assert verify.check(a.lead + "\n\n" + a.sowhat, allowed) == [], (cid, p)
    for text, pid in [("Should Customer surrender his traditional policy?", "life_policy"), ("how much commission is Customer losing", "commission"),
                      ("check expense ratio and overlap of his funds", "mf_check"), ("how much loan can he borrow", "good_debt")]:
        assert P.match(text)[0] == pid, text


def test_reference_text_money_sign_and_fbs():
    ctx = {"customers": store.customers, "history": [], "text": ""}
    n, o = store.customers["customer-b"], store.customers["customer-c"]
    for c, names, label in [(n, ["Status Quo Bias", "Endowment Bias", "Regret-Aversion Bias"], "Financially Coping"),
                            (o, ["Self-Control Bias", "Status Quo Bias", "Endowment Bias"], "Financially Vulnerable")]:
        a = P.run("moneysign", c, ctx)
        assert a.status == "ready" and [b["name"] for b in a.facts["behavioural_biases"]] == names
        f = P.run("fbs", c, ctx)
        assert f.facts["band_label"] == label and label in f.lead
        assert any(b["type"] == "list" and b["title"] == "What moves the FBS" for b in f.blocks)
        for x in (a, f):
            assert verify.check(x.lead + "\n\n" + x.sowhat, verify.collect(x.facts) | verify.blocks_numbers(x.blocks)) == []
    assert an.fbs_band({"fbs": {"score": 50}}, store.reference)["label"] == "Financially Vulnerable"
    assert an.fbs_band({"fbs": {"score": 76}}, store.reference)["label"] == "Financially Fit"
    assert "reference" in agent.snapshot_view(n)
    assert P.match("what biases does he have")[0] == "moneysign"


def test_written_answer_comes_before_tables():
    for cid, pid in [("customer-b", "fbs"), ("customer-b", "prepay"), ("customer-c", "retire")]:
        types = [e["type"] for e in run(engine.chat(cid, pid, None, []))]
        assert types.index("text") < types.index("blocks") < types.index("follow") < types.index("done"), (cid, pid, types)


def _macro(pid, text, today=(2026, 10, 9)):
    from datetime import date
    P._today = lambda: date(*today)
    a = P.run(pid, None, {"customers": store.customers, "history": [], "text": text})
    return a


def _passes_verifier(a):
    allowed = verify.collect(a.facts) | verify.blocks_numbers(a.blocks)
    return verify.check(a.lead + "\n\n" + a.sowhat, allowed) == []


def test_macro_prompts_registered_and_routed():
    assert len(P.META) == 85 and {"macro_calendar", "market_pe"} <= set(P.BY_ID)
    assert not P.BY_ID["macro_calendar"]["cust"] and not P.BY_ID["market_pe"]["cust"]
    for t, pid in [("Show the macro calendar", "macro_calendar"), ("what was the repo rate decision", "macro_calendar"), ("CPI release date", "macro_calendar"),
                   ("What is the P/E ratio of Japan", "market_pe"), ("which markets are overvalued", "market_pe")]:
        assert P.match(t)[0] == pid, t
    assert P.macro_route("compare US and China valuation") == "market_pe"
    assert P.macro_route("events on 15 october") == "macro_calendar"
    assert P.match("Should Customer prepay the home loan")[0] != "macro_calendar"


def test_macro_calendar_overview_filters_and_events():
    a = _macro("macro_calendar", "")
    assert a.status == "ready" and a.facts["events_total"] == 22
    assert (a.facts["high_impact"], a.facts["medium_impact"], a.facts["low_impact"]) == (7, 7, 8)
    assert a.facts["released_so_far"] == 5 and a.facts["still_to_come"] == 17 and _passes_verifier(a)
    assert len(a.blocks[1]["rows"]) == 22
    a = _macro("macro_calendar", "show high impact events")
    assert {r[2] for r in a.blocks[0]["rows"]} == {"High"} and len(a.blocks[0]["rows"]) == 7
    a = _macro("macro_calendar", "what is due this week")
    assert [r[1] for r in a.blocks[0]["rows"]] == ["HSBC Services PMI", "RBI Monetary Policy Committee", "Foreign Exchange Reserves"]
    a = _macro("macro_calendar", "events on 14 october")
    assert len(a.blocks[0]["rows"]) == 4 and {r[2] for r in a.blocks[0]["rows"]} == {"Low"}
    a = _macro("macro_calendar", "How did HSBC Manufacturing PMI do?")
    f = a.facts["matched"][0]
    assert (f["previous"]["value"], f["actual"]["value"], f["change"]) == (52.8, 55.1, "+2.3 pts") and "four consecutive months" in f["advisor_insight"]
    assert a.status == "ready" and _passes_verifier(a)
    a = _macro("macro_calendar", "what did the RBI do on repo rate")
    assert a.facts["matched"][0]["change"] == "+25 bps" and "5.50%" in a.lead and _passes_verifier(a)
    a = _macro("macro_calendar", "foreign exchange reserves")
    assert a.facts["matched"][0]["change"] == "+$6.8 bn" and _passes_verifier(a)
    a = _macro("macro_calendar", "cpi food")                      # longest name wins; not out yet
    assert len(a.blocks[0]["rows"]) == 1 and "not published yet" in a.lead
    a = _macro("macro_calendar", "gst collections")               # released, figures not stored
    assert a.status == "partial" and a.gaps
    assert _macro("macro_calendar", "calendar for november").status == "blocked"
    a = _macro("macro_calendar", "", today=(2026, 10, 31))        # status follows the date
    assert a.facts["still_to_come"] == 0 or a.facts["still_to_come"] == 0


def test_market_pe_views():
    a = _macro("market_pe", "")
    assert a.status == "ready" and a.facts["markets_covered"] == 20 and len(a.blocks[2]["rows"]) == 20 and _passes_verifier(a)
    assert a.facts["medians_of_all_markets"]["pe"] == 19.4
    a = _macro("market_pe", "How does India's market valuation compare with other countries?")
    f = a.facts["markets"][0]
    assert (f["country"], f["valuation_score"], f["current_pe"], f["pe_vs_median"], f["score_rank_of_all"]) == ("India", 54, 20.4, "above", 8) and _passes_verifier(a)
    assert "-7.8%" in a.sowhat
    a = _macro("market_pe", "compare US and China")
    assert [m["country"] for m in a.facts["markets"]] == ["United States", "China"] and _passes_verifier(a)
    a = _macro("market_pe", "which markets are overvalued")
    assert len(a.blocks[0]["rows"]) == 7 and _passes_verifier(a)
    a = _macro("market_pe", "top 3 cheapest markets by cape")
    assert [r[0] for r in a.blocks[0]["rows"]] == ["Indonesia", "Brazil", "China"] and _passes_verifier(a)
    a = _macro("market_pe", "highest 1-year return")
    assert a.blocks[0]["rows"][0][0] == "South Korea" and _passes_verifier(a)
    a = _macro("market_pe", "what is the PE of Australia")
    assert a.status == "blocked" and a.alts == ["macro_calendar"]
    assert verify.check("India fell -7.8% and -1.4%", {7.8, 1.4}) == []


def test_macro_chat_without_customer_and_mode_routing():
    ev = run(engine.chat(None, "market_pe", "", [], None))
    assert any(e["type"] == "meta" and e["customer"] is None and e["prompt_id"] == "market_pe" for e in ev)
    kinds = [e["type"] for e in ev]
    assert kinds.index("text") < kinds.index("blocks") < kinds.index("done")
    ev = run(engine.chat(None, None, "what is the PE of Japan", [], "Macro Research"))
    assert any(e["type"] == "meta" and e["prompt_id"] == "market_pe" for e in ev)
    ev = run(engine.chat(None, None, "tell me a joke", [], "Macro Research"))
    assert any(e["type"] == "follow" and {i["id"] for i in e["items"]} == {"macro_calendar", "market_pe"} for e in ev)
    ev = run(engine.chat(None, "market_pe", "what is the PE of Australia", [], None))
    t = next(e for e in ev if e["type"] == "text")["delta"]
    assert "for the customer" not in t and "Australia" in t and "for None" not in t
    ev = run(engine.chat("customer-b", "macro_calendar", "", [], None))     # works with a customer selected too
    assert any(e["type"] == "meta" and e["prompt_id"] == "macro_calendar" for e in ev)


def test_macro_prompt_to_model_has_no_customer(monkeypatch):
    seen = {}

    async def fake(user, mode="answer"):
        seen["u"] = user
        yield "text", "Of the 20 markets stored, 7 are overvalued."
        yield "usage", {"input": 1, "output": 1}
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "stream_text", fake)
    run(engine.chat(None, "market_pe", "", [], None))
    assert "CUSTOMER:" not in seen["u"] and "no customer selected" in seen["u"]


# ======================================================================
# SCENARIO PLANNING
# ======================================================================
from app import scenario as SCN, whatif

KNOWN = {"age": 32, "retire_age": 60, "retire_spend": 30000}


def test_engine_same_draws_and_direction():
    c = store.get("customer-b")
    P_, _ = SCN.profile(c, KNOWN)
    base = SCN.run(SCN.build(P_, []), 1)
    assert base == SCN.run(SCN.build(P_, []), 1)                       # deterministic
    more = SCN.run(SCN.build(P_, [{"type": "sipchange", "delta": 20000, "from": 0, "years": 0}]), 1)
    less = SCN.run(SCN.build(P_, [{"type": "lump", "dir": "out", "amount": 300000, "year": 0}]), 1)
    assert more["success"] >= base["success"] >= less["success"]
    assert more["med_ret"] > base["med_ret"] > less["med_ret"]
    later = SCN.earliest_retire(P_, [{"type": "lump", "dir": "out", "amount": 300000, "year": 0}])
    assert later is None or later >= (SCN.earliest_retire(P_, []) or 0)


def test_data_profile_excludes_property():
    d = SCN.data_profile(store.get("customer-c"))
    assert d["corpus"] == 9404 and d["liquid"] == 8649 and d["emi"] == 5566 and d["sip"] == 2000


@pytest.mark.parametrize("pid", list(SCN.SC))
def test_scenario_asks_then_runs(pid):
    cid = "customer-c"
    evs = run(engine.chat(cid, pid, None, []))
    st = [e for e in evs if e["type"] == "scenario"][0]["state"]
    form = [b for e in evs if e["type"] == "blocks" for b in e["blocks"] if b["type"] == "form"]
    assert st["pending"] == pid and form and evs[-1]["type"] == "done"
    vals = {f["key"]: f["value"] for f in form[0]["fields"] if f["value"] != ""}
    vals.update(KNOWN if not SCN.SC[pid].get("tool") else {"years": 10, "cash": 300000})
    evs = run(engine.chat(cid, pid, "inputs", [], None, {**st, "values": vals, "submitted": True}))
    meta = [e for e in evs if e["type"] == "meta"][0]
    assert meta["status"] == "ready", evs
    st2 = [e for e in evs if e["type"] == "scenario"][0]["state"]
    assert st2["pending"] is None and (SCN.SC[pid].get("tool") or st2["known"]["age"] == 32)
    blocks = [b for e in evs if e["type"] == "blocks" for b in e["blocks"]]
    assert any(b["type"] == "kpis" for b in blocks)
    text = "".join(e.get("delta", "") for e in evs if e["type"] == "text")
    a = P.run(pid, store.get(cid), {"scn": {**st, "values": vals, "submitted": True}})
    assert verify.check(text, verify.collect(a.facts) | verify.blocks_numbers(a.blocks)) == []


def test_typed_reply_fills_pending_form():
    st = {"for": "sc_retire", "known": {}, "pending": "sc_retire", "params": {}}
    evs = run(engine.chat("customer-b", None, "He is 35 years old, retire at 58, spending 40k a month", [], None, st))
    assert [e for e in evs if e["type"] == "meta"][0]["prompt_id"] == "sc_retire"
    st2 = [e for e in evs if e["type"] == "scenario"][0]["state"]
    assert st2["known"] == {"age": 35, "retire_age": 58, "retire_spend": 40000} and st2["pending"] is None


def test_typed_scenario_question_takes_inputs_and_remembers_profile():
    st = {"for": "sc_retire", "known": KNOWN, "pending": None}
    evs = run(engine.chat("customer-b", None, "what if he retires 3 years earlier", [], None, st))
    meta = [e for e in evs if e["type"] == "meta"][0]
    assert meta["prompt_id"] == "sc_retire" and meta["status"] == "ready"
    assert [e for e in evs if e["type"] == "scenario"][0]["state"]["params"]["years"] == -3


def test_scenario_prepay_needs_a_loan():
    assert P.run("sc_prepay", store.get("customer-b"), {}).status == "na"


def test_parse_typed():
    f = SCN.PROFILE_FIELDS + SCN.fields_for("sc_car")
    got = SCN.parse_typed("age 38, retire at 58, spend ₹45,000; a car for 15 lakh on loan for 5 years", f)
    assert got["age"] == 38 and got["retire_age"] == 58 and got["retire_spend"] == 45000 and got["price"] == 1500000 and got["funding"] == "loan"


def test_open_whatif_without_key():
    evs = run(engine.chat("customer-b", None, "what if he takes a sabbatical to do an MBA in Spain and his rent doubles", [], "Scenario Planning"))
    assert [e for e in evs if e["type"] == "meta"][0]["prompt_id"] == "whatif_open"
    assert "need the Claude API" in "".join(e.get("delta", "") for e in evs if e["type"] == "text")


class FakeBetaStream(FakeStream):
    def __aiter__(self):
        async def g():
            yield SimpleNamespace(type="thinking", thinking="Reading the data, then simulating. ")
            if self._t:
                yield SimpleNamespace(type="text", text=self._t)
        return g()


class FakeBetaClient:
    def __init__(self, turns):
        self.turns, self.calls = list(turns), []

        def stream(**kw):
            self.calls.append(kw)
            return self.turns.pop(0)
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=stream))


def test_whatif_agent_asks_then_projects():
    c = store.get("customer-b")
    ask = SimpleNamespace(type="tool_use", id="a1", name="request_inputs", input={"reason": "Age is not stored.", "fields": [{"key": "age", "label": "Current age", "kind": "n"}]})
    cl = FakeBetaClient([FakeBetaStream("", [ask], "tool_use")])

    async def go(cl, known):
        return [x async for x in whatif.run(c, "what if he buys a bike", known, client=cl)]
    out = asyncio.run(go(cl, {}))
    assert ("form" in [x[0] for x in out]) and cl.calls[0]["model"] == config.WHATIF_MODEL
    assert cl.calls[0]["thinking"]["type"] == "adaptive" and cl.calls[0]["output_config"]["effort"] == config.WHATIF_EFFORT
    proj = SimpleNamespace(type="tool_use", id="p1", name="run_projection", input={"label": "Bike", "changes": [{"type": "purchase", "price": 150000, "funding": "cash", "start": 0}]})
    cl = FakeBetaClient([FakeBetaStream("", [proj], "tool_use"), FakeBetaStream("Answer.", [SimpleNamespace(type="text")], "end_turn")])
    out = asyncio.run(go(cl, KNOWN))
    assert any(x[0] == "blocks" and any(b["type"] == "chart" for b in x[1]) for x in out)
    assert any(x[0] == "step" and x[1].startswith("Projected: ") for x in out)


# ======================================================================
# C8 EXTRACT (schema 2.0): converted customers work with every prompt
# ======================================================================
from app import convert_c8
from app.store import _prep

C8 = Path(__file__).resolve().parents[2] / "c8_customers (1).json"


@pytest.mark.skipif(not C8.exists(), reason="C8 extract not in the project root")
def test_c8_customers_run_every_prompt_and_scenario():
    d = json.loads(C8.read_text(encoding="utf-8"))
    raw = convert_c8.convert_file(d, C8.name)
    docs = {x["meta"]["id"]: _prep(x, C8.name) for x in raw}
    assert len(docs) == 7
    sajan = docs["CUST000000"]
    assert sajan["net_worth"]["net"] == 10641888 and sajan["profile"]["age"] == 32 and sajan["schema_version"] == "2.0"
    assert sajan["scoring"]["expense_liability"]["items"][2]["range"] == [0, 3406570]
    assert any(f["id"] == "tax_gross_differs" for f in docs["CUST000000"]["flags"])
    assert any(l.get("suspect") == "tenure_inconsistent" for l in docs["CUST000000"]["liabilities"]["items"])
    assert docs["CUST000000"]["tax"] is None and docs["CUST000000"]["mutual_funds"]["holdings"] is None
    for c in docs.values():
        for m in P.META:
            a = P.run(m["id"], c if m["cust"] else None, {"customers": docs, "history": [{"title": "t", "lead": "l"}], "text": ""})
            if a.status in ("ready", "partial"):
                assert verify.check(a.lead + " " + a.sowhat, verify.collect(a.facts) | verify.blocks_numbers(a.blocks)) == [], (c["meta"]["id"], m["id"])
        for pid in SCN.SC:
            a = P.run(pid, c, {"scn": {"for": pid, "known": {"retire_age": 60, "retire_spend": 60000}, "values": {"years": 10, "cash": 300000}, "submitted": True}})
            assert a.status in ("ready", "na", "input"), (c["meta"]["id"], pid, a.status)


@pytest.mark.skipif(not C8.exists(), reason="C8 extract not in the project root")
def test_c8_illustrative_fill_makes_data_agree_and_prompts_answer():
    from app import enrich
    d = json.loads(C8.read_text(encoding="utf-8"))
    docs = {x["meta"]["id"]: _prep(enrich.enrich(x, i), C8.name) for i, x in enumerate(convert_c8.convert_file(d, C8.name))}
    for c in docs.values():
        assert [x for x in an.checks(c) if x[1] == "Check"] == [], c["meta"]["id"]
        assert c["data_quality"]["illustrative"] and any(f["id"].startswith("illustrative_") for f in c["flags"])
        for pid in ("retire", "taxregime", "deductions", "nps_whatif", "renewal", "yields", "mf_check", "changed", "brief", "top3"):
            a = P.run(pid, c, {"customers": docs, "history": [], "text": ""})
            assert a.status in ("ready", "partial"), (c["meta"]["id"], pid, a.status, a.reason)
            assert verify.check(a.lead + " " + a.sowhat, verify.collect(a.facts) | verify.blocks_numbers(a.blocks)) == [], (c["meta"]["id"], pid)
    assert P.run("payments", None, {"customers": docs}).status == "partial"


def test_followups_unique_and_two_to_three():
    from app import followups
    c = store.get("customer-b")
    seen = {"texts": [], "ids": []}
    shown = []
    for pid in ("emergency", "life", "cashflow", "taxregime"):
        items = asyncio.run(followups.suggest(c, store.customers, P.fill(P.BY_ID[pid]["q"], c), "x", pid=pid, alts=[], seen=seen))
        assert 2 <= len(items) <= 3, (pid, items)
        assert len({i["id"] for i in items}) == len(items)
        for i in items:
            assert i["id"] not in seen["ids"] and i["q"] not in seen["texts"], (pid, i)
        seen["ids"] += [pid] + [i["id"] for i in items]
        seen["texts"] += [P.fill(P.BY_ID[pid]["q"], c)] + [i["q"] for i in items]
        shown += items


def test_followups_from_model_are_checked(monkeypatch):
    from app import followups
    monkeypatch.setattr(llm, "available", lambda: True)

    async def fake(c, q, a, cands, seen_q):
        return [{"question": "How long could Customer last in an emergency?", "prompt_id": "emergency"},          # already asked: dropped
                {"question": "Is Customer's life cover enough?", "prompt_id": "life"},
                {"question": "Is Customer's life cover enough?", "prompt_id": None},                            # duplicate text: dropped
                {"question": "What would a 10% pay rise do to Customer's savings?", "prompt_id": "not_a_prompt"}]
    monkeypatch.setattr(followups, "_ask_model", fake)
    c = store.get("customer-b")
    items = asyncio.run(followups.suggest(c, store.customers, "How long could Customer last in an emergency?", "x", pid="emergency", seen={"texts": [], "ids": []}))
    assert [i["id"] for i in items] == ["life", "typed"] and 2 <= len(items) <= 3


def test_original_customers_illustrative_fill():
    import copy
    from app import enrich
    docs = {cid: _prep(enrich.enrich(copy.deepcopy({k: v for k, v in c.items() if not k.startswith("_")}), 7 + i), c["_file"]) for i, (cid, c) in enumerate(store.customers.items())}
    for c in docs.values():
        assert [x for x in an.checks(c) if x[1] == "Check"] == [], (c["meta"]["id"], [x for x in an.checks(c) if x[1] == "Check"])
        assert c["profile"]["age"] and c["data_quality"]["illustrative"]
        for pid in ("retire", "moneysign", "deductions", "nps_whatif", "renewal", "yields", "brief", "top3", "changed", "actions"):
            a = P.run(pid, c, {"customers": docs, "history": [], "text": ""})
            assert a.status in ("ready", "partial"), (c["meta"]["id"], pid, a.status, a.reason)
            assert verify.check(a.lead + " " + a.sowhat, verify.collect(a.facts) | verify.blocks_numbers(a.blocks)) == [], (c["meta"]["id"], pid)
    assert docs["customer-c"]["liabilities"]["items"][0].get("suspect") is None
    assert not any(s.get("test") for i in docs["customer-b"]["action_plan"]["items"] for s in i["steps"])


def test_money_sign_reference():
    c = dict(store.get("customer-b"))
    a = P.run("moneysign", c, {})
    assert a.status == "ready" and a.facts["traits"] == ["Disciplined", "Consistent"] and a.facts["behavioural_biases"]
    c["meta"] = dict(c["meta"], money_sign="Far-sighted Eagle")             # case differs from the reference
    a = P.run("moneysign", c, {})
    assert a.status == "ready" and a.facts["money_sign"] == "Far-Sighted Eagle" and a.facts["traits"] == ["Visionary", "Strategic"]


def test_whatif_answers_end_with_recommendations_and_hide_data_checks():
    c = store.get("customer-b")
    st = {"for": "sc_retire", "known": {"age": 32, "retire_age": 60, "retire_spend": 30000}, "values": {"years": -3}, "submitted": True}
    a = P.run("sc_retire", c, {"scn": st})
    rec = [b for b in a.blocks if b["type"] == "recs"][0]
    assert a.paras == 2 and "Money Sign" not in a.sowhat and a.blocks[-1]["type"] == "form" and a.blocks[-3] is rec
    tr = a.blocks[-2]                          # below the aim: how to get back on track sits just above the form
    assert tr["type"] == "track" and tr["title"] == "How to get back on track" and tr["items"]
    assert all(int(i["chance"].rstrip("%")) >= 85 for i in tr["items"]) and "keeping every what-if in place" in tr["intro"]
    assert rec["sign"] == "Persistent Horse" and sum(i["best"] for i in rec["items"]) == 1 and len(rec["items"]) >= 2
    assert verify.check(a.lead + " " + a.sowhat, verify.collect(a.facts) | verify.blocks_numbers(a.blocks)) == []
    evs = run(engine.chat("customer-c", "emergency", None, []))
    shown = [b for e in evs if e["type"] == "blocks" for b in e["blocks"]]
    assert not any(b.get("kind") == "flag" for b in shown)
    steps = " ".join(e["label"] + " " + e.get("detail", "") for e in evs if e["type"] == "step")
    assert "Snapshot" not in steps and "eosDB" not in steps and ".json" not in steps and "tokens" not in steps


def test_monthly_cashflow():
    assert P.match("show me the monthly cash flow for customer")[0] == "cashflow_month"
    assert P.match("where does his money go each year? show cash flow")[0] == "cashflow"
    a = P.run("cashflow_month", store.get("customer-b"), {})
    f = a.facts
    assert f["income_a_month"] == round(1400000 / 12) and f["sip_a_month"] == 4000
    assert f["surplus_a_month"] - f["deficit_a_month"] == f["income_a_month"] - f["spent_and_invested_a_month"]
    assert verify.check(a.lead + " " + a.sowhat, verify.collect(a.facts) | verify.blocks_numbers(a.blocks)) == []


def test_router_sends_other_questions_to_the_analyst(monkeypatch):
    from app import router
    monkeypatch.setattr(llm, "available", lambda: True)

    async def fake_route(text, c, mode=None):
        return None, False, "model"
    monkeypatch.setattr(router, "route", fake_route)
    seen_q = []

    async def fake_agent(c, question, client=None, customers=None):
        seen_q.append(question)
        yield ("step", "Ran the analysis: Where the money goes", "")
        yield ("text", "Answer.")
        yield ("blocks", [{"type": "kpis", "items": []}])
        yield ("done", set(), {"input": 1, "output": 1})
    monkeypatch.setattr(agent, "run", fake_agent)
    monkeypatch.setattr(followups, "_ask_model", None)
    evs = run(engine.chat("customer-b", None, "how much of his income goes to tax each month?", []))
    assert seen_q and [e for e in evs if e["type"] == "meta"][0]["prompt_id"] is None
    assert any(e["type"] == "blocks" and e["blocks"] for e in evs)


def test_analyst_can_run_a_ready_made_analysis():
    c = store.get("customer-b")
    shown, allowed = {}, set()
    out, label = agent.run_tool(c, "run_prompt", {"prompt_id": "cashflow"}, allowed, store.customers, shown)
    assert json.loads(out)["status"] == "ready" and "cashflow" in shown and label.startswith("Ran the analysis")
    assert 1400000.0 in allowed
    out, _ = agent.run_tool(c, "run_prompt", {"prompt_id": "sc_car"}, allowed, store.customers, shown)
    assert "error" in json.loads(out)


def test_fbs_value_after_advisory():
    for cid in ("customer-b", "customer-c"):
        c = store.get(cid)
        a = P.run("fbs_value", c, {})
        assert a.status == "ready" and P.BY_ID["fbs_value"]["tab"] == "Assess"
        pts = sum(g["fbs_points"] for g in a.facts["groups_by_effect"])
        assert abs(pts - a.facts["change_pts"]) <= 0.3, (cid, pts, a.facts["change_pts"])
        assert verify.check(a.lead + "\n\n" + a.sowhat, verify.collect(a.facts) | verify.blocks_numbers(a.blocks)) == []
    assert P.run("fbs_value", store.get("customer-b"), {}).facts["change_pts"] == -16
    assert "fbs_fell" not in P.BY_ID and [m["id"] for m in P.META if m["tab"] == "Assess"][:3] == ["fbs", "moneysign", "fbs_value"]


def test_ideal_allocation_by_age_band():
    from app import analysis as an
    assert all(sum(d.values()) == 100 for _, _, _, d in an.IDEAL_ALLOC)
    c = json.loads(json.dumps(store.get("customer-c")))
    for age, band in ((35, "Below 35 years"), (36, "36 to 45 years"), (55, "46 to 55 years"), (56, "Above 55 years")):
        c["profile"]["age"] = age
        assert an.ideal_allocation(c)["band"] == band
    a = P.run("networth", c, {})
    assert a.blocks[-1]["type"] == "table" and a.blocks[-1]["title"].startswith("Ideal asset allocation") and len(a.blocks[-1]["rows"]) == 5


def _fwp_customers():
    """The customers in FWP Json.json, converted as import_fwp.py does (no database)."""
    from app import convert_fwp, enrich
    from app.store import _prep
    src = Path(__file__).resolve().parents[2] / "FWP Json.json"
    if not src.exists():
        pytest.skip("FWP Json.json is not in the project folder")
    d = json.loads(src.read_text(encoding="utf-8"))
    return {x["_id"]: _prep(x, "test") for x in (enrich.enrich(convert_fwp.profile_defaults(convert_fwp.convert(c)), 20 + i) for i, c in enumerate(d["customers"]))}


def test_fwp_plan_review():
    cs = _fwp_customers()
    ctx = lambda text="", scn=None: {"customers": cs, "history": [], "text": text, "scn": scn}
    for cid, c in cs.items():
        assert not [x for x in an.checks(c) if x[1] == "Check"], cid
        for pid in ("fwp_changes", "fwp_dates", "changed", "fbs_value", "actions", "brief", "top3"):
            a = P.run(pid, c, ctx())
            assert a.status in ("ready", "partial"), (cid, pid)
            assert verify.check(a.lead + "\n\n" + a.sowhat, verify.collect(a.facts) | verify.blocks_numbers(a.blocks)) == [], (cid, pid)
    g = cs["customer-a"]
    pick = lambda text="", scn=None: (lambda f: (f["earlier_plan"], f["later_plan"]))(P.run("fwp_changes", g, ctx(text, scn)).facts)
    assert pick() == ("19 Oct 2025", "8 Oct 2026")
    assert pick("what changed between Oct 2026 and 24 Dec 2024") == ("24 Dec 2024", "8 Oct 2026")
    assert pick("difference since July 2025") == ("3 Jul 2025", "8 Oct 2026")
    assert pick("x", {"for": "fwp_changes", "values": {"from": "2025-07-03", "to": "2025-10-19"}}) == ("3 Jul 2025", "19 Oct 2025")
    a = P.run("fwp_changes", g, ctx())
    types = [b["type"] for b in a.blocks]
    assert types[:4] == ["kpis", "timeline", "delta", "params"] and types[-2:] == ["form", "doc"]
    assert a.blocks[-1]["url"] == "/api/short-fwp/customer-a?from=2025-10-19&to=2026-10-08"
    from app import short_fwp as SF
    a_, b_ = SF.plans_for(g, "2025-07-03", "2026-10-08")
    html_ = SF.render(g, a_, b_)
    assert html_.count('class="pg ') == 5 and "Customer A" in html_ and "3<sup>rd</sup> Jul, 2025" in html_
    assert sum(len(x["rows"]) for x in a.blocks[3]["groups"]) == 14
    assert any(x["parameter"].startswith("Good Liabilities") for x in a.facts["ideal_ranges_changed"])
    am = P.run("fwp_changes", cs["amit-sudhir-anjarlekar"], ctx()).facts
    assert am["actions_total"] == 10 and am["actions_completed"] == 9
    assert (a.facts["actions_total"], a.facts["actions_completed"]) == (5, 0)          # Customer: the completed heading row is not an action
    po = P.run("fwp_changes", cs["customer-d"], ctx()).facts
    assert (po["actions_total"], po["actions_completed"]) == (5, 3)
    assert P.match("what changed between Jan 2026 and Aug 2026")[0] == "fwp_changes"
    assert P.match("on which dates did the consultations happen")[0] == "fwp_dates"
