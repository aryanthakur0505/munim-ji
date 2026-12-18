"""Server test with the fake Claude client: checks the HTTP API the web page uses."""

from fastapi.testclient import TestClient

import app.main as main
from app.agent import Agent
from app.ledger import Ledger, connect
from app.llm import ClaudeBackend, ProviderAuthError
from tests.test_agent import FakeClient, text, tool_call


def test_turn_endpoint_returns_pending_then_ledger(tmp_path, monkeypatch):
    lg = Ledger(connect(":memory:"))
    fake = FakeClient([
        ([tool_call("propose_entry", {"customer_name": "Raju bhaiya", "kind": "credit", "amount_rupees": 250,
                                      "items": "doodh", "is_new_customer": True}, "a")], "tool_use"),
        ([tool_call("confirm_entry", {}, "b")], "tool_use"),
    ])
    monkeypatch.setattr(main, "ledger", lg)
    monkeypatch.setattr(main, "_agent", Agent(lg, backend=ClaudeBackend(client=fake)))
    monkeypatch.setattr(main, "LOG_FILE", tmp_path / "turns.jsonl")
    client = TestClient(main.app)

    r = client.post("/api/turn", json={"session_id": "s1", "text": "raju bhaiya naye hain, dhai sau ka doodh"}).json()
    assert r["pending"]["amount"] == 250 and r["ledger"]["total"] == 0

    r = client.post("/api/turn", json={"session_id": "s1", "text": "haan"}).json()
    assert r["pending"] is None and r["ledger"]["total"] == 250
    assert r["ledger"]["dues"][0]["name"] == "Raju bhaiya"
    assert (tmp_path / "turns.jsonl").read_text(encoding="utf-8").count("\n") == 2


def test_full_khata_and_excel_download(monkeypatch):
    lg = Ledger(connect(":memory:"))
    lg.add_entry("Sharma ji", "credit", 180, "दो किलो चावल", "शर्मा जी ने चावल लिया")
    lg.add_entry("Sharma ji", "payment", 30)
    lg.add_entry("Gupta ji", "payment", 500)  # paid in advance
    monkeypatch.setattr(main, "ledger", lg)
    client = TestClient(main.app)

    k = client.get("/api/khata").json()
    by = {c["name"]: c for c in k["customers"]}
    assert by["Sharma ji"]["balance"] == 150 and by["Sharma ji"]["entry_count"] == 2
    assert by["Gupta ji"]["balance"] == -500  # advance customers are listed too
    assert k["total"] == 150  # advances don't reduce what others owe
    assert by["Sharma ji"]["entries"][1]["said"] == "शर्मा जी ने चावल लिया"

    r = client.get("/api/khata.csv")
    assert r.headers["content-type"].startswith("text/csv")
    assert r.content.startswith(b"\xef\xbb\xbf")  # BOM so Excel shows Hindi
    text = r.content.decode("utf-8-sig")
    assert "दो किलो चावल" in text and text.count("\n") == 4  # header + 3 entries
    assert client.get("/khata").status_code == 200

    # the in-app register: every give and take across customers, newest first
    entries = client.get("/api/entries").json()["entries"]
    assert [(e["name"], e["kind"], e["amount"]) for e in entries] == [
        ("Gupta ji", "payment", 500), ("Sharma ji", "payment", 30), ("Sharma ji", "credit", 180)]


def test_manual_khata_you_gave_you_got(monkeypatch):
    lg = Ledger(connect(":memory:"))
    monkeypatch.setattr(main, "ledger", lg)
    client = TestClient(main.app)

    r = client.post("/api/customers", json={"name": "  Pinky   didi "})
    assert r.status_code == 200 and r.json()["name"] == "Pinky didi"
    assert client.post("/api/customers", json={"name": "pinky DIDI"}).status_code == 409  # no duplicates

    gave = client.post("/api/entries", json={"customer_name": "Pinky didi", "kind": "credit", "amount": 300, "items": "atta"})
    assert gave.json()["balance"] == 300
    got = client.post("/api/entries", json={"customer_name": "pinky didi", "kind": "payment", "amount": 100}).json()
    assert got["balance"] == 200 and got["ledger"]["total"] == 200

    detail = client.get("/api/customers/Pinky didi").json()
    assert [e["amount"] for e in detail["entries"]] == [100, 300]  # newest first
    assert detail["entries"][1]["said"] == ""  # typed, not spoken

    assert client.post("/api/entries", json={"customer_name": "Pinky didi", "kind": "credit", "amount": 0}).status_code == 400
    assert client.post("/api/entries", json={"customer_name": "Nobody", "kind": "credit", "amount": 5}).status_code == 404

    client.delete(f"/api/entries/{got['id']}")
    assert client.get("/api/customers/Pinky didi").json()["balance"] == 300

    client.post("/api/entries", json={"customer_name": "Pinky didi", "kind": "payment", "amount": 500})
    assert client.get("/api/ledger").json()["advance_total"] == 200  # paid 200 more than owed


def test_turn_in_english(tmp_path, monkeypatch):
    lg = Ledger(connect(":memory:"))
    fake = FakeClient([
        ([tool_call("propose_entry", {"customer_name": "Raju", "kind": "credit", "amount_rupees": 40,
                                      "items": "2 kg rice", "is_new_customer": True}, "a")], "tool_use"),
        ([tool_call("confirm_entry", {}, "b")], "tool_use"),
    ])
    monkeypatch.setattr(main, "ledger", lg)
    monkeypatch.setattr(main, "_agent", Agent(lg, backend=ClaudeBackend(client=fake)))
    monkeypatch.setattr(main, "LOG_FILE", tmp_path / "turns.jsonl")
    client = TestClient(main.app)

    en = {"voice": "en", "screen": "en"}
    r = client.post("/api/turn", json={"session_id": "en1", "text": "Raju is new, rice for 40", **en}).json()
    assert r["reply"] == r["display"] == "Raju (new customer), ₹40 on credit (you gave), 2 kg rice. Is that correct?"
    r = client.post("/api/turn", json={"session_id": "en1", "text": "yes", **en}).json()
    assert r["reply"] == "Saved. Raju now owes ₹40 in total."
    system = fake.sent[0]["system"]
    assert "Indian-English text-to-speech" in system and "They speak English" in system
    assert "===" not in system  # same language on screen and voice: no double reply needed


def test_hindi_voice_with_english_screen(tmp_path, monkeypatch):
    """Speak and hear Hindi, read English: templates give both; free model text is split on ===."""
    lg = Ledger(connect(":memory:"))
    lg.add_entry("Raju", "credit", 40)
    fake = FakeClient([
        ([tool_call("confirm_entry", {}, "x")], "tool_use"),  # nothing pending -> error -> model talks
        ([text("राजू का ₹40 बाकी है।\n===\nRaju owes ₹40.")], "end_turn"),
        ([tool_call("propose_entry", {"customer_name": "Raju", "kind": "payment", "amount_rupees": 40,
                                      "items": "", "is_new_customer": False}, "p")], "tool_use"),
    ])
    monkeypatch.setattr(main, "ledger", lg)
    monkeypatch.setattr(main, "_agent", Agent(lg, backend=ClaudeBackend(client=fake)))
    monkeypatch.setattr(main, "LOG_FILE", tmp_path / "turns.jsonl")
    client = TestClient(main.app)
    mix = {"voice": "hi", "screen": "en"}

    r = client.post("/api/turn", json={"session_id": "mix", "text": "राजू का कितना बाकी है", **mix}).json()
    assert r["reply"] == "राजू का ₹40 बाकी है।" and r["display"] == "Raju owes ₹40."
    r = client.post("/api/turn", json={"session_id": "mix", "text": "राजू ने 40 दिए", **mix}).json()
    assert r["reply"] == "Raju, ₹40 जमा — सही है?"
    assert r["display"] == "Raju, ₹40 paid (you got). Is that correct?"
    assert "===" in fake.sent[0]["system"] and "screen shows English" in fake.sent[0]["system"]


def test_missing_key_gives_clear_message(monkeypatch):
    class NoKey:
        def handle(self, *a):
            raise ProviderAuthError("No Gemini API key found. Put GEMINI_API_KEY in .env and restart.")
    monkeypatch.setattr(main, "_agent", NoKey())
    r = TestClient(main.app).post("/api/turn", json={"session_id": "s2", "text": "hello"})
    assert r.status_code == 500 and "API key" in r.json()["detail"]
