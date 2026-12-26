"""Only accept a recovery run if the next batch really started after the restart."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2] / "scripts"), *sys.path]):
    from night_watch_check import verdict


class NightWatchTests(unittest.TestCase):
    def test_restart_must_precede_the_next_batch(self):
        report = {"max_gap_s": 8, "restarts": [], "waves": [
            {"first_event": "2026-12-24T23:10:03+08:00"}, {"first_event": "2026-12-24T23:11:08+08:00"}]}
        self.assertEqual(verdict(report, None), "passed")
        self.assertEqual(verdict(report, 1), "missed_restart")
        restart = {"at": "2026-12-24T23:12:07+08:00", "type": "planned", "after_batches": 1}
        report["restarts"].append(restart)
        self.assertEqual(verdict(report, 1), "missed_restart")
        restart["at"] = "2026-12-24T23:10:45+08:00"
        self.assertEqual(verdict(report, 1), "passed")
        report["max_gap_s"] = 91
        self.assertEqual(verdict(report, 1), "gap")
