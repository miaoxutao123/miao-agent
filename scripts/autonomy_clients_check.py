"""Read-only checks of the supplied autonomy fixture after successful replanning."""
from pathlib import Path

from adaptive_clients_check import inspect


def inspect_clients(api, group, app: bool, tui: bool, shots: Path | None):
    assert group["state"] == "ready_to_merge"
    change, = group["automations"]
    assert change["kind"] == "decompose" and change["task"] == "regions"
    assert not change["before"] and change["depends_on"] == ["seed"]
    roles = {t["id"]: t for t in group["tasks"]}
    for child in change["children"]:
        assert roles[child]["model"] == change["model"] and roles[child]["depends_on"] == ["seed"]
    assert set(roles["total"]["depends_on"]) == set(change["children"])
    inspect(api, group, app, tui, shots, "autonomy")
