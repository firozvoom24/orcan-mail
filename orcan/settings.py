"""Small, shared configuration store. Passwords are encrypted with an external key."""
import os
import re
from urllib.parse import urlsplit
from cryptography.fernet import Fernet, InvalidToken
from .core import db

DEFAULTS={
    "SMTP_HOST":"","SMTP_PORT":"587","SMTP_SECURITY":"starttls",
    "SMTP_USERNAME":"","SMTP_PASSWORD":"","SMTP_FROM":"",
    "IMAP_HOST":"","IMAP_PORT":"993","IMAP_USERNAME":"","IMAP_PASSWORD":"",
    "IMAP_FOLDER":"INBOX","ORCAN_PUBLIC_URL":"","ORCAN_SENDER_FOOTER":"",
    "ORCAN_DAILY_LIMIT":"20","ORCAN_AUTO_REPLY":"false","ORCAN_AI_DRAFTS":"false",
    "OLLAMA_PORT":"11434","OLLAMA_MODEL":"qwen2.5:3b",
    "ORCAN_OSM_ENABLED":"false","ORCAN_OSM_BBOX":"",
    "ORCAN_FOLLOWUP_ENABLED":"false","ORCAN_FOLLOWUP_DAYS":"4",
    "ORCAN_FOLLOWUP_SUBJECT":"","ORCAN_FOLLOWUP_BODY":"",
    "ORCAN_SEARCH_ENABLED":"false","ORCAN_SEARCH_QUERIES":"",
    "ORCAN_AI_FAQ_MATCH":"false"
}
SECRET_KEYS={"SMTP_PASSWORD","IMAP_PASSWORD"}

def cipher():
    key=os.getenv("ORCAN_SETTINGS_KEY","").strip()
    if not key:
        raise ValueError("Set ORCAN_SETTINGS_KEY before saving passwords")
    try:
        return Fernet(key.encode())
    except (ValueError,TypeError) as exc:
        raise ValueError("Invalid ORCAN_SETTINGS_KEY") from exc

def snapshot(c=None,include_secrets=False):
    if c is None:
        with db() as conn:
            return snapshot(conn,include_secrets)
    values={k:os.getenv(k,v) for k,v in DEFAULTS.items()}
    stored=dict(c.execute("SELECT key,value FROM settings").fetchall())
    for key,value in stored.items():
        if key not in DEFAULTS:
            continue
        if key in SECRET_KEYS:
            if include_secrets:
                try:
                    values[key]=cipher().decrypt(value.encode()).decode()
                except (InvalidToken,ValueError) as exc:
                    raise ValueError("Cannot decrypt saved mailbox password") from exc
            else:
                values[key]="configured"
        else:
            values[key]=value
    if not include_secrets:
        for key in SECRET_KEYS:
            values[key]=bool(values[key])
    return values

def value(key,c=None):
    return snapshot(c)[key]

def bbox(raw):
    if not raw.strip():
        return None
    try:
        s,w,n,e=map(float,raw.split(","))
    except (ValueError,TypeError) as exc:
        raise ValueError("Enter south,west,north,east coordinates") from exc
    if not (-90<=s<n<=90 and -180<=w<e<=180 and n-s<=0.3 and e-w<=0.3):
        raise ValueError("Use a valid local area up to 0.3 degrees per side")
    return s,w,n,e

def validate(key,v):
    if not isinstance(v,str) or len(v)>3000:
        raise ValueError("Invalid setting value")
    if key not in SECRET_KEYS and key not in ("ORCAN_SENDER_FOOTER","ORCAN_FOLLOWUP_BODY","ORCAN_SEARCH_QUERIES"):
        v=v.strip()
        if "\r" in v or "\n" in v:
            raise ValueError("Setting must be a single line")
    if key in ("SMTP_HOST","IMAP_HOST") and v and not re.fullmatch(r"[A-Za-z0-9.-]{1,253}",v):
        raise ValueError("Enter a hostname without protocol or path")
    if key in ("SMTP_PORT","IMAP_PORT","OLLAMA_PORT","ORCAN_DAILY_LIMIT","ORCAN_FOLLOWUP_DAYS"):
        try:
            n=int(v)
        except ValueError as exc:
            raise ValueError("Enter a valid integer") from exc
        if key=="ORCAN_DAILY_LIMIT":
            if not 0<=n<=1000:
                raise ValueError("Daily limit must be 0 to 1000")
        elif key=="ORCAN_FOLLOWUP_DAYS":
            if not 3<=n<=30:
                raise ValueError("Follow-up delay must be 3 to 30 days")
        elif not 1<=n<=65535:
            raise ValueError("Invalid port")
        v=str(n)
    if key=="SMTP_SECURITY" and v not in ("ssl","starttls"):
        raise ValueError("SMTP requires TLS")
    if key in ("ORCAN_AUTO_REPLY","ORCAN_AI_DRAFTS","ORCAN_OSM_ENABLED","ORCAN_FOLLOWUP_ENABLED","ORCAN_SEARCH_ENABLED","ORCAN_AI_FAQ_MATCH") and v not in ("true","false"):
        raise ValueError("Use true or false")
    if key=="ORCAN_SEARCH_QUERIES":
        lines=[q.strip() for q in v.splitlines() if q.strip()]
        if len(lines)>20 or any(len(q)>200 for q in lines):
            raise ValueError("Use up to 20 search phrases of at most 200 characters")
        v="\n".join(lines)
    if key=="ORCAN_FOLLOWUP_SUBJECT" and len(v)>200:
        raise ValueError("Follow-up subject must be at most 200 characters")
    if key=="ORCAN_PUBLIC_URL" and v:
        u=urlsplit(v)
        if u.scheme!="https" or not u.hostname or u.username or u.password or u.query or u.fragment or u.path not in ("","/"):
            raise ValueError("Public URL must be an HTTPS origin")
    if key=="ORCAN_OSM_BBOX":
        bbox(v)
    if key=="SMTP_FROM" and v:
        from email_validator import validate_email, EmailNotValidError
        try:
            v=validate_email(v,check_deliverability=False).normalized
        except EmailNotValidError as exc:
            raise ValueError("Enter a valid sender email") from exc
    if key=="OLLAMA_MODEL" and not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,150}",v):
        raise ValueError("Invalid local model name")
    return v

def revision(c=None):
    if c is None:
        with db() as conn:
            return revision(conn)
    row=c.execute("SELECT value FROM agent_state WHERE key='settings_revision'").fetchone()
    return int(row[0]) if row else 0

def current_revision(c,cfg):
    # Direct transport unit tests may omit the revision. Production transport always sets it.
    return "settings_revision" not in cfg or revision(c)==cfg["settings_revision"]

def save(c,changes):
    if set(changes)-set(DEFAULTS):
        raise ValueError("Unknown setting")
    if not changes:
        return
    prepared={}
    for key,val in changes.items():
        v=validate(key,val)
        if key in SECRET_KEYS:
            if not v:  # blank preserves existing password
                continue
            v=cipher().encrypt(v.encode()).decode()
        prepared[key]=v
    current=snapshot(c)
    current.update({k:v for k,v in prepared.items() if k not in SECRET_KEYS})
    if current["ORCAN_OSM_ENABLED"]=="true":
        if not bbox(current["ORCAN_OSM_BBOX"]) and not os.getenv("ORCAN_OSM_FILE"):
            raise ValueError("Set a discovery area or configure a local OSM extract")
        if not (os.getenv("ORCAN_OSM_ENDPOINT") or os.getenv("ORCAN_OSM_FILE")):
            raise ValueError("Configure an authorized OSM provider or extract in .env")
    if current["ORCAN_SEARCH_ENABLED"]=="true" and (not os.getenv("ORCAN_SEARCH_ENDPOINT") or not current["ORCAN_SEARCH_QUERIES"].strip()):
        raise ValueError("Configure authorized search endpoint and search phrases")
    if current["ORCAN_FOLLOWUP_ENABLED"]=="true" and not all(current[k].strip() for k in ("ORCAN_FOLLOWUP_SUBJECT","ORCAN_FOLLOWUP_BODY")):
        raise ValueError("Save an approved follow-up subject and body")
    if current["ORCAN_FOLLOWUP_ENABLED"]=="false":
        c.execute("UPDATE followups SET status='cancelled',error='disabled' WHERE status='queued'")
    for key,val in prepared.items():
        c.execute("INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(key,val))
    # Any configuration change pauses sending until the operator verifies and resumes.
    c.execute("UPDATE automation SET paused=1,last_inbox_check=NULL,inbox_error=NULL WHERE id=1")
    c.execute("INSERT INTO agent_state VALUES ('settings_revision','1') ON CONFLICT(key) DO UPDATE SET value=CAST(CAST(value AS INTEGER)+1 AS TEXT)")

def delivery_ready(values):
    required=("SMTP_HOST","SMTP_USERNAME","SMTP_PASSWORD","SMTP_FROM","IMAP_HOST",
              "IMAP_USERNAME","IMAP_PASSWORD","ORCAN_PUBLIC_URL","ORCAN_SENDER_FOOTER")
    return all(values.get(k) for k in required) and urlsplit(values["ORCAN_PUBLIC_URL"]).scheme=="https"
