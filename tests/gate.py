"""Run exactly the numbered acceptance suite. Missing, skipped and duplicate cases fail."""

import os
import re
import sys
import unittest
from collections import Counter
from pathlib import Path

root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))
if not os.getenv("VOX_TEST_WORKER"):
    raise SystemExit("Set VOX_TEST_WORKER to the compiled Linux comparator")


def flatten(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from flatten(test)
        else:
            yield test


suite = unittest.defaultTestLoader.discover(str(root / "tests"), pattern="test_acceptance.py")
ids = [case.id() for case in flatten(suite)]
actual = Counter(m[1] for name in ids if (m := re.search(r"\.test_(A\d\d)_", name)))
expected = Counter(f"A{i:02}" for i in range(1, 33))
if actual != expected or len(ids) != 32:
    raise SystemExit(f"Invalid inventory: {ids}")
result = unittest.TextTestRunner(verbosity=2).run(suite)
if not result.wasSuccessful() or result.skipped or result.expectedFailures or result.testsRun != 32:
    raise SystemExit(1)
print("A01–A32: 32 passed, no skips")
