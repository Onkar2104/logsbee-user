import pytest
from services.security_cron_guard import validate


BASE = dict(ref="refs/heads/main", event="workflow_dispatch", mode="apply",
            manual="true", active="false", worker="true", provider="mailjet", retention="90")


@pytest.mark.parametrize("changes", [
    {},
    {"mode": "dry-run", "worker": "false", "provider": ""},
    {"mode": "lock-test", "worker": "false"},
    {"event": "schedule", "active": "true", "manual": "false"},
    {"provider": "smtp"},
    {"delivery_mode": "external", "provider": ""},
])
def test_valid_modes(changes):
    validate(**(BASE | changes))


@pytest.mark.parametrize("changes", [
    {"ref": "refs/heads/feature"},
    {"manual": "false"},
    {"worker": "false"},
    {"worker": ""},
    {"mode": "invalid"},
    {"provider": ""},
    {"delivery_mode": "invalid"},
    {"event": "schedule", "active": "false"},
    {"event": "schedule", "active": "true", "mode": "dry-run"},
    {"event": "push"},
    {"retention": "0"},
    {"retention": "-1"},
    {"retention": "abc"},
])
def test_invalid_configuration_fails_closed(changes):
    with pytest.raises(ValueError):
        validate(**(BASE | changes))
