"""Fail-closed, credential-free validation of scheduled and manual worker runs."""
import os


def validate(ref, event, mode, manual, active, worker, provider, retention, delivery_mode="internal"):
    if ref != "refs/heads/main":
        raise ValueError("Only main may execute the production worker")
    if event == "workflow_dispatch":
        if manual != "true":
            raise ValueError("SECURITY_CRON_MANUAL_ENABLED must be true")
        if mode not in {"dry-run", "apply", "lock-test"}:
            raise ValueError("Unsupported manual execution mode")
    elif event == "schedule":
        if active != "true" or mode != "apply":
            raise ValueError("Scheduled apply requires SECURITY_CRON_ACTIVE=true")
    else:
        raise ValueError("Unsupported workflow event")
    if delivery_mode not in {"internal", "external"}:
        raise ValueError("EMAIL_DELIVERY_MODE must be internal or external")
    if mode == "apply":
        if worker != "true":
            raise ValueError("SECURITY_NOTIFICATION_WORKER_ENABLED must be true")
        if delivery_mode == "internal" and provider not in {"mailjet", "smtp"}:
            raise ValueError("SECURITY_CRON_EMAIL_PROVIDER must be mailjet or smtp")
    if not retention.isascii() or not retention.isdecimal() or int(retention) <= 0:
        raise ValueError("SECURITY_ACTIVITY_RETENTION_DAYS must be a positive integer")


def main():
    keys = ("REF", "EVENT", "MODE", "MANUAL", "ACTIVE", "WORKER", "PROVIDER", "RETENTION", "DELIVERY_MODE")
    values = [os.environ.get("CRON_" + key, "") for key in keys[:-1]]
    values.append(os.environ.get("CRON_DELIVERY_MODE", "internal"))
    for key, value in zip(keys, values):
        # Do not echo arbitrary variable contents or allow workflow command injection.
        allowed = {"true", "false", "refs/heads/main", "workflow_dispatch", "schedule",
                   "dry-run", "apply", "lock-test", "smtp", "mailjet", "internal", "external"}
        safe = value if value in allowed or (key == "RETENTION" and value.isascii() and value.isdecimal()) else ("<unset>" if not value else "<invalid>")
        print(f"{key}: {safe}")
    try:
        validate(*values)
    except ValueError as exc:
        raise SystemExit(f"Configuration rejected: {exc}") from None
    print("Execution configuration validated")


if __name__ == "__main__":
    main()
