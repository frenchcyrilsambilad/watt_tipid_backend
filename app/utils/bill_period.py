"""One billing-day policy for reviewed bills, advice and challenge snapshots."""

from datetime import date


def bill_period_days(start: date | str, end: date | str, printed_days: int | None = None) -> int:
    first = date.fromisoformat(start) if isinstance(start, str) else start
    last = date.fromisoformat(end) if isinstance(end, str) else end
    span = (last - first).days
    if not 0 <= span <= 62:
        raise ValueError("A billing period must run forwards and span at most 62 days")
    if printed_days is not None:
        # Meter-reading boundaries can give a printed day count one less than
        # an inclusive calendar count. Neither convention is silently inferred.
        if printed_days not in {max(1, span), span + 1}:
            raise ValueError("Billing days must match the bill's period dates")
        return printed_days
    return span + 1  # Preserve legacy records and clients without a printed count.
