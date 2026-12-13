from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest


PACKAGE = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("verify_e0_review_v2", PACKAGE / "scripts/verify_e0_review_v2.py")
verifier = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(verifier)


class E0ReviewV2Tests(unittest.TestCase):
    def test_v2_rejects_new_knowledge_without_upgrading_review_identity(self):
        with self.assertRaisesRegex(ValueError, "source drift"):
            verifier.verify()


if __name__ == "__main__":
    unittest.main()
