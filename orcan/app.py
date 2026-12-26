import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit
from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, EmailStr, Field, field_validator
from .core import db, init, enroll, suppress, now

@asynccontextmanager
async def lifespan(app):
    if len(os.getenv("ORCAN_ADMIN_PASSWORD", "")) < 16:
        raise RuntimeError("Set ORCAN_ADMIN_PASSWORD to at least 16 characters")
    init()
    yield

app = FastAPI(title="Orcan Mail", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
basic = HTTPBasic()

def admin(credentials: HTTPBasicCredentials = Depends(basic)):
    if not (secrets.compare_digest(credentials.username.encode(), b"admin") and
            secrets.compare_digest(credentials.password.encode(), os.environ["ORCAN_ADMIN_PASSWORD"].encode())):
        raise HTTPException(401, "Invalid credentials", headers={"WWW-Authenticate":"Basic"})

def write_guard(request: Request, _: None = Depends(admin)):
    # Browser cross-origin forms cannot supply this header.
    if request.headers.get("X-Orcan-Request") != "1":
        raise HTTPException(403, "Request header required")

class Contact(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    website: str = Field(min_length=1, max_length=500)
    source: str = Field(min_length=1, max_length=500)
    email: EmailStr
    permission_evidence: str = Field(min_length=1, max_length=1000)
    opted_in: bool
    @field_validator("website")
    @classmethod
    def website_valid(cls, v):
        u = urlsplit(v.strip())
        if u.scheme not in ("http","https") or not u.hostname or u.username or u.password:
            raise ValueError("Use a valid business website URL")
        return v.strip().rstrip("/")
    @field_validator("name","source","permission_evidence")
    @classmethod
    def nonblank(cls, v):
        if not v.strip() or any(x in v for x in ("\r","\n")):
            raise ValueError("Use non-empty single-line text")
        return v.strip()

class Template(BaseModel):
    subject: str = Field(min_length=1,max_length=200)
    body: str = Field(min_length=1,max_length=10000)
    @field_validator("subject")
    @classmethod
    def subject_valid(cls,v):
        if not v.strip() or "\n" in v or "\r" in v:
            raise ValueError("Invalid subject")
        return v

@app.get("/",response_class=HTMLResponse,dependencies=[Depends(admin)])
def home():
    return Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8")

@app.get("/health")
def health():
    return {"status":"ok"}

@app.get("/api/dashboard",dependencies=[Depends(admin)])
def dashboard():
    with db() as c:
        counts = {k:c.execute("SELECT COUNT(*) FROM "+k).fetchone()[0] for k in ("businesses","contacts")}
        statuses = dict(c.execute("SELECT status,COUNT(*) FROM outbox GROUP BY status").fetchall())
        counts["suppressed"] = c.execute("SELECT COUNT(*) FROM contacts WHERE suppressed=1").fetchone()[0]
        return {"counts":counts,"statuses":statuses,
                "sending_enabled":os.getenv("ORCAN_SEND_ENABLED","false").lower()=="true",
                "businesses":[dict(x) for x in c.execute("SELECT name,website,source FROM businesses ORDER BY id DESC LIMIT 100")],
                "activity":[dict(x) for x in c.execute("""SELECT b.name,ct.email,o.status,o.attempted_at
                    FROM outbox o JOIN contacts ct ON ct.id=o.contact_id JOIN businesses b ON b.id=ct.business_id
                    ORDER BY o.id DESC LIMIT 100""")],
                "template":dict(c.execute("SELECT subject,body FROM templates WHERE id=1").fetchone())}

@app.post("/api/contacts",dependencies=[Depends(write_guard)])
def add_contact(contact: Contact):
    if not contact.opted_in:
        raise HTTPException(422,"Confirmed marketing permission is required")
    with db() as c:
        added=enroll(c,contact.name,contact.website,contact.source,str(contact.email),contact.permission_evidence)
    return {"added":added}

@app.put("/api/template",dependencies=[Depends(write_guard)])
def update_template(template: Template):
    with db() as c:
        c.execute("UPDATE templates SET subject=?,body=?,updated_at=? WHERE id=1",
                  (template.subject,template.body,now()))
    return {"saved":True}

@app.get("/unsubscribe/{token}",response_class=HTMLResponse)
def unsubscribe_page(token: str):
    if len(token)!=43 or not all(ch.isalnum() or ch in "-_" for ch in token):
        raise HTTPException(404)
    return '<h1>Orcan Mail</h1><p>Stop receiving marketing emails.</p><form method="post"><button>Unsubscribe</button></form>'

@app.post("/unsubscribe/{token}",response_class=HTMLResponse)
def unsubscribe(token: str):
    with db() as c:
        suppress(c,token)
    return "<h1>Unsubscribed</h1><p>No further marketing emails will be sent to this address.</p>"
