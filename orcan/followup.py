"""One optional reminder per opted-in contact. No reply or delivery event => eligible."""
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import make_msgid
import smtplib
from .core import db, now, attempts_today, sending_paused, render, suppress
from .settings import snapshot, current_revision
from .design import html_email

def stop_reminder(c,contact_id,reason="incoming_message"):
    c.execute("""UPDATE followups SET status='cancelled',error=?
      WHERE contact_id=? AND status='queued'""",(reason,contact_id))

def schedule(c,parent_id):
    cfg=snapshot(c)
    if cfg["ORCAN_FOLLOWUP_ENABLED"]!="true":
        return False
    subject,body=cfg["ORCAN_FOLLOWUP_SUBJECT"].strip(),cfg["ORCAN_FOLLOWUP_BODY"].strip()
    try:
        days=int(cfg["ORCAN_FOLLOWUP_DAYS"])
    except ValueError:
        return False
    if not subject or not body or not 3<=days<=30 or "\r" in subject or "\n" in subject:
        return False
    row=c.execute("""SELECT o.id,ct.id AS contact_id,ct.email FROM outbox o
      JOIN contacts ct ON ct.id=o.contact_id
      WHERE o.id=? AND o.status='accepted' AND o.message_id IS NOT NULL
      AND ct.suppressed=0 AND ct.permission_evidence<>''""",(parent_id,)).fetchone()
    if row is None or c.execute("SELECT 1 FROM inbox WHERE sender=? COLLATE NOCASE LIMIT 1",(row["email"],)).fetchone():
        return False
    due=(datetime.now(timezone.utc)+timedelta(days=days)).isoformat(timespec="seconds")
    result=c.execute("""INSERT OR IGNORE INTO followups(contact_id,parent_id,due_at,subject,body,created_at)
        VALUES (?,?,?,?,?,?)""",(row["contact_id"],parent_id,due,subject,body,now()))
    return result.rowcount==1

def eligible(c,contact_id,parent_id):
    return c.execute("""SELECT 1 FROM contacts ct JOIN outbox o ON o.contact_id=ct.id
        WHERE ct.id=? AND o.id=? AND o.status='accepted' AND ct.suppressed=0
        AND ct.permission_evidence<>'' AND NOT EXISTS
        (SELECT 1 FROM inbox i WHERE i.sender=ct.email COLLATE NOCASE)""",(contact_id,parent_id)).fetchone() is not None

def deliver_followup(cfg,transmit,limit,*,inbox_fresh=False):
    # The worker sets inbox_fresh only after a successful, complete IMAP poll.
    if not inbox_fresh:
        return False
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        if sending_paused(c) or attempts_today(c)>=limit or snapshot(c)["ORCAN_FOLLOWUP_ENABLED"]!="true":
            return False
        row=c.execute("""SELECT f.*,ct.email,ct.token,b.name,b.website,o.message_id AS original_id
            FROM followups f JOIN contacts ct ON ct.id=f.contact_id
            JOIN outbox o ON o.id=f.parent_id JOIN businesses b ON b.id=ct.business_id
            WHERE f.status='queued' AND f.due_at<=? ORDER BY f.due_at,f.id LIMIT 1""",(now(),)).fetchone()
        if row is None:
            return False
        if not eligible(c,row["contact_id"],row["parent_id"]):
            stop_reminder(c,row["contact_id"],"no_longer_eligible")
            return True
        c.execute("UPDATE followups SET status='sending',attempted_at=? WHERE id=?",(now(),row["id"]))
    mid=make_msgid()
    try:
        msg=EmailMessage()
        msg["From"]=cfg["SMTP_FROM"]
        msg["To"]=row["email"]
        msg["Subject"]=render(row["subject"],row)[:200]
        msg["Message-ID"]=mid
        msg["In-Reply-To"]=row["original_id"]
        msg["References"]=row["original_id"]
        url=cfg["ORCAN_PUBLIC_URL"].rstrip("/")+"/unsubscribe/"+row["token"]
        msg["List-Unsubscribe"]="<"+url+">"
        msg["List-Unsubscribe-Post"]="List-Unsubscribe=One-Click"
        body=render(row["body"],row)
        msg.set_content(body+"\n\n"+cfg["ORCAN_SENDER_FOOTER"]+"\nUnsubscribe: "+url)
        msg.add_alternative(html_email(body,"followup",cfg["ORCAN_SENDER_FOOTER"],url),subtype="html")
        with db() as c:
            if snapshot(c)["ORCAN_FOLLOWUP_ENABLED"]!="true" or not eligible(c,row["contact_id"],row["parent_id"]):
                c.execute("UPDATE followups SET status='cancelled',error='no_longer_eligible' WHERE id=?",(row["id"],))
                return True
            if sending_paused(c) or not current_revision(c,cfg):
                c.execute("UPDATE followups SET status='queued',attempted_at=NULL WHERE id=?",(row["id"],))
                return True
            c.execute("UPDATE followups SET message_id=? WHERE id=?",(mid,row["id"]))
        transmit(cfg,msg)
        status,error="accepted",None
    except smtplib.SMTPRecipientsRefused as exc:
        codes=[code for code,_ in exc.recipients.values()]
        status,error=("bounced" if codes and all(500<=x<600 for x in codes) else "review"),"recipient_refused"
    except Exception as exc:
        status,error="review",type(exc).__name__
    with db() as c:
        c.execute("UPDATE followups SET status=?,message_id=?,error=? WHERE id=?",(status,mid,error,row["id"]))
        if status=="bounced":
            suppress(c,row["token"])
    return True
