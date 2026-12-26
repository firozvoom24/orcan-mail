import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit
from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, EmailStr, Field, field_validator
from .core import db, init, enroll, suppress, now
from .inbox import approve_draft
from .settings import snapshot, save, delivery_ready
from .connections import check
from .consent import apply_event
from .state import get_state, daily_activity
from .operations import QUEUES, queue_page, cancel_pending, contacts_page, suppress_contact, recent_operations, record
from .auth import COOKIE, TTL, valid_session, password_valid, login, logout
from .design import DESIGNS, LOGO
import json

@asynccontextmanager
async def lifespan(app):
    if len(os.getenv("ORCAN_ADMIN_PASSWORD", "")) < 16:
        raise RuntimeError("Set ORCAN_ADMIN_PASSWORD to at least 16 characters")
    init()
    yield

app = FastAPI(title="Orcan Mail", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
basic = HTTPBasic(auto_error=False)

@app.middleware("http")
async def response_security(request: Request, call_next):
    request.state.csp_nonce=secrets.token_urlsafe(24)
    response=await call_next(request)
    response.headers["Cache-Control"]="no-store"
    response.headers["X-Content-Type-Options"]="nosniff"
    response.headers["X-Frame-Options"]="DENY"
    response.headers["Referrer-Policy"]="no-referrer"
    response.headers["Content-Security-Policy"]=(
        "default-src 'none'; script-src 'nonce-"+request.state.csp_nonce+"'; "
        "style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; "
        "form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
    )
    return response

def authenticated(request,credentials):
    return valid_session(request.cookies.get(COOKIE)) or bool(credentials and password_valid(credentials.username,credentials.password))

def admin(request: Request,credentials: HTTPBasicCredentials | None=Depends(basic)):
    if not authenticated(request,credentials):
        raise HTTPException(401,"Sign in required")

def write_guard(request: Request, _: None = Depends(admin)):
    # Browser cross-origin forms cannot supply this header.
    if request.headers.get("X-Orcan-Request") != "1":
        raise HTTPException(403, "Request header required")

class Contact(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    website: str = Field(default="", max_length=500)
    source: str = Field(min_length=1, max_length=500)
    email: EmailStr
    permission_evidence: str = Field(min_length=1, max_length=1000)
    opted_in: bool
    @field_validator("website")
    @classmethod
    def website_valid(cls, v):
        if not v.strip():
            return ""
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
    style: str = "plain"
    @field_validator("style")
    @classmethod
    def style_valid(cls,v):
        if v!="plain" and v not in DESIGNS:
            raise ValueError("Unknown design")
        return v
    @field_validator("subject")
    @classmethod
    def subject_valid(cls,v):
        if not v.strip() or "\n" in v or "\r" in v:
            raise ValueError("Invalid subject")
        return v

@app.get("/",response_class=HTMLResponse)
def home(request: Request):
    html=Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8")
    return html.replace("<script>","<script nonce='"+request.state.csp_nonce+"'>")

@app.get("/health")
def health():
    try:
        with db() as c:
            c.execute("SELECT 1 FROM automation WHERE id=1").fetchone()
    except Exception:
        raise HTTPException(503,"Service unavailable")
    return {"status":"ok"}

@app.get("/api/dashboard",dependencies=[Depends(admin)])
def dashboard():
    with db() as c:
        counts = {k:c.execute("SELECT COUNT(*) FROM "+k).fetchone()[0] for k in ("businesses","contacts")}
        statuses = dict(c.execute("SELECT status,COUNT(*) FROM outbox GROUP BY status").fetchall())
        counts["suppressed"] = c.execute("SELECT COUNT(*) FROM contacts WHERE suppressed=1").fetchone()[0]
        return {"counts":counts,"statuses":statuses,
                "sending_enabled":os.getenv("ORCAN_SEND_ENABLED","false").lower()=="true",
                "businesses":[dict(x) for x in c.execute("SELECT name,CASE WHEN website LIKE 'urn:orcan:business:%' THEN '' ELSE website END AS website,source FROM businesses ORDER BY id DESC LIMIT 100")],
                "activity":[dict(x) for x in c.execute("""SELECT b.name,ct.email,o.status,o.attempted_at
                    FROM outbox o JOIN contacts ct ON ct.id=o.contact_id JOIN businesses b ON b.id=ct.business_id
                    ORDER BY o.id DESC LIMIT 100""")],
                "template":dict(c.execute("SELECT t.subject,t.body,d.style FROM templates t JOIN template_design d ON t.id=d.id WHERE t.id=1").fetchone()),
                "automation": automation_state(c),
                "agent":get_state(c),
                "daily":daily_activity(c),
                "followup_counts":dict(c.execute("SELECT status,COUNT(*) FROM followups GROUP BY status").fetchall()),
                "followups":[dict(x) for x in c.execute("""SELECT b.name,ct.email,f.due_at,f.status,f.attempted_at,f.error
                    FROM followups f JOIN contacts ct ON ct.id=f.contact_id JOIN businesses b ON b.id=ct.business_id
                    ORDER BY f.id DESC LIMIT 100""")],
                "discovery_runs":[dict(x) for x in c.execute("SELECT source,status,added,error,created_at FROM discovery_runs ORDER BY id DESC LIMIT 15")],
                "inbox_counts": dict(c.execute("SELECT status,COUNT(*) FROM inbox GROUP BY status").fetchall()),
                "inbox":[dict(x) for x in c.execute("""SELECT id,sender,subject,body,reply,status,created_at,
                    CASE WHEN contact_id IS NOT NULL AND attempted_at IS NULL THEN 1 ELSE 0 END AS linked
                    FROM inbox ORDER BY id DESC LIMIT 50""")]}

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
        c.execute("UPDATE template_design SET style=? WHERE id=1",(template.style,))
    return {"saved":True}

@app.get("/unsubscribe/{token}",response_class=HTMLResponse)
def unsubscribe_page(token: str):
    if len(token)!=43 or not all(ch.isalnum() or ch in "-_" for ch in token):
        raise HTTPException(404)
    return '<h1>Orcan Mail</h1><p>Stop receiving marketing emails.</p><form method="post"><button>Unsubscribe</button></form>'

@app.post("/unsubscribe/{token}",response_class=HTMLResponse)
def unsubscribe(token: str):
    if len(token)!=43 or not all(ch.isalnum() or ch in "-_" for ch in token):
        raise HTTPException(404)
    with db() as c:
        suppress(c,token)
    return "<h1>Unsubscribed</h1><p>No further marketing emails will be sent to this address.</p>"


class FAQ(BaseModel):
    question: str = Field(min_length=1,max_length=500)
    answer: str = Field(min_length=1,max_length=3000)
    aliases: list[str] = Field(default_factory=list,max_length=10)
    @field_validator("aliases")
    @classmethod
    def alias_lengths(cls,values):
        if any(not v.strip() or len(v)>500 for v in values):
            raise ValueError("FAQ aliases must contain 1–500 characters")
        return [v.strip() for v in values]

class Knowledge(BaseModel):
    knowledge: str = Field(default="",max_length=12000)
    faqs: list[FAQ] = Field(default_factory=list,max_length=30)

class Pause(BaseModel):
    paused: bool

class ReplyApproval(BaseModel):
    reply: str = Field(min_length=1,max_length=3000)

def automation_state(c):
    row=dict(c.execute("SELECT paused,knowledge,faqs,last_inbox_check,inbox_error FROM automation WHERE id=1").fetchone())
    row["faqs"]=json.loads(row["faqs"])
    row["paused"]=bool(row["paused"])
    config=snapshot(c)
    row["imap_configured"]=all(config[k] for k in ("IMAP_HOST","IMAP_USERNAME","IMAP_PASSWORD"))
    row["auto_reply_enabled"]=config["ORCAN_AUTO_REPLY"].lower()=="true"
    row["ai_drafts_enabled"]=config["ORCAN_AI_DRAFTS"].lower()=="true"
    row["osm_enabled"]=config["ORCAN_OSM_ENABLED"].lower()=="true"
    row["search_enabled"]=config["ORCAN_SEARCH_ENABLED"]=="true"
    row["daily_limit"]=int(config["ORCAN_DAILY_LIMIT"])
    return row

@app.put("/api/knowledge",dependencies=[Depends(write_guard)])
def update_knowledge(data: Knowledge):
    with db() as c:
        c.execute("UPDATE automation SET knowledge=?,faqs=? WHERE id=1",
                  (data.knowledge,json.dumps([x.model_dump() for x in data.faqs],ensure_ascii=False)))
    return {"saved":True}

@app.put("/api/automation",dependencies=[Depends(write_guard)])
def pause(data: Pause):
    if not data.paused and os.getenv("ORCAN_SEND_ENABLED","false").lower()!="true":
        raise HTTPException(409,"Enable sending in server configuration first")
    with db() as c:
        if not data.paused:
            try:
                ready=delivery_ready(snapshot(c,include_secrets=True))
            except ValueError as exc:
                raise HTTPException(409,str(exc))
            if not ready:
                raise HTTPException(409,"Configure SMTP, IMAP, sender footer and HTTPS URL first")
        c.execute("UPDATE automation SET paused=? WHERE id=1",(int(data.paused),))
        record(c,"pause_sending" if data.paused else "resume_sending","automation")
    return {"paused":data.paused}

@app.post("/api/inbox/{item_id}/approve",dependencies=[Depends(write_guard)])
def approve(item_id: int, data: ReplyApproval):
    with db() as c:
        if not approve_draft(c,item_id,data.reply):
            raise HTTPException(409,"Reply is not eligible or no longer pending")
    return {"queued":True}

@app.post("/api/inbox/{item_id}/ignore",dependencies=[Depends(write_guard)])
def ignore(item_id: int):
    with db() as c:
        result=c.execute("UPDATE inbox SET status='ignored' WHERE id=? AND status IN ('new','draft','review') AND attempted_at IS NULL",(item_id,))
        if result.rowcount!=1:
            raise HTTPException(409,"Cannot ignore this item")
    return {"ignored":True}

@app.post("/api/intake")
def intake(contact: Contact, request: Request):
    # Only a trusted, first-party opt-in backend may call this endpoint.
    # Do not embed the key in a public form or use this for harvested contacts.
    expected=os.getenv("ORCAN_INTAKE_KEY","")
    if len(expected)<32 or not secrets.compare_digest(request.headers.get("X-Orcan-Intake-Key","").encode(),expected.encode()):
        raise HTTPException(403,"Intake is disabled or unauthorized")
    if not contact.opted_in:
        raise HTTPException(422,"Confirmed marketing permission is required")
    with db() as c:
        added=enroll(c,contact.name,contact.website,contact.source,str(contact.email),contact.permission_evidence)
    return {"added":added}


class SettingsPatch(BaseModel):
    values: dict[str,str] = Field(max_length=40)

@app.get("/api/settings",dependencies=[Depends(admin)])
def read_settings():
    with db() as c:
        return {"values":snapshot(c),
                "osm_provider_configured":bool(os.getenv("ORCAN_OSM_ENDPOINT") or os.getenv("ORCAN_OSM_FILE")),
                "search_provider_configured":bool(os.getenv("ORCAN_SEARCH_ENDPOINT")),
                "consent_file_configured":bool(os.getenv("ORCAN_CONSENT_FILE")),
                "settings_key_configured":bool(os.getenv("ORCAN_SETTINGS_KEY")),
                "live_send_switch":os.getenv("ORCAN_SEND_ENABLED","false").lower()=="true"}

@app.put("/api/settings",dependencies=[Depends(write_guard)])
def write_settings(data: SettingsPatch):
    try:
        with db() as c:
            save(c,data.values)
            record(c,"update_settings","configuration")
    except ValueError as exc:
        raise HTTPException(422,str(exc))
    return {"saved":True,"paused":True}


@app.post("/api/settings/test/{service}",dependencies=[Depends(write_guard)])
def test_connection(service: str):
    if service not in ("smtp","imap","ollama"):
        raise HTTPException(404,"Unknown service")
    try:
        config=snapshot(include_secrets=service in ("smtp","imap"))
    except ValueError:
        return {"ok":False,"message":"Cannot read encrypted settings; check server key."}
    return check(config,service)


@app.get("/api/businesses",dependencies=[Depends(admin)])
def list_businesses(q: str="",offset: int=0,limit: int=50):
    if len(q)>200 or offset<0 or not 1<=limit<=100:
        raise HTTPException(422,"Invalid search or pagination")
    term="%"+q.strip().lower()+"%"
    with db() as c:
        clause=" WHERE lower(name) LIKE ? OR lower(website) LIKE ? OR lower(source) LIKE ?"
        args=(term,term,term)
        total=c.execute("SELECT COUNT(*) FROM businesses"+clause,args).fetchone()[0]
        rows=[dict(r) for r in c.execute("""SELECT name,CASE WHEN website LIKE 'urn:orcan:business:%'
            THEN '' ELSE website END AS website,source FROM businesses"""+clause+
            " ORDER BY id DESC LIMIT ? OFFSET ?",args+(limit,offset))]
    return {"total":total,"offset":offset,"items":rows}

@app.post("/api/intake/event")
def intake_event(event: dict,request: Request):
    expected=os.getenv("ORCAN_INTAKE_KEY","")
    if len(expected)<32 or not secrets.compare_digest(request.headers.get("X-Orcan-Intake-Key","").encode(),expected.encode()):
        raise HTTPException(403,"Intake disabled or unauthorized")
    try:
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            outcome=apply_event(c,event)
    except ValueError as exc:
        raise HTTPException(422,str(exc))
    return {"outcome":outcome}


@app.get("/api/queue",dependencies=[Depends(admin)])
def view_queue(kind: str="introduction",status: str="",offset: int=0,limit: int=50):
    valid={"","queued","sending","accepted","review","cancelled","bounced","new","draft","ignored"}
    if kind not in QUEUES or status not in valid or offset<0 or not 1<=limit<=100:
        raise HTTPException(422,"Invalid queue filter")
    with db() as c:
        return queue_page(c,kind,status,offset,limit)

@app.post("/api/queue/{kind}/{item_id}/cancel",dependencies=[Depends(write_guard)])
def cancel_queue_item(kind: str,item_id: int):
    if kind not in QUEUES:
        raise HTTPException(404,"Unknown queue")
    with db() as c:
        if not cancel_pending(c,kind,item_id):
            raise HTTPException(409,"Only pending queued messages can be cancelled")
    return {"cancelled":True}

@app.get("/api/contacts",dependencies=[Depends(admin)])
def list_contacts(q: str="",offset: int=0,limit: int=50):
    if len(q)>200 or offset<0 or not 1<=limit<=100:
        raise HTTPException(422,"Invalid search or pagination")
    with db() as c:
        return contacts_page(c,q,offset,limit)

@app.post("/api/contacts/{contact_id}/suppress",dependencies=[Depends(write_guard)])
def block_contact(contact_id: int):
    with db() as c:
        if not suppress_contact(c,contact_id):
            raise HTTPException(404,"Contact not found")
    return {"suppressed":True}

@app.get("/api/operations",dependencies=[Depends(admin)])
def operations():
    with db() as c:
        cfg=snapshot(c)
        agent=get_state(c)
        template=c.execute("SELECT subject,body FROM templates WHERE id=1").fetchone()
        age=agent["heartbeat_age_seconds"]
        readiness={
            "database":True,
            "worker_active":age is not None and age<=180,
            "mailbox_configured":delivery_ready(cfg),
            "template_configured":bool(template["subject"].strip() and template["body"].strip()),
            "master_send_enabled":os.getenv("ORCAN_SEND_ENABLED","false").lower()=="true",
            "paused":bool(c.execute("SELECT paused FROM automation WHERE id=1").fetchone()[0]),
            "last_inbox_check":c.execute("SELECT last_inbox_check FROM automation WHERE id=1").fetchone()[0]
        }
        return {"readiness":readiness,"events":recent_operations(c)}


class LoginRequest(BaseModel):
    username: str = Field(min_length=1,max_length=100)
    password: str = Field(min_length=1,max_length=512)

@app.get("/api/session")
def session_status(request: Request,credentials: HTTPBasicCredentials | None=Depends(basic)):
    return {"authenticated":authenticated(request,credentials)}

@app.post("/api/session/login")
def session_login(data: LoginRequest,request: Request):
    if request.headers.get("X-Orcan-Request")!="1":
        raise HTTPException(403,"Request header required")
    outcome,token=login(data.username,data.password,request.client.host if request.client else "unknown")
    if outcome=="limited":
        raise HTTPException(429,"Too many attempts. Try again in five minutes.")
    if outcome!="ok":
        raise HTTPException(401,"Invalid username or password")
    logout(request.cookies.get(COOKIE))
    response=JSONResponse({"authenticated":True})
    response.set_cookie(COOKIE,token,max_age=TTL,httponly=True,secure=request.url.scheme=="https",samesite="strict",path="/")
    return response

@app.post("/api/session/logout",dependencies=[Depends(write_guard)])
def session_logout(request: Request):
    logout(request.cookies.get(COOKIE))
    response=JSONResponse({"authenticated":False})
    response.delete_cookie(COOKIE,path="/",httponly=True,samesite="strict",secure=request.url.scheme=="https")
    return response

@app.get("/brand/logo.png",include_in_schema=False)
def brand_logo():
    # Public corporate brand asset only. No account or contact data.
    return FileResponse(LOGO,media_type="image/png")
