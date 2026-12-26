import os
import sqlite3
import secrets
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

@contextmanager
def db():
    path = Path(os.getenv("ORCAN_DB", "./data/orcan.sqlite3"))
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=15000")
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()

def init():
    with db() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript("""
        CREATE TABLE IF NOT EXISTS businesses (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL,
            website TEXT NOT NULL UNIQUE, source TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS contacts (
            id INTEGER PRIMARY KEY, business_id INTEGER NOT NULL REFERENCES businesses(id),
            email TEXT NOT NULL UNIQUE COLLATE NOCASE,
            permission_evidence TEXT NOT NULL, permission_at TEXT NOT NULL,
            token TEXT NOT NULL UNIQUE, suppressed INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS templates (
            id INTEGER PRIMARY KEY CHECK(id=1),
            subject TEXT NOT NULL, body TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS outbox (
            id INTEGER PRIMARY KEY, contact_id INTEGER NOT NULL UNIQUE REFERENCES contacts(id),
            status TEXT NOT NULL DEFAULT 'queued'
                CHECK(status IN ('queued','sending','accepted','review','cancelled','bounced')),
            attempted_at TEXT, message_id TEXT, error TEXT, created_at TEXT NOT NULL
        );
        """)
        c.execute("INSERT OR IGNORE INTO templates VALUES (1, '', '', ?)", (now(),))

def save_business(c, name, website, source):
    c.execute("INSERT OR IGNORE INTO businesses(name,website,source,created_at) VALUES (?,?,?,?)",
              (name, website, source, now()))
    return c.execute("SELECT id FROM businesses WHERE website=?", (website,)).fetchone()[0]

def enroll(c, name, website, source, email, evidence):
    if not evidence.strip():
        raise ValueError("Permission evidence required")
    business_id = save_business(c, name, website, source)
    email = email.strip().lower()
    cursor = c.execute("""INSERT OR IGNORE INTO contacts
        (business_id,email,permission_evidence,permission_at,token,created_at)
        VALUES (?,?,?,?,?,?)""", (business_id,email,evidence,now(),secrets.token_urlsafe(32),now()))
    if cursor.rowcount != 1:
        return False
    c.execute("INSERT INTO outbox(contact_id,created_at) VALUES (?,?)",
              (cursor.lastrowid,now()))
    return True

def suppress(c, token):
    c.execute("UPDATE contacts SET suppressed=1 WHERE token=?", (token,))
    c.execute("""UPDATE outbox SET status='cancelled' WHERE status='queued'
        AND contact_id IN (SELECT id FROM contacts WHERE token=?)""", (token,))

def claim(c, daily_limit):
    # Commit reservation BEFORE SMTP. No blind retry after an ambiguous failure.
    c.execute("BEGIN IMMEDIATE")
    attempted = c.execute("SELECT COUNT(*) FROM outbox WHERE attempted_at>=?",
                          (now()[:10],)).fetchone()[0]
    if attempted >= daily_limit:
        return None
    template = c.execute("SELECT subject,body FROM templates WHERE id=1").fetchone()
    if not template["subject"].strip() or not template["body"].strip():
        return None
    row = c.execute("""SELECT o.id,ct.email,ct.token,b.name,b.website
        FROM outbox o JOIN contacts ct ON ct.id=o.contact_id
        JOIN businesses b ON b.id=ct.business_id
        WHERE o.status='queued' AND ct.suppressed=0 AND ct.permission_evidence<>''
        ORDER BY o.id LIMIT 1""").fetchone()
    if row is None:
        return None
    c.execute("UPDATE outbox SET status='sending',attempted_at=? WHERE id=?", (now(),row["id"]))
    return dict(row) | dict(template)

def render(text, business):
    return text.replace("{{business_name}}", business["name"]).replace("{{website}}", business["website"])
