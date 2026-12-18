"""Offline tests: no API key needed. A fake Claude client plays back scripted tool calls,
so we test our own code (ledger, tools, confirm-before-save rule, agent loop)."""

from types import SimpleNamespace as NS

from app.agent import Agent, Session, run_tool
from app.ledger import Ledger, connect
from app.llm import ClaudeBackend


def fresh_ledger() -> Ledger:
    return Ledger(connect(":memory:"))


# ---------------- ledger + tools ----------------

def test_balance_math():
    lg = fresh_ledger()
    lg.add_entry("Sharma ji", "credit", 180, "chawal")
    lg.add_entry("Sharma ji", "credit", 70)
    lg.add_entry("sharma JI", "payment", 100)  # same person, different case
    assert lg.balance("Sharma ji") == 150
    assert lg.dues() [0]["name"] == "Sharma ji"


def test_similar_names():
    lg = fresh_ledger()
    for n in ["Sharma ji", "Sharma aunty", "Gupta ji"]:
        lg.add_customer(n)
    assert set(lg.find_similar("sharma")) == {"Sharma ji", "Sharma aunty"}
    assert "Gupta ji" in lg.find_similar("gupta")


def test_nothing_saved_until_confirm():
    lg, s = fresh_ledger(), Session()
    lg.add_customer("Sharma ji")
    out, err = run_tool("propose_entry", {"customer_name": "sharma ji", "kind": "credit", "amount_rupees": 180,
                                          "items": "chawal", "is_new_customer": False}, s, lg)
    assert not err and s.pending["customer_name"] == "Sharma ji"
    assert lg.balance("Sharma ji") == 0  # not saved yet
    # a correction replaces the pending entry
    run_tool("propose_entry", {"customer_name": "Sharma ji", "kind": "credit", "amount_rupees": 150,
                               "items": "chawal", "is_new_customer": False}, s, lg)
    run_tool("confirm_entry", {}, s, lg)
    assert lg.balance("Sharma ji") == 150 and s.pending is None
    run_tool("undo_last_entry", {}, s, lg)
    assert lg.balance("Sharma ji") == 0


def test_ambiguous_name_is_refused_with_suggestions():
    lg, s = fresh_ledger(), Session()
    lg.add_customer("Sharma ji")
    lg.add_customer("Sharma aunty")
    out, err = run_tool("propose_entry", {"customer_name": "Sharma", "kind": "credit", "amount_rupees": 50,
                                          "items": "", "is_new_customer": False}, s, lg)
    assert err and "Sharma ji" in out and "Sharma aunty" in out and s.pending is None


def test_partial_name_with_one_match_resolves():
    lg, s = fresh_ledger(), Session()
    lg.add_customer("Gupta ji")
    out, err = run_tool("propose_entry", {"customer_name": "gupta", "kind": "payment", "amount_rupees": 50,
                                          "items": "", "is_new_customer": False}, s, lg)
    assert not err and s.pending["customer_name"] == "Gupta ji"
    assert s.say == {"hi": "Gupta ji, ₹50 जमा — सही है?", "en": "Gupta ji, ₹50 paid (you got). Is that correct?"}


def test_misheard_name_is_not_silently_resolved():
    lg, s = fresh_ledger(), Session()
    lg.add_customer("Sharma ji")
    out, err = run_tool("propose_entry", {"customer_name": "Verma ji", "kind": "credit", "amount_rupees": 80,
                                          "items": "", "is_new_customer": False}, s, lg)
    assert err and "Sharma ji" in out and s.pending is None  # suggested, never auto-picked


def test_crazy_amount_rejected():
    lg, s = fresh_ledger(), Session()
    out, err = run_tool("propose_entry", {"customer_name": "Raju", "kind": "credit", "amount_rupees": 180000,
                                          "items": "", "is_new_customer": True}, s, lg)
    assert err and s.pending is None


def test_reminder_link():
    lg, s = fresh_ledger(), Session()
    lg.add_entry("Gupta ji", "credit", 500)
    run_tool("draft_reminder", {"customer_name": "gupta ji"}, s, lg)
    assert s.reminder["whatsapp_url"].startswith("https://wa.me/?text=")
    assert "500" in s.reminder["text"]


# ---------------- agent loop with a fake Claude ----------------

def tool_call(name, args, id_):
    return NS(type="tool_use", name=name, input=args, id=id_)


def text(t):
    return NS(type="text", text=t)


class FakeClient:
    """Returns scripted responses in order, and records what it was sent."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.sent = []
        self.beta = NS(messages=NS(create=self.create))

    def create(self, **kwargs):
        self.sent.append(kwargs)
        content, stop = self.responses.pop(0)
        return NS(content=content, stop_reason=stop)


def test_full_turns_propose_then_confirm():
    lg = fresh_ledger()
    lg.add_customer("Sharma ji")
    fake = FakeClient([
        # turn 1: shopkeeper says the udhaar -> one model call; the read-back comes from our template
        ([tool_call("propose_entry", {"customer_name": "Sharma ji", "kind": "credit", "amount_rupees": 180,
                                      "items": "chawal", "is_new_customer": False}, "t1")], "tool_use"),
        # turn 2: shopkeeper says haan -> one model call
        ([tool_call("confirm_entry", {}, "t2")], "tool_use"),
    ])
    agent, s = Agent(lg, backend=ClaudeBackend(client=fake)), Session()

    r1 = agent.handle(s, "शर्मा जी ने चावल लिया 180 उधार")
    assert r1["pending"]["amount"] == 180 and lg.balance("Sharma ji") == 0
    assert r1["reply"] == "Sharma ji, ₹180 उधार, chawal — सही है?"

    r2 = agent.handle(s, "हाँ")
    assert r2["pending"] is None and lg.balance("Sharma ji") == 180
    assert r2["reply"] == "लिख दिया। Sharma ji का अब कुल ₹180 बाकी है।"
    assert len(fake.sent) == 2  # one model call per turn
    # the entry remembers what was said when it was proposed
    assert lg.recent()[0]["said"] == "शर्मा जी ने चावल लिया 180 उधार"
    # history is append-only: user, assistant(tool), user(result), assistant(text), user, ...
    roles = [m["role"] for m in s.messages]
    assert roles == ["user", "assistant", "user", "assistant", "user", "assistant", "user", "assistant"]
    # every request carries the tools and low effort
    assert all(call["tools"] and call["output_config"] == {"effort": "low"} for call in fake.sent)


def test_undo_then_new_instruction_in_same_sentence():
    """Regression from live testing: the shortcut ended the turn after undo and lost the new udhaar."""
    lg = fresh_ledger()
    fake = FakeClient([
        ([tool_call("propose_entry", {"customer_name": "Gupta ji", "kind": "payment", "amount_rupees": 500,
                                      "items": "", "is_new_customer": True}, "p1")], "tool_use"),
        ([tool_call("confirm_entry", {}, "c1")], "tool_use"),
        # the correction sentence: undo, THEN propose the real entry, in one turn
        ([tool_call("undo_last_entry", {}, "u1")], "tool_use"),
        ([tool_call("propose_entry", {"customer_name": "Gupta ji", "kind": "credit", "amount_rupees": 500,
                                      "items": "चावल", "is_new_customer": True}, "p2")], "tool_use"),
    ])
    agent, s = Agent(lg, backend=ClaudeBackend(client=fake)), Session()
    agent.handle(s, "गुप्ता जी ने 500 दे दिए")
    agent.handle(s, "हाँ")
    assert lg.balance("Gupta ji") == -500
    r = agent.handle(s, "गुप्ता जी ने 500 एडवांस नहीं दिया, गुप्ता जी ने 500 का चावल खरीदा")
    assert [t["tool"] for t in r["tools_used"]] == ["undo_last_entry", "propose_entry"]
    assert r["pending"]["kind"] == "credit" and r["pending"]["amount"] == 500
    assert lg.get_customer("Gupta ji") is None  # the empty new customer was removed by undo


def test_short_yes_still_uses_shortcut():
    lg = fresh_ledger()
    lg.add_customer("Raju")
    fake = FakeClient([
        ([tool_call("propose_entry", {"customer_name": "Raju", "kind": "credit", "amount_rupees": 40,
                                      "items": "", "is_new_customer": False}, "p")], "tool_use"),
        ([tool_call("confirm_entry", {}, "c")], "tool_use"),
    ])
    agent, s = Agent(lg, backend=ClaudeBackend(client=fake)), Session()
    agent.handle(s, "राजू 40 उधार")
    r = agent.handle(s, "हाँ सही है")
    assert r["reply"].startswith("लिख दिया") and len(fake.sent) == 2


def test_refusal_gives_spoken_fallback():
    fake = FakeClient([([], "refusal")])
    r = Agent(fresh_ledger(), backend=ClaudeBackend(client=fake)).handle(Session(), "kuch bhi")
    assert r["reply"]
