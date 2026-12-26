"""Branded, self-contained HTML emails. Copy is escaped; assets are attached inline."""
import json
from pathlib import Path
from html import escape
from email.utils import make_msgid

PRESETS=json.loads(Path(__file__).with_name("presets.json").read_text(encoding="utf-8"))
DESIGNS={p["id"]:p for p in PRESETS}
BRAND_URL="https://orcanaicommerce.in/"
LOGO=Path(__file__).with_name("orcan-logo.png")

def para(text):
    return "".join('<p style="font-size:15px;line-height:1.7;color:#334155;margin:0 0 17px">'+escape(x).replace("\n","<br>")+'</p>' for x in text.split("\n\n") if x.strip())

def visual(p):
    items=p["visualItems"]
    layout=p["layout"]
    dark,accent,light=p["dark"],p["accent"],p["light"]
    # Table-based illustration, no fake metrics, remote pixels or external CSS.
    if layout in ("network","channels"):
        chips="".join(f'<td align="center" width="{100//len(items)}%" style="padding:9px 3px;border:2px solid {light};background:#ffffff;color:#17243b;font-size:13px;font-weight:bold">{escape(x)}</td>' for x in items)
        return f"""<table width="100%" role="presentation" cellspacing="0" cellpadding="0">
<tr>{chips}</tr><tr><td colspan="{len(items)}" align="center" style="padding:8px;color:{accent};font-size:19px">&#8595; &nbsp; &#8595; &nbsp; &#8595;</td></tr>
<tr><td colspan="{len(items)}" align="center" bgcolor="{dark}" style="padding:16px;color:#fff;background:{dark};font-size:18px;font-weight:bold">ORCAN AI COMMERCE<br><span style="font-size:11px;font-weight:normal;color:#dce8fa">CONNECTED SELLER WORKSPACE</span></td></tr>
<tr><td colspan="{len(items)}" align="center" style="padding-top:13px;color:{dark};font-size:12px;font-weight:bold">Catalog &nbsp; / &nbsp; Orders &nbsp; / &nbsp; Inventory &nbsp; / &nbsp; AI</td></tr></table>"""
    if layout=="workspace":
        rows=[]
        for index in range(0,len(items),2):
            cells="".join(f'<td width="50%" bgcolor="#ffffff" style="background:#fff;border:3px solid {light};padding:16px;color:{dark};font-size:13px;font-weight:bold"><span style="color:{accent};font-size:19px">&#9670;</span><br>{escape(x)}</td>' for x in items[index:index+2])
            rows.append("<tr>"+cells+"</tr>")
        return f'<table width="100%" role="presentation" cellspacing="0" cellpadding="0"><tr><td colspan="2" bgcolor="{dark}" style="background:{dark};padding:12px;color:white;font-size:12px;font-weight:bold">ORCAN &nbsp; / &nbsp; WORKSPACE</td></tr>{"".join(rows)}</table>'
    if layout in ("steps","agenda"):
        rows=[]
        for i,x in enumerate(items,1):
            rows.append(f'<tr><td width="46" align="center" bgcolor="{accent}" style="background:{accent};color:white;font-size:17px;font-weight:bold;padding:11px 4px;border-bottom:5px solid {light}">{i:02}</td><td bgcolor="#ffffff" style="padding:11px 12px;background:white;color:{dark};font-size:14px;font-weight:bold;border-bottom:5px solid {light}">{escape(x)}</td></tr>')
        return '<table width="100%" role="presentation" cellspacing="0" cellpadding="0">'+"".join(rows)+"</table>"
    return '<table role="presentation" width="100%" cellspacing="0" cellpadding="0">'+''.join(f'<tr><td style="background:#fff;color:{dark};font-size:13px;padding:10px;border-bottom:5px solid {light}"><span style="color:{accent};font-weight:bold">&#10003;&nbsp;</span>{escape(x)}</td></tr>' for x in items)+'</table>'

def html_email(body,style,footer,unsubscribe,logo_cid="orcan-logo"):
    p=DESIGNS.get(style,DESIGNS["signature"])
    dark,accent,light=p["dark"],p["accent"],p["light"]
    features="".join(f"""<tr><td width="36" valign="top" style="padding:12px 8px 12px 0;font-weight:bold;font-size:15px;color:{accent}">{escape(n)}</td><td style="padding:12px 0;border-bottom:1px solid #e2e8f0"><strong style="color:#10243f;font-size:15px">{escape(title)}</strong><br><span style="font-size:13px;color:#475569;line-height:1.55">{escape(desc)}</span></td></tr>""" for n,title,desc in p["features"])
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head><body style="margin:0;background:#edf2f8;font-family:Arial,sans-serif">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" bgcolor="#edf2f8"><tr><td align="center" style="padding:20px 8px"><table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:600px;background:#ffffff;border:1px solid #dce5ef">
<tr><td align="center" style="background:white;padding:12px 20px"><img src="cid:{escape(logo_cid,quote=True)}" alt="Orcan AI Commerce — Intelligence for a Bigger Tomorrow" width="210" style="display:block;width:210px;max-width:100%;height:auto;border:0"></td></tr>
<tr><td bgcolor="{dark}" style="background:{dark};padding:34px 28px;color:#ffffff"><div style="color:#dce9f8;font-size:11px;font-weight:bold;letter-spacing:1.7px">{escape(p['kicker'])}</div><h1 style="margin:12px 0 13px;font-size:31px;line-height:1.18;color:#fff">{escape(p['headline'])}</h1><p style="margin:0;font-size:15px;line-height:1.6;color:#e4efff">{escape(p['summary'])}</p></td></tr>
<tr><td bgcolor="{light}" style="background:{light};padding:22px 24px"><div style="font-size:11px;font-weight:bold;letter-spacing:1px;color:{dark};margin:0 0 12px">{escape(p['visualTitle'].upper())}</div>{visual(p)}</td></tr>
<tr><td style="padding:28px 28px 12px">{para(body)}</td></tr>
<tr><td style="padding:4px 28px 22px"><h2 style="margin:0 0 8px;font-size:20px;color:#10243f">What Orcan helps you explore</h2><table role="presentation" width="100%" cellspacing="0" cellpadding="0">{features}</table></td></tr>
<tr><td style="padding:0 24px 24px"><table role="presentation" width="100%" cellspacing="0" cellpadding="0" bgcolor="{light}"><tr><td style="padding:23px;background:{light};border-left:4px solid {accent}"><div style="font-size:10px;font-weight:bold;letter-spacing:1.5px;color:{accent}">YOUR NEXT STEP</div><h2 style="font-size:22px;line-height:1.25;color:{dark};margin:10px 0">{escape(p['offer'])}</h2><p style="font-size:14px;color:#334155;line-height:1.6;margin:0 0 18px">{escape(p['offerBody'])}</p><table role="presentation" cellspacing="0" cellpadding="0"><tr><td bgcolor="{accent}" style="background:{accent};border-radius:6px"><a href="{BRAND_URL}" style="display:inline-block;padding:14px 19px;color:#fff;text-decoration:none;font-weight:bold;font-size:14px">{escape(p['cta'])} &#8594;</a></td></tr></table></td></tr></table></td></tr>
<tr><td bgcolor="#10243f" style="background:#10243f;color:#e1eafa;padding:22px 28px;font-size:12px;line-height:1.65"><strong style="font-size:14px;color:#fff">Orcan AI Commerce</strong><br>Intelligence for a Bigger Tomorrow<br><a href="{BRAND_URL}" style="color:#9dd5ff;text-decoration:underline">orcanaicommerce.in</a><br><br>{escape(footer).replace(chr(10),'<br>')}<br><br><a href="{escape(unsubscribe,quote=True)}" style="color:#dce9f8;text-decoration:underline">Unsubscribe</a> from marketing emails.</td></tr></table></td></tr></table></body></html>"""

def add_branded_alternative(msg,body,style,footer,unsubscribe):
    # Related MIME image renders without a remote logo request.
    cid=make_msgid(domain="orcanaicommerce.in")
    msg.add_alternative(html_email(body,style,footer,unsubscribe,cid[1:-1]),subtype="html")
    msg.get_payload()[-1].add_related(LOGO.read_bytes(),maintype="image",subtype="png",cid=cid,filename="orcan-logo.png",disposition="inline")
