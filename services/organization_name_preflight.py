"""Read-only duplicate-name report for migration 0005; never updates data."""
from collections import defaultdict
import json

from core.database import engine
from sqlalchemy import MetaData, Table, select

from services.organization_name import normalize_organization_name


def find_conflicts(connection):
    accounts = Table("accounts", MetaData(), autoload_with=connection)
    grouped = defaultdict(list)
    invalid = []
    for account_id, name in connection.execute(
        select(accounts.c.account_id, accounts.c.name).order_by(accounts.c.account_id)
    ):
        try:
            display, key = normalize_organization_name(name)
        except ValueError as exc:
            invalid.append({"account_id": str(account_id), "name": name, "reason": str(exc)})
            continue
        grouped[key].append({"account_id": str(account_id), "name": display})
    conflicts = {key: rows for key, rows in grouped.items() if len(rows) > 1}
    return conflicts, invalid


def main():
    with engine.connect() as connection:
        conflicts, invalid = find_conflicts(connection)
    report = {"duplicate_names": conflicts, "invalid_names": invalid}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if conflicts or invalid:
        raise SystemExit(1)
    print("No normalized organization-name conflicts found.")


if __name__ == "__main__":
    main()
