# Civo / Ubuntu deployment (manual, after tests)
This is an isolated service and does not replace any existing Orcan backend.

1. Verify TCP port 8014 is free. Choose another port in both web unit and Nginx if needed.
2. Clone the reviewed branch to /opt/orcan-mail and create .venv; pip install -r requirements.txt.
3. Create a dedicated unprivileged system user/group orcanmail with no login and directory /var/lib/orcan-mail, owned by that user, mode 0700.
4. Copy .env.example to /etc/orcan-mail/orcan-mail.env (root-owned, mode 0600); systemd reads this file. Set ORCAN_DB=/var/lib/orcan-mail/orcan.sqlite3, a strong admin password and a generated ORCAN_SETTINGS_KEY. Keep ORCAN_SEND_ENABLED=false during testing. Preserve the key for restores. Optional OSM extract must be readable by the service user.
5. Install both .service files in /etc/systemd/system; run systemctl daemon-reload, then systemctl enable --now orcan-mail-web orcan-mail-worker. Check systemctl status and journalctl.
6. Configure DNS, obtain a certificate, adapt nginx.conf.example and verify nginx -t before reload. Do not overwrite existing site configs. Restrict dashboard and API admin access via VPN/IP allowlist if possible, keeping intended unsubscribe URLs reachable. Configure a reverse proxy rate limit and avoid logging private message content and tokens.
7. Configure a dedicated sender/IMAP test mailbox from the dashboard. Verify domain authentication, opt-in intake and sample message handling. Enable the master switch and restart both services only after review; explicitly resume sending in the dashboard.
8. Back up SQLite using its online backup API or stop both services before copying the database and associated state. Protect backups and keep the encryption key separately.


## Consolidated release setup
For optional web discovery, run a separately managed authorized SearXNG service with JSON enabled; configure ORCAN_SEARCH_ENDPOINT in the protected environment and enable search phrases from the dashboard. No bundled search server is installed automatically. For consent sync, place a confirmed first-party event export in a directory readable by the worker, set ORCAN_CONSENT_FILE, and replace the file atomically. Keep both sources outside Git and do not use purchased or scraped addresses. Monitor the dashboard heartbeat, inbox and daily attempts. The online backup module can be run by the service account against the database; keep backups private and do not restore over a running service.


## Fresh installation shortcut
From a reviewed checkout on Ubuntu with Python venv support:
```sh
sudo bash deploy/install.sh
```
The script refuses to overwrite existing application, data, environment or systemd files. It does not install system packages, configure DNS, modify Nginx or enable live sending. It creates an isolated service account, generates credentials locally and starts web/worker plus a daily private backup timer (retains 14 recent backups). If interrupted, inspect and reconcile the partial installation; do not rerun blindly. See upgrade.md for existing installations. Keep an encrypted off-server backup of the database and encryption key separately; local backups do not protect against host loss.
