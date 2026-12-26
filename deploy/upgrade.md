# Upgrade an existing installation
Do not run the fresh installer against an existing Orcan Mail install.

1. Pause sending in the dashboard and set ORCAN_SEND_ENABLED=false in the protected environment.
2. Stop both Orcan Mail services and the backup timer. Do not stop unrelated services.
3. Preserve the entire old application directory and back up the database, including WAL state (or use the verified backup command before stopping). Preserve the encryption key and environment separately. Restrict access to backups.
4. Stage a reviewed checkout in a new directory. Create a fresh virtual environment, install requirements and run the test suite there with a temporary test database and sending disabled.
5. Replace only the Orcan Mail application directory after confirming all paths and ownership. Apply reviewed unit changes and daemon-reload. Start the web service, then the worker and timer. Check health and dashboard readiness. Test the dedicated mailbox without real campaign recipients.
6. To roll back, stop both services and timer, restore the old application and matching database backup, preserve the original encryption key, and keep live sending disabled. Reconcile any real delivery that occurred after the backup; never blindly resend an interrupted or previously accepted message.
7. Enable sending only after checking the current permissions, template, suppression list, SPF/DKIM/DMARC and a controlled provider test. Explicitly resume in the dashboard.
