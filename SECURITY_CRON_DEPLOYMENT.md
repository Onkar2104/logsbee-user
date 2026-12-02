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
- SECURITY_ACTIVITY_RETENTION_DAYS=90
- SECURITY_CRON_EMAIL_PROVIDER=mailjet (or smtp; optionally SECURITY_CRON_SMTP_HOST and SECURITY_CRON_SMTP_PORT)

Enable only manual dry-run first by setting SECURITY_CRON_MANUAL_ENABLED=true. Dispatch mode dry-run on main and verify output. It does not send mail or delete data. Verify actual retention candidates and test delivery against disposable records before approving apply. Enable SECURITY_NOTIFICATION_WORKER_ENABLED=true only after approval; dispatch apply and verify results. Finally enable SECURITY_CRON_ACTIVE=true only after approving the runner budget.

## Schedule and free allowance

Default UTC schedule is minute 2,7,12,...57 every hour (five minutes). GitHub schedules can be delayed or dropped. 8,640 runs per 30 days can exceed private repository included runner minutes; this schedule is NOT guaranteed free. To stay within the available allowance, edit the workflow schedule before enabling, e.g. '2,32 * * * *' (1,440 runs/month) or '2 * * * *' (720 runs/month), and budget for duration, existing DocsBee workflows and other repository usage. Set a zero additional-spend budget with stop usage where supported. No paid service is provisioned by this change. The workflow is disabled by default regardless of the schedule.

## Stop and monitor

Set SECURITY_CRON_ACTIVE=false and SECURITY_CRON_MANUAL_ENABLED=false and SECURITY_NOTIFICATION_WORKER_ENABLED=false to stop future workflow runs. Running jobs may complete. Local CLI flags are independent; disable local workers separately. Monitor GitHub job summaries and email provider delivery logs. Database advisory locks prevent overlapping worker cycles, but provider acceptance followed by a crash before database commit can still lead to redelivery; exactly-once external delivery is not guaranteed. Never run through a transaction-pooling connection.
