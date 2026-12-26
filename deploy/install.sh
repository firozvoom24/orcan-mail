#!/usr/bin/env bash
# Fresh, isolated installation from a reviewed local checkout. No existing installs overwritten.
set -euo pipefail
umask 077
[[ $EUID -eq 0 ]] || { echo "Run with sudo from a reviewed checkout."; exit 1; }
SRC="$(cd -- "$(dirname -- "$0")/.." && pwd)"
APP=/opt/orcan-mail
CONF=/etc/orcan-mail
DATA=/var/lib/orcan-mail
[[ -f "$SRC/orcan/app.py" && -f "$SRC/requirements.txt" ]] || exit 1
for p in "$APP" "$CONF" "$DATA" /etc/systemd/system/orcan-mail-web.service /etc/systemd/system/orcan-mail-worker.service /etc/systemd/system/orcan-mail-backup.service /etc/systemd/system/orcan-mail-backup.timer; do
  [[ ! -e "$p" ]] || { echo "Existing path: $p. Refusing to overwrite. Use documented manual upgrade."; exit 1; }
done
if id orcanmail >/dev/null 2>&1 || getent group orcanmail >/dev/null 2>&1; then
  echo "Dedicated account already exists; review existing installation first."
  exit 1
fi
for cmd in python3 systemctl ss useradd curl install; do command -v "$cmd" >/dev/null || { echo "Missing command: $cmd"; exit 1; }; done
if ss -H -ltn 'sport = :8014' | grep -q .; then echo "Port 8014 in use. No changes made."; exit 1; fi
useradd --system --user-group --home-dir "$DATA" --shell /usr/sbin/nologin orcanmail
install -d -m 0755 "$APP"
install -d -m 0700 "$CONF"
install -d -m 0700 -o orcanmail -g orcanmail "$DATA" "$DATA/backups"
cp -r "$SRC/orcan" "$APP/"
find "$APP/orcan" -type d -name __pycache__ -exec rm -rf {} +
install -m 0644 "$SRC/requirements.txt" "$APP/requirements.txt"
python3 -m venv "$APP/.venv"
"$APP/.venv/bin/python" -m pip install -r "$APP/requirements.txt"
"$APP/.venv/bin/python" - "$SRC/.env.example" "$CONF/orcan-mail.env" <<'PY'
import secrets,sys
from pathlib import Path
from cryptography.fernet import Fernet
values={"ORCAN_DB":"/var/lib/orcan-mail/orcan.sqlite3",
        "ORCAN_ADMIN_PASSWORD":secrets.token_urlsafe(32),
        "ORCAN_SETTINGS_KEY":Fernet.generate_key().decode(),
        "ORCAN_INTAKE_KEY":secrets.token_urlsafe(40),
        "ORCAN_SEND_ENABLED":"false"}
source=Path(sys.argv[1]).read_text()
lines=[]
for line in source.splitlines():
    key=line.split("=",1)[0]
    lines.append(key+"="+values.pop(key) if key in values else line)
lines.extend(k+"="+v for k,v in values.items())
Path(sys.argv[2]).write_text("\n".join(lines)+"\n")
PY
chmod 0600 "$CONF/orcan-mail.env"
# Root owns the source and venv; the unprivileged app only writes to its data directory.
chmod -R a+rX "$APP"
for unit in orcan-mail-web.service orcan-mail-worker.service orcan-mail-backup.service orcan-mail-backup.timer; do
  install -m 0644 "$SRC/deploy/$unit" "/etc/systemd/system/$unit"
done
systemctl daemon-reload
systemctl enable --now orcan-mail-web.service orcan-mail-worker.service orcan-mail-backup.timer
for _ in $(seq 1 15); do
  if curl -fsS --max-time 2 http://127.0.0.1:8014/health >/dev/null; then
    echo "Orcan Mail web health check passed. Live sending is OFF."
    echo "Admin credentials: sudo grep '^ORCAN_ADMIN_PASSWORD=' /etc/orcan-mail/orcan-mail.env"
    echo "Configure HTTPS using deploy/nginx.conf.example. Existing Nginx was not changed."
    exit 0
  fi
  sleep 2
done
echo "Health check failed. Inspect journalctl -u orcan-mail-web -u orcan-mail-worker."
echo "Partial installation may exist. Live sending is OFF; do not rerun over it."
exit 1
