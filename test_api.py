#!/usr/bin/env python3
"""HTTP integration tests for api.py."""

import json
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
import tempfile
from http.server import HTTPServer
from pathlib import Path

import api
from test_sop_lint import ledger_md, rule, sop_md


class TestCheckApi(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="sop_api_test_")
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

        self.server = HTTPServer(("127.0.0.1", 0), api.CheckHandler)
        self.server_thread = threading.Thread(target=self.server.serve_forever)
        self.server_thread.start()
        self.addCleanup(self.stop_server)
        self.base_url = "http://127.0.0.1:{}".format(self.server.server_address[1])

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.server_thread.join(timeout=5)
        self.assertFalse(self.server_thread.is_alive(), "API server thread did not stop")

    def request_json(self, method, params):
        url = self.base_url + "/check"
        if method == "GET":
            url += "?" + urllib.parse.urlencode(params)
            request = urllib.request.Request(url, method="GET")
        else:
            body = json.dumps(params).encode("utf-8")
            request = urllib.request.Request(
                url, data=body, headers={"Content-Type": "application/json"},
                method=method,
            )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            try:
                return error.code, json.loads(error.read().decode("utf-8"))
            finally:
                error.close()

    def test_clean_post_with_personal_ledger(self):
        status, result = self.request_json("POST", {
            "sop_path": str(self.sop_personal),
            "ledger_path": str(self.personal_ledger),
        })

        self.assertEqual(status, 200)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["errors"], [])

    def test_clean_get_with_client_ledger(self):
        status, result = self.request_json("GET", {
            "sop_path": str(self.sop_client),
            "client_ledger_path": str(self.client_ledger),
        })

        self.assertEqual(status, 200)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["errors"], [])

    def test_mode_ledger_mismatch_returns_nonzero_result(self):
        status, result = self.request_json("POST", {
            "sop_path": str(self.sop_personal),
            "client_ledger_path": str(self.client_ledger),
        })

        self.assertEqual(status, 200)
        self.assertFalse(result["ok"])
        self.assertEqual(result["exit_code"], 1)
        self.assertIn("mode-ledger-mismatch",
                      [finding["code"] for finding in result["errors"]])

    def test_missing_sop_path_is_rejected(self):
        status, result = self.request_json("POST", {})

        self.assertEqual(status, 400)
        self.assertIn("error", result)

    def test_missing_sop_file_returns_exit_code_2(self):
        missing_sop = Path(self.tmp.name) / "missing_sop.md"
        status, result = self.request_json("GET", {"sop_path": str(missing_sop)})

        self.assertEqual(status, 200)
        self.assertFalse(result["ok"])
        self.assertEqual(result["exit_code"], 2)

    def test_missing_ledger_file_returns_exit_code_2(self):
        missing_ledger = Path(self.tmp.name) / "missing_ledger.md"
        status, result = self.request_json("POST", {
            "sop_path": str(self.sop_personal),
            "ledger_path": str(missing_ledger),
        })

        self.assertEqual(status, 200)
        self.assertFalse(result["ok"])
        self.assertEqual(result["exit_code"], 2)


if __name__ == "__main__":
    unittest.main()
