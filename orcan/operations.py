"""Operational controls, queue visibility and single-worker recovery."""
import os
from contextlib import contextmanager
from pathlib import Path
from .core import db, now, suppress

QUEUES={"introduction":("outbox","message_id"),
        "reply":("inbox","outgoing_id"),
        "followup":("followups","message_id")}

def record(c,action,target):
    c.execute("INSERT INTO operations_log(action,target,created_at) VALUES (?,?,?)",
              (action,target,now()))
    c.execute("DELETE FROM operations_log WHERE id NOT IN (SELECT id FROM operations_log ORDER BY id DESC LIMIT 1000)")

@contextmanager
def worker_lock():
    # Use a kernel-held lock, not a stale PID file. Released automatically at process death.
    path=Path(os.getenv("ORCAN_DB","./data/orcan.sqlite3")).resolve()
    path.parent.mkdir(parents=True,exist_ok=True)
    fd=os.open(str(path)+".worker.lock",os.O_CREAT|os.O_RDWR,0o600)
    stream=os.fdopen(fd,"r+b")
    try:
        if os.name=="nt":
            import msvcrt
            if not stream.read(1):
                stream.seek(0)
                stream.write(b"\0")
                stream.flush()
            stream.seek(0)
            try:
                msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            except OSError as exc:
                raise RuntimeError("Another Orcan worker is already running") from exc
        else:
            import fcntl
            try:
                fcntl.flock(stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            except OSError as exc:
                raise RuntimeError("Another Orcan worker is already running") from exc
        yield
    finally:
        stream.close()

def recover_interrupted():
    # Called only while holding the worker lock, before any transport can start.
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        recovered=0
        for table,_ in QUEUES.values():
            result=c.execute(f"UPDATE {table} SET status='review',error='interrupted_delivery' WHERE status='sending'")
            recovered+=result.rowcount
        if recovered:
            record(c,"recover_interrupted",str(recovered))
        return recovered

def queue_page(c,kind,status,offset,limit):
    table,mid=QUEUES[kind]
    # Only identifiers and delivery metadata; never expose unsubscribe tokens or message bodies.
    condition=" WHERE q.status=?" if status else ""
    args=(status,) if status else ()
    total=c.execute(f"SELECT COUNT(*) FROM {table} q"+condition,args).fetchone()[0]
    due="q.due_at" if kind=="followup" else "NULL"
    rows=c.execute(f"""SELECT q.id,ct.email,b.name,q.status,q.attempted_at,q.error,
        q.{mid} AS message_id,q.created_at,{due} AS due_at
        FROM {table} q LEFT JOIN contacts ct ON ct.id=q.contact_id
        LEFT JOIN businesses b ON b.id=ct.business_id"""+condition+
        " ORDER BY q.id DESC LIMIT ? OFFSET ?",args+(limit,offset))
    return {"total":total,"offset":offset,"items":[dict(row) for row in rows]}

def cancel_pending(c,kind,item_id):
    table,_=QUEUES[kind]
    result=c.execute(f"UPDATE {table} SET status='cancelled',error='operator_cancelled' WHERE id=? AND status='queued'",(item_id,))
    if result.rowcount:
        record(c,"cancel_pending",f"{kind}:{item_id}")
    return result.rowcount==1

def suppress_contact(c,contact_id):
    row=c.execute("SELECT token FROM contacts WHERE id=?",(contact_id,)).fetchone()
    if not row:
        return False
    suppress(c,row["token"])
    record(c,"suppress_contact",str(contact_id))
    return True

def contacts_page(c,q,offset,limit):
    search="%"+q.strip().lower()+"%"
    args=(search,search)
    clause=" WHERE lower(ct.email) LIKE ? OR lower(b.name) LIKE ?"
    joins=" FROM contacts ct JOIN businesses b ON b.id=ct.business_id"
    total=c.execute("SELECT COUNT(*)"+joins+clause,args).fetchone()[0]
    rows=c.execute("""SELECT ct.id,ct.email,b.name,ct.suppressed,ct.permission_at,
       o.status AS introduction_status"""+joins+" LEFT JOIN outbox o ON o.contact_id=ct.id"+
       clause+" ORDER BY ct.id DESC LIMIT ? OFFSET ?",args+(limit,offset))
    return {"total":total,"offset":offset,"items":[dict(x) for x in rows]}

def recent_operations(c):
    return [dict(x) for x in c.execute("SELECT action,target,created_at FROM operations_log ORDER BY id DESC LIMIT 30")]
