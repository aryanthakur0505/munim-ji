"""Web server: serves the page and connects it to the agent.

Run:  uvicorn app.main:app --reload --port 8000
"""

import csv
import io
import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()  # must run before importing agent, which reads env vars

from fastapi import FastAPI, HTTPException, Request  # noqa: E402
from typing import Literal  # noqa: E402

from fastapi.responses import FileResponse, RedirectResponse, Response  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from . import auth  # noqa: E402
from .agent import SHOP_NAME, Agent, Session  # noqa: E402
from .ledger import Ledger, connect, seed_demo  # noqa: E402
from .llm import ProviderAuthError, ProviderTemporaryError  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
LOG_FILE = ROOT / "logs" / "turns.jsonl"
LOG_FILE.parent.mkdir(exist_ok=True)

# On a public server the khata must not be open to anyone with the link.
if auth.hosted() and not auth.enabled():
    raise RuntimeError("SHOP_PIN is not set. Add it in your host's dashboard (Railway: Variables, "
                       "Render: Environment) before going live.")

app = FastAPI(title="Munim ji - kirana udhaar voice agent")
app.middleware("http")(auth.gate)  # every request passes the shop-PIN check first (see auth.py)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")

ledger = Ledger(connect())
# Free hosting wipes the khata file when the server sleeps or restarts. With DEMO_DATA=1 an
# empty khata is refilled with the demo customers, so a demo link never opens blank.
if os.getenv("DEMO_DATA", "").strip() == "1":
    seed_demo(ledger)
sessions: dict[str, Session] = {}
lock = threading.Lock()  # one shop, one ledger: handle one turn at a time
_agent: Agent | None = None


def get_agent() -> Agent:
    global _agent
    if _agent is None:
        _agent = Agent(ledger)
    return _agent


class TurnIn(BaseModel):
    session_id: str
    text: str
    voice: Literal["hi", "en"] = "hi"   # language spoken by the shopkeeper and by Munim ji
    screen: Literal["hi", "en"] = "hi"  # language of the text on screen


class SessionIn(BaseModel):
    session_id: str


class CustomerIn(BaseModel):
    name: str


class EntryIn(BaseModel):
    customer_name: str
    kind: Literal["credit", "payment"]  # credit = "you gave" (udhaar), payment = "you got"
    amount: int
    items: str = ""


MAX_MANUAL_AMOUNT = 1_000_000  # typed entries are deliberate, so allow more than the voice limit


def snapshot() -> dict:
    dues = ledger.dues()
    customers = ledger.customers_summary()
    return {"shop": SHOP_NAME, "dues": dues, "total": sum(d["balance"] for d in dues),
            "advance_total": -sum(c["balance"] for c in customers if c["balance"] < 0),
            "customers": customers, "recent": ledger.recent()}


def log_turn(record: dict) -> None:
    """Every turn goes to logs/turns.jsonl - this is the raw material for the failure log."""
    with LOG_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")


@app.get("/")
def index():
    # no-cache: browsers must check for a newer page each time, so a fix reaches them on reload
    # (the page then loads app.js?v=N, so changing N also refreshes the script)
    return FileResponse(ROOT / "static" / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/health")
def health():
    """For the host's health check: answers without the PIN and without touching the model."""
    return {"ok": True}


@app.get("/login")
def login_form():
    return auth.login_page() if auth.enabled() else RedirectResponse("/")


@app.post("/login")
async def login(request: Request):
    return await auth.login_submit(request)


@app.get("/api/ledger")
def get_ledger():
    return snapshot()


@app.get("/khata")
def khata_page():
    return RedirectResponse("/")  # old link: the customer list is now the app's home screen


# ---------- manual khata (typed entries, no AI, no quota) ----------

@app.get("/api/entries")
def list_entries():
    """Every entry across all customers, newest first - the in-app register (no CSV needed)."""
    return {"entries": ledger.all_entries()}

@app.get("/api/customers/{name}")
def customer_detail(name: str):
    cust = ledger.get_customer(name)
    if not cust:
        raise HTTPException(404, "No such customer")
    n = cust["name"]
    return {"name": n, "balance": ledger.balance(n),
            "entries": [e for e in ledger.all_entries() if e["name"] == n]}


@app.post("/api/customers")
def add_customer(body: CustomerIn):
    name = " ".join(body.name.split())
    if not name:
        raise HTTPException(400, "Name is empty")
    with lock:
        if ledger.get_customer(name):
            raise HTTPException(409, f"{name} already exists")
        ledger.add_customer(name)
    return {"name": name, "ledger": snapshot()}


@app.post("/api/entries")
def add_entry(body: EntryIn):
    cust = ledger.get_customer(body.customer_name)
    if not cust:
        raise HTTPException(404, "No such customer - add the customer first")
    if not 0 < body.amount <= MAX_MANUAL_AMOUNT:
        raise HTTPException(400, f"Amount must be between 1 and {MAX_MANUAL_AMOUNT}")
    with lock:
        entry_id = ledger.add_entry(cust["name"], body.kind, body.amount, body.items.strip(), said="")
    return {"id": entry_id, "balance": ledger.balance(cust["name"]), "ledger": snapshot()}


@app.delete("/api/entries/{entry_id}")
def delete_entry(entry_id: int):
    with lock:
        ledger.delete_entry(entry_id)
    return {"ok": True, "ledger": snapshot()}


@app.get("/api/khata")
def full_khata():
    """Every customer with every entry - for the full khata page. No AI involved, so no quota used."""
    customers = ledger.customers_summary()
    by_name: dict[str, list] = {}
    for e in ledger.all_entries():
        by_name.setdefault(e["name"], []).append(e)
    for c in customers:
        c["entries"] = by_name.get(c["name"], [])
    return {"shop": SHOP_NAME, "total": sum(c["balance"] for c in customers if c["balance"] > 0),
            "customers": customers}


@app.get("/api/khata.csv")
def khata_csv():
    """All entries as a CSV file that opens in Excel / Google Sheets (Hindi included)."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Date", "Customer", "Type", "Amount (Rs)", "Items", "How added"])
    for e in reversed(ledger.all_entries()):  # oldest first, like a notebook
        w.writerow([e["created_at"].replace("T", " "), e["name"],
                    "You gave (udhaar)" if e["kind"] == "credit" else "You got (payment)",
                    e["amount"], e["items"], f"Voice: {e['said']}" if e["said"] else "Typed"])
    # utf-8-sig adds a marker so Excel shows Devanagari correctly instead of garbage
    return Response(buf.getvalue().encode("utf-8-sig"), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="khata-{datetime.now():%Y-%m-%d}.csv"'})


@app.post("/api/turn")
def turn(body: TurnIn):
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "empty text")
    started = time.time()
    with lock:
        session = sessions.setdefault(body.session_id, Session())
        try:
            agent = get_agent()
            result = agent.handle(session, text, body.voice, body.screen)
        except ProviderAuthError as e:
            raise HTTPException(500, str(e))
        except ProviderTemporaryError as e:
            log_turn({"at": datetime.now(), "session": body.session_id, "heard": text, "error": repr(e)})
            # The user message is already in history; the next turn simply continues from it.
            sorry = {"hi": "नेटवर्क में दिक्कत है, एक बार फिर बोलिए।", "en": "Network problem, please say it again."}
            return {"reply": sorry[body.voice], "display": sorry[body.screen], "pending": session.pending,
                    "reminder": None, "tools_used": [], "error": True, "ledger": snapshot()}
    result["latency_s"] = round(time.time() - started, 2)
    result["model"] = f"{agent.backend.name}:{getattr(agent.backend, 'last_model_used', agent.backend.model)}"
    log_turn({"at": datetime.now(), "session": body.session_id, "heard": text, **result})
    result["ledger"] = snapshot()
    return result


@app.post("/api/reset")
def reset(body: SessionIn):
    with lock:
        sessions.pop(body.session_id, None)
    return {"ok": True}
