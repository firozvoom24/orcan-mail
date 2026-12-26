"""Import a permitted directory feed, without extracting contact emails."""
import json
import os
from pathlib import Path
from urllib.request import urlopen, Request
from urllib.parse import urlencode
from urllib.parse import urlsplit
from .core import db, save_business, now
from .settings import snapshot, bbox
from .web_discovery import discover_web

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
            stable_id=row.get("id")
            label="authorized_directory"
            if isinstance(stable_id,(str,int)) and 0<len(str(stable_id))<=150:
                label+=":"+str(stable_id).replace("\n"," ").replace("\r"," ")
            save_business(c,name,website,label)
            count+=int(c.total_changes>before)
    return count


OSM_MAX_BYTES=5_000_000
# Public data only. The operator must supply a provider permitting this workload.
# Do not configure a shared public instance for regular commercial use.
def osm_query(area):
    coords=",".join(f"{x:.6f}" for x in area)
    return (
        "[out:json][timeout:30];("
        f'nwr["name"]["shop"]["shop"!~"^(vacant|no|closed)$"]({coords});'
        f'nwr["name"]["craft"]({coords});'
        f'nwr["name"]["office"]["office"!~"^(government|administrative|ngo|association|political_party|religion|diplomatic|no)$"]({coords});'
        f'nwr["name"]["amenity"~"^(restaurant|cafe|fast_food|bar|pub|clinic|dentist|pharmacy|veterinary|bank|car_rental|car_wash|fuel|marketplace|cinema|nightclub|food_court)$"]({coords});'
        f'nwr["name"]["tourism"~"^(hotel|guest_house|hostel|motel|apartment|chalet)$"]({coords});'
        f'nwr["name"]["industrial"]({coords});'
        ");out tags 2000;"
    )

def osm_rows(payload):
    if not isinstance(payload,dict) or not isinstance(payload.get("elements"),list) or payload.get("remark"):
        raise ValueError("Incomplete or invalid OSM response")
    for item in payload["elements"][:2000]:
        if not isinstance(item,dict):
            continue
        kind,ident,tags=item.get("type"),item.get("id"),item.get("tags")
        if kind not in ("node","way","relation") or type(ident) is not int or not isinstance(tags,dict):
            continue
        # Local extracts may include unrelated objects. Only use business-type map tags.
        shop=tags.get("shop")
        office=tags.get("office")
        business=(bool(shop) and shop not in ("vacant","no","closed") or
            bool(tags.get("craft")) or
            bool(office) and office not in ("government","administrative","ngo","association","political_party","religion","diplomatic","no") or
            tags.get("amenity") in ("restaurant","cafe","fast_food","bar","pub","clinic","dentist","pharmacy","veterinary","bank","car_rental","car_wash","fuel","marketplace","cinema","nightclub","food_court") or
            tags.get("tourism") in ("hotel","guest_house","hostel","motel","apartment","chalet") or
            bool(tags.get("industrial")))
        name=tags.get("name")
        if not business or not isinstance(name,str):
            continue
        name=" ".join(name.split())[:200]
        if not name:
            continue
        website=tags.get("website") or tags.get("contact:website") or ""
        if not isinstance(website,str):
            website=""
        website=website.strip().rstrip("/")
        if len(website)>500:
            website=""
        try:
            u=urlsplit(website)
            if website and (u.scheme not in ("https","http") or not u.hostname or u.username or u.password):
                website=""
        except ValueError:
            website=""
        yield name,website,f"OpenStreetMap {kind}/{ident}"

def discover_osm():
    settings=snapshot()
    if settings["ORCAN_OSM_ENABLED"]!="true":
        return 0
    file=os.getenv("ORCAN_OSM_FILE","")
    if file:
        with Path(file).open("rb") as f:
            raw=f.read(OSM_MAX_BYTES+1)
    else:
        endpoint=os.getenv("ORCAN_OSM_ENDPOINT","")
        u=urlsplit(endpoint)
        if u.scheme!="https" or not u.hostname or u.username or u.password:
            raise ValueError("Configure permitted HTTPS OSM provider")
        area=bbox(settings["ORCAN_OSM_BBOX"])
        if not area:
            raise ValueError("Configure local discovery area")
        body=urlencode({"data":osm_query(area)}).encode()
        req=Request(endpoint,data=body,headers={"User-Agent":"OrcanMail/0.3 (business directory import; https://orcanaicommerce.in/)","Content-Type":"application/x-www-form-urlencoded"})
        with urlopen(req,timeout=45) as f:
            if urlsplit(f.geturl()).scheme!="https":
                raise ValueError("Insecure redirect")
            raw=f.read(OSM_MAX_BYTES+1)
    if len(raw)>OSM_MAX_BYTES:
        raise ValueError("OSM response exceeds configured limit")
    count=0
    with db() as c:
        for name,website,source in osm_rows(json.loads(raw)):
            # No contact emails, phone numbers or owner identities are imported.
            if c.execute("SELECT 1 FROM businesses WHERE source=?",(source,)).fetchone():
                continue
            before=c.total_changes
            save_business(c,name,website,source)
            count+=int(c.total_changes>before)
    return count

def run_discovery():
    sources=[]
    if os.getenv("ORCAN_DIRECTORY_FILE") or os.getenv("ORCAN_DIRECTORY_URL"):
        sources.append(("Authorized directory",discover))
    if snapshot()["ORCAN_OSM_ENABLED"]=="true":
        sources.append(("OpenStreetMap",discover_osm))
    if snapshot()["ORCAN_SEARCH_ENABLED"]=="true":
        sources.append(("Web search",discover_web))
    total=0
    for label,fn in sources:
        try:
            count=fn()
            status,error="success",None
        except Exception as exc:
            count,status,error=0,"error",type(exc).__name__
        with db() as c:
            c.execute("INSERT INTO discovery_runs(source,status,added,error,created_at) VALUES (?,?,?,?,?)",(label,status,count,error,now()))
            c.execute("DELETE FROM discovery_runs WHERE id NOT IN (SELECT id FROM discovery_runs ORDER BY id DESC LIMIT 200)")
        total+=count
    return total
