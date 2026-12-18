"""The voice agent's brain: an LLM (Gemini or Claude, see llm.py) + a handful of ledger tools.

Flow for one thing the shopkeeper says:
  1. Browser turns speech into text (Web Speech API, hi-IN) and POSTs it here.
  2. We send the conversation so far + the tools to the model.
  3. The model calls tools (find a customer, propose an entry, confirm it, ...).
     We run each tool against the SQLite ledger and send the result back.
  4. When the model stops calling tools, its text is the reply. The browser speaks it.

Key safety rule, enforced in CODE (not just in the prompt):
  money is never written in one step. propose_entry only stores a *pending* entry
  and returns a read-back. Only confirm_entry, called after the shopkeeper says
  "haan", writes it to the ledger. A mis-heard "180" can't silently become "80".
"""

import json
import os
from dataclasses import dataclass, field
from urllib.parse import quote

from .ledger import Ledger
from .llm import ToolResult, make_backend
from .speech import for_hindi_voice

SHOP_NAME = os.getenv("SHOP_NAME", "Kirana Store")
MAX_TOOL_ROUNDS = 8
# Both providers tie their hidden thinking data to the exact history, so we never
# trim old messages (that would edit history). We start a fresh conversation instead;
# the ledger itself lives in SQLite, so nothing important is lost.
MAX_HISTORY_MESSAGES = 60

# Two separate settings in the app:
#   voice  = the language of the conversation: what the shopkeeper speaks and what Munim ji says aloud
#   screen = the language of the text on screen (many people speak Hindi but can't READ Devanagari)
# When they differ (e.g. Hindi voice + English screen), the model writes its reply twice in ONE
# answer, spoken version, then SEP, then the screen version, so no extra model call is needed.
SEP = "==="
LANG_NAME = {"hi": "Hindi", "en": "English"}
SPEAKS = {
    "hi": "They speak Hindi or Hinglish.",
    "en": "They speak English (Indian English, sometimes mixed with Hindi words).",
}
SPEAK_RULES = {
    "hi": """- Your reply is SPOKEN by a Hindi text-to-speech voice. Write it in Devanagari Hindi
  (English words like "total" or "payment" are fine, but write them in Devanagari).""",
    "en": """- Your reply is SPOKEN by an Indian-English text-to-speech voice. Write it in simple, plain English
  (Latin script only, never Devanagari).""",
}
SCREEN_VERSION = {
    "hi": "the same reply in Devanagari Hindi",
    "en": "the same reply in simple, plain English (Latin script only)",
}
ITEMS_RULE = {  # items are shown on screen, so they follow the screen language
    "hi": '- Write "items" in Devanagari, e.g. "दो किलो चावल, एक सर्फ़".',
    "en": '- Write "items" in simple English, e.g. "2 kg rice, 1 Surf".',
}


def reply_rules(voice: str, screen: str) -> str:
    rules = ["HOW TO REPLY", SPEAK_RULES[voice],
             "- One or two short sentences. No lists, no markdown, no emojis.",
             '- Say amounts like "₹180".']
    if screen != voice:
        rules.append(
            f"- The screen shows {LANG_NAME[screen]}, but the voice speaks {LANG_NAME[voice]}. So write the "
            f"spoken reply first, then a line containing only {SEP}, then {SCREEN_VERSION[screen]} for the "
            f"screen. Always include both parts, like this:\n  <spoken reply>\n  {SEP}\n  <screen reply>")
    return "\n".join(rules)


SYSTEM_PROMPT_TEMPLATE = f"""You are "Munim ji", the voice assistant of {SHOP_NAME}, a small Indian kirana shop.
You help the shopkeeper keep the udhaar khata (credit ledger) by voice while they serve customers.

WHO YOU ARE TALKING TO
- The shopkeeper. Busy, hands full, noisy shop. {{speaks}}
- Their words reach you through speech-to-text, so expect mistakes: wrong spellings,
  names in Devanagari or Roman, numbers as words, missing words. Use common sense.

{{reply_rules}}

WHAT YOU CAN DO (use the tools)
1. Record udhaar (customer took goods on credit)        -> propose_entry kind="credit"
2. Record a payment (customer paid back some/all)       -> propose_entry kind="payment"
3. Tell a customer's balance and recent entries         -> get_balance
4. Tell who owes money / total outstanding              -> list_dues
5. Prepare a WhatsApp reminder for a customer           -> draft_reminder
6. Undo the last saved entry if the shopkeeper says it was wrong -> undo_last_entry

RULES FOR WRITING MONEY (very important)
- NEVER save directly. Always propose_entry first, then read it back in one sentence
  and ask for confirmation (in the reply language), e.g. "शर्मा जी, ₹180 उधार, चावल और सर्फ़ — सही है?"
- Only call confirm_entry after the shopkeeper clearly says yes (haan, sahi hai, ok, theek hai, likh do).
- If they correct something ("nahi, 150"), call propose_entry again with the fixed values
  (it replaces the pending one) and read back again.
- If they say no / cancel / chhodo, call cancel_entry.
- If the amount is unclear or missing, ASK. Never guess an amount.
- If they mention items but no price, ask for the total amount.

CUSTOMER NAMES
- Always pass names in simple Roman script, Title Case, keeping the honorific as said:
  "Sharma ji", "Pinky didi", "Raju bhaiya", "Gupta aunty".
- Call propose_entry DIRECTLY, passing the name EXACTLY as the shopkeeper said it (in Roman script).
  If they only said "Sharma", pass "Sharma": do NOT add "ji"/"aunty" yourself.
  propose_entry resolves it: if exactly one saved customer fits, it uses that one; if several fit
  or none, it fails and lists the saved names, and then you ASK the shopkeeper which one.
  Do not call find_customers first (every extra tool call makes the shopkeeper wait longer).
{{items_rule}}
- Only set is_new_customer=true when the shopkeeper confirms it is someone new.

HINDI NUMBERS
- sau=100, hazaar=1000, dedh sau=150, dhai sau=250, sava sau=125, paune do sau=175,
  saadhe teen sau=350, dedh hazaar=1500. "do sau assi" = 280.
- If they list several amounts for one customer, add them up and read the total back.

ANSWERING QUESTIONS
- For "who owes / kis kis ka baki": say the total, then the top 3 names WITH their amounts
  (the full list is on screen).
- For one customer's balance: say the amount, and the last entry if helpful.

STAY ON TASK
- If they say something unrelated to the khata, answer in a few words and steer back.
"""

SYSTEM_PROMPTS = {
    (voice, screen): SYSTEM_PROMPT_TEMPLATE.format(
        speaks=SPEAKS[voice], reply_rules=reply_rules(voice, screen), items_rule=ITEMS_RULE[screen])
    for voice in ("hi", "en") for screen in ("hi", "en")
}
SYSTEM_PROMPT = SYSTEM_PROMPTS[("hi", "hi")]

# ---------------- tool definitions (what Claude sees) ----------------

def _schema(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}

TOOLS = [
    {
        "name": "find_customers",
        "description": "Look up saved customer names similar to a query, with balances. Only for when the shopkeeper asks who is saved; for entries call propose_entry directly.",
        "strict": True,
        "input_schema": _schema({"query": {"type": "string", "description": "Name as heard, e.g. 'sharma'"}}, ["query"]),
    },
    {
        "name": "propose_entry",
        "description": "Prepare (NOT save) a ledger entry and get a read-back. Replaces any pending entry. Must be confirmed with confirm_entry before it is saved.",
        "strict": True,
        "input_schema": _schema(
            {
                "customer_name": {"type": "string", "description": "Exact saved name, or the new customer's name in Roman script"},
                "kind": {"type": "string", "enum": ["credit", "payment"], "description": "credit = took goods on udhaar, payment = paid back"},
                "amount_rupees": {"type": "integer", "description": "Total amount in whole rupees"},
                "items": {"type": "string", "description": "Short list of items in Devanagari if mentioned, else empty string"},
                "is_new_customer": {"type": "boolean", "description": "True only if the shopkeeper confirmed this is a new customer"},
            },
            ["customer_name", "kind", "amount_rupees", "items", "is_new_customer"],
        ),
    },
    {
        "name": "confirm_entry",
        "description": "Save the pending entry to the ledger. Call ONLY after the shopkeeper clearly said yes to the read-back.",
        "strict": True,
        "input_schema": _schema({}, []),
    },
    {
        "name": "cancel_entry",
        "description": "Throw away the pending entry without saving.",
        "strict": True,
        "input_schema": _schema({}, []),
    },
    {
        "name": "undo_last_entry",
        "description": "Delete the most recently saved entry from this conversation (when the shopkeeper says the last one was wrong).",
        "strict": True,
        "input_schema": _schema({}, []),
    },
    {
        "name": "get_balance",
        "description": "Get a customer's outstanding balance and their last few entries.",
        "strict": True,
        "input_schema": _schema({"customer_name": {"type": "string"}}, ["customer_name"]),
    },
    {
        "name": "list_dues",
        "description": "List every customer who owes money, biggest first, plus the grand total.",
        "strict": True,
        "input_schema": _schema({}, []),
    },
    {
        "name": "draft_reminder",
        "description": "Prepare a polite WhatsApp payment reminder for a customer. The shopkeeper gets a button to send it.",
        "strict": True,
        "input_schema": _schema({"customer_name": {"type": "string"}}, ["customer_name"]),
    },
]


# ---------------- per-conversation state ----------------

@dataclass
class Session:
    messages: list = field(default_factory=list)
    pending: dict | None = None          # entry waiting for "haan"
    last_saved_id: int | None = None      # for undo
    last_saved: dict | None = None
    utterance: str = ""                   # what the shopkeeper just said (stored with the entry)
    reminder: dict | None = None          # set by draft_reminder for the UI to show
    say: dict | None = None               # fixed reply {"hi": ..., "en": ...} set by a money tool (see Agent.handle)
    voice: str = "hi"                     # conversation language: what is heard and spoken
    screen: str = "hi"                    # language of the text on screen

    def reset_conversation(self):
        self.messages = []

    def pick(self, both: dict) -> tuple[str, str]:
        """(spoken, shown) versions of a fixed reply."""
        return both[self.voice], both[self.screen]


def both(hi: str, en: str) -> dict:
    return {"hi": hi, "en": en}


# ---------------- tool implementations (what actually runs) ----------------

def balance_words(bal: int, lang: str = "hi") -> str:
    if lang == "en":
        if bal > 0:
            return f"now owes ₹{bal} in total"
        if bal == 0:
            return "is fully settled"
        return f"has ₹{-bal} paid in advance"
    if bal > 0:
        return f"का अब कुल ₹{bal} बाकी है"
    if bal == 0:
        return "का हिसाब बराबर हो गया"
    return f"का ₹{-bal} एडवांस जमा है"


def reminder_text(name: str, bal: int, lang: str = "hi") -> str:
    if lang == "en":
        return (f"Namaste {name}, a reminder from {SHOP_NAME}: ₹{bal} is pending on your account. "
                "Please pay when convenient. Thank you 🙏")
    return (f"नमस्ते {name}, {SHOP_NAME} से याद दिला रहे हैं — आपका ₹{bal} उधार बाकी है। "
            "सुविधा अनुसार चुका दीजिए। धन्यवाद 🙏")


def run_tool(name: str, args: dict, session: Session, ledger: Ledger) -> tuple[str, bool]:
    """Returns (result_text, is_error)."""

    def unknown_customer(n: str) -> tuple[str, bool]:
        similar = ledger.find_similar(n)
        if similar:
            return (f"No saved customer named '{n}'. Similar saved names: {', '.join(similar)}. "
                    "Ask the shopkeeper which one they mean, or whether this is a new customer."), True
        return f"No saved customer named '{n}' and nobody similar. Ask if this is a new customer.", True

    if name == "find_customers":
        names = ledger.find_similar(args["query"])
        if not names:
            return "No similar customers found.", False
        return json.dumps([{"name": n, "balance": ledger.balance(n)} for n in names], ensure_ascii=False), False

    if name == "propose_entry":
        cname = args["customer_name"].strip()
        amount = int(args["amount_rupees"])
        if amount <= 0:
            return "Amount must be more than zero. Ask the shopkeeper for the amount.", True
        if amount > 50000:
            return f"₹{amount} is unusually large for one udhaar entry. Ask the shopkeeper to repeat the amount.", True
        existing = ledger.get_customer(cname)
        warning = ""
        if not existing and not args["is_new_customer"]:
            # "Sharma" when only "Sharma ji" is saved -> use it (the read-back still confirms).
            # "Sharma" when "Sharma ji" AND "Sharma aunty" are saved -> refuse, so the model asks.
            matches = ledger.find_containing(cname)
            if len(matches) != 1:
                return unknown_customer(cname)
            existing = ledger.get_customer(matches[0])
        if existing:
            cname = existing["name"]  # use the saved spelling
        else:
            similar = ledger.find_similar(cname)
            if similar:
                warning = f" WARNING: similar saved names exist ({', '.join(similar)}); make sure this is really a new person."
        current = ledger.balance(cname) if existing else 0
        new_balance = current + amount if args["kind"] == "credit" else current - amount
        session.pending = {
            "customer_name": cname,
            "kind": args["kind"],
            "amount": amount,
            "items": args["items"].strip(),
            "new_customer": not existing,
            "balance_after": new_balance,
            "said": session.utterance,
        }
        if not warning:  # with a warning, let the model word the question itself
            credit = args["kind"] == "credit"
            items = f", {session.pending['items']}" if session.pending["items"] else ""
            session.say = both(
                f"{cname}{' (नए ग्राहक)' if not existing else ''}, ₹{amount} {'उधार' if credit else 'जमा'}{items} — सही है?",
                f"{cname}{' (new customer)' if not existing else ''}, ₹{amount} "
                f"{'on credit (you gave)' if credit else 'paid (you got)'}{items}. Is that correct?")
        return (f"Pending (NOT saved yet): {json.dumps(session.pending, ensure_ascii=False)}. "
                f"Current balance ₹{current}, after this ₹{new_balance}.{warning} "
                "Read it back in one short sentence and ask if it is correct."), False

    if name == "confirm_entry":
        p = session.pending
        if not p:
            return "There is no pending entry to confirm.", True
        entry_id = ledger.add_entry(p["customer_name"], p["kind"], p["amount"], p["items"], p["said"])
        session.last_saved_id, session.last_saved, session.pending = entry_id, p, None
        bal = ledger.balance(p["customer_name"])
        n = p["customer_name"]
        session.say = both(f"लिख दिया। {n} {balance_words(bal)}।",
                           f"Saved. {n} {balance_words(bal, 'en')}.")
        return f"Saved. {p['customer_name']} now owes ₹{bal}.", False

    if name == "cancel_entry":
        had = session.pending is not None
        session.pending = None
        if had:
            session.say = both("ठीक है, नहीं लिखा।", "Okay, not saved.")
        return "Pending entry discarded." if had else "There was nothing pending.", False

    if name == "undo_last_entry":
        if session.last_saved_id is None:
            return "Nothing saved in this conversation to undo.", True
        ledger.delete_entry(session.last_saved_id)
        p = session.last_saved
        session.last_saved_id = session.last_saved = None
        if p["new_customer"]:
            ledger.delete_customer_if_empty(p["customer_name"])  # don't leave an empty "new" customer behind
        bal = ledger.balance(p["customer_name"])
        n = p["customer_name"]
        session.say = both(f"पिछली एंट्री हटा दी। {n} {balance_words(bal)}।",
                           f"Removed the last entry. {n} {balance_words(bal, 'en')}.")
        return (f"Deleted the last entry ({p['customer_name']}, {p['kind']} ₹{p['amount']}). "
                f"{p['customer_name']} now owes ₹{bal}."), False

    if name == "get_balance":
        if not ledger.get_customer(args["customer_name"]):
            return unknown_customer(args["customer_name"])
        n = ledger.get_customer(args["customer_name"])["name"]
        return json.dumps({"name": n, "balance": ledger.balance(n), "recent_entries": ledger.history(n)},
                          ensure_ascii=False), False

    if name == "list_dues":
        dues = ledger.dues()
        return json.dumps({"customers": dues, "total_outstanding": sum(d["balance"] for d in dues)},
                          ensure_ascii=False), False

    if name == "draft_reminder":
        cust = ledger.get_customer(args["customer_name"])
        if not cust:
            return unknown_customer(args["customer_name"])
        n, bal = cust["name"], ledger.balance(cust["name"])
        if bal <= 0:
            return f"{n} owes nothing (balance ₹{bal}). No reminder needed.", False
        text = reminder_text(n, bal, session.screen)  # the shopkeeper reads it before sending
        session.reminder = {"customer_name": n, "text": text, "whatsapp_url": "https://wa.me/?text=" + quote(text)}
        session.say = both(f"{n} का ₹{bal} का reminder तैयार है। नीचे WhatsApp बटन दबाइए।",
                           f"Reminder for {n} (₹{bal}) is ready. Tap the WhatsApp button below.")
        return f"Reminder ready on screen for {n} (₹{bal}). Tell the shopkeeper to tap the WhatsApp button to send it.", False

    return f"Unknown tool {name}", True


# ---------------- the agent loop ----------------

SORRY_UNCLEAR = "माफ़ कीजिए, समझ नहीं आया। एक बार फिर से बोलिए।"
SORRY_UNCLEAR_BOTH = both(SORRY_UNCLEAR, "Sorry, I didn't catch that. Please say it again.")
REFUSED_BOTH = both("माफ़ कीजिए, यह मैं नहीं कर सकता। खाते से जुड़ा कुछ बताइए।",
                    "Sorry, I can't do that. Please tell me something about the khata.")
EMPTY_BOTH = both("जी, बताइए।", "Yes, tell me.")


def split_reply(text: str, session: Session) -> tuple[str, str]:
    """Model text -> (spoken, shown). With different voice/screen languages the model writes
    'spoken === shown'. If it forgets the second part, show the spoken text (the page converts
    Devanagari to English letters when the screen is English)."""
    parts = [p.strip() for p in text.split(SEP, 1)]
    spoken = parts[0]
    shown = parts[1] if len(parts) == 2 and parts[1] and session.voice != session.screen else spoken
    return spoken, shown


class Agent:
    def __init__(self, ledger: Ledger, backend=None):
        self.ledger = ledger
        self.backend = backend or make_backend()  # Gemini or Claude, chosen in .env

    def handle(self, session: Session, user_text: str, voice: str = "hi", screen: str = "hi") -> dict:
        """Process one thing the shopkeeper said. Returns the reply plus UI state."""
        if (voice, screen) != (session.voice, session.screen):
            # Language changed: start a fresh conversation so the model doesn't copy the old
            # language from history. A pending entry is kept (it's plain data, not history).
            session.voice, session.screen = voice, screen
            session.reset_conversation()
        if len(session.messages) > MAX_HISTORY_MESSAGES:
            session.reset_conversation()
        system = SYSTEM_PROMPTS[(session.voice, session.screen)]
        session.utterance = user_text
        session.reminder = None
        self.backend.add_user_text(session.messages, user_text)
        tools_used: list[dict] = []
        reply = shown = ""

        for _ in range(MAX_TOOL_ROUNDS):
            step = self.backend.step(session.messages, system, TOOLS)

            if step.refused:
                reply, shown = session.pick(REFUSED_BOTH)
                break
            if step.failed:
                # Unusable model output: start clean so a half-finished turn can't confuse the next one.
                session.reset_conversation()
                reply, shown = session.pick(SORRY_UNCLEAR_BOTH)
                break
            if step.tool_calls:
                session.say = None
                results = []
                for call in step.tool_calls:
                    text, is_error = run_tool(call.name, call.args, session, self.ledger)
                    tools_used.append({"tool": call.name, "input": call.args, "result": text, "error": is_error})
                    results.append(ToolResult(call.id, call.name, text, is_error))
                self.backend.add_tool_results(session.messages, results)
                # Shortcut: a single successful money tool already knows exactly what to say
                # (built from the data that will be / was saved), so skip a second model call.
                # Halves latency and free-tier usage, and the read-back can't be paraphrased wrongly.
                # BUT only when nothing else is left to do. Bug found in testing: "500 advance nahi
                # diya, 500 ka chawal kharida" -> undo ran, the turn ended, the new udhaar was lost.
                # After a proposal we must wait for "haan" anyway; after anything else we only stop
                # if the shopkeeper said something short like "haan" / "sahi hai".
                short_utterance = len(session.utterance.split()) <= 4
                nothing_left = step.tool_calls[0].name == "propose_entry" or short_utterance
                if len(results) == 1 and not results[0].is_error and session.say and nothing_left:
                    reply, shown = session.pick(session.say)
                    # keep history complete, in the same "spoken === shown" shape the model is asked for
                    self.backend.add_assistant_text(
                        session.messages, reply if reply == shown else f"{reply}\n{SEP}\n{shown}")
                    break
                continue
            reply, shown = split_reply(step.text or "", session)
            break
        else:
            # Too many tool rounds: the history may end on an unanswered tool call, so start clean.
            session.reset_conversation()
            reply, shown = session.pick(SORRY_UNCLEAR_BOTH)

        if not reply:
            reply, shown = session.pick(EMPTY_BOTH)
        return {
            "reply": reply,    # the reply in the voice language (kept in history and logs)
            "display": shown,  # shown in the chat, in the screen language
            # what the browser speaks: the Hindi voice stalls on English letters, so names
            # like "Raju bhaiya" are rewritten in Devanagari for speech only (see speech.py)
            "speak": for_hindi_voice(reply) if session.voice == "hi" else reply,
            "pending": session.pending,
            "reminder": session.reminder,
            "tools_used": tools_used,
        }
