"""Recognize standard DSNs for known outgoing message IDs; never infer a recipient."""
import re
from .core import suppress
from .followup import stop_reminder

MID=re.compile(r"^<[^<>\s]{1,250}>$")

def handle_dsn(c,message):
    # Return None for ordinary messages, False for uncorrelated reports, True for a match.
    if message.get_content_type()!="multipart/report" or message.get_param("report-type")!="delivery-status":
        return None
    ids=set()
    blocks=[]
    for part in message.iter_parts():
        if part.get_content_type()=="message/delivery-status":
            payload=part.get_payload()
            if isinstance(payload,list):
                for block in payload:
                    blocks.append(block)
                    for key in ("Original-Message-ID","Message-ID"):
                        mid=str(block.get(key,"")).strip()
                        if MID.fullmatch(mid):
                            ids.add(mid)
        elif part.get_content_type()=="message/rfc822":
            payload=part.get_payload()
            if isinstance(payload,list) and payload:
                mid=str(payload[0].get("Message-ID","")).strip()
                if MID.fullmatch(mid):
                    ids.add(mid)
        elif part.get_content_type()=="text/rfc822-headers":
            from email.parser import BytesHeaderParser
            from email import policy
            raw=part.get_payload(decode=True)
            if raw:
                mid=str(BytesHeaderParser(policy=policy.default).parsebytes(raw).get("Message-ID","")).strip()
                if MID.fullmatch(mid):
                    ids.add(mid)
    if not ids:
        return False
    matched=False
    for block in blocks:
        action=str(block.get("Action","")).strip().lower()
        status=str(block.get("Status","")).strip()
        permanent=action=="failed" and status.startswith("5.")
        delayed=action=="delayed" and status.startswith("4.")
        if not (permanent or delayed):
            continue
        recipient=str(block.get("Final-Recipient",""))
        if ";" not in recipient:
            continue
        recipient_type,address=recipient.split(";",1)
        if recipient_type.strip().lower()!="rfc822":
            continue
        address=address.strip().lower()
        contact=c.execute("SELECT id,token FROM contacts WHERE email=?",(address,)).fetchone()
        if contact is None:
            continue
        for mid in ids:
            for table,field in (("outbox","message_id"),("followups","message_id"),("inbox","outgoing_id")):
                row=c.execute(f"""SELECT id FROM {table} WHERE {field}=? AND contact_id=?
                    AND status IN ('accepted','sending','review','bounced')""",(mid,contact["id"])).fetchone()
                if not row:
                    continue
                matched=True
                stop_reminder(c,contact["id"],"delivery_report")
                if permanent:
                    suppress(c,contact["token"])
                    state="review" if table=="inbox" else "bounced"
                    c.execute(f"UPDATE {table} SET status=?,error='permanent_dsn' WHERE id=?",(state,row["id"]))
    return matched
