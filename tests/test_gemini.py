"""Gemini backend tests with a fake client but REAL google-genai types,
so a bad tool schema or wrong field name fails here instead of in front of the shopkeeper."""

from types import SimpleNamespace as NS

from google.genai import types

from app.agent import TOOLS, Agent, Session
from app.ledger import Ledger, connect
from app.llm import GeminiBackend


def model_turn(*parts, finish="STOP"):
    content = types.Content(role="model", parts=list(parts))
    return NS(candidates=[NS(content=content, finish_reason=types.FinishReason[finish])], prompt_feedback=None)


def call(name, args, id_):
    return types.Part(function_call=types.FunctionCall(id=id_, name=name, args=args))


def say(text):
    return types.Part(text=text)


class FakeGenai:
    def __init__(self, responses):
        self.responses = list(responses)
        self.sent = []
        self.models = NS(generate_content=self.generate_content)

    def generate_content(self, model, contents, config):
        self.sent.append({"model": model, "contents": list(contents), "config": config})
        return self.responses.pop(0)


def test_tool_declarations_are_valid():
    cfg = GeminiBackend(client=FakeGenai([]), model="m")._config("sys", TOOLS)
    names = [d.name for d in cfg.tools[0].function_declarations]
    assert names == [t["name"] for t in TOOLS]
    assert cfg.automatic_function_calling.disable is True
    assert cfg.thinking_config.thinking_level == types.ThinkingLevel.LOW


def test_gemini_propose_then_confirm():
    lg = Ledger(connect(":memory:"))
    lg.add_customer("Gupta ji")
    fake = FakeGenai([
        model_turn(call("propose_entry", {"customer_name": "Gupta ji", "kind": "payment", "amount_rupees": 200,
                                          "items": "", "is_new_customer": False}, "c1")),
        model_turn(call("confirm_entry", {}, "c2")),
    ])
    agent, s = Agent(lg, backend=GeminiBackend(client=fake, model="gemini-test")), Session()

    r1 = agent.handle(s, "गुप्ता जी ने 200 दिए")
    assert r1["pending"]["kind"] == "payment" and r1["reply"] == "Gupta ji, ₹200 जमा — सही है?"
    r2 = agent.handle(s, "हाँ")
    assert r2["pending"] is None and lg.balance("Gupta ji") == -200
    assert r2["reply"] == "लिख दिया। Gupta ji का ₹200 एडवांस जमा है।"
    assert len(fake.sent) == 2  # one model call per turn

    # tool results go back as function_response parts with the matching call id,
    # and the templated reply is recorded as a model turn so history stays complete
    fr = s.messages[2].parts[0].function_response
    assert fr.id == "c1" and fr.name == "propose_entry" and "result" in fr.response
    assert s.messages[3].parts[0].text == r1["reply"]
    roles = [c.role for c in s.messages]
    assert roles == ["user", "model", "user", "model", "user", "model", "user", "model"]


def test_gemini_broken_tool_call_resets_conversation():
    fake = FakeGenai([model_turn(say(""), finish="MALFORMED_FUNCTION_CALL")])
    s = Session()
    r = Agent(Ledger(connect(":memory:")), backend=GeminiBackend(client=fake, model="m")).handle(s, "kuch")
    assert "फिर से" in r["reply"] and s.messages == []


def test_rate_limited_model_falls_back_to_next(monkeypatch):
    from google.genai import errors

    monkeypatch.setenv("GEMINI_FALLBACK_MODELS", "backup-model")
    limited = errors.ClientError(429, {"error": {"code": 429, "message": "quota", "status": "RESOURCE_EXHAUSTED",
                                                 "details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo",
                                                              "retryDelay": "40s"}]}})

    class Flaky(FakeGenai):
        def generate_content(self, model, contents, config):
            self.sent.append({"model": model})
            if model == "main-model":
                raise limited
            return model_turn(say("जी, बताइए।"))

    fake = Flaky([])
    backend = GeminiBackend(client=fake, model="main-model")
    backend.models = ["main-model", "backup-model"]  # fake client: set the chain explicitly
    r = Agent(Ledger(connect(":memory:")), backend=backend).handle(Session(), "हेलो")
    assert r["reply"] == "जी, बताइए।"
    assert [c["model"] for c in fake.sent] == ["main-model", "backup-model"]  # 40s wait -> no retry, just fall back
    assert backend.last_model_used == "backup-model"

    # next turn skips the resting model without spending a request on it
    Agent(Ledger(connect(":memory:")), backend=backend).handle(Session(), "फिर से")
    assert [c["model"] for c in fake.sent][2:] == ["backup-model"]


def test_slow_model_times_out_and_falls_back():
    class ReadTimeout(Exception):  # same name as httpx's timeout error
        pass

    class SlowThenFast:
        def __init__(self):
            self.models = NS(generate_content=self.generate_content)
            self.asked = []

        def generate_content(self, model, contents, config):
            self.asked.append(model)
            if model == "slow":
                raise ReadTimeout("took too long")
            return model_turn(say("ठीक है"))

    fake = SlowThenFast()
    b = GeminiBackend(client=fake, model="slow")
    b.models = ["slow", "fast"]
    b.step([], "sys", TOOLS)
    b.step([], "sys", TOOLS)
    assert fake.asked == ["slow", "fast", "fast"]  # the slow model rests after timing out
    assert b.last_model_used == "fast"


def test_real_client_gets_default_fallback_chain(monkeypatch):
    # Regression: the chain was empty for the real client because the client was created first.
    monkeypatch.setenv("GEMINI_API_KEY", "AQ.fake-key-for-test")
    monkeypatch.delenv("GEMINI_FALLBACK_MODELS", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    b = GeminiBackend()  # creates a real genai.Client but makes no request
    assert b.models == ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.6-flash"]  # fastest first


def test_gemini_empty_safety_block():
    blocked = NS(candidates=[NS(content=None, finish_reason=types.FinishReason.SAFETY)], prompt_feedback=None)
    r = Agent(Ledger(connect(":memory:")), backend=GeminiBackend(client=FakeGenai([blocked]), model="m")) \
        .handle(Session(), "kuch")
    assert "नहीं कर सकता" in r["reply"]
