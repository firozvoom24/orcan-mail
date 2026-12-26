# Orcan Mail

A small, self-hosted business marketing application for Orcan AI Commerce. All genuine businesses are in scope, regardless of size, industry, online/offline status or marketplace presence. No lead scoring, qualification or CRM pipeline.

## V1 foundation
- Password-protected dashboard, business records, contacts, template editor and activity counts.
- Scheduled discovery from an operator-authorized business directory JSON feed. Discovery records business names and websites only; it does not harvest email addresses.
- Import contacts with documented permission to receive marketing. Discovered business status is independent of mailing permission.
- SMTP delivery worker, explicit live-send switch, configurable daily cap, deduplication, suppression and signed-by-random-token unsubscribe links.
- One introduction per contact; ambiguous delivery failures require reconciliation instead of automatic retries.
- IMAP and AI reply/follow-up automation are planned, not implemented in this first commit.

## Local setup (Python 3.11+)
```sh
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Set a long random ORCAN_ADMIN_PASSWORD in .env.
uvicorn orcan.app:app --host 127.0.0.1 --port 8000
```
Open http://127.0.0.1:8000 and sign in using username admin and the password in .env.

In another terminal, run `python -m orcan.worker`. Both processes use the same database and .env. One worker process only in V1. Configure the email template in the dashboard. Email sending defaults to OFF. Before enabling, set verified sender SMTP credentials, a real HTTPS public URL, a business postal/contact footer, check SPF/DKIM/DMARC and provider limits, and verify permission records. Never import purchased or scraped email lists as opted in. Do not store credentials in Git.

Optional discovery: set ORCAN_DIRECTORY_URL to an HTTPS JSON feed you are authorized to consume, or ORCAN_DIRECTORY_FILE to an authorized local JSON file. Example:
```json
[{"name":"Example Shop","website":"https://example.com","is_business":true}]
```
The worker refreshes the directory periodically. Discovery does not enroll businesses in email campaigns. Import permissioned business contact records through the dashboard.

Tests: `python -m unittest discover -s tests -v`.

For production run behind HTTPS (Nginx), protect .env and the SQLite database, restrict admin access, use a separate sender mailbox, and back up the database. SQLite is used for a lightweight first release; MySQL migration is a later option if needed. SMTP acceptance is not confirmed delivery. Live sending, IMAP bounce processing, and production hardening must be validated before launch.
