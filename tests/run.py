"""Runs the tests: fast (about a second), all (with the TUI), or real (with the actual LibreLane too).

    uv run python tests/run.py [fast|all|real]
"""

import os
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).parent
SLOW = {"fast": {"test_tui", "test_real_flow"}, "all": {"test_real_flow"}, "real": set()}


def main() -> int:
    level = sys.argv[1] if len(sys.argv) > 1 else "fast"
    if level not in SLOW or len(sys.argv) > 2:
        print(__doc__)
        return 2
    if level == "real":
        os.environ["REAL_FLOW"] = "1"
    sys.path.insert(0, str(TESTS))
    names = sorted(path.stem for path in TESTS.glob("test_*.py") if path.stem not in SLOW[level])
    suite = unittest.defaultTestLoader.loadTestsFromNames(names)
    return not unittest.TextTestRunner().run(suite).wasSuccessful()


if __name__ == "__main__":
    sys.exit(main())
