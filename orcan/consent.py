"""Import confirmed first-party subscription events; discovery never implies permission."""
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from email_validator import validate_email, EmailNotValidError
from .core import db, now, enroll, suppress

def text_field(event,key,limit,optional=False):
    value=event.get(key,"")
    if not isinstance(value,str):
        raise ValueError("Invalid "+key)
    value=value.strip()
    if len(value)>limit or (not optional and not value) or any(x in value for x in "\r\n"):
        raise ValueError("Invalid "+key)
    return value

def apply_event(c,event):
    if not isinstance(event,dict):
        raise ValueError("Invalid consent event")
    event_id=text_field(event,"event_id",150)
    action=event.get("action")
    if action not in ("subscribe","unsubscribe"):
        raise ValueError("Unknown consent event action")
    try:
        email=validate_email(text_field(event,"email",254),check_deliverability=False).normalized.lower()
    except EmailNotValidError as exc:
        raise ValueError("Invalid consent event email") from exc
    # A stable event ID must never be reused for a different event.
    fingerprint=hashlib.sha256(json.dumps(event,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()
    previous=c.execute("SELECT fingerprint,outcome FROM consent_events WHERE event_id=?",(event_id,)).fetchone()
    if previous:
        if previous["fingerprint"]!=fingerprint:
            raise ValueError("Consent event ID reused with different data")
        return "already_processed"
    if action=="unsubscribe":
        c.execute("INSERT OR IGNORE INTO contact_blocks VALUES (?,?)",(email,now()))
        row=c.execute("SELECT token FROM contacts WHERE email=?",(email,)).fetchone()
        if row:
            suppress(c,row["token"])
        outcome="unsubscribed"
    else:
        if event.get("opted_in") is not True:
            raise ValueError("Confirmed marketing permission required")
        name=text_field(event,"name",200)
        source=text_field(event,"source",500)
        evidence=text_field(event,"permission_evidence",1000)
        website=text_field(event,"website",500,optional=True).rstrip("/")
        if website:
            u=urlsplit(website)
            if u.scheme not in ("http","https") or not u.hostname or u.username or u.password:
                raise ValueError("Invalid website")
        blocked=c.execute("SELECT 1 FROM contact_blocks WHERE email=?",(email,)).fetchone()
        existing=c.execute("SELECT suppressed FROM contacts WHERE email=?",(email,)).fetchone()
        if blocked or (existing and existing["suppressed"]):
            outcome="blocked"
        else:
            outcome="enrolled" if enroll(c,name,website,source,email,evidence) else "duplicate"
    c.execute("INSERT INTO consent_events VALUES (?,?,?,?,?)",(event_id,fingerprint,action,outcome,now()))
    return outcome

def sync_file():
    path=os.getenv("ORCAN_CONSENT_FILE","")
    if not path:
        return {}
    with Path(path).open("rb") as f:
        raw=f.read(1_000_001)
    if len(raw)>1_000_000:
        raise ValueError("Consent feed too large")
    rows=json.loads(raw)
    if not isinstance(rows,list) or len(rows)>500:
        raise ValueError("Expected at most 500 consent events")
    results={}
    with db() as c:
        # Atomic batch: malformed records must not result in sending before opt-outs are read.
        c.execute("BEGIN IMMEDIATE")
        for row in rows:
            result=apply_event(c,row)
            results[result]=results.get(result,0)+1
    return results
