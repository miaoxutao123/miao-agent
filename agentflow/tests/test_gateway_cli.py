"""CLI tests with a synthetic terminal and an in-memory gateway."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2] / "scripts"), *sys.path]):
    import gateway_setup as cli


class GatewayCli(unittest.TestCase):
    def interact(self, answers, *args, available=True):
        calls = []

        def exchange(_, request):
            calls.append(request)
            if request["action"] == "models":
                return dict(ok=available, message="discovery", models=["one", "two", "three"],
                            protocol="openai_responses", base_url="https://example.invalid/v1")
            return dict(ok=True, message="saved")

        out = io.StringIO()
        with (patch.object(sys, "argv", ["gateway_setup.py", *args]),
              patch.object(sys.stdin, "isatty", return_value=True),
              patch("builtins.input", side_effect=answers),
              patch.object(cli, "getpass", return_value="synthetic-secret"),
              patch.object(cli, "settings_file", return_value=Path("unused")),
              patch.object(cli, "exchange", exchange), redirect_stdout(out)):
            cli.main()
        self.assertNotIn("synthetic-secret", out.getvalue())
        return calls

    def test_auto_detect_and_deduplicate_selection_in_order(self):
        calls = self.interact(["https://example.invalid", "http://127.0.0.1:10808", "", "",
                               "0,5", "3，1 3", "", "y", "y"])
        self.assertEqual([r["action"] for r in calls], ["models", "test", "add_models"])
        self.assertEqual(calls[0]["profile"]["protocol"], "auto")
        self.assertEqual(calls[1]["profile"]["model"], "three")
        batch = calls[-1]
        self.assertEqual(batch["models"], ["three", "one"])
        self.assertTrue(batch["activate"])
        profile = batch["profile"]
        self.assertEqual(profile["alias"], "")
        self.assertEqual(profile["protocol"], "openai_responses")
        self.assertEqual(profile["base_url"], "https://example.invalid/v1")
        self.assertEqual(profile["proxy"], "http://127.0.0.1:10808")
        self.assertEqual(profile["api_key"], "synthetic-secret")

    def test_manual_ids_after_discovery_failure(self):
        calls = self.interact(["https://example.invalid", "", "4", "y", "alpha,beta", "n", "", "s"],
                              "add", available=False)
        self.assertEqual([r["action"] for r in calls], ["models", "add_models"])
        self.assertEqual(calls[-1]["models"], ["alpha", "beta"])
        self.assertFalse(calls[-1]["activate"])
        self.assertEqual(calls[-1]["profile"]["protocol"], "anthropic_messages")
        self.assertFalse(calls[-1]["profile"]["tools"])

    def test_cancel_with_no_gateway_calls(self):
        self.assertEqual(self.interact(["https://example.invalid", "", "6", "n", "demo", "", "", ""]), [])
