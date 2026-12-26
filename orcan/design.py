"""Escaped HTML email designs with a plain text alternative."""
import json
from pathlib import Path
from html import escape
PRESETS=json.loads(Path(__file__).with_name("presets.json").read_text(encoding="utf-8"))
DESIGNS={p["id"]:p for p in PRESETS}

def html_email(body,style,footer,unsubscribe):
    p=DESIGNS.get(style,DESIGNS["signature"])
    content="".join('<p style="font-size:15px;line-height:1.65;color:#334155;margin:0 0 18px">'+escape(x).replace("\n","<br>")+'</p>' for x in body.split("\n\n") if x.strip())
    return f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head><body style="margin:0;background:#f1f5f9;font-family:Arial,sans-serif">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0"><tr><td align="center" style="padding:24px 10px"><table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:600px;background:#fff;border:1px solid #e2e8f0">
<tr><td style="padding:22px 28px;font-size:17px;font-weight:bold;color:{p['dark']}">ORCAN <span style="color:{p['accent']}">AI</span> COMMERCE</td></tr>
<tr><td bgcolor="{p['dark']}" style="background:{p['dark']};color:white;padding:30px 28px"><div style="font-size:11px;letter-spacing:2px;color:#e2e8f0">ORCAN AI COMMERCE</div><h1 style="font-size:30px;line-height:1.2;margin:12px 0 0;color:white">{escape(p['headline'])}</h1></td></tr>
<tr><td style="padding:28px">{content}<table role="presentation"><tr><td bgcolor="{p['accent']}" style="background:{p['accent']};border-radius:6px"><a href="https://orcanaicommerce.in/" style="display:inline-block;padding:12px 18px;color:white;text-decoration:none;font-weight:bold">{escape(p['cta'])}</a></td></tr></table></td></tr>
<tr><td bgcolor="{p['light']}" style="background:{p['light']};padding:20px 28px;font-size:12px;color:#475569;line-height:1.6">{escape(footer).replace(chr(10),'<br>')}<br><br><a href="{escape(unsubscribe,quote=True)}" style="color:#334155">Unsubscribe</a> from marketing emails.</td></tr></table></td></tr></table></body></html>"""
