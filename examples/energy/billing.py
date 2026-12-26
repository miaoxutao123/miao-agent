"""Daily billing from parsed meter records."""

from datetime import datetime, timedelta


def daily(rows, price):
    """Split rows by calendar day and compute per-device daily charges.

    rows: list of (device, start, end, watts) from meter.parse.
    price: non-negative integer cents per kWh.
    Returns list of dicts sorted by device then day.
    """
    if isinstance(price, bool) or not isinstance(price, int) or price < 0:
        raise ValueError("price must be a non-negative integer")

    agg = {}
    for device, start, end, watts in rows:
        cur = start
        while cur < end:
            day = cur.date()
            seg_end = end if day == end.date() else datetime.combine(day + timedelta(days=1), datetime.min.time())
            minutes = (seg_end - cur) // timedelta(minutes=1)
            key = (device, day)
            if key not in agg:
                agg[key] = 0
            agg[key] += watts * minutes
            cur = seg_end

    result = []
    for (device, day), wm in sorted(agg.items()):
        cents = (wm * price + 30000) // 60000
        result.append({
            "device": device,
            "day": "%04d-%02d-%02d" % (day.year, day.month, day.day),
            "watt_minutes": wm,
            "cents": cents,
        })
    return result
