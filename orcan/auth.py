"""Revocable admin sessions; credentials are never stored in the browser."""
import os, hmac, hashlib, secrets, time
from .core import db
COOKIE="orcan_session"
TTL=28800

def password_valid(username,password):
    return hmac.compare_digest(username.encode(),b"admin") and hmac.compare_digest(password.encode(),os.environ["ORCAN_ADMIN_PASSWORD"].encode())

def token_hash(token):
    return hmac.new(os.environ["ORCAN_ADMIN_PASSWORD"].encode(),token.encode(),hashlib.sha256).hexdigest()

def valid_session(token):
    if not token or len(token)!=43:
        return False
    with db() as c:
        return bool(c.execute("SELECT 1 FROM web_sessions WHERE token_hash=? AND expires_at>?",(token_hash(token),int(time.time()))).fetchone())

def login(username,password,host):
    now=int(time.time())
    key=hashlib.sha256(host.encode()).hexdigest()
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute("DELETE FROM login_attempts WHERE window_start<=?",(now-300,))
        row=c.execute("SELECT failures FROM login_attempts WHERE client_key=?",(key,)).fetchone()
        if row and row[0]>=8:
            return "limited",None
        if not password_valid(username,password):
            c.execute("INSERT INTO login_attempts VALUES (?,1,?) ON CONFLICT(client_key) DO UPDATE SET failures=failures+1",(key,now))
            return "invalid",None
        c.execute("DELETE FROM login_attempts WHERE client_key=?",(key,))
        c.execute("DELETE FROM web_sessions WHERE expires_at<=?",(now,))
        token=secrets.token_urlsafe(32)
        c.execute("INSERT INTO web_sessions VALUES (?,?)",(token_hash(token),now+TTL))
        return "ok",token

def logout(token):
    if token and len(token)==43:
        with db() as c:
            c.execute("DELETE FROM web_sessions WHERE token_hash=?",(token_hash(token),))
