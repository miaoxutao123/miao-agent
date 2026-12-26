"""Streak detection for consecutive high-cost days per device."""

import datetime
import report


def streaks(text, price, threshold):
    """Find maximal streaks of consecutive days where daily cost exceeds threshold.

    Args:
        text: CSV string passed through to report.summarize.
        price: Non-negative integer price in cents per kWh.
        threshold: Non-negative integer cents; a day's cost must be
            strictly greater than this value to count.

    Returns:
        List of dicts with keys device, first, last (YYYY-MM-DD strings,
        inclusive), and cents (sum of daily costs in the streak), sorted
        by device then first date.  Only streaks of at least two
        consecutive days are returned.

    Raises:
        ValueError: On invalid threshold, invalid price, or upstream
            validation errors from report.summarize.
    """
    if isinstance(threshold, bool) or not isinstance(threshold, int):
        raise ValueError("threshold must be a non-negative integer")
    if threshold < 0:
        raise ValueError("threshold must be non-negative")

    summary = report.summarize(text, price)
    daily = summary["daily"]

    if not daily:
        return []

    by_device = {}
    for entry in daily:
        dev = entry["device"]
        if dev not in by_device:
            by_device[dev] = []
        by_device[dev].append(entry)

    result = []
    for device in sorted(by_device):
        entries = sorted(by_device[device], key=lambda e: e["day"])
        streak_start = None
        streak_end = None
        streak_cents = 0
        streak_len = 0

        for entry in entries:
            day = entry["day"]
            cents = entry["cents"]

            if cents > threshold:
                if streak_start is None:
                    streak_start = day
                    streak_end = day
                    streak_cents = cents
                    streak_len = 1
                else:
                    prev = datetime.date.fromisoformat(streak_end)
                    curr = datetime.date.fromisoformat(day)
                    if (curr - prev).days == 1:
                        streak_end = day
                        streak_cents += cents
                        streak_len += 1
                    else:
                        if streak_len >= 2:
                            result.append({
                                "device": device,
                                "first": streak_start,
                                "last": streak_end,
                                "cents": streak_cents,
                            })
                        streak_start = day
                        streak_end = day
                        streak_cents = cents
                        streak_len = 1
            else:
                if streak_start is not None:
                    if streak_len >= 2:
                        result.append({
                            "device": device,
                            "first": streak_start,
                            "last": streak_end,
                            "cents": streak_cents,
                        })
                    streak_start = None
                    streak_end = None
                    streak_cents = 0
                    streak_len = 0

        if streak_start is not None and streak_len >= 2:
            result.append({
                "device": device,
                "first": streak_start,
                "last": streak_end,
                "cents": streak_cents,
            })

    return result
