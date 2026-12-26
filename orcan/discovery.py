"""Import a permitted directory feed, without extracting contact emails."""
import json
import os
from pathlib import Path
from urllib.request import urlopen
from urllib.parse import urlsplit
from .core import db, save_business

MAX_BYTES=1_000_000

def discover():
    source=os.getenv("ORCAN_DIRECTORY_FILE") or os.getenv("ORCAN_DIRECTORY_URL")
    if not source:
        return 0
    if os.getenv("ORCAN_DIRECTORY_FILE"):
        with Path(source).open("rb") as f:
            raw=f.read(MAX_BYTES+1)
    else:
        if urlsplit(source).scheme!="https":
            raise ValueError("Directory feed must be HTTPS")
        with urlopen(source,timeout=15) as f:
            if urlsplit(f.geturl()).scheme!="https":
                raise ValueError("Directory redirected to non-HTTPS")
            raw=f.read(MAX_BYTES+1)
    if len(raw)>MAX_BYTES:
        raise ValueError("Directory feed too large")
    rows=json.loads(raw)
    if not isinstance(rows,list):
        raise ValueError("Expected array of directory businesses")
    count=0
    with db() as c:
        for row in rows[:1000]:
            if not isinstance(row,dict) or row.get("is_business") is not True:
                continue
            name,website=row.get("name"),row.get("website") or ""
            if not isinstance(name,str) or not isinstance(website,str):
                continue
            name,website=name.strip(),website.strip().rstrip("/")
            if not name or len(name)>200 or len(website)>500 or "\n" in name or "\r" in name:
                continue
            try:
                u=urlsplit(website)
                if website and (u.scheme not in ("http","https") or not u.hostname or u.username or u.password):
                    continue
            except ValueError:
                continue
            before=c.total_changes
            save_business(c,name,website,"authorized_directory")
            count+=int(c.total_changes>before)
    return count
