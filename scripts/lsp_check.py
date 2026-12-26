"""Exercise real packaged language servers, independent of the gateway and model."""
import argparse
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agentflow"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", action="store_true", help="require gopls and rust-analyzer")
    args = parser.parse_args()
    os.environ["MIAO_REQUIRE_LSP"] = "1"
    if args.native:
        os.environ["MIAO_REQUIRE_NATIVE_LSP"] = "1"
    suite = unittest.defaultTestLoader.discover(str(ROOT / "agentflow/tests"), pattern="test_lsp.py")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful() or not result.testsRun or (args.native and result.skipped):
        raise SystemExit(1)
    print("PASS Pyright + TypeScript + JavaScript, UTF-16, diagnostics and worktree isolation")
    if args.native:
        print("PASS gopls + rust-analyzer, definition, references, hover and dependency updates")
