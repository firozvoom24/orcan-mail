import os
import sqlite3
import secrets
import hashlib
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
        CREATE TABLE IF NOT EXISTS template_design (id INTEGER PRIMARY KEY CHECK(id=1),style TEXT NOT NULL DEFAULT 'plain');
        INSERT OR IGNORE INTO template_design(id) VALUES (1);
        CREATE TABLE IF NOT EXISTS web_sessions (token_hash TEXT PRIMARY KEY,expires_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS login_attempts (client_key TEXT PRIMARY KEY,failures INTEGER NOT NULL,window_start INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS outbox (
            id INTEGER PRIMARY KEY, contact_id INTEGER NOT NULL UNIQUE REFERENCES contacts(id),
            status TEXT NOT NULL DEFAULT 'queued'
                CHECK(status IN ('queued','sending','accepted','review','cancelled','bounced')),
            attempted_at TEXT, message_id TEXT, error TEXT, created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS automation (
            id INTEGER PRIMARY KEY CHECK(id=1),
            paused INTEGER NOT NULL DEFAULT 1,
            knowledge TEXT NOT NULL DEFAULT '',
            faqs TEXT NOT NULL DEFAULT '[]',
            last_inbox_check TEXT,
            inbox_error TEXT
        );
        INSERT OR IGNORE INTO automation(id) VALUES (1);
        CREATE TABLE IF NOT EXISTS followups (
            id INTEGER PRIMARY KEY,
            contact_id INTEGER NOT NULL UNIQUE REFERENCES contacts(id),
            parent_id INTEGER NOT NULL REFERENCES outbox(id),
            due_at TEXT NOT NULL, subject TEXT NOT NULL, body TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued'
                CHECK(status IN ('queued','sending','accepted','review','cancelled','bounced')),
            attempted_at TEXT, message_id TEXT, error TEXT, created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_followups_due ON followups(status,due_at);
        CREATE TABLE IF NOT EXISTS consent_events (
            event_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL,
            action TEXT NOT NULL, outcome TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS contact_blocks (
            email TEXT PRIMARY KEY COLLATE NOCASE, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS agent_state (
            key TEXT PRIMARY KEY, value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS operations_log (
            id INTEGER PRIMARY KEY, action TEXT NOT NULL, target TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_operations_created ON operations_log(created_at);
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY, value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS discovery_runs (
            id INTEGER PRIMARY KEY, source TEXT NOT NULL,
            status TEXT NOT NULL, added INTEGER NOT NULL DEFAULT 0,
            error TEXT, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS inbox_cursor (
            mailbox TEXT PRIMARY KEY, validity TEXT NOT NULL, last_uid INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS inbox (
            id INTEGER PRIMARY KEY,
            mailbox TEXT NOT NULL, validity TEXT NOT NULL, uid INTEGER NOT NULL,
            message_id TEXT NOT NULL, sender TEXT NOT NULL, subject TEXT NOT NULL,
            body TEXT NOT NULL, contact_id INTEGER REFERENCES contacts(id),
            status TEXT NOT NULL CHECK(status IN ('new','draft','queued','sending','accepted','review','ignored','cancelled')),
            reply TEXT, attempted_at TEXT, outgoing_id TEXT, error TEXT, created_at TEXT NOT NULL,
            UNIQUE(mailbox, validity, uid), UNIQUE(sender,message_id)
        );
        CREATE INDEX IF NOT EXISTS idx_inbox_sender ON inbox(sender COLLATE NOCASE);
        CREATE INDEX IF NOT EXISTS idx_outbox_status ON outbox(status,id);
        CREATE INDEX IF NOT EXISTS idx_inbox_status ON inbox(status,id);
        CREATE INDEX IF NOT EXISTS idx_outbox_attempt ON outbox(attempted_at);
        CREATE INDEX IF NOT EXISTS idx_inbox_attempt ON inbox(attempted_at);
        CREATE INDEX IF NOT EXISTS idx_followups_attempt ON followups(attempted_at);
        """)
        c.execute("INSERT OR IGNORE INTO templates VALUES (1, '', '', ?)", (now(),))

def save_business(c, name, website, source):
    # Offline businesses have no URL. Internal keys are not displayed as websites.
    if not website:
        identity = (name.casefold().strip() + "|" + source.casefold().strip()).encode()
        website = "urn:orcan:business:" + hashlib.sha256(identity).hexdigest()
    c.execute("INSERT OR IGNORE INTO businesses(name,website,source,created_at) VALUES (?,?,?,?)",
              (name, website, source, now()))
    return c.execute("SELECT id FROM businesses WHERE website=?", (website,)).fetchone()[0]

def enroll(c, name, website, source, email, evidence):
    if not evidence.strip():
        raise ValueError("Permission evidence required")
    email = email.strip().lower()
    if c.execute("SELECT 1 FROM contact_blocks WHERE email=?", (email,)).fetchone():
        return False
    business_id = save_business(c, name, website, source)
    cursor = c.execute("""INSERT OR IGNORE INTO contacts
        (business_id,email,permission_evidence,permission_at,token,created_at)
        VALUES (?,?,?,?,?,?)""", (business_id,email,evidence,now(),secrets.token_urlsafe(32),now()))
    if cursor.rowcount != 1:
        return False
    c.execute("INSERT INTO outbox(contact_id,created_at) VALUES (?,?)",
              (cursor.lastrowid,now()))
    return True

def suppress(c, token):
    c.execute("INSERT OR IGNORE INTO contact_blocks(email,created_at) SELECT email,? FROM contacts WHERE token=?", (now(),token))
    c.execute("UPDATE contacts SET suppressed=1 WHERE token=?", (token,))
    c.execute("""UPDATE outbox SET status='cancelled' WHERE status='queued'
        AND contact_id IN (SELECT id FROM contacts WHERE token=?)""", (token,))
    c.execute("""UPDATE inbox SET status='cancelled' WHERE status IN ('new','draft','queued')
        AND contact_id IN (SELECT id FROM contacts WHERE token=?)""", (token,))
    c.execute("""UPDATE followups SET status='cancelled',error='suppressed' WHERE status='queued'
        AND contact_id IN (SELECT id FROM contacts WHERE token=?)""", (token,))

def sending_paused(c):
    return bool(c.execute("SELECT paused FROM automation WHERE id=1").fetchone()[0])

def attempts_today(c):
    return sum(c.execute("SELECT COUNT(*) FROM "+table+" WHERE attempted_at>=?",
                         (now()[:10],)).fetchone()[0] for table in ("outbox","inbox","followups"))

def claim(c, daily_limit):
    # Commit reservation BEFORE SMTP. No blind retry after an ambiguous failure.
    c.execute("BEGIN IMMEDIATE")
    if sending_paused(c) or attempts_today(c) >= daily_limit:
        return None
    template = c.execute("SELECT t.subject,t.body,d.style FROM templates t JOIN template_design d ON d.id=t.id WHERE t.id=1").fetchone()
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
    website = business["website"]
    if website.startswith("urn:orcan:business:"):
        website = ""
    return text.replace("{{business_name}}", business["name"]).replace("{{website}}", website)
