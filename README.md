# logsbee-user
## Transactional email delivery

`EMAIL_DELIVERY_MODE=internal` uses the configured SMTP or Mailjet provider. With `external`, this API submits registration, verification, login, recovery, security challenge, invitation and scheduled notification emails to the LogsBee Email Service. OTP generation and verification remain in the identity database. A successful submission means the queue accepted the email for delivery.

1. Start the centralized API on port 8090 and its worker using the centralized README. Choose the mock test provider or local Mailpit and use disposable data.
2. Register a dedicated `logsbee-user` identity with issuer `logsbee-user`, product `logsbee`, default audience `logsbee-email-service` and only `email:send`. Use a unique key ID and mount the private PEM outside the checkout, readable only by the process. Set the service URL, identity and key settings from `.env.example`. For local loopback HTTP, explicitly enable `EMAIL_SERVICE_ALLOW_LOCAL_HTTP`.
3. Start the identity API on port 8000 with `python -m uvicorn main:app --host 127.0.0.1 --port 8000` from its own virtual environment. Use a new test registration or password recovery request and check the local worker or sink. Run `python -m pytest -q tests/test_external_email_client.py tests/test_account_security_v1.py` for provider-free tests.

Configure the security CRON separately when it runs outside the API process. Set `FRONTEND_APP_URL` to the HTTPS browser app origin when registration expiration reminders are enabled. Use TLS in production and rotate keys by registering the new public key, updating the private mount and key ID, restarting callers, then revoking the previous key.

Check the registered product, issuer, key ID and permission on authentication errors. A timeout can leave an email queued, so normal resend cooldowns still apply. For manual rollback, restore `EMAIL_DELIVERY_MODE=internal` on each caller process with its existing provider credentials and restart it. Review pending centralized work during the cutover to avoid duplicate sends.
