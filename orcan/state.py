"""Persist small non-secret agent status values and operational metrics."""
from datetime import datetime, timedelta, timezone
from .core import db, now, attempts_today

def set_state(**values):
    with db() as c:
        for key,val in values.items():
            c.execute("INSERT INTO agent_state VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                      (key,str(val)))

def get_state(c):
    result=dict(c.execute("SELECT key,value FROM agent_state").fetchall())
    last=result.get("heartbeat")
    try:
        age=(datetime.now(timezone.utc)-datetime.fromisoformat(last)).total_seconds()
    except (TypeError,ValueError):
        age=None
    result["heartbeat_age_seconds"]=max(0,int(age)) if age is not None else None
    result["attempts_today"]=attempts_today(c)
    result["consent_events"]=dict(c.execute("SELECT outcome,COUNT(*) FROM consent_events GROUP BY outcome").fetchall())
    result["blocked_count"]=c.execute("SELECT COUNT(*) FROM contact_blocks").fetchone()[0]
    return result

def daily_activity(c):
    today=datetime.now(timezone.utc).date()
    days=[(today-timedelta(days=i)).isoformat() for i in range(6,-1,-1)]
    counts={d:{"date":d,"businesses":0,"attempts":0,"smtp_accepted":0,"incoming":0} for d in days}
    for day,count in c.execute("SELECT substr(created_at,1,10),COUNT(*) FROM businesses WHERE created_at>=? GROUP BY 1",(days[0],)):
        if day in counts:
            counts[day]["businesses"]=count
    for table in ("outbox","inbox","followups"):
        for day,count,accepted in c.execute(f"""SELECT substr(attempted_at,1,10),COUNT(*),
            SUM(CASE WHEN status='accepted' THEN 1 ELSE 0 END) FROM {table}
            WHERE attempted_at>=? GROUP BY 1""",(days[0],)):
            if day in counts:
                counts[day]["attempts"]+=count
                counts[day]["smtp_accepted"]+=accepted or 0
    for day,count in c.execute("SELECT substr(created_at,1,10),COUNT(*) FROM inbox WHERE created_at>=? GROUP BY 1",(days[0],)):
        if day in counts:
            counts[day]["incoming"]=count
    return list(counts.values())
