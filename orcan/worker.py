import os
import time
import ssl
import smtplib
import logging
from email.message import EmailMessage
from email.utils import make_msgid
from urllib.parse import urlsplit
from .core import db, init, claim, render, sending_paused, now
from .inbox import poll, prepare_draft, deliver_reply
from .discovery import discover

log=logging.getLogger("orcan.worker")

def smtp_config():
    if os.getenv("ORCAN_SEND_ENABLED","false").lower()!="true":
        return None
    cfg={k:os.getenv(k,"").strip() for k in ("SMTP_HOST","SMTP_USERNAME","SMTP_PASSWORD","SMTP_FROM",
                                             "ORCAN_PUBLIC_URL","ORCAN_SENDER_FOOTER")}
    if not all(cfg.values()) or urlsplit(cfg["ORCAN_PUBLIC_URL"]).scheme!="https":
        raise ValueError("Live SMTP settings, HTTPS URL and sender footer required")
    cfg["port"]=int(os.getenv("SMTP_PORT","587"))
    cfg["security"]=os.getenv("SMTP_SECURITY","starttls")
    if cfg["security"] not in ("ssl","starttls"):
        raise ValueError("SMTP TLS required")
    return cfg

def transmit(cfg, msg):
    ctx=ssl.create_default_context()
    if cfg["security"]=="ssl":
        client=smtplib.SMTP_SSL(cfg["SMTP_HOST"],cfg["port"],timeout=20,context=ctx)
    else:
        client=smtplib.SMTP(cfg["SMTP_HOST"],cfg["port"],timeout=20)
    with client as s:
        if cfg["security"]=="starttls":
            s.ehlo()
            s.starttls(context=ctx)
            s.ehlo()
        s.login(cfg["SMTP_USERNAME"],cfg["SMTP_PASSWORD"])
        refused=s.send_message(msg)
        if refused:
            raise smtplib.SMTPRecipientsRefused(refused)

def run_once():
    cfg=smtp_config()
    if cfg is None:
        return False
    limit=max(0,min(int(os.getenv("ORCAN_DAILY_LIMIT","20")),1000))
    if deliver_reply(cfg, transmit, limit):
        return True
    with db() as c:
        job=claim(c,limit)
    if job is None:
        return False
    mid=make_msgid()
    try:
        url=cfg["ORCAN_PUBLIC_URL"].rstrip("/")+"/unsubscribe/"+job["token"]
        msg=EmailMessage()
        msg["From"]=cfg["SMTP_FROM"]
        msg["To"]=job["email"]
        msg["Subject"]=render(job["subject"],job)
        msg["Message-ID"]=mid
        msg["List-Unsubscribe"]="<"+url+">"
        msg.set_content(render(job["body"],job)+"\n\n"+cfg["ORCAN_SENDER_FOOTER"]+"\nUnsubscribe: "+url)
        # Recheck suppression immediately before transport.
        with db() as c:
            suppressed=c.execute("SELECT suppressed FROM contacts WHERE token=?",(job["token"],)).fetchone()[0]
            if suppressed:
                c.execute("UPDATE outbox SET status='cancelled' WHERE id=?",(job["id"],))
                return True
            if sending_paused(c):
                c.execute("UPDATE outbox SET status='queued',attempted_at=NULL WHERE id=?",(job["id"],))
                return True
            c.execute("UPDATE outbox SET message_id=? WHERE id=?",(mid,job["id"]))
        transmit(cfg,msg)
        status,error="accepted",None
    except smtplib.SMTPRecipientsRefused as exc:
        codes=[code for code,_ in exc.recipients.values()]
        status,error=("bounced" if codes and all(500<=x<600 for x in codes) else "review"),"recipient_refused"
    except Exception as exc:
        status,error="review",type(exc).__name__
    with db() as c:
        c.execute("UPDATE outbox SET status=?,message_id=?,error=? WHERE id=?",(status,mid,error,job["id"]))
        if status=="bounced":
            c.execute("UPDATE contacts SET suppressed=1 WHERE token=?",(job["token"],))
    return True

def main():
    logging.basicConfig(level=logging.INFO)
    init()
    next_discovery=0.0
    interval=max(10,int(os.getenv("ORCAN_WORKER_INTERVAL","60")))
    discovery_interval=max(300,int(os.getenv("ORCAN_DISCOVERY_INTERVAL","3600")))
    while True:
        if time.monotonic()>=next_discovery:
            try:
                log.info("New businesses: %s",discover())
            except Exception as exc:
                log.error("Discovery failed: %s",type(exc).__name__)
            next_discovery=time.monotonic()+discovery_interval
        try:
            inbox_configured=bool(os.getenv("IMAP_HOST"))
            if inbox_configured:
                try:
                    poll()
                except Exception as exc:
                    with db() as c:
                        c.execute("UPDATE automation SET inbox_error=? WHERE id=1",(type(exc).__name__,))
                    raise
                else:
                    with db() as c:
                        c.execute("UPDATE automation SET last_inbox_check=?,inbox_error=NULL WHERE id=1",(now(),))
            prepare_draft()
            run_once()
        except Exception as exc:
            log.error("Worker failed: %s",type(exc).__name__)
        time.sleep(interval)

if __name__=="__main__":
    main()
