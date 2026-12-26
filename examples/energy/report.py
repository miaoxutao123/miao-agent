import meter
import billing


def summarize(text, price):
    rows = meter.parse(text)
    daily = billing.daily(rows, price)
    total_cents = sum(item["cents"] for item in daily)
    peak = None
    if daily:
        peak = max(daily, key=lambda item: item["watt_minutes"])
    return {"daily": daily, "total_cents": total_cents, "peak": peak}
