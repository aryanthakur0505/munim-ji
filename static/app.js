// Munim ji - a voice-first udhaar khata, in the browser.
//
// Three screens (switched with the URL hash):
//   #/            customer list: who owes how much
//   #/entries     every give and take, day by day (Today / 7 days / month / all)
//   #/c/<name>    one customer's khata, with "You gave ₹" / "You got ₹" buttons for typed entries
//   #/munim       the voice assistant (hold the mic anywhere and speak; it opens this screen)
//
// Two separate language settings:
//   lang      (हिं / EN, header)  = the text on screen. Many people speak Hindi but can't read Devanagari.
//   voiceLang (button by the mic) = the conversation: what the shopkeeper speaks AND what Munim ji says.
// So "Hindi voice + English text" works: you talk and listen in Hindi, and read in English.
// Speech-to-text and text-to-speech use the browser's built-in Web Speech API. Chrome works best.

const $ = (id) => document.getElementById(id);
const sessionId = localStorage.getItem("munim_session") ||
  (crypto.randomUUID ? crypto.randomUUID() : String(Math.random()).slice(2));
localStorage.setItem("munim_session", sessionId);

let lang = localStorage.getItem("munim_lang") === "en" ? "en" : "hi";
let voiceLang = localStorage.getItem("munim_voice") === "en" ? "en" : "hi";
let busy = false;
let ledger = null;          // snapshot from the server: customers, totals, recent entries
let customer = null;        // the open customer's {name, balance, entries}
let entryKind = "credit";   // which button opened the entry dialog

// ---------------- all on-screen text, in both languages ----------------

const STR = {
  hi: {
    appName: "मुनीम जी", khata: "उधार खाता", langBtn: "EN",
    chatTitle: "मुनीम जी से बात", entriesTitle: "सारी एंट्री",
    seeAllEntries: "📒 सारी एंट्री देखें (लेन-देन)", tapHint: "किसी ग्राहक का पूरा खाता देखने के लिए नाम दबाएँ",
    allEntries: "सारी एंट्री", fToday: "आज", fWeek: "7 दिन", fMonth: "इस महीने", fAll: "सब",
    today: "आज", yesterday: "कल", noEntriesPeriod: "इस समय में कोई एंट्री नहीं",
    backupCsv: "⬇ बैकअप फ़ाइल (CA / Excel के लिए)",
    youWillGet: "आपको मिलेंगे", youWillGive: "आपको देने हैं (एडवांस)",
    searchPh: "ग्राहक ढूँढें…", addCustomer: "+ ग्राहक",
    noCustomers: "अभी कोई ग्राहक नहीं। + ग्राहक दबाएँ, या माइक दबाकर बोलें।",
    noMatch: "कोई ग्राहक नहीं मिला",
    entriesN: (n) => `${n} एंट्री`,
    owes: "बाकी", advance: "एडवांस", settled: "बराबर",
    balOwes: (n) => `${n} से लेने हैं`, balAdvance: (n) => `${n} का एडवांस जमा है`, balSettled: "हिसाब बराबर",
    remind: "WhatsApp पर याद दिलाएँ",
    entriesCol: "एंट्री", youGave: "आपने दिए", youGot: "आपको मिले",
    gaveBtn: "उधार दिया ₹", gotBtn: "पैसे मिले ₹",
    noEntries: "अभी कोई एंट्री नहीं",
    runBal: (b) => `बाकी ${b}`, heard: "सुना", typed: "हाथ से लिखा",
    deleteQ: (amt) => `${amt} की यह एंट्री हटा दें?`,
    gaveTitle: (n) => `${n} को उधार दिया`, gotTitle: (n) => `${n} से पैसे मिले`,
    itemsPh: "सामान / नोट (ज़रूरी नहीं)", save: "सेव करें", cancel: "रद्द",
    newCustTitle: "नया ग्राहक", namePh: "नाम, जैसे Sharma ji",
    munimTitle: "मुनीम जी (आवाज़ से)", newChat: "नई बात",
    hint: (v) => v === "en"
      ? "माइक दबाकर रखें और English में बोलें, जैसे:\n“Sharma ji took 2 kg rice, 180 on credit”\n“Gupta ji paid 500”\n“Who owes me money?”\nमुनीम जी English में बोलेंगे।"
      : "माइक दबाकर रखें और बोलें, जैसे:\n“शर्मा जी ने दो किलो चावल लिया, 180 उधार”\n“गुप्ता जी ने 500 दे दिए”\n“किस किस का बाकी है?”",
    voiceCap: "बोली", langName: { hi: "हिंदी", en: "English" },
    voiceNow: (n) => `अब बातचीत ${n} में`,
    ready: "तैयार", thinking: "मुनीम जी सोच रहे हैं…",
    holdToTalk: "दबाकर बोलें", listening: "सुन रहा हूँ… छोड़ें तो भेज दूँगा", speakNow: "बोलिए",
    notHeard: "कुछ सुनाई नहीं दिया, फिर से बोलिए",
    noSR: "इस ब्राउज़र में आवाज़ पहचान नहीं है — Chrome इस्तेमाल करें या लिखें",
    micBlocked: "माइक की अनुमति दीजिए (browser settings)", speechErr: "आवाज़ में दिक्कत: ",
    typePh: "या यहाँ लिखें…", send: "भेजें",
    credit: "उधार", payment: "जमा", newCust: "नया ग्राहक", balAfter: "इसके बाद बाकी",
    yes: "✓ हाँ, सही है", no: "✗ नहीं", yesText: "हाँ, सही है", noText: "नहीं, कैंसल करो",
    sendWA: "WhatsApp पर भेजें", voice: "आवाज़", noVoice: "default (सही आवाज़ नहीं मिली)",
    error: "कुछ गड़बड़ हुई", chatCleared: "नई बातचीत शुरू",
    reminderMsg: (n, amt, shop) => `नमस्ते ${n}, ${shop} से याद दिला रहे हैं — आपका ${amt} उधार बाकी है। सुविधा अनुसार चुका दीजिए। धन्यवाद 🙏`,
  },
  en: {
    appName: "Munim ji", khata: "Credit book", langBtn: "हिं",
    chatTitle: "Talk to Munim ji", entriesTitle: "All entries",
    seeAllEntries: "📒 See all entries (gives & takes)", tapHint: "Tap a name to see that customer's full khata",
    allEntries: "All entries", fToday: "Today", fWeek: "7 days", fMonth: "This month", fAll: "All",
    today: "Today", yesterday: "Yesterday", noEntriesPeriod: "No entries in this period",
    backupCsv: "⬇ Backup file (for accountant / Excel)",
    youWillGet: "You will get", youWillGive: "You will give (advance)",
    searchPh: "Search customer…", addCustomer: "+ Customer",
    noCustomers: "No customers yet. Tap + Customer, or hold the mic and speak.",
    noMatch: "No customer found",
    entriesN: (n) => `${n} ${n === 1 ? "entry" : "entries"}`,
    owes: "to get", advance: "advance", settled: "settled",
    balOwes: (n) => `${n} owes you`, balAdvance: (n) => `${n} has paid in advance`, balSettled: "All settled",
    remind: "Send reminder on WhatsApp",
    entriesCol: "Entries", youGave: "You gave", youGot: "You got",
    gaveBtn: "You gave ₹", gotBtn: "You got ₹",
    noEntries: "No entries yet",
    runBal: (b) => `Bal. ${b}`, heard: "Heard", typed: "Typed",
    deleteQ: (amt) => `Delete this ${amt} entry?`,
    gaveTitle: (n) => `You gave ${n} (credit)`, gotTitle: (n) => `You got from ${n} (payment)`,
    itemsPh: "Items / note (optional)", save: "Save", cancel: "Cancel",
    newCustTitle: "New customer", namePh: "Name, e.g. Sharma ji",
    munimTitle: "Munim ji (voice)", newChat: "New chat",
    hint: (v) => v === "en"
      ? "Hold the button and speak in English, for example:\n“Sharma ji took 2 kg rice, 180 on credit”\n“Gupta ji paid 500”\n“Who owes me money?”"
      : "Hold the button and speak in Hindi, for example:\n“Sharma ji ne do kilo chawal liya, 180 udhaar”\n“Gupta ji ne 500 de diye”\n“Kis kis ka baaki hai?”\nMunim ji talks in Hindi; the text here is in English.",
    voiceCap: "Voice", langName: { hi: "Hindi", en: "English" },
    voiceNow: (n) => `Conversation is now in ${n}`,
    ready: "Ready", thinking: "Munim ji is thinking…",
    holdToTalk: "Hold to talk", listening: "Listening… release to send", speakNow: "Speak now",
    notHeard: "Didn't hear anything, please speak again",
    noSR: "This browser can't recognise speech — use Chrome, or type",
    micBlocked: "Please allow the microphone (browser settings)", speechErr: "Speech problem: ",
    typePh: "Or type here…", send: "Send",
    credit: "on credit (you gave)", payment: "paid (you got)", newCust: "new customer", balAfter: "Balance after",
    yes: "✓ Yes, correct", no: "✗ No", yesText: "yes, correct", noText: "no, cancel it",
    sendWA: "Send on WhatsApp", voice: "Voice", noVoice: "default (no matching voice found)",
    error: "Something went wrong", chatCleared: "New chat started",
    reminderMsg: (n, amt, shop) => `Namaste ${n}, a reminder from ${shop}: ${amt} is pending on your account. Please pay when convenient. Thank you 🙏`,
  },
};
const T = (key, ...args) => {
  const v = STR[lang][key];
  return typeof v === "function" ? v(...args) : v;
};

// ---------------- Hindi (Devanagari) -> English letters ----------------
// In EN mode, what the shopkeeper said (recognised as Devanagari) and older Hindi items are
// shown in English letters, e.g. "शर्मा जी ने चावल लिया" -> "sharma ji ne chaaval liya".
// It's a simple letter-by-letter conversion, not a translation, so spellings are approximate.

const VOWELS = { "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo", "ऋ": "ri", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "ऑ": "o" };
const MATRAS = { "ा": "aa", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo", "ृ": "ri", "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ॉ": "o" };
const CONS = {
  "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
  "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
  "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r", "ल": "l", "व": "v",
  "श": "sh", "ष": "sh", "स": "s", "ह": "h",
};
const NUKTA = { "क": "q", "ख": "kh", "ग": "gh", "ज": "z", "ड": "r", "ढ": "rh", "फ": "f" };
const SCHWA = "\u0001"; // marks a consonant's built-in "a", which Hindi drops at the end of words

function toRoman(text) {
  if (!text || !/[ऀ-ॿ]/.test(text)) return text;
  const ch = [...text.normalize("NFD")]; // NFD splits क़ into क + ़ so one rule handles nukta
  let out = "";
  for (let i = 0; i < ch.length; i++) {
    const c = ch[i];
    if (CONS[c] !== undefined) {
      let r = CONS[c];
      if (ch[i + 1] === "़") { r = NUKTA[c] || r; i++; }
      const next = ch[i + 1];
      if (next === "्") { i++; out += r; }                         // halant: no vowel
      else if (MATRAS[next] !== undefined) { i++; out += r + MATRAS[next]; }
      else out += r + SCHWA;
    } else if (VOWELS[c] !== undefined) out += VOWELS[c];
    else if (c === "ं" || c === "ँ") out += "n";
    else if (c === "ः") out += "h";
    else if (c >= "०" && c <= "९") out += String(c.charCodeAt(0) - 0x966);
    else if (c === "।") out += ".";
    else if (c !== "़") out += c;
  }
  const end = "(?=$|[^a-z" + SCHWA + "])";
  return out
    .replace(new RegExp("(?<=[a-z" + SCHWA + "]{2})" + SCHWA + end, "g"), "") // kamal, not kamala
    .replace(new RegExp("aa" + end, "g"), "a")                                   // liyaa -> liya
    .replace(new RegExp("ee" + end, "g"), "i")                                   // jee -> ji
    .replaceAll(SCHWA, "a");
}
const show = (text) => (lang === "en" ? toRoman(text || "") : text || "");

// ---------------- small helpers ----------------

const rupees = (n) => "₹" + Number(n).toLocaleString("en-IN");
function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}
function when(iso) {
  return new Date(iso).toLocaleString(lang === "en" ? "en-IN" : "hi-IN",
    { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
}
function status(text) { $("status").textContent = text; }
async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" }, ...options,
    body: options.body ? JSON.stringify(options.body) : undefined,
  });
  if (res.status === 401) { location.href = "/login"; throw new Error("PIN required"); } // shop PIN (auth.py)
  const raw = await res.text();
  let data;
  try { data = JSON.parse(raw); } catch { throw new Error(raw.slice(0, 120) || res.statusText); }
  if (!res.ok) throw new Error(data.detail || res.statusText);
  return data;
}

// ---------------- screens ----------------

function route() {
  const h = location.hash;
  if (h.startsWith("#/c/")) return { view: "customer", name: decodeURIComponent(h.slice(4)) };
  if (h === "#/munim") return { view: "munim" };
  if (h === "#/entries") return { view: "entries" };
  return { view: "home" };
}

async function render() {
  const r = route();
  for (const v of ["home", "entries", "customer", "munim"]) $("view-" + v).hidden = v !== r.view;
  $("gave-got").hidden = r.view !== "customer";
  $("type-form").hidden = r.view !== "munim";
  if (r.view === "home") renderHome();
  if (r.view === "entries") await openEntries();
  if (r.view === "customer") await openCustomer(r.name);
  if (r.view === "munim") $("chat").lastElementChild?.scrollIntoView({ block: "end" });
}
window.addEventListener("hashchange", render);

// ---- 1. home ----
function renderHome() {
  if (!ledger) return;
  $("sum-get").textContent = rupees(ledger.total);
  $("sum-give").textContent = rupees(ledger.advance_total);
  const list = $("customers");
  list.replaceChildren();
  const q = $("search").value.trim().toLowerCase();
  const rows = ledger.customers.filter((c) => !q || c.name.toLowerCase().includes(q));
  if (!rows.length) {
    list.appendChild(el("li", "empty", ledger.customers.length ? T("noMatch") : T("noCustomers")));
    return;
  }
  for (const c of rows) {
    const li = el("li");
    li.onclick = () => { location.hash = "#/c/" + encodeURIComponent(c.name); };
    const who = el("div", "who grow");
    who.append(el("div", "", c.name),
      el("small", "", T("entriesN", c.entry_count) + (c.last_entry ? " · " + when(c.last_entry) : "")));
    const bal = el("div", "bal");
    if (c.balance > 0) bal.append(el("span", "amt-gave", rupees(c.balance)), el("small", "", T("owes")));
    else if (c.balance < 0) bal.append(el("span", "amt-got", rupees(-c.balance)), el("small", "", T("advance")));
    else bal.append(el("span", "", "₹0"), el("small", "", T("settled")));
    li.append(el("div", "avatar", c.name.trim()[0]?.toUpperCase() || "?"), who, bal);
    list.appendChild(li);
  }
}
$("search").oninput = renderHome;

// ---- 1b. all entries: the day-by-day register of every give and take ----
let allEntries = [];
let entriesFilter = "today";

const dayKey = (d) => d.toLocaleDateString("en-CA"); // YYYY-MM-DD in local time

function inPeriod(iso, f) {
  if (f === "all") return true;
  const d = new Date(iso), now = new Date();
  if (f === "today") return dayKey(d) === dayKey(now);
  if (f === "week") return now - d < 7 * 24 * 3600 * 1000;
  return d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth(); // month
}

function dayLabel(iso) {
  const d = new Date(iso), now = new Date();
  const yesterday = new Date(now.getTime() - 24 * 3600 * 1000);
  if (dayKey(d) === dayKey(now)) return T("today");
  if (dayKey(d) === dayKey(yesterday)) return T("yesterday");
  return d.toLocaleDateString(lang === "en" ? "en-IN" : "hi-IN", { weekday: "short", day: "numeric", month: "short" });
}

async function openEntries() {
  allEntries = (await api("/api/entries")).entries; // newest first
  renderEntries();
}

function renderEntries() {
  for (const b of $("filters").children) b.classList.toggle("on", b.dataset.f === entriesFilter);
  const rows = allEntries.filter((e) => inPeriod(e.created_at, entriesFilter));
  const sum = (k) => rows.filter((e) => e.kind === k).reduce((s, e) => s + e.amount, 0);
  $("e-gave").textContent = rupees(sum("credit"));
  $("e-got").textContent = rupees(sum("payment"));

  const list = $("all-entries");
  list.replaceChildren();
  if (!rows.length) { list.appendChild(el("li", "empty", T("noEntriesPeriod"))); return; }
  let lastDay = null;
  for (const e of rows) {
    const day = dayKey(new Date(e.created_at));
    if (day !== lastDay) { list.appendChild(el("li", "dayhead", dayLabel(e.created_at))); lastDay = day; }
    const li = el("li");
    const info = el("div");
    const who = el("div", "who", e.name);
    who.onclick = () => { location.hash = "#/c/" + encodeURIComponent(e.name); };
    info.appendChild(who);
    const time = new Date(e.created_at).toLocaleTimeString(lang === "en" ? "en-IN" : "hi-IN", { hour: "numeric", minute: "2-digit" });
    info.appendChild(el("div", "when", time + " · " + (e.said ? "🎙" : "✍") + (e.items ? " " + show(e.items) : "")));
    li.append(info,
      el("div", "cell" + (e.kind === "credit" ? " gave" : ""), e.kind === "credit" ? rupees(e.amount) : ""),
      el("div", "cell" + (e.kind === "payment" ? " got" : ""), e.kind === "payment" ? rupees(e.amount) : ""));
    list.appendChild(li);
  }
}
for (const b of $("filters").children) {
  b.onclick = () => { entriesFilter = b.dataset.f; renderEntries(); };
}

// ---- 2. one customer ----
async function openCustomer(name) {
  try {
    customer = await api("/api/customers/" + encodeURIComponent(name));
  } catch {
    location.hash = "#/";
    return;
  }
  renderCustomer();
}

function renderCustomer() {
  const c = customer;
  $("c-avatar").textContent = c.name.trim()[0]?.toUpperCase() || "?";
  $("c-name").textContent = c.name;
  $("c-sub").textContent = T("entriesN", c.entries.length);
  const card = $("c-balance");
  card.className = "balance-card" + (c.balance > 0 ? " owes" : c.balance < 0 ? " advance" : "");
  $("c-bal-label").textContent = c.balance > 0 ? T("balOwes", c.name) : c.balance < 0 ? T("balAdvance", c.name) : T("balSettled");
  $("c-bal-amt").textContent = rupees(Math.abs(c.balance));
  const remind = $("c-remind");
  remind.hidden = c.balance <= 0;
  remind.href = "https://wa.me/?text=" + encodeURIComponent(T("reminderMsg", c.name, rupees(c.balance), ledger?.shop || ""));
  $("gave-got").querySelector(".gave").textContent = T("gaveBtn");
  $("gave-got").querySelector(".got").textContent = T("gotBtn");

  const list = $("c-entries");
  list.replaceChildren();
  if (!c.entries.length) { list.appendChild(el("li", "empty", T("noEntries"))); return; }
  // Running balance after each entry (entries arrive newest first).
  let running = c.balance;
  for (const e of c.entries) {
    const li = el("li");
    const info = el("div");
    const top = el("div", "when", when(e.created_at));
    const del = el("button", "del", "✕");
    del.title = "Delete";
    del.onclick = () => deleteEntry(e);
    top.appendChild(del);
    info.appendChild(top);
    if (e.items) info.appendChild(el("div", "note", show(e.items)));
    info.appendChild(el("div", "said", e.said ? `${T("heard")}: “${show(e.said)}”` : T("typed")));
    info.appendChild(el("div", "runbal", T("runBal", rupees(running))));
    const gave = el("div", "cell" + (e.kind === "credit" ? " gave" : ""), e.kind === "credit" ? rupees(e.amount) : "");
    const got = el("div", "cell" + (e.kind === "payment" ? " got" : ""), e.kind === "payment" ? rupees(e.amount) : "");
    li.append(info, gave, got);
    list.appendChild(li);
    running -= e.kind === "credit" ? e.amount : -e.amount;
  }
}

async function deleteEntry(e) {
  if (!confirm(T("deleteQ", rupees(e.amount)))) return;
  const data = await api("/api/entries/" + e.id, { method: "DELETE" });
  ledger = data.ledger;
  await openCustomer(customer.name);
}

// Typed entries: "You gave ₹" (udhaar) / "You got ₹" (payment)
function openEntryDialog(kind) {
  entryKind = kind;
  const dlg = $("entry-dlg");
  dlg.className = kind === "credit" ? "gave" : "got";
  $("entry-title").textContent = kind === "credit" ? T("gaveTitle", customer.name) : T("gotTitle", customer.name);
  $("entry-amount").value = "";
  $("entry-items").value = "";
  $("entry-items").hidden = kind !== "credit"; // items only make sense for udhaar
  $("entry-err").textContent = "";
  dlg.showModal();
  $("entry-amount").focus();
}
$("btn-gave").onclick = () => openEntryDialog("credit");
$("btn-got").onclick = () => openEntryDialog("payment");
$("entry-cancel").onclick = () => $("entry-dlg").close();
$("entry-form").onsubmit = async (ev) => {
  ev.preventDefault();
  try {
    const data = await api("/api/entries", {
      method: "POST",
      body: { customer_name: customer.name, kind: entryKind,
              amount: parseInt($("entry-amount").value, 10), items: $("entry-items").value },
    });
    ledger = data.ledger;
    $("entry-dlg").close();
    await openCustomer(customer.name);
  } catch (err) {
    $("entry-err").textContent = err.message;
  }
};

// New customer
$("add-cust").onclick = () => {
  $("cust-name").value = $("search").value.trim();
  $("cust-err").textContent = "";
  $("cust-dlg").showModal();
  $("cust-name").focus();
};
$("cust-cancel").onclick = () => $("cust-dlg").close();
$("cust-form").onsubmit = async (ev) => {
  ev.preventDefault();
  try {
    const data = await api("/api/customers", { method: "POST", body: { name: $("cust-name").value } });
    ledger = data.ledger;
    $("cust-dlg").close();
    $("search").value = "";
    location.hash = "#/c/" + encodeURIComponent(data.name);
  } catch (err) {
    $("cust-err").textContent = err.message;
  }
};

// ---- 3. Munim ji (voice) ----
function addMsg(text, who, meta) {
  $("hint")?.remove();
  const div = el("div", "msg " + who, text);
  if (meta) div.appendChild(el("small", "", meta));
  $("chat").appendChild(div);
  div.scrollIntoView({ behavior: "smooth", block: "end" });
}

function renderPending(p) {
  if (!p) { $("pending").classList.add("hidden"); return; }
  $("pending-text").textContent =
    `${p.customer_name}${p.new_customer ? ` (${T("newCust")})` : ""}: ${rupees(p.amount)} ` +
    `${p.kind === "credit" ? T("credit") : T("payment")}${p.items ? " — " + show(p.items) : ""}. ` +
    `${T("balAfter")}: ${rupees(p.balance_after)}`;
  $("pending").classList.remove("hidden");
}

function renderReminder(r) {
  if (!r) { $("reminder").classList.add("hidden"); return; }
  $("reminder-text").textContent = r.text;
  $("reminder-link").href = r.whatsapp_url;
  $("reminder").classList.remove("hidden");
}

async function sendTurn(text) {
  text = text.trim();
  if (!text || busy) return;
  if (route().view !== "munim") location.hash = "#/munim";
  busy = true;
  $("mic").classList.add("busy");
  addMsg(show(text), "me");
  status(T("thinking"));
  try {
    const data = await api("/api/turn", {
      method: "POST", body: { session_id: sessionId, text, voice: voiceLang, screen: lang },
    });
    // display = screen language, reply = voice language (they differ for Hindi voice + English text)
    addMsg(show(data.display ?? data.reply), "bot" + (data.error ? " err" : ""),
      data.latency_s ? `${data.latency_s}s · ${data.model} · ${data.tools_used.map((t) => t.tool).join(", ") || "no tools"}` : "");
    renderPending(data.pending);
    renderReminder(data.reminder);
    ledger = data.ledger;
    speak(data.speak ?? data.reply); // names already in Devanagari for the Hindi voice
    status(T("ready"));
  } catch (err) {
    addMsg("Error: " + err.message, "bot err");
    status(T("error"));
  } finally {
    busy = false;
    $("mic").classList.remove("busy");
  }
}

// The ✓/✗ buttons "say" yes/no in the conversation language.
$("yes").onclick = () => sendTurn(STR[voiceLang].yesText);
$("no").onclick = () => sendTurn(STR[voiceLang].noText);
$("type-form").onsubmit = (e) => {
  e.preventDefault();
  const t = $("type-input").value;
  $("type-input").value = "";
  sendTurn(t);
};
$("reset").onclick = async () => {
  await api("/api/reset", { method: "POST", body: { session_id: sessionId } });
  $("chat").replaceChildren(el("p", "hint", T("hint", voiceLang)));
  $("chat").firstChild.id = "hint";
  renderPending(null); renderReminder(null);
  status(T("chatCleared"));
};

// ---------------- language switch ----------------

function applyLanguage() {
  document.documentElement.lang = lang;
  for (const e of document.querySelectorAll("[data-t]")) e.textContent = T(e.dataset.t);
  for (const e of document.querySelectorAll("[data-ph]")) e.placeholder = T(e.dataset.ph);
  for (const e of document.querySelectorAll("[data-title]")) e.title = T(e.dataset.title);
  $("lang").textContent = T("langBtn");
  $("mic-label").textContent = T("holdToTalk");
  if ($("hint")) $("hint").textContent = T("hint", voiceLang);
  if (ledger) $("shop-name").textContent = ledger.shop + " · " + T("khata");
  $("voice-lang-cap").textContent = "🗣 " + T("voiceCap");
  $("voice-lang-name").textContent = T("langName")[voiceLang];
  pickVoice();
}
// Screen text only: the conversation language does not change.
$("lang").onclick = () => {
  lang = lang === "hi" ? "en" : "hi";
  localStorage.setItem("munim_lang", lang);
  $("lang").blur();
  applyLanguage();
  render();
};
// Conversation language: what you speak and what Munim ji speaks back.
$("voice-lang").onclick = () => {
  voiceLang = voiceLang === "hi" ? "en" : "hi";
  localStorage.setItem("munim_voice", voiceLang);
  $("voice-lang").blur(); // so holding the space bar to talk doesn't flip it again
  applyLanguage();
  status(T("voiceNow", T("langName")[voiceLang]) + (voice ? ` · ${T("voice")}: ${voice.name}` : ""));
};

// ---------------- text-to-speech ----------------

let voice = null;
function pickVoice() {
  if (!("speechSynthesis" in window)) return;
  const voices = speechSynthesis.getVoices();
  const want = voiceLang === "en" ? "en-IN" : "hi-IN";
  const base = want.slice(0, 2);
  voice = voices.find((v) => v.lang === want && /google/i.test(v.name)) ||
    voices.find((v) => v.lang === want) ||
    voices.find((v) => v.lang.replace("_", "-") === want) ||
    voices.find((v) => v.lang.startsWith(base)) || null;
  if (!busy) status(`${T("ready")} · ${T("voice")}: ${voice ? voice.name : T("noVoice")}`);
}
if ("speechSynthesis" in window) {
  pickVoice();
  speechSynthesis.onvoiceschanged = pickVoice;
}

// The first 1-2 words of a reply used to be cut off (found in testing). Two causes, two fixes:
// 1. Speakers / Bluetooth headphones sleep when idle and lose the start of the sound while waking.
//    Fix: keep an inaudible audio stream running (browsers only allow this after a tap).
// 2. Chrome can swallow the start of speech that begins right after cancel().
//    Fix: only cancel if something is actually speaking, then wait a moment before speaking.
let audioCtx = null;
function keepAudioAwake() {
  const AC = window.AudioContext || window.webkitAudioContext;
  if (!AC) return;
  if (!audioCtx) {
    audioCtx = new AC();
    const osc = audioCtx.createOscillator();
    const gain = audioCtx.createGain();
    gain.gain.value = 0.001; // far too quiet to hear, but not pure silence, which some devices ignore
    osc.frequency.value = 20;
    osc.connect(gain).connect(audioCtx.destination);
    osc.start();
  }
  if (audioCtx.state === "suspended") audioCtx.resume();
}
document.addEventListener("pointerdown", keepAudioAwake);
document.addEventListener("keydown", keepAudioAwake);

let currentUtterance = null; // keep a reference: Chrome can stop speech whose utterance got garbage-collected
function speak(text) {
  if (!("speechSynthesis" in window)) return;
  keepAudioAwake();
  const wasSpeaking = speechSynthesis.speaking || speechSynthesis.pending;
  if (wasSpeaking) speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(text);
  u.lang = voiceLang === "en" ? "en-IN" : "hi-IN";
  if (voice) u.voice = voice;
  u.rate = 1.05;
  currentUtterance = u;
  setTimeout(() => speechSynthesis.speak(u), wasSpeaking ? 300 : 150);
}

// ---------------- speech-to-text (hold to talk) ----------------

const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
let rec = null;
let heard = "";
let listening = false;

function startListening() {
  if (busy || listening || document.querySelector("dialog[open]")) return;
  if (!SR) { status(T("noSR")); return; }
  if (speechSynthesis.speaking || speechSynthesis.pending) speechSynthesis.cancel(); // shopkeeper can interrupt
  keepAudioAwake();
  heard = "";
  rec = new SR();
  rec.lang = voiceLang === "en" ? "en-IN" : "hi-IN"; // Indian English understands Indian names
  rec.interimResults = true;
  rec.continuous = true;
  rec.onresult = (e) => {
    let text = "";
    for (let i = 0; i < e.results.length; i++) text += e.results[i][0].transcript;
    heard = text;
    $("live").textContent = show(text);
  };
  rec.onerror = (e) => {
    if (e.error === "not-allowed") status(T("micBlocked"));
    else if (e.error !== "aborted" && e.error !== "no-speech") status(T("speechErr") + e.error);
  };
  rec.onend = () => {
    listening = false;
    $("mic").classList.remove("listening");
    $("mic-label").textContent = T("holdToTalk");
    $("live").textContent = "";
    if (heard.trim()) sendTurn(heard);
    else status(T("notHeard"));
  };
  rec.start();
  listening = true;
  $("mic").classList.add("listening");
  $("mic-label").textContent = T("listening");
  status(T("speakNow"));
}

function stopListening() {
  if (rec && listening) rec.stop(); // onend fires after the last result arrives
}

const mic = $("mic");
mic.addEventListener("pointerdown", (e) => { e.preventDefault(); startListening(); });
for (const ev of ["pointerup", "pointerleave", "pointercancel"]) mic.addEventListener(ev, stopListening);
mic.addEventListener("contextmenu", (e) => e.preventDefault());

// Desktop: hold the space bar to talk (unless typing in a box).
const typing = () => document.activeElement?.matches("input, textarea") || document.querySelector("dialog[open]");
document.addEventListener("keydown", (e) => {
  if (e.code === "Space" && !e.repeat && !typing()) { e.preventDefault(); startListening(); }
});
document.addEventListener("keyup", (e) => {
  if (e.code === "Space" && !typing()) stopListening();
});

// ---------------- start ----------------

(async () => {
  applyLanguage();
  ledger = await api("/api/ledger");
  applyLanguage(); // again, now that the shop name is known
  render();
})();
