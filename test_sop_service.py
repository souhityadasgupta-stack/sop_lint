#!/usr/bin/env python3
"""Standard-library unittest coverage for sop_service.run_check."""

import tempfile
import unittest
from pathlib import Path

from sop_service import run_check
from test_sop_lint import ledger_md, rule, sop_md


class TestRunCheck(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="sop_service_test_")
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)

        self.sop_personal = root / "personal_sop.md"
        self.sop_personal.write_text(sop_md(), encoding="utf-8")
        self.sop_client = root / "client_sop.md"
        self.sop_client.write_text(
            sop_md(mode="CLIENT", with_4a=True), encoding="utf-8"
        )
        self.personal_ledger = root / "personal_ledger.md"
        self.personal_ledger.write_text(
            ledger_md([rule("P-007", "retired"), rule("P-010", supersedes="P-007")]),
            encoding="utf-8",
        )
        self.client_ledger = root / "client_ledger.md"
        self.client_ledger.write_text(
            ledger_md([rule("C-001", scope="CLIENT:acme")], with_example=False),
            encoding="utf-8",
        )

    def assert_result_keys(self, result):
        self.assertEqual(
            set(result),
            {"ok", "exit_code", "errors", "warnings", "stdout", "stderr"},
        )

    def test_valid_sop_and_ledger(self):
        result = run_check(self.sop_personal, ledger_path=self.personal_ledger)

        self.assert_result_keys(result)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["errors"], [])

    def test_mode_ledger_mismatch(self):
        result = run_check(
            self.sop_personal, client_ledger_path=self.client_ledger
        )

        self.assert_result_keys(result)
        self.assertFalse(result["ok"])
        self.assertEqual(result["exit_code"], 1)
        self.assertIn(
            "mode-ledger-mismatch",
            [finding["code"] for finding in result["errors"]],
        )

    def test_missing_sop_or_ledger_file(self):
        missing_sop = Path(self.tmp.name) / "missing_sop.md"
        missing_ledger = Path(self.tmp.name) / "missing_ledger.md"
        results = (
            run_check(missing_sop),
            run_check(self.sop_personal, ledger_path=missing_ledger),
        )

        for result in results:
            with self.subTest(result=result):
                self.assert_result_keys(result)
                self.assertFalse(result["ok"])
                self.assertEqual(result["exit_code"], 2)


if __name__ == "__main__":
    unittest.main()