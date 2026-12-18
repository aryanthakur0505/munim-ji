# Munim ji: a voice udhaar khata for kirana shops

The shopkeeper holds a button and says, in Hindi or Hinglish:

> "शर्मा जी ने दो किलो चावल और एक सर्फ़ लिया, 180 उधार"

Munim ji repeats it back ("शर्मा जी, ₹180 उधार, चावल और सर्फ़ — सही है?") and saves it only after the shopkeeper says **haan**. Later the shopkeeper can ask "शर्मा जी का कितना बाकी है?" or "किस किस का बाकी है?", or say "गुप्ता जी को reminder भेजो", which gives a one-tap WhatsApp message.

**Who it's for:** small shop owners who still keep credit in a paper notebook. Their hands are busy, the shop is noisy, and many of them would rather talk in Hindi than type.

It's also a normal khata app: a customer list with "you will get / you will give" totals, and a page for each customer with their full history, a running balance, **You gave ₹ / You got ₹** buttons for typed entries, and a WhatsApp reminder. Voice is the fast path; typing is the fallback.

**Two separate language settings:**
- **Screen text (हिं / EN, top right):** many people speak Hindi but can't read Devanagari. EN changes only what's on screen. What they said is shown in English letters ("sharma ji ne chaaval liya").
- **Voice (button next to the mic): Hindi or English.** This is the language of the conversation: what the shopkeeper speaks, and what Munim ji says back.

Any combination works. With a Hindi voice and English text, the read-back templates have both versions, and for free-form answers the model writes both in one reply (`spoken === shown`), so it costs no extra model call.

---

## Run it

Needs Python 3.10+, Chrome, and one model API key:
- **Gemini (free):** get a key at aistudio.google.com → *Get API key*. No card needed. This is the default.
- **Claude (paid):** get a key at platform.claude.com → *API Keys*, then set `LLM_PROVIDER=claude`.

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env      # then open .env and paste your GEMINI_API_KEY
uvicorn app.main:app --reload --port 8000
```

Open **http://localhost:8000** in Chrome and allow the microphone. The home screen is the customer list; tap a customer for their full khata. **📒** shows every give and take by day, and **EN / हिं** switches the screen language. The data lives in `kirana.db` in the project folder. Hold the big button (or the space bar) while speaking, then release. You can also type into the box under the button.

> Windows note: if `pip install` fails with "filename too long", move the project to a short path like `C:\munim`.

### On the shopkeeper's phone

Phone browsers only allow the microphone on HTTPS. The quickest way to get an HTTPS link is a free Cloudflare tunnel (no account needed):

```powershell
cloudflared tunnel --url http://localhost:8000
```

Open the `https://….trycloudflare.com` link it prints in **Chrome on Android**. iPhone Safari's speech recognition is unreliable.

### Tests (no API key needed)

```powershell
pytest -q
```

Fake model clients play back scripted tool calls for both Claude and Gemini, so the tests cover our own code: ledger math, name matching, the confirm-before-save rule, the agent loop with each backend, and the HTTP API. The Gemini tests use the real `google-genai` types, so a bad tool schema fails here instead of in a live demo.

### Deploy on Railway (free, no card)

Railway's Free plan is $0 with $5 of usage credit a month and needs no credit card. Railway detects FastAPI and runs `uvicorn main:app`; the root [`main.py`](main.py) points it at the app, so there is no config file to write.

1. Sign in at [railway.com](https://railway.com) with GitHub. If it says "Limited Trial", verify at railway.com/verify: unverified accounts can't reach outside APIs such as Gemini.
2. **New Project → Deploy from GitHub repo**, then pick this repository.
3. On the service, open **Variables** and add:
   - `GEMINI_API_KEY`: your Gemini key
   - `SHOP_PIN`: 6 or more digits (the app refuses to start without it)
   - `SHOP_NAME`: shown on screen and in reminders
   - `DEMO_DATA` = `1` (optional: an empty khata starts with the demo customers)
4. Add a **volume** (right-click the project canvas → Volume, or ⌘K / Ctrl+K), attach it to the service with mount path `/data`. The app stores `kirana.db` there automatically (it reads `RAILWAY_VOLUME_MOUNT_PATH`), so entries survive restarts.
5. Service **Settings → Networking → Generate Domain**. Open the `https://….up.railway.app` link in Chrome on Android, enter the PIN, allow the microphone.

The Free plan sleeps the app after 5–10 minutes without traffic; the first visit after that can take a few seconds (refresh if you see a 502). If the monthly credit runs out, the app stops until next month; with no card on file there is nothing to charge.

### Deploy on Render

The repo also includes [`render.yaml`](render.yaml), so Render can set the service up for you:

1. Sign in at [render.com](https://render.com) with GitHub.
2. **New → Blueprint**, then pick this repository.
3. Render asks for three values (they stay in Render, never in the repo):
   - `GEMINI_API_KEY`: your Gemini key
   - `SHOP_PIN`: a PIN of 6 or more digits; the app asks for it before opening
   - `SHOP_NAME`: shown on screen and in reminders
4. Deploy. Render gives an `https://….onrender.com` link. Open it in Chrome on Android, enter the PIN once, and allow the microphone.

Every push to GitHub redeploys automatically.

**What the free plan means for this app**
- It sleeps after 15 minutes with no visitors; the next visit takes about a minute to wake it.
- Its files are wiped on sleep, restart and redeploy, and that includes `kirana.db`. `DEMO_DATA=1` (set in `render.yaml`) refills an empty khata with the demo customers, so a demo link never opens blank. For a real shop, use a paid plan with a disk and set `KIRANA_DB_PATH` to a file on it (for example `/var/data/kirana.db`).
- Without `SHOP_PIN` the app refuses to start on Render or Railway, so the khata is never open to anyone with the link.

**Security, in short:** the PIN check runs before every page and API call ([`app/auth.py`](app/auth.py)). The login cookie holds a signature of the PIN made with a secret random key (`SESSION_SECRET`, or one the app creates and keeps next to the khata), never the PIN itself. Wrong guesses are limited to 5 per address and 30 in total every 10 minutes.

---

## How it works

```
 Phone/laptop (Chrome)                     Python server (FastAPI)                  LLM (llm.py)
┌──────────────────────┐   text    ┌───────────────────────────────┐  messages  ┌────────────┐
│ hold-to-talk button  │ ────────► │ /api/turn                     │ ─────────► │ Gemini     │
│ Web Speech (hi-IN)   │           │  agent loop (app/agent.py)    │ ◄───────── │  or Claude │
│  speech → text       │ ◄──────── │  runs tool calls on ledger    │ tool calls │  + tools   │
│ speechSynthesis      │  reply +  │  SQLite khata (app/ledger.py) │            └────────────┘
│  text → Hindi voice  │  ledger   │  logs/turns.jsonl (every turn)│
└──────────────────────┘           └───────────────────────────────┘
```

| File | What it does |
|---|---|
| `app/ledger.py` | SQLite tables `customers` and `entries`. A balance is always computed as credits minus payments and never stored. |
| `app/agent.py` | System prompt (Hindi and English versions), tool definitions, tool implementations and the agent loop |
| `app/llm.py` | The only provider-specific code: `GeminiBackend` and `ClaudeBackend`, which share three methods |
| `app/main.py` | FastAPI routes: the voice turn, typed entries and customers (no AI, so no quota), Excel export, and a log of every turn |
| `static/app.js` | Three screens (customers, one customer, voice chat), all text in हिं and EN, hold-to-talk speech recognition, text-to-speech, and Devanagari-to-English-letters conversion |
| `tests/` | Offline tests with a fake Claude client |

**Tools the model can call:** `find_customers`, `propose_entry`, `confirm_entry`, `cancel_entry`, `undo_last_entry`, `get_balance`, `list_dues`, `draft_reminder`.

### The important design rule: never write money in one step

`propose_entry` only stores a **pending** entry and returns a read-back. Nothing touches the ledger until the model calls `confirm_entry`, which it should only do after the shopkeeper says yes. The rule is enforced in code: there is no tool that writes directly. A misheard "80" for "180" gets caught at the read-back instead of silently going into the khata. Corrections like "nahi, 150" simply propose again. The shopkeeper can also tap ✓/✗ on screen instead of speaking.

**The read-back is built from a template, not written by the model.** After a single successful money tool (propose, confirm, cancel, undo, reminder), the spoken reply is filled in from the exact pending data, e.g. "Sharma ji, ₹180 उधार, चावल — सही है?". That skips a second model call, which halves the latency and the free-tier usage. It also guarantees the shopkeeper hears exactly what will be saved.

Other guards in code:
- Names are resolved in code. "Sharma" with only "Sharma ji" saved is used automatically, and the read-back still confirms it. "Sharma" with both "Sharma ji" and "Sharma aunty" saved is refused, so the model has to ask which one. A misheard "Verma ji" is never auto-matched to "Sharma ji"; it's only offered as a suggestion.
- A new customer whose name is close to an existing one gets a warning.
- Amounts above ₹50,000 are rejected as probably misheard.
- Every entry stores the sentence the shopkeeper actually said, for later disputes.

---

## Trade-offs and what I left out on purpose

| Choice | Why | Cost |
|---|---|---|
| **Hold-to-talk**, not a hands-free call | Shops are noisy, and voice-activity detection picks up customers talking. Holding a button makes it clear when the shopkeeper is speaking. | Needs one free hand. |
| **Browser speech (Web Speech API)** for STT and TTS | Free, no extra keys, and good enough at Hindi. | Chrome only, needs internet, and Hinglish names and numbers are sometimes misheard. Sarvam's Indian-language STT would be the upgrade. |
| **Swappable model, Gemini free tier by default** | I had no budget for a paid API. Gemini's free tier handles Hindi and tool calling, and Claude stays one `.env` line away. | On the free tier, Google may use prompts to improve its products, so a real shop's customer names go to Google. Free-tier rate limits also apply. |
| **Low thinking or effort settings** | Voice needs speed more than deep reasoning. | Harder sentences (several customers at once) may get worse answers. |
| **Own agent loop** (not a framework or hosted agent) | The tools are a local SQLite file, latency matters for voice, and the whole loop is about 40 lines I can explain. | I handle the loop, retries and history myself. |
| **SQLite** instead of Google Sheets | Zero setup and transactional. | The shopkeeper's family can't open it in Sheets yet. |
| **WhatsApp link (`wa.me`)** instead of the WhatsApp API | No business account needed, and the shopkeeper sends the message themself, which is also safer. | One extra tap. |
| No login and a single shop | It's a 5-hour prototype. | Anyone with the link can see the khata. Don't share the tunnel URL publicly. |

**Not built:** multiple shops or users, login, item prices and inventory, partial "items only" entries without an amount, offline mode, an edit UI (corrections go through voice or undo).

---

## What broke during live testing, and the fixes

Tested on 15 Dec 2026 with typed Hindi and Hinglish sentences against the Gemini free tier.

| # | What happened | Fix |
|---|---|---|
| 1 | **The free tier ran out after a few turns.** `gemini-3.6-flash` allows 5 requests a minute and only **20 a day**, and each turn used 2–3 requests. | Templated replies after money tools (one call per turn), and a fallback chain across free models (`3.6-flash`, then `3.5-flash-lite`, then `3.1-flash-lite`; each has its own limit). A model that reports a long wait is skipped until its quota returns. |
| 2 | **Turns took 8–12 seconds**, because there were two model calls per turn plus waits. | One call per turn brought it down to about **1.5–5 seconds**. |
| 3 | After I told the model to "propose directly" to save calls, it **guessed "Sharma ji" when the shopkeeper only said "Sharma"**, even though "Sharma aunty" also exists. | Name resolution moved into code (see above). The model now passes the name exactly as heard and has to ask when the name is ambiguous. |
| 4 | **The fallback chain was empty in the real server**, though it worked in tests: the Gemini client was created before checking whether one had been passed in. I found it when the browser test failed. | Fixed, with a regression test. |
| 5 | The answer to "kis kis ka baki hai" gave only the total, with no names. | Prompt now asks for the total plus the top 3 names with amounts. |
| 6 | **Found in a real voice test.** "गुप्ता जी ने 500 एडवांस नहीं दिया, 500 का चावल खरीदा" ran the undo but then ended the turn, so the new ₹500 udhaar was never written. My one-call shortcut (fix 1) caused it by stopping after any single tool. Undo also left behind an empty "new" customer. | The shortcut now applies after a proposal, or after a short "haan". For longer sentences the model continues and handles the rest. Undoing a new customer's only entry also removes the customer. Both have regression tests. |
| 7 | **Found in a real voice test:** the first one or two words of each spoken reply were cut off. | A silent keep-awake audio stream so the speakers don't sleep, plus a short pause before speaking. Confirmed fixed by ear. |
| 8 | **Found in a real voice test:** the tester couldn't find where the entries were stored; recent entries were hidden in a collapsed section. | Turned the app into a proper khata: the customer list is the home screen, each customer has a full history page, plus search and an Excel download. |
| 9 | **Tester feedback:** "most people can speak Hindi but can't read it." | My first version tied everything to one switch: English text also made the voice speak English. The tester wanted English text with Hindi audio. Split it into two settings: screen text and conversation language. |
| 10 | **Tester feedback:** they wanted the familiar khata-app flow, not voice only. | Added **You gave ₹ / You got ₹** buttons for typed entries, a running balance per entry, adding customers by hand, and deleting a wrong entry. Typed entries use no AI, so they cost no quota. |
| 12 | **Tester feedback:** "a CSV download is too hard for a kirana owner." | Right: I'd built it for myself, not the user. Added an in-app **All entries** register: every give and take by day, Today / 7 days / month filters, and gave/got totals. The CSV is now a small "backup for accountant" link. |
| 11 | One balance question took **43 s**: the main free-tier model hung instead of returning an error, so the fallback never kicked in. | Each Gemini request now has a time limit (`GEMINI_TIMEOUT_S`). A model that times out rests and the next model answers. Regression test added. |
| 13 | **Tester:** "the replies suddenly became very slow." The turn log showed why: before 1:30 PM IST every turn ran on `gemini-3.5-flash-lite` (1–7 s) because the main model's daily quota was used up. At 1:30 PM (midnight Pacific) the quota reset, `gemini-3.6-flash` came back as the main model, and turns took 10–43 s. | Made the fast lite model the default; 3.6-flash is now the last fallback. A timed-out model rests for 5 minutes, not 1. **My first fix broke it:** I set an 8 s timeout, and Google rejects anything under 10 s, so every request failed. The fake-client tests couldn't catch that; one live request did. Now clamped to 10 s or more. Re-measured: 1.5 s for a read-back, 0.7 s for a cancel. |

What worked first time: the "nahi, 150" correction, ढाई सौ = ₹250, asking for a missing amount, recognising a new customer, the WhatsApp reminder, and the ✓ button on the pending card.

**Free-tier budget:** about 20 requests per model per day, times 3 models, is roughly 60 turns a day. The limit resets at midnight Pacific time (around 1:30 PM IST). That's enough for a demo and one shopkeeper session, but not for daily use in a real shop. That would need the paid tier, which costs very little for flash-lite.

## Where I expect it to break

These are hypotheses to check with a real shopkeeper. Record what actually happened in `NOTES.md`.

1. **Names through speech-to-text:** "Sharma ji" can come back as "शर्मा जी", "Sharma G" or "Verma ji". Fuzzy matching and asking help, but similar names will still cause wrong guesses.
2. **Numbers:** "dedh sau", "dhai sau", or "do sau assi" being heard as "200 80".
3. **Several customers in one sentence:** "Sharma ji 180, Gupta ji 50". The prompt asks it to handle one at a time, but it may get confused.
4. **Latency:** a few seconds per turn when the model makes two tool calls. During a rush that feels slow.
5. **Background voices** while the button is held get mixed into the transcript.

Every turn is logged in `logs/turns.jsonl` with what was heard, the tools called, the reply and the latency. Use this log to write the failure log.
