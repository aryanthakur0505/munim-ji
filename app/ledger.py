"""The udhaar khata (credit ledger), stored in a single SQLite file.

Two tables:
  customers(id, name)                      - one row per customer, name is unique (case-insensitive)
  entries(id, customer_id, kind, amount, items, said, created_at)
      kind = 'credit'  -> customer took goods on udhaar (balance goes UP)
      kind = 'payment' -> customer paid back            (balance goes DOWN)

Balance of a customer = sum(credit) - sum(payment). We never store the balance;
we always compute it, so it can never drift out of sync with the entries.
"""

import difflib
import os
import sqlite3
from datetime import datetime
from pathlib import Path


def default_db_path() -> Path:
    """Where the khata file lives, in this order:
    1. KIRANA_DB_PATH, if set;
    2. on a Railway volume (Railway sets RAILWAY_VOLUME_MOUNT_PATH), so entries survive restarts;
    3. kirana.db in the project folder (laptop)."""
    custom = os.getenv("KIRANA_DB_PATH", "").strip()
    volume = os.getenv("RAILWAY_VOLUME_MOUNT_PATH", "").strip()
    if custom:
        path = Path(custom)
    elif volume:
        path = Path(volume) / "kirana.db"
    else:
        path = Path(__file__).resolve().parent.parent / "kirana.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


DB_PATH = default_db_path()


def connect(db_path: Path | str = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS customers (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL UNIQUE COLLATE NOCASE
        );
        CREATE TABLE IF NOT EXISTS entries (
            id INTEGER PRIMARY KEY,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            kind TEXT NOT NULL CHECK (kind IN ('credit', 'payment')),
            amount INTEGER NOT NULL CHECK (amount > 0),
            items TEXT NOT NULL DEFAULT '',
            said TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        """
    )
    return conn


class Ledger:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    # ---------- customers ----------

    def all_names(self) -> list[str]:
        return [r["name"] for r in self.conn.execute("SELECT name FROM customers ORDER BY name")]

    def get_customer(self, name: str):
        return self.conn.execute(
            "SELECT * FROM customers WHERE name = ? COLLATE NOCASE", (name.strip(),)
        ).fetchone()

    def find_similar(self, query: str, limit: int = 5) -> list[str]:
        """Names that look like `query`: substring matches first, then fuzzy matches.

        "sharma" should find "Sharma ji" and "Sharma aunty", and a mis-heard
        "Verma ji" should still suggest "Sharma ji"/"Varma ji" so the agent can ask.
        """
        q = query.strip().lower()
        names = self.all_names()
        if not q:
            return names[:limit]
        q_words = [w for w in q.split() if w not in ("ji", "bhai", "bhaiya", "aunty", "uncle")] or [q]
        substring = [n for n in names if any(w in n.lower() for w in q_words)]
        fuzzy = difflib.get_close_matches(q, [n.lower() for n in names], n=limit, cutoff=0.6)
        fuzzy_names = [n for n in names if n.lower() in fuzzy]
        out: list[str] = []
        for n in substring + fuzzy_names:
            if n not in out:
                out.append(n)
        return out[:limit]

    def find_containing(self, query: str) -> list[str]:
        """Saved names that contain every word the shopkeeper said ("sharma" -> "Sharma ji", "Sharma aunty").
        Strict on purpose (no fuzzy matching): used to resolve a name without asking."""
        words = query.strip().lower().split()
        if not words:
            return []
        return [n for n in self.all_names() if all(w in n.lower().split() for w in words)]

    def add_customer(self, name: str) -> int:
        cur = self.conn.execute("INSERT INTO customers(name) VALUES (?)", (name.strip(),))
        self.conn.commit()
        return cur.lastrowid

    # ---------- entries ----------

    def add_entry(self, customer_name: str, kind: str, amount: int, items: str = "", said: str = "") -> int:
        cust = self.get_customer(customer_name)
        customer_id = cust["id"] if cust else self.add_customer(customer_name)
        cur = self.conn.execute(
            "INSERT INTO entries(customer_id, kind, amount, items, said, created_at) VALUES (?,?,?,?,?,?)",
            (customer_id, kind, int(amount), items, said, datetime.now().isoformat(timespec="seconds")),
        )
        self.conn.commit()
        return cur.lastrowid

    def delete_entry(self, entry_id: int) -> None:
        self.conn.execute("DELETE FROM entries WHERE id = ?", (entry_id,))
        self.conn.commit()

    def delete_customer_if_empty(self, customer_name: str) -> None:
        self.conn.execute(
            "DELETE FROM customers WHERE name = ? COLLATE NOCASE "
            "AND NOT EXISTS (SELECT 1 FROM entries e WHERE e.customer_id = customers.id)",
            (customer_name.strip(),),
        )
        self.conn.commit()

    def balance(self, customer_name: str) -> int:
        row = self.conn.execute(
            """
            SELECT COALESCE(SUM(CASE WHEN e.kind='credit' THEN e.amount ELSE -e.amount END), 0) AS bal
            FROM customers c LEFT JOIN entries e ON e.customer_id = c.id
            WHERE c.name = ? COLLATE NOCASE
            """,
            (customer_name.strip(),),
        ).fetchone()
        return int(row["bal"])

    def history(self, customer_name: str, limit: int = 5) -> list[dict]:
        rows = self.conn.execute(
            """
            SELECT e.id, e.kind, e.amount, e.items, e.created_at
            FROM entries e JOIN customers c ON c.id = e.customer_id
            WHERE c.name = ? COLLATE NOCASE
            ORDER BY e.id DESC LIMIT ?
            """,
            (customer_name.strip(), limit),
        ).fetchall()
        return [dict(r) for r in rows]

    def dues(self) -> list[dict]:
        """Everyone who owes money, biggest first."""
        rows = self.conn.execute(
            """
            SELECT c.name,
                   COALESCE(SUM(CASE WHEN e.kind='credit' THEN e.amount ELSE -e.amount END), 0) AS balance,
                   MAX(e.created_at) AS last_entry
            FROM customers c LEFT JOIN entries e ON e.customer_id = c.id
            GROUP BY c.id
            HAVING balance > 0
            ORDER BY balance DESC
            """
        ).fetchall()
        return [dict(r) for r in rows]

    def customers_summary(self) -> list[dict]:
        """Every customer (including settled ones) with balance and entry count, biggest balance first."""
        rows = self.conn.execute(
            """
            SELECT c.name,
                   COALESCE(SUM(CASE WHEN e.kind='credit' THEN e.amount ELSE -e.amount END), 0) AS balance,
                   COUNT(e.id) AS entry_count,
                   MAX(e.created_at) AS last_entry
            FROM customers c LEFT JOIN entries e ON e.customer_id = c.id
            GROUP BY c.id
            ORDER BY balance DESC, c.name
            """
        ).fetchall()
        return [dict(r) for r in rows]

    def all_entries(self) -> list[dict]:
        """Every entry ever saved, newest first."""
        rows = self.conn.execute(
            """
            SELECT e.id, c.name, e.kind, e.amount, e.items, e.said, e.created_at
            FROM entries e JOIN customers c ON c.id = e.customer_id
            ORDER BY e.id DESC
            """
        ).fetchall()
        return [dict(r) for r in rows]

    def recent(self, limit: int = 15) -> list[dict]:
        rows = self.conn.execute(
            """
            SELECT e.id, c.name, e.kind, e.amount, e.items, e.said, e.created_at
            FROM entries e JOIN customers c ON c.id = e.customer_id
            ORDER BY e.id DESC LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]


DEMO_ENTRIES = [  # (customer, kind, amount, items): the customers from the demo video
    ("Sharma ji", "credit", 500, "पाँच किलो आटा, तेल"),
    ("Sharma ji", "payment", 180, ""),
    ("Raju bhaiya", "credit", 150, "दूध, ब्रेड"),
    ("Sharma aunty", "credit", 120, "चीनी"),
    ("Sharma aunty", "payment", 30, ""),
]


def seed_demo(ledger: "Ledger") -> bool:
    """Fill an EMPTY khata with demo customers (used on free hosting, where the file is wiped).
    Never touches a khata that already has customers. Returns True if it added anything."""
    if ledger.all_names():
        return False
    for name, kind, amount, items in DEMO_ENTRIES:
        if not ledger.get_customer(name):
            ledger.add_customer(name)
        ledger.add_entry(name, kind, amount, items, said="")
    return True
