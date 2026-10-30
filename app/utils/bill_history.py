"""Prefer reviewed bills over their best-effort monthly chart snapshots."""

from typing import Any, Iterable


def merge_bill_history(history: Iterable[dict[str, Any]], bills: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    by_month = {(row["user_id"], row["month"]): dict(row) for row in history}
    for bill in bills:
        by_month[(bill["user_id"], bill["billing_month"])] = dict(
            id=bill["id"], user_id=bill["user_id"], month=bill["billing_month"],
            kwh=bill["kwh"], cost_php=bill["amount_due_php"],
            rate_php_kwh=bill["amount_due_php"] / bill["kwh"] if bill["kwh"] else None,
            created_at=bill.get("created_at"), source_bill_id=bill["id"], is_bill_linked=True,
        )
    return sorted(by_month.values(), key=lambda row: (row["user_id"], row["month"]))
