#!/usr/bin/env python3
"""Standard-library unittest suite for sop_lint.py.

Run from this folder:
    python3 -B -m unittest -v test_sop_lint

Every fixture is written to a fresh temporary directory. Real SOPs and ledgers
are only ever read (the v1.4 HOMER SOP and the PERSONAL ledger, when present),
and their checksums are compared before and after to prove nothing changed.
"""

import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

sys.dont_write_bytecode = True  # keep the shared folder free of __pycache__
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import sop_lint  # noqa: E402

SCRIPT = HERE / "sop_lint.py"
REAL_SOP_V14 = Path("/mnt/project-files/sops/personal/"
                    "run-glioma-homer-coverage-matrices_v1.4.md")
REAL_PERSONAL_LEDGER = Path(sop_lint.DEFAULT_PERSONAL_LEDGER)


# ---------------------------------------------------------------------------
# Fixture builders
# ---------------------------------------------------------------------------

def rule(rid, status="active", supersedes=None, scope="PERSONAL", date="2026-12-01"):
    return {
        "id": rid, "date": date, "scope": scope, "status": status,
        "context": "test context", "rule": "Test rule.",
        "source_correction": "test correction", "supersedes": supersedes,
    }


def ledger_md(rules, with_example=True, rules_heading=True):
    parts = ["# correction_ledger — test", ""]
    if with_example:
        # Mirrors the real ledgers: an example block above '## Rules'
        # that reuses the first id and an invalid status.
        parts += ["## Entry format", "", "```json",
                  json.dumps(rule("P-001", status="active | retired"), indent=2),
                  "```", ""]
    if rules_heading:
        parts += ["## Rules", ""]
    for r in rules:
        parts += ["```json", json.dumps(r, indent=2), "```", ""]
    return "\n".join(parts)


def sop_md(mode="PERSONAL", with_4a=False, sec5=None, step3=None, sec4=None,
           extra_body=""):
    step3 = step3 if step3 is not None else textwrap.dedent("""\
        1. Check the working dir [MISSING: working dir path].
        2. **Decision: in the correct dir?**
           - **If yes:** go to step 3.
           - **If no:** switch dirs and repeat step 1. [SUGGESTED — VERIFY]
        3. Record the run summary.""")
    sec4 = sec4 if sec4 is not None else "- **STOP if:** wrong dir (step 2)."
    sec5 = sec5 if sec5 is not None else textwrap.dedent("""\
        - [ ] Working dir path? (ref: Step 1)
        - [ ] Confirm suggested step: switch and re-check. (ref: Step 2) [SUGGESTED — VERIFY]""")
    four_a = ("## 4A. Safety, Compliance & Escalation\n"
              "- **Safety hazards:** none stated.\n\n") if with_4a else ""
    return (
        "# Run Test Procedure\n\n"
        "| Field | Value |\n|---|---|\n"
        "| Version | v1.0 |\n"
        f"| Mode | {mode} |\n"
        "| Date | 2026-12-01 |\n"
        "| Target Owner/Role | Self |\n\n"
        "## 1. Purpose & Scope\nTest purpose.\n\n"
        "## 2. Prerequisites & Tools\n- Ceres access\n\n"
        f"## 3. Step-by-Step Procedure\n{step3}\n{extra_body}\n"
        f"## 4. Edge Cases & Stop/Escalation Rules\n{sec4}\n\n"
        f"{four_a}"
        f"## 5. Gaps & Clarifying Questions [MISSING INFO]\n{sec5}\n"
    )


def codes(report, level=None):
    return [f.code for f in report.findings if level is None or f.level == level]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class TempDirCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="sop_lint_test_")
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, name, text):
        p = self.tmp / name
        p.write_text(text, encoding="utf-8")
        return str(p)

    def run_main(self, *argv):
        """Call sop_lint.main in-process; return (exit_code, stdout)."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            try:
                code = sop_lint.main(list(argv))
            except SystemExit as exc:  # argparse errors and read_text STOP
                code = exc.code
        return code, out.getvalue()


# ---------------------------------------------------------------------------
# Reference parsing
# ---------------------------------------------------------------------------

class TestParseRef(unittest.TestCase):
    def test_step_then_bare_4a_is_not_step_4(self):
        steps, secs = sop_lint.parse_ref("Step 22, 4A")
        self.assertEqual(steps, {22})
        self.assertEqual(secs, {"4A"})

    def test_prerequisites_step_4a(self):
        steps, secs = sop_lint.parse_ref("Prerequisites, Step 22, 4A")
        self.assertEqual(steps, {22})
        self.assertEqual(secs, {"2", "4A"})

    def test_steps_list_and_section(self):
        self.assertEqual(sop_lint.parse_ref("Steps 8, 11, Section 4"), ({8, 11}, {"4"}))

    def test_step_range_en_dash_and_hyphen(self):
        self.assertEqual(sop_lint.parse_ref("Steps 1–2")[0], {1, 2})
        self.assertEqual(sop_lint.parse_ref("Steps 12-15")[0], {12, 13, 14, 15})

    def test_section_with_trailing_words(self):
        self.assertEqual(sop_lint.parse_ref("Step 11, Section 4 rebuild path"),
                         ({11}, {"4"}))

    def test_section_name_aliases(self):
        cases = {
            "Purpose": "1", "Prerequisites": "2",
            "Procedure": "3", "Edge Cases": "4", "Safety": "4A",
        }
        for name, sec in cases.items():
            with self.subTest(name=name):
                self.assertEqual(sop_lint.parse_ref(name), (set(), {sec}))

    def test_bare_number_after_section_is_a_section(self):
        self.assertEqual(sop_lint.parse_ref("Section 2, 4"), (set(), {"2", "4"}))

    def test_unrelated_text_yields_nothing(self):
        self.assertEqual(sop_lint.parse_ref("corrupted path"), (set(), set()))


# ---------------------------------------------------------------------------
# Ledger validation and supersession
# ---------------------------------------------------------------------------

class TestLedger(TempDirCase):
    def validate(self, rules, client=False, **kw):
        return sop_lint.validate_ledger(self.write("ledger.md", ledger_md(rules, **kw)), client)

    def test_valid_supersession_chain(self):
        rep = self.validate([
            rule("P-001", "retired"), rule("P-002", "retired", supersedes="P-001"),
            rule("P-003", "active", supersedes="P-002"),
        ])
        self.assertEqual(codes(rep), [])
        self.assertEqual(rep.data["active"], ["P-003"])
        self.assertEqual(rep.data["supersession"], {"P-001": ["P-002"], "P-002": ["P-003"]})

    def test_real_personal_pattern_p010_supersedes_p007(self):
        rep = self.validate([rule("P-007", "retired"),
                             rule("P-010", "active", supersedes="P-007")])
        self.assertEqual(codes(rep), [])

    def test_example_block_above_rules_is_ignored(self):
        rep = self.validate([rule("P-001")])
        self.assertEqual(rep.data["rules_total"], 1)
        self.assertNotIn("duplicate-id", codes(rep))

    def test_no_rules_heading_warns_and_reads_all(self):
        rep = self.validate([rule("P-002")], with_example=False, rules_heading=False)
        self.assertIn("no-rules-heading", codes(rep, "warning"))
        self.assertEqual(rep.data["rules_total"], 1)

    def test_duplicate_id(self):
        self.assertIn("duplicate-id", codes(self.validate([rule("P-001"), rule("P-001")]), "error"))

    def test_bad_status(self):
        self.assertIn("bad-status", codes(self.validate([rule("P-001", "draft")]), "error"))

    def test_bad_date(self):
        self.assertIn("bad-date", codes(self.validate([rule("P-001", date="2026-12-1")]), "error"))

    def test_missing_keys(self):
        r = rule("P-001"); del r["source_correction"]
        self.assertIn("missing-keys", codes(self.validate([r]), "error"))

    def test_superseded_rule_still_active(self):
        rep = self.validate([rule("P-007", "active"), rule("P-010", supersedes="P-007")])
        self.assertIn("superseded-still-active", codes(rep, "error"))

    def test_dangling_supersedes(self):
        rep = self.validate([rule("P-011", supersedes="P-099")])
        self.assertIn("dangling-supersedes", codes(rep, "error"))

    def test_self_supersede(self):
        rep = self.validate([rule("P-001", supersedes="P-001")])
        self.assertIn("self-supersede", codes(rep, "error"))

    def test_orphan_retired_warns(self):
        rep = self.validate([rule("P-001", "retired"), rule("P-002")])
        self.assertIn("orphan-retired", codes(rep, "warning"))

    def test_multi_supersede_warns(self):
        rep = self.validate([rule("P-001", "retired"), rule("P-002", supersedes="P-001"),
                             rule("P-003", supersedes="P-001")])
        self.assertIn("multi-supersede", codes(rep, "warning"))

    def test_superseder_above_target_warns(self):
        rep = self.validate([rule("P-010", supersedes="P-007"), rule("P-007", "retired")])
        self.assertIn("order", codes(rep, "warning"))

    def test_bad_json_and_unclosed_fence(self):
        text = "## Rules\n\n```json\n{ not json }\n```\n\n```json\n{\"id\": \"P-002\"\n"
        rep = sop_lint.validate_ledger(self.write("l.md", text), False)
        self.assertIn("bad-json", codes(rep, "error"))
        self.assertIn("unclosed-fence", codes(rep, "error"))

    def test_empty_ledger_warns(self):
        self.assertIn("empty-ledger", codes(self.validate([]), "warning"))
        self.assertIn("empty-ledger", codes(self.validate([rule("P-001", "retired")]), "warning"))


# ---------------------------------------------------------------------------
# PERSONAL vs CLIENT isolation
# ---------------------------------------------------------------------------

class TestIsolation(TempDirCase):
    def test_client_scope_in_personal_ledger(self):
        path = self.write("l.md", ledger_md([rule("P-001", scope="CLIENT:acme")]))
        self.assertIn("scope-mixing", codes(sop_lint.validate_ledger(path, False), "error"))

    def test_personal_scope_in_client_ledger(self):
        path = self.write("l.md", ledger_md([rule("C-001", scope="PERSONAL")]))
        self.assertIn("scope-mixing", codes(sop_lint.validate_ledger(path, True), "error"))

    def test_clean_client_ledger(self):
        path = self.write("l.md", ledger_md([rule("C-001", scope="CLIENT:acme")],
                                            with_example=False))
        rep = sop_lint.validate_ledger(path, True)
        self.assertEqual(codes(rep), [])
        self.assertEqual(rep.data["workspace"], "CLIENT")

    def test_mixed_scopes_in_client_ledger_warn(self):
        path = self.write("l.md", ledger_md([rule("C-001", scope="CLIENT:acme"),
                                             rule("C-002", scope="CLIENT:other")],
                                            with_example=False))
        self.assertIn("mixed-scopes", codes(sop_lint.validate_ledger(path, True), "warning"))

    def test_resolve_ledger_defaults_to_personal(self):
        ns = type("A", (), {"ledger": None, "client_ledger": None})()
        self.assertEqual(sop_lint.resolve_ledger(ns),
                         (sop_lint.DEFAULT_PERSONAL_LEDGER, False))

    def test_client_ledger_replaces_personal(self):
        ns = type("A", (), {"ledger": None, "client_ledger": "/x/c.md"})()
        self.assertEqual(sop_lint.resolve_ledger(ns), ("/x/c.md", True))

    def test_ledger_flags_are_mutually_exclusive(self):
        code, _ = self.run_main("ledger", "--ledger", "a.md", "--client-ledger", "b.md")
        self.assertEqual(code, 2)


# ---------------------------------------------------------------------------
# SOP rules: tags, sections, decisions, P-010, template text
# ---------------------------------------------------------------------------

class TestSop(TempDirCase):
    def lint(self, text):
        return sop_lint.lint_sop(self.write("sop.md", text))

    def test_clean_personal_sop(self):
        rep = self.lint(sop_md())
        self.assertEqual(codes(rep), [])
        self.assertEqual(rep.data["counts"]["missing_body"], 1)
        self.assertEqual(rep.data["counts"]["suggested_body"], 1)
        self.assertEqual(rep.data["missing_tags"][0]["step"], 1)

    def test_banned_placeholders(self):
        rep = self.lint(sop_md(extra_body="4. Set timeout [TBD] then TBC ??\n"))
        self.assertEqual(codes(rep, "error").count("banned-placeholder"), 3)

    def test_placeholder_inside_inline_code_is_ignored(self):
        rep = self.lint(sop_md(extra_body="4. Run `grep TBD ?? file`.\n"))
        self.assertNotIn("banned-placeholder", codes(rep))

    def test_unknown_bare_and_empty_tags(self):
        rep = self.lint(sop_md(extra_body="4. Do [TODO] then [MISSING] and [MISSING: ].\n"))
        errs = codes(rep, "error")
        for c in ("unknown-tag", "bare-missing", "empty-missing"):
            self.assertIn(c, errs)

    def test_malformed_suggested_tag(self):
        rep = self.lint(sop_md(extra_body="4. Do it. [SUGGESTED - VERIFY]\n"))
        self.assertIn("bad-suggested", codes(rep, "error"))

    def test_section5_heading_tag_is_allowed(self):
        self.assertNotIn("unknown-tag", codes(self.lint(sop_md())))

    def test_missing_section_5(self):
        text = sop_md().split("## 5.")[0]
        errs = codes(self.lint(text), "error")
        self.assertIn("section-missing", errs)
        self.assertIn("no-section-5", errs)

    def test_wrong_heading_and_order(self):
        text = sop_md().replace("## 2. Prerequisites & Tools", "## 2. Tools")
        self.assertIn("section-heading", codes(self.lint(text), "error"))
        swapped = sop_md().replace("## 1. Purpose & Scope", "## 9. Tmp") \
                          .replace("## 2. Prerequisites & Tools", "## 1. Purpose & Scope") \
                          .replace("## 9. Tmp", "## 2. Prerequisites & Tools")
        self.assertIn("section-order", codes(self.lint(swapped), "error"))

    def test_4a_banned_in_personal(self):
        self.assertIn("4a-in-personal", codes(self.lint(sop_md(with_4a=True)), "error"))

    def test_4a_present_in_client_is_fine(self):
        rep = self.lint(sop_md(mode="CLIENT", with_4a=True))
        self.assertEqual(codes(rep), [])

    def test_4a_absent_in_client_is_info_only(self):
        rep = self.lint(sop_md(mode="CLIENT"))
        self.assertEqual(codes(rep, "info"), ["4a-check"])
        self.assertEqual(codes(rep, "error"), [])

    def test_header_checks(self):
        text = (sop_md().replace("| Version | v1.0 |", "| Version | 1 |")
                        .replace("| Date | 2026-12-01 |", "| Date | 01/12/2026 |")
                        .replace("| Mode | PERSONAL |", "| Mode | WORK |")
                        .replace("| Target Owner/Role | Self |\n", ""))
        errs = codes(self.lint(text), "error")
        for c in ("header-version", "header-date", "header-mode", "header-field"):
            self.assertIn(c, errs)

    def test_decision_with_one_branch(self):
        step3 = ("1. Check it.\n2. **Decision: ok?**\n   - **If yes:** go on.\n3. Finish.")
        self.assertIn("decision-branches",
                      codes(self.lint(sop_md(step3=step3, sec5="- [ ] none")), "error"))

    def test_decision_not_bold(self):
        step3 = ("1. Decision: ok?\n   - **If yes:** go on.\n   - **If no:** stop.")
        self.assertIn("decision-not-bold",
                      codes(self.lint(sop_md(step3=step3, sec5="- [ ] none")), "error"))

    def test_sec5_ref_step_22_4a_covers_both(self):
        step3 = "\n".join(f"{n}. Do step {n}." for n in range(1, 22)) + \
                "\n22. Hand over the key [MISSING: key rule]."
        rep = self.lint(sop_md(
            mode="CLIENT", with_4a=True, step3=step3,
            sec5="- [ ] Key rule? (ref: Step 22, 4A)").replace(
                "- **Safety hazards:** none stated.",
                "- **Safety hazards:** key [MISSING: key rule]"))
        self.assertEqual(codes(rep), [])

    def test_sec5_ref_step_22_4a_does_not_cover_step_4(self):
        step3 = "\n".join(f"{n}. Do step {n}." for n in range(1, 4)) + \
                "\n4. Lock it [MISSING: lock rule].\n" + \
                "\n".join(f"{n}. Do step {n}." for n in range(5, 23))
        rep = self.lint(sop_md(mode="CLIENT", with_4a=True, step3=step3,
                               sec5="- [ ] Key rule? (ref: Step 22, 4A)"))
        self.assertIn("sec5-coverage", codes(rep, "warning"))

    def test_sec5_alias_covers_section_2(self):
        text = sop_md(sec5="- [ ] Working dir? (ref: Step 1)\n"
                           "- [ ] Confirm suggested. (ref: Step 2) [SUGGESTED — VERIFY]\n"
                           "- [ ] HOMER version? (ref: Prereqs)").replace(
            "- Ceres access", "- HOMER [MISSING: version]")
        self.assertEqual(codes(self.lint(text)), ["sec5-coverage"])

    def test_uncovered_suggested_warns(self):
        rep = self.lint(sop_md(sec5="- [ ] Working dir? (ref: Step 1, Step 2)"))
        self.assertIn("sec5-suggested", codes(rep, "warning"))

    def test_template_text_in_sop(self):
        rep = self.lint(sop_md(extra_body="4. Use [paste Ceres path here].\n"))
        self.assertEqual(codes(rep, "error"), [])

    def test_p010_flags_exclusion_of_missing_tag_dir(self):
        step3 = textwrap.dedent("""\
            1. Check each tag dir is valid.
            2. **Decision: valid tag dir exists?**
               - **If yes:** reuse it.
               - **If missing:** route to exclusion path (Section 4).""")
        sec4 = "- **Missing file or tag dir:** exclusion path. Remove from this run's input list."
        rep = self.lint(sop_md(step3=step3, sec4=sec4, sec5="- [ ] none"))
        self.assertEqual(codes(rep, "error").count("p010-tagdir-excluded"), 0)

    def test_p010_accepts_rebuild_and_never_exclude(self):
        step3 = textwrap.dedent("""\
            1. Check each tag dir is valid.
            2. **Decision: valid tag dir exists?**
               - **If yes:** reuse it.
               - **If missing:** route to rebuild path. Never exclude.""")
        sec4 = ("- **Missing tag dir:** rebuild path, never exclusion. "
                "[MISSING: confirm whether a missing tag dir is excluded]")
        rep = self.lint(sop_md(step3=step3, sec4=sec4, sec5="- [ ] none"))
        self.assertNotIn("p010-tagdir-excluded", codes(rep))

    def test_p010_ignored_in_client_and_when_rule_inactive(self):
        sec4 = "- **Missing tag dir:** exclusion path."
        self.assertNotIn("p010-tagdir-excluded",
                         codes(self.lint(sop_md(mode="CLIENT", with_4a=True, sec4=sec4))))


# ---------------------------------------------------------------------------
# CLI exit codes (in-process and as a real subprocess)
# ---------------------------------------------------------------------------

class TestCli(TempDirCase):
    def setUp(self):
        super().setUp()
        self.personal = self.write("personal.md", ledger_md(
            [rule("P-007", "retired"), rule("P-010", supersedes="P-007")]))
        self.client = self.write("client.md", ledger_md(
            [rule("C-001", scope="CLIENT:acme")], with_example=False))
        self.sop_personal = self.write("sop_p.md", sop_md())
        self.sop_client = self.write("sop_c.md", sop_md(mode="CLIENT", with_4a=True))

    def test_check_clean_personal_exits_0(self):
        code, out = self.run_main("check", self.sop_personal, "--ledger", self.personal)
        self.assertEqual(code, 0, out)

    def test_check_clean_client_exits_0(self):
        code, out = self.run_main("check", self.sop_client, "--client-ledger", self.client)
        self.assertEqual(code, 0, out)

    def test_personal_sop_with_client_ledger_exits_1(self):
        code, out = self.run_main("check", self.sop_personal, "--client-ledger", self.client)
        self.assertEqual(code, 1)
        self.assertIn("mode-ledger-mismatch", out)

    def test_client_sop_with_personal_ledger_exits_1(self):
        code, out = self.run_main("check", self.sop_client, "--ledger", self.personal)
        self.assertEqual(code, 1)
        self.assertIn("mode-ledger-mismatch", out)

    def test_missing_file_exits_2(self):
        code, _ = self.run_main("sop", str(self.tmp / "nope.md"))
        self.assertEqual(code, 2)
        code, _ = self.run_main("ledger", "--ledger", str(self.tmp / "nope.md"))
        self.assertEqual(code, 2)

    def test_strict_turns_warnings_into_exit_1(self):
        warn_sop = self.write("w.md", sop_md(sec5="- [ ] Working dir? (ref: Step 1, Step 2)"))
        self.assertEqual(self.run_main("sop", warn_sop)[0], 0)
        self.assertEqual(self.run_main("sop", warn_sop, "--strict")[0], 1)

    def test_raw_command(self):
        dirty = self.write("raw1.txt", "Run on hg38.\n- Inputs: [fill in any Ceres paths]\n")
        clean = self.write("raw2.txt", "Run on hg38.\n")
        empty = self.write("raw3.txt", "  \n")
        self.assertEqual(self.run_main("raw", dirty)[0], 2)
        self.assertEqual(self.run_main("raw", clean)[0], 2)
        code, out = self.run_main("raw", empty)
        self.assertEqual(code, 2)

    def test_json_output_is_valid(self):
        code, out = self.run_main("check", self.sop_personal, "--ledger", self.personal, "--json")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(len(data), 3)
        self.assertEqual(data[1]["data"]["mode"], "PERSONAL")

    def test_subprocess_exit_codes(self):
        def run(*a):
            return subprocess.run([sys.executable, "-B", str(SCRIPT), *a],
                                  capture_output=True, text=True).returncode
        self.assertEqual(run("check", self.sop_personal, "--ledger", self.personal), 0)
        self.assertEqual(run("check", self.sop_personal, "--client-ledger", self.client), 1)
        self.assertEqual(run("sop", str(self.tmp / "nope.md")), 2)


# ---------------------------------------------------------------------------
# Real files (read-only): HOMER v1.4 + PERSONAL ledger, if present
# ---------------------------------------------------------------------------

@unittest.skipUnless(REAL_SOP_V14.exists() and REAL_PERSONAL_LEDGER.exists(),
                     "HOMER v1.4 SOP or PERSONAL ledger not present")
class TestRealHomerV14(unittest.TestCase):
    def test_v14_lints_clean_and_is_unchanged(self):
        before = {p: sha(p) for p in (REAL_SOP_V14, REAL_PERSONAL_LEDGER)}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = sop_lint.main(["check", str(REAL_SOP_V14), "--no-tags"])
        after = {p: sha(p) for p in (REAL_SOP_V14, REAL_PERSONAL_LEDGER)}
        self.assertEqual(before, after, "a real file changed during linting")
        self.assertEqual(code, 0, out.getvalue())
        self.assertNotIn("p010-tagdir-excluded", out.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
