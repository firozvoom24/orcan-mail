# Orcan Mail

A small, self-hosted business marketing application for Orcan AI Commerce. All genuine businesses are in scope, regardless of size, industry, online/offline status or marketplace presence. No lead scoring, qualification or CRM pipeline.

## V1 foundation
- Password-protected dashboard, business records, contacts, template editor and activity counts.
- Scheduled discovery from an operator-authorized business directory JSON feed. Discovery records business names and websites only; it does not harvest email addresses.
- Import contacts with documented permission to receive marketing. Discovered business status is independent of mailing permission.
- SMTP delivery worker, explicit live-send switch, configurable daily cap, deduplication, suppression and signed-by-random-token unsubscribe links.
- One introduction per contact; ambiguous delivery failures require reconciliation instead of automatic retries.
- IMAP inbox polling with UID tracking, duplicate detection, known-thread matching, auto-message exclusion and unsubscribe handling.
- Exact FAQ questions can receive a preapproved answer automatically; Ollama drafts other answers for review. No autonomous free-form model sending.
- Dashboard sending pause/resume, knowledge editor, inbox and counts.
- First-party confirmed-opt-in intake endpoint and offline business support without a website.
- OpenStreetMap business directory adapter (local extract or authorized Overpass provider) with scheduled discovery and source attribution.
- Dashboard SMTP, IMAP, AI, sending limit and discovery configuration, with encrypted stored passwords.
- Optional single timed follow-up for permissioned contacts, with a configurable approved template, shared sending cap and cancellation on inbound messages.
- Standard matched delivery-status notification handling and non-sending SMTP/IMAP/Ollama connection checks.
- Broad web search remains pending.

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

In another terminal, run `python -m orcan.worker`. Both processes use the same database and .env. One worker process only in V1. Configure the email template in the dashboard. Email sending defaults to OFF; the dashboard also starts paused, and must be explicitly resumed. Before enabling, set verified sender SMTP credentials, a real HTTPS public URL, a business postal/contact footer, check SPF/DKIM/DMARC and provider limits, and verify permission records. Never import purchased or scraped email lists as opted in. Do not store credentials in Git.

Optional discovery: set ORCAN_DIRECTORY_URL to an HTTPS JSON feed you are authorized to consume, or ORCAN_DIRECTORY_FILE to an authorized local JSON file. Example:
```json
[{"name":"Example Shop","website":"https://example.com","is_business":true}]
```
The worker refreshes the directory periodically. Discovery does not enroll businesses in email campaigns. Import permissioned business contact records through the dashboard.

Tests: `python -m unittest discover -s tests -v`.

For production run behind HTTPS (Nginx), protect .env and the SQLite database, restrict admin access, use a separate sender mailbox, and back up the database. SQLite is used for a lightweight first release; MySQL migration is a later option if needed. SMTP acceptance is not confirmed delivery. Live sending, IMAP bounce processing, and production hardening must be validated before launch.

## Inbox and AI
Configure IMAP_HOST, IMAP_USERNAME and IMAP_PASSWORD in .env for a dedicated mailbox; the worker uses TLS, read-only IMAP and UIDVALIDITY tracking. Existing messages are processed in batches of 50. If mailbox polling fails or catch-up is incomplete, that worker cycle sends no emails. Oversized messages need operator reconciliation. Auto-generated messages are ignored; HTML-only or unlinked messages require review. Auto-replies target only the same known contact in an existing accepted thread. The daily limit includes initial messages and replies. Delivery errors are not blindly retried.

Add approved product facts and exact question/answer pairs from the dashboard. Set ORCAN_AUTO_REPLY=true to automatically queue exact FAQ answers (at most one automatically queued/sent reply per contact per day). Set ORCAN_AI_DRAFTS=true and run a local Ollama instance with the configured model to draft responses for other recognized replies. Review/edit model drafts before approving them. No live sending is enabled by these settings alone.

The optional POST /api/intake endpoint accepts the same contact JSON as /api/contacts, with X-Orcan-Intake-Key matching the server-side ORCAN_INTAKE_KEY (at least 32 characters). Call it only from your trusted backend after genuine confirmed opt-in. Keep the key out of public pages. A business without a website may use an empty website field; offline records deduplicate on business name + source, so use a stable source identifier to distinguish different businesses with the same name.

V2 limitations: no full delivery-status notification processing; no internet-wide autonomous discovery, timed follow-ups or settings UI for secrets. The first-party intake is not a public subscription form. Do not expose the admin dashboard or credentials without HTTPS, access controls and backups. Validate SMTP, IMAP and AI against a test mailbox before enabling live sending.

## V3 settings and business discovery
Generate ORCAN_SETTINGS_KEY with the command in .env.example and keep it separate from database backups. The dashboard stores mailbox passwords using Fernet; passwords are never returned in the settings API. Empty password inputs preserve previously configured values. Non-secret fields can be edited in the dashboard; saved values override .env defaults. Saving pauses sending. ORCAN_SEND_ENABLED remains an environment-only master switch. Live delivery requires a configured dedicated IMAP mailbox, SMTP account, HTTPS URL and sender address/footer.

To discover local online/offline businesses, configure ORCAN_OSM_FILE (an Overpass JSON extract) or ORCAN_OSM_ENDPOINT (an HTTPS Overpass provider which explicitly permits your workload, including a self-hosted instance). Then turn on OpenStreetMap discovery in Settings and supply a local bounding box in south,west,north,east order for remote queries. Each scheduled query is limited to a local area and 2000 results; it does not provide complete coverage. Do not use a shared public Overpass instance for scheduled commercial workloads. OpenStreetMap data © OpenStreetMap contributors, licensed under ODbL: https://www.openstreetmap.org/copyright. Observe attribution and share-alike obligations if distributing the data. The adapter imports only business names, websites (when available) and source IDs; it does not scrape contact details or automatically enroll discovered listings. Confirmed permission is still required for email enrollment. The same business can have multiple locations; current website deduplication can collapse some of them.

Discovery runs appear in the dashboard. The worker uses the configured interval (minimum 300 seconds); an API failure is recorded and retried on the next interval, not in a tight loop.

Deployment examples are in deploy/. Use a dedicated application directory, service account, protected .env, HTTPS and backups. Do not merge or enable sending until local integration tests and provider configuration are verified.

## V4 follow-up and connection checks
Use Settings to configure an approved follow-up subject/body and a 3–30 day delay, then enable automatic follow-up only if permission covers reminders. This schedules at most one reminder after a new introduction is accepted by SMTP; existing accepted introductions are not enrolled retroactively. The template and due time are snapshotted at scheduling. Turning follow-up off cancels queued reminders; turning it on does not recreate them. Any incoming message from the same contact, opt-out, permanent bounce or correlated delayed DSN stops the reminder. The worker must complete its IMAP poll before dispatching a due reminder. Initial, reply and follow-up attempts share the daily cap. Ambiguous SMTP outcomes remain for review, not blind retry.

Standard multipart/report delivery-status reports are correlated using the exact original outgoing Message-ID and exact recipient. Matched permanent failures suppress the contact; matched delays cancel the reminder. Nonstandard/unmatched reports need review; this is not comprehensive delivery confirmation. SMTP accepted is not delivered. One-click unsubscribe headers are included; the SMTP provider must apply appropriate DKIM signing to satisfy receiver requirements.

Settings includes SMTP TLS/login, read-only IMAP access and local Ollama model checks. They use saved settings and do not send email, change a mailbox or invoke inference. These checks do not prove delivery or production readiness.

## Consolidated release: autonomous operations dashboard

- Dashboard, searchable paginated Businesses, Templates & knowledge, AI Inbox and Settings tabs.
- Seven-day UTC activity, queue counts, worker heartbeat, last successful cycle, consent sync and discovery status.
- Optional web business discovery: deploy/configure an authorized SearXNG instance with JSON output enabled, set ORCAN_SEARCH_ENDPOINT to its /search endpoint (HTTPS or loopback), enable web search and enter ordinary business search phrases in Settings. One query rotates per scheduled discovery run. Local Ollama identifies single businesses from titles/snippets; only source-grounded names and result URLs are stored. These are unverified candidates; no owner identity or contact emails are harvested, no recipient is enrolled by discovery. Directory/OSM adapters remain supported.
- Confirmed first-party consent events: POST /api/intake/event using X-Orcan-Intake-Key, or set ORCAN_CONSENT_FILE to a trusted local JSON export (at most 500 events, atomically replace file when updating). The worker syncs the file before any sending. Duplicate event IDs are idempotent; conflicting IDs or malformed records fail closed. Opt-outs remain suppressed even if the same email is imported later. Never use the intake as a substitute for obtaining permission.
- Example subscribe event: {"event_id":"form-001","action":"subscribe","name":"Example Shop","website":"","email":"owner@example.com","source":"Orcan confirmed signup","permission_evidence":"confirmed signup reference 001","opted_in":true}. Unsubscribe: {"event_id":"form-002","action":"unsubscribe","email":"owner@example.com"}.
- FAQ aliases allow approved variants including Hindi/English questions to use the existing approved automatic answers. Optional semantic FAQ matching through Ollama selects only an approved answer for a draft; unknown messages remain AI drafts requiring review. HTML-only incoming email text can be read without executing HTML. The model does not decide recipients, pricing or arbitrary sending actions.
- Backup: run python -m orcan.backup /private/backups/orcan-YYYY-MM-DD.sqlite3 with the same database environment and service permissions. It makes a consistent online copy, checks integrity and refuses to overwrite. Preserve the encryption key separately and verify restore on an isolated instance.
- Before launch: configure data source authorization, sender identity, verified opt-ins, HTTPS, mail authentication and Ollama; test with a dedicated mailbox. Worker is single-process. Search source coverage and real-world reply matching depend on available data and the model. Live sending remains disabled by default.


## Production-readiness release
- A single-worker OS lock prevents accidental concurrent workers. Startup moves interrupted SMTP attempts to review, never back to the automatic queue.
- Every worker-driven send requires a successful complete IMAP poll with unchanged settings revision. Settings updates pause delivery. A message already handed to a provider cannot be recalled.
- The dashboard now exposes paginated contact and queue views, cancellation of pending messages, permanent suppression and administrative activity without exposing tokens or passwords.
- Nonce-based script policy, frame protection and no-store responses are applied by the web server. The systemd web service suppresses access logs (including unsubscribe tokens).
- Fresh isolated Ubuntu install script, backup timer and upgrade/rollback instructions are included under deploy/.
- API integration tests cover authentication, permissions, one-click unsubscribe, queue controls and crash recovery. Use `pip install -r requirements-dev.txt` for tests.

Live provider, browser usability and Civo deployment validation are still required. All discovery sources remain separate from permissioned email enrollment. No mass unsolicited outreach is enabled.

## Workspace redesign
Server-side revocable admin sessions (eight-hour expiry, HttpOnly and SameSite cookies, HTTPS required in production), independent page navigation, six editable visual presets and HTML email alternatives. Existing templates keep plain-text style until selected. Follow-ups use a branded reminder design. All data endpoints require authentication. The public Pages version is a fictional UI-only demo.

## Ready-made Orcan campaigns
Template Studio includes six complete Orcan-branded campaigns with the original frontend logo, product diagrams, capability descriptions, personalized copy, walkthrough invitation and website CTA. The inline PNG logo is attached as a related MIME part; HTML uses email-compatible tables, escaped text, plain-text fallback and unsubscribe. Existing saved templates are not silently overwritten. New/blank editor starts with the flagship draft; select and save to activate. The invitation is to request a walkthrough and ask about current plans/offers; no unverified trial, discount or pricing commitment is advertised. Brand source: Orcan frontend assets/img/logo.png; product scope grounded in Orcan backend README and implemented marketplace modules. The public demo uses fictional data; no email is sent.
