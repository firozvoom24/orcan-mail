import os
import time
import ssl
import smtplib
import logging
from email.message import EmailMessage
from email.utils import make_msgid
from urllib.parse import urlsplit
from .core import db, init, claim, render, sending_paused, now, suppress
from .inbox import poll, prepare_draft, deliver_reply
from .discovery import run_discovery
from .settings import snapshot, value, delivery_ready, revision, current_revision
from .followup import schedule, deliver_followup
from .connections import smtp_session
from .consent import sync_file
from .state import set_state
from .operations import worker_lock, recover_interrupted
from .design import html_email

log=logging.getLogger("orcan.worker")

def smtp_config(expected_revision=None):
    if os.getenv("ORCAN_SEND_ENABLED","false").lower()!="true":
        return None
    with db() as c:
        c.execute("BEGIN")
        settings=snapshot(c,include_secrets=True)
        configured_revision=revision(c)
    if expected_revision is not None and configured_revision!=expected_revision:
        return None
    if not delivery_ready(settings):
        raise ValueError("Live SMTP and IMAP settings, HTTPS URL and sender footer required")
    cfg={k:settings[k] for k in ("SMTP_HOST","SMTP_USERNAME","SMTP_PASSWORD","SMTP_FROM",
                                 "ORCAN_PUBLIC_URL","ORCAN_SENDER_FOOTER")}
    cfg["settings_revision"]=configured_revision
    cfg["port"]=int(settings["SMTP_PORT"])
    cfg["security"]=settings["SMTP_SECURITY"]
    if cfg["security"] not in ("ssl","starttls"):
        raise ValueError("SMTP TLS required")
    return cfg

def transmit(cfg, msg):
    with smtp_session(cfg) as s:
        refused=s.send_message(msg)
        if refused:
            raise smtplib.SMTPRecipientsRefused(refused)

def run_once(*,inbox_fresh=False,mailbox_revision=None):
    # All outgoing traffic requires a completed poll of the current mailbox configuration.
    if not inbox_fresh or mailbox_revision is None:
        return False
    cfg=smtp_config(mailbox_revision)
    if cfg is None:
        return False
    limit=max(0,min(int(value("ORCAN_DAILY_LIMIT")),1000))
    if deliver_reply(cfg, transmit, limit):
        return True
    if deliver_followup(cfg,transmit,limit,inbox_fresh=inbox_fresh):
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
        msg["List-Unsubscribe-Post"]="List-Unsubscribe=One-Click"
        body=render(job["body"],job)
        msg.set_content(body+"\n\n"+cfg["ORCAN_SENDER_FOOTER"]+"\nUnsubscribe: "+url)
        if job.get("style","plain")!="plain":
            msg.add_alternative(html_email(body,job["style"],cfg["ORCAN_SENDER_FOOTER"],url),subtype="html")
        # Recheck suppression immediately before transport.
        with db() as c:
            suppressed=c.execute("SELECT suppressed FROM contacts WHERE token=?",(job["token"],)).fetchone()[0]
            if suppressed:
                c.execute("UPDATE outbox SET status='cancelled' WHERE id=?",(job["id"],))
                return True
            if sending_paused(c) or not current_revision(c,cfg):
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
            suppress(c,job["token"])
        elif status=="accepted":
            schedule(c,job["id"])
    return True

def main():
    logging.basicConfig(level=logging.INFO)
    with worker_lock():
        init()
        recovered=recover_interrupted()
        log.info("Interrupted deliveries moved to review: %s",recovered)
        run_loop()

def run_loop():
    next_discovery=0.0
    interval=max(10,int(os.getenv("ORCAN_WORKER_INTERVAL","60")))
    discovery_interval=max(300,int(os.getenv("ORCAN_DISCOVERY_INTERVAL","3600")))
    while True:
        set_state(heartbeat=now(),stage="starting")
        if time.monotonic()>=next_discovery:
            try:
                set_state(heartbeat=now(),stage="discovering")
                log.info("New businesses: %s",run_discovery())
            except Exception as exc:
                log.error("Discovery failed: %s",type(exc).__name__)
            next_discovery=time.monotonic()+discovery_interval
        try:
            set_state(heartbeat=now(),stage="consent_sync")
            if os.getenv("ORCAN_CONSENT_FILE"):
                results=sync_file()
                set_state(last_consent_sync=now(),last_consent_result=repr(results))
            set_state(heartbeat=now(),stage="inbox")
            mailbox_revision=revision()
            inbox_configured=bool(value("IMAP_HOST"))
            if inbox_configured:
                try:
                    poll()
                except Exception as exc:
                    with db() as c:
                        c.execute("UPDATE automation SET inbox_error=? WHERE id=1",(type(exc).__name__,))
                    raise
                else:
                    with db() as c:
                        c.execute("BEGIN IMMEDIATE")
                        if revision(c)!=mailbox_revision:
                            raise RuntimeError("Mailbox settings changed; poll again")
                        c.execute("UPDATE automation SET last_inbox_check=?,inbox_error=NULL WHERE id=1",(now(),))
            set_state(heartbeat=now(),stage="ai")
            prepare_draft()
            set_state(heartbeat=now(),stage="sending")
            run_once(inbox_fresh=inbox_configured,mailbox_revision=mailbox_revision)
        except Exception as exc:
            set_state(heartbeat=now(),stage="error",last_error=type(exc).__name__)
            log.error("Worker failed: %s",type(exc).__name__)
        else:
            set_state(heartbeat=now(),stage="idle",last_success=now(),last_error="")
        time.sleep(interval)

if __name__=="__main__":
    main()
