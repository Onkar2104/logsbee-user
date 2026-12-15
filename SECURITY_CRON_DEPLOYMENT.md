# Identity security notification scheduling

The worker sends security alerts, retries failed deliveries with existing backoff, and deletes security activity older than the configured retention period (90 days by default). It is separate from all DocsBee backend jobs. No HTTP keep-alive traffic or new Render paid cron service is required.

## Local development

After pulling the feature branch, run:
```powershell
python -m pytest -q
python -m alembic check
python -m pip check
python -m services.security_notification_worker --dry-run
```

Set SECURITY_NOTIFICATION_WORKER_ENABLED=true only for the intended development database and run python -m services.security_notification_worker to send queued mail and apply retention. The CLI exits nonzero if delivery fails; future scheduled runs retry according to the existing backoff. A busy worker returns status already_running without executing a second cycle. SQLite unit tests exercise the cycle, not real advisory locks. Test concurrent workers on disposable MySQL and PostgreSQL before production.

## Production rollout (separate approval)

Do not enable production until the branch is reviewed and merged by the owner, migrations are applied, PostgreSQL backup/restore readiness is confirmed, and actual cookie deployment and regression checks pass. GitHub scheduled workflows run from the default branch. No workflow automatically applies migrations. Use a direct external PostgreSQL connection (not a transaction-pooling proxy) with TLS, preferably sslmode=verify-full with the appropriate trusted CA. Restrict database access as supported by the host. Do not put credentials into source or logs. Use a dedicated least-privilege database login for the worker with necessary read/write/delete privileges on the security tables, read privileges on users and alembic_version. The JWT setting is required by shared application config but this worker does not authenticate requests; use a separate random placeholder secret instead of the application's signing secret.

In repository Settings > Environments create identity-security-cron, restricting deployment to main where supported. Configure secrets for that environment:
- SECURITY_CRON_DATABASE_URL (external identity PostgreSQL URL, not the DocsBee database)
- SECURITY_CRON_JWT_SECRET_KEY (random worker-only value)
- SECURITY_CRON_MAILJET_APIKEY_PUBLIC, SECURITY_CRON_MAILJET_APIKEY_PRIVATE, SECURITY_CRON_MAILJET_SENDER_EMAIL for Mailjet
- SECURITY_CRON_GMAIL_ADDRESS, SECURITY_CRON_GMAIL_APP_PASSWORD for SMTP, if selected

Configure Actions repository variables:
- SECURITY_CRON_ACTIVE=false
- SECURITY_CRON_MANUAL_ENABLED=false
- SECURITY_NOTIFICATION_WORKER_ENABLED=false
- REGISTRATION_CLEANUP_ENABLED=false
- REGISTRATION_EXPIRATION_REMINDER_ENABLED=false
- REGISTRATION_RESERVATION_HOURS=24
- REGISTRATION_EXPIRATION_REMINDER_MINUTES=60
- SECURITY_ACTIVITY_RETENTION_DAYS=90
- SECURITY_CRON_EMAIL_PROVIDER=mailjet (or smtp; optionally SECURITY_CRON_SMTP_HOST and SECURITY_CRON_SMTP_PORT)

Enable only manual dry-run first by setting SECURITY_CRON_MANUAL_ENABLED=true. Dispatch mode dry-run on main and verify output. It does not send mail or change rows. Verify actual retention and registration candidates before approving apply. Dispatch lock-test on main while the worker is idle. It checks PostgreSQL advisory lock contention across independent connections, survival across commit and release/reacquisition; it sends no mail and changes no records. Manual runs on main now report configuration values and fail explicitly before dependency installation or database access if invalid; disabled schedules still skip. Enable each worker flag only after approval, then dispatch apply and verify results. Finally enable SECURITY_CRON_ACTIVE=true only after approving the runner budget.

## Schedule and free allowance

Default UTC schedule is every 10 minutes (4,320 runs per 30 days). GitHub schedules may be delayed or dropped. Budget for rounded runner duration, existing DocsBee workflows and other repository usage. Set a zero additional-spend budget with stop usage where supported. No paid service is provisioned. Scheduling remains opt-in.

## Stop and monitor

Set SECURITY_CRON_ACTIVE=false and SECURITY_CRON_MANUAL_ENABLED=false and all worker flags to false to stop future workflow runs. Running jobs may complete. Local CLI flags are independent; disable local workers separately. Monitor GitHub job summaries and email provider delivery logs. Database advisory locks prevent overlapping worker cycles, but provider acceptance followed by a crash before database commit can still lead to redelivery; exactly-once external delivery is not guaranteed. Never run through a transaction-pooling connection.

Manual registration job commands (after pointing `DATABASE_URL` to a disposable local/test database):

```powershell
$env:REGISTRATION_CLEANUP_ENABLED = 'true'
$env:REGISTRATION_EXPIRATION_REMINDER_ENABLED = 'true'
python -m services.security_notification_worker --dry-run
python -m services.security_notification_worker
```

Dry-run reports eligible registrations and reminders without sending email or changing rows. Apply uses the shared PostgreSQL advisory lock. Production CRON remains disabled during development.

## Centralized email mode

In the `identity-security-cron` environment, set `SECURITY_CRON_EMAIL_DELIVERY_MODE=external`, `EMAIL_SERVICE_BASE_URL` to the HTTPS API root ending in `/api/v1`, and the registered identity through `EMAIL_SERVICE_CLIENT_NAME` and `EMAIL_SERVICE_KEY_ID`. `EMAIL_SERVICE_TIMEOUT_SECONDS` defaults to 5 seconds. Set the private PEM as the environment secret `EMAIL_SERVICE_PRIVATE_KEY_PEM`. The runner exposes it through a restricted temporary file for the duration of the job. Use the identity backend's registered product and the `email:send` permission. Set `FRONTEND_APP_URL` when registration expiration reminders are enabled. Existing schedules and job flags still govern submissions. Queued rows record successful submission without setting the delivery timestamp.
