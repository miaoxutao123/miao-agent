"""Inspect the finished, unpublished synthetic watch_check group without posting."""
from pathlib import Path

from adaptive_clients_check import inspect


def inspect_clients(api, group, app: bool, tui: bool, shots: Path | None):
    watch = group["watch"]
    assert group["state"] == "ready_to_merge" and watch["state"] == "finished"
    assert len(watch["history"]) == watch["used"] == watch["max_approvals"] == 6
    inspect(api, group, app, tui, shots, "watch")
