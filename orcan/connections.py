"""Verify configured services without sending a message or mutating a mailbox."""
import ssl
import smtplib
import imaplib
import json
from contextlib import contextmanager
from urllib.request import urlopen

@contextmanager
def smtp_session(cfg):
    ctx=ssl.create_default_context()
    if cfg["security"]=="ssl":
        client=smtplib.SMTP_SSL(cfg["SMTP_HOST"],cfg["port"],timeout=15,context=ctx)
    elif cfg["security"]=="starttls":
        client=smtplib.SMTP(cfg["SMTP_HOST"],cfg["port"],timeout=15)
    else:
        raise ValueError("SMTP requires TLS")
    with client as s:
        if cfg["security"]=="starttls":
            s.ehlo()
            s.starttls(context=ctx)
            s.ehlo()
        s.login(cfg["SMTP_USERNAME"],cfg["SMTP_PASSWORD"])
        yield s

def check(config,service):
    try:
        if service=="smtp":
            required=("SMTP_HOST","SMTP_USERNAME","SMTP_PASSWORD")
            if not all(config.get(k) for k in required):
                return {"ok":False,"message":"SMTP credentials are incomplete"}
            cfg=dict(config,port=int(config["SMTP_PORT"]),security=config["SMTP_SECURITY"])
            with smtp_session(cfg):
                pass
            return {"ok":True,"message":"SMTP TLS and login successful. No email sent."}
        if service=="imap":
            required=("IMAP_HOST","IMAP_USERNAME","IMAP_PASSWORD")
            if not all(config.get(k) for k in required):
                return {"ok":False,"message":"IMAP credentials are incomplete"}
            with imaplib.IMAP4_SSL(config["IMAP_HOST"],int(config["IMAP_PORT"]),ssl_context=ssl.create_default_context(),timeout=15) as client:
                client.login(config["IMAP_USERNAME"],config["IMAP_PASSWORD"])
                status,_=client.select(config["IMAP_FOLDER"],readonly=True)
                if status!="OK":
                    raise RuntimeError("Folder unavailable")
            return {"ok":True,"message":"IMAP TLS, login and read-only folder access successful."}
        if service=="ollama":
            port=int(config["OLLAMA_PORT"])
            with urlopen(f"http://127.0.0.1:{port}/api/tags",timeout=10) as f:
                raw=f.read(256001)
            if len(raw)>256000:
                raise ValueError("Response too large")
            names=[m.get("name") for m in json.loads(raw).get("models",[])]
            model=config["OLLAMA_MODEL"]
            present=model in names or model+":latest" in names
            return {"ok":present,"message":"Local Ollama model available." if present else "Ollama reachable; configured model is not installed."}
    except Exception as exc:
        # Do not return provider exception text, credentials or network internals.
        return {"ok":False,"message":f"{service.upper()} check failed ({type(exc).__name__})"}
    return {"ok":False,"message":"Unknown service"}
