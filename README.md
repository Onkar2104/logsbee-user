# logsbee-user
## Transactional email delivery

`EMAIL_DELIVERY_MODE=internal` uses the configured SMTP or Mailjet provider. With `external`, this API submits registration, verification, login, recovery, security challenge, invitation and scheduled notification emails to the LogsBee Email Service. OTP generation and verification remain in the identity database. A successful submission means the queue accepted the email for delivery.

1. Start the centralized API on port 8090 and its worker using the centralized README. Choose the mock test provider or local Mailpit and use disposable data.
2. Register a dedicated `logsbee-user` identity with issuer `logsbee-user`, product `logsbee`, default audience `logsbee-email-service` and only `email:send`. Use a unique key ID and mount the private PEM outside the checkout, readable only by the process. Set the service URL, identity and key settings from `.env.example`. For local loopback HTTP, explicitly enable `EMAIL_SERVICE_ALLOW_LOCAL_HTTP`.
3. Start the identity API on port 8000 with `python -m uvicorn main:app --host 127.0.0.1 --port 8000` from its own virtual environment. Use a new test registration or password recovery request and check the local worker or sink. Run `python -m pytest -q tests/test_external_email_client.py tests/test_account_security_v1.py` for provider-free tests.

Configure the security CRON separately when it runs outside the API process. Set `FRONTEND_APP_URL` to the HTTPS browser app origin when registration expiration reminders are enabled. Use TLS in production and rotate keys by registering the new public key, updating the private mount and key ID, restarting callers, then revoking the previous key.

Check the registered product, issuer, key ID and permission on authentication errors. A timeout can leave an email queued, so normal resend cooldowns still apply. For manual rollback, restore `EMAIL_DELIVERY_MODE=internal` on each caller process with its existing provider credentials and restart it. Review pending centralized work during the cutover to avoid duplicate sends.

## Swagger response contracts for UI developers

Run the service locally from its own virtual environment with the normal local
database configuration, then open:

- Swagger UI: http://127.0.0.1:8000/docs
- OpenAPI JSON: http://127.0.0.1:8000/openapi.json
- ReDoc: http://127.0.0.1:8000/redoc

Every public operation documents its success payload (or the conflict response
for disabled legacy two-factor operations), with named schemas, nullable fields,
UUID/date-time formats, and applicable HTTP error responses. Existing response
serialization and status codes are preserved. New schemas in
`schemas/response_schema.py` are OpenAPI-only for previously untyped endpoints;
they intentionally do not filter or coerce existing runtime payloads.

### Integration rules

- Read the HTTP status first. For normal HTTP errors, read `detail`.
- A 422 can contain a string `detail` or an array of field errors with
  `type`, `loc`, and `msg`; do not expect raw submitted values.
- A 429 may contain `detail` (verification cooldown) or `error` (SlowAPI).
  Respect cooldowns and do not retry automatically.
- An unhandled server error or an upstream gateway may return non-JSON.
  Use a generic UI message when the body cannot be parsed safely.
- Do not infer business behavior by matching English error or success messages.
- The managed browser password route returns either a two-factor challenge
  or an access token. Refresh credentials are only in an HttpOnly cookie,
  not JSON. Legacy login and refresh use their existing separate contracts.
- Paginated employee, invitation and assignment results include `total_pages`;
  session and security activity pagination does not. Use `has_next` and
  `has_previous` for navigation.
- `verification_email_sent` indicates transport acceptance, not inbox delivery.
  Password recovery and registration resend messages deliberately avoid
  confirming whether an account exists.
- The internal reminder lookup stays excluded from the public Swagger schema.
- The old two-factor routes return 409; use the password-confirmed security flow.

Run `python -m pytest -q tests/test_openapi_response_contracts.py` to verify
the documented operations without starting the application or contacting a
database or email provider. Full regression tests should use disposable test data.

## Standardized API errors

Successful response bodies, no-content responses, file downloads and redirects keep their existing formats. HTTP errors have a common envelope: `success: false`, `code`, `message`, `data: null`, legacy `detail`, `errors` (safe field issues), and a UUID `request_id`. The HTTP status remains authoritative. The legacy `detail` remains a string, validation array or supported structured object; internal 5xx and unsafe diagnostics are deliberately replaced with generic messages. Validation entries no longer echo submitted values or context, and custom validator text is normalized to safe messages. SlowAPI rate-limit errors retain the legacy `error` field where applicable.

All application HTTP responses include `X-Request-ID` (a validated UUID from the caller or a generated UUID); CORS exposes it. Use the error code for program logic and the safe message for UI feedback. Error logs include the request ID and status or exception class, without raw body, query, authorization or provider details. Proxies and disconnected networks may return non-JSON errors or no request ID. A timed-out write does not prove that the operation failed; verify its outcome before retrying.

Feature-specific codes are set explicitly at selected business-error call sites; other failures use status-based codes. No database migration or configuration changes are required. Run:
```powershell
python -m pytest -q tests/test_standardized_api_errors.py tests/test_openapi_response_contracts.py
```
and the complete regression suite before deployment.
