#!/usr/bin/env python3
"""sop_lint.py: read-only helper for the Voice-to-SOP Engine.

Checks a correction ledger and/or a draft SOP against the v1.0 project
instructions. It never writes to any file: every input is opened read-only,
and results go to stdout only.

Subcommands
  ledger   Parse and validate a correction ledger.
  sop      Lint a draft SOP Markdown file.
  check    Run both, plus a mode/ledger-scope match check.

Ledger selection (ledger and check)
  Default: the PERSONAL ledger (DEFAULT_PERSONAL_LEDGER below).
  --ledger PATH         use a different PERSONAL ledger file.
  --client-ledger PATH  use a client ledger INSTEAD of the personal one.
  The two flags are mutually exclusive, so ledgers are never mixed.

Exit codes: 0 = no errors, 1 = errors found (or warnings with --strict),
2 = file missing/unreadable or bad usage.

Standard library only. Python 3.8+.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field, asdict
from pathlib import Path

DEFAULT_PERSONAL_LEDGER = "/mnt/project-files/sop-engine/correction_ledger-PERSONAL.md"

# ---------------------------------------------------------------------------
# Findings
# ---------------------------------------------------------------------------


@dataclass
class Finding:
    level: str  # "error" | "warning" | "info"
    code: str
    message: str
    line: int | None = None


@dataclass
class Report:
    target: str
    findings: list[Finding] = field(default_factory=list)
    data: dict = field(default_factory=dict)

    def add(self, level, code, message, line=None):
        self.findings.append(Finding(level, code, message, line))

    def count(self, level):
        return sum(1 for f in self.findings if f.level == level)


def read_text(path: str) -> str:
    """Open read-only. Exit 2 (stop and ask) if missing or unreadable."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read()
    except OSError as exc:
        print(f"STOP: cannot read {path}: {exc.strerror or exc}", file=sys.stderr)
        sys.exit(2)
    except UnicodeDecodeError:
        print(f"STOP: {path} is not valid UTF-8 text", file=sys.stderr)
        sys.exit(2)


# ---------------------------------------------------------------------------
# Ledger
# ---------------------------------------------------------------------------

REQUIRED_KEYS = ["id", "date", "scope", "status", "context", "rule",
                 "source_correction", "supersedes"]
VALID_STATUS = {"active", "retired"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
FENCE_OPEN_RE = re.compile(r"^```json\s*$")
FENCE_CLOSE_RE = re.compile(r"^```\s*$")
RULES_HEADING_RE = re.compile(r"^##\s+Rules\s*$")


def extract_json_blocks(text: str):
    """Yield (start_line, raw_json) for fenced ```json blocks after '## Rules'.

    The ledger's 'Entry format' section holds an example block (id P-001,
    status "active | retired"), so only blocks under the '## Rules' heading
    are treated as rules. If there is no such heading, all blocks are used.
    """
    lines = text.splitlines()
    start_idx = 0
    has_rules_heading = False
    for i, ln in enumerate(lines):
        if RULES_HEADING_RE.match(ln):
            start_idx, has_rules_heading = i + 1, True
            break
    blocks, i = [], start_idx
    while i < len(lines):
        if FENCE_OPEN_RE.match(lines[i]):
            j = i + 1
            while j < len(lines) and not FENCE_CLOSE_RE.match(lines[j]):
                j += 1
            blocks.append((i + 1, "\n".join(lines[i + 1:j]), j >= len(lines)))
            i = j + 1
        else:
            i += 1
    return blocks, has_rules_heading


def validate_ledger(path: str, client: bool) -> Report:
    rep = Report(target=path)
    rep.data["workspace"] = "CLIENT" if client else "PERSONAL"
    text = read_text(path)
    blocks, has_heading = extract_json_blocks(text)
    if not has_heading:
        rep.add("warning", "no-rules-heading",
                "No '## Rules' heading; every ```json block was read as a rule.")

    rules = []
    for line, raw, unclosed in blocks:
        if unclosed:
            rep.add("error", "unclosed-fence", "```json block is never closed.", line)
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError as exc:
            rep.add("error", "bad-json", f"Invalid JSON: {exc.msg}", line + exc.lineno)
            continue
        if not isinstance(obj, dict):
            rep.add("error", "bad-json", "Rule block is not a JSON object.", line)
            continue
        obj["_line"] = line
        rules.append(obj)

    ids: dict[str, int] = {}
    for r in rules:
        ln, rid = r["_line"], r.get("id")
        missing = [k for k in REQUIRED_KEYS if k not in r]
        if missing:
            rep.add("error", "missing-keys", f"{rid or '?'}: missing keys {missing}", ln)
        extra = [k for k in r if k not in REQUIRED_KEYS and k != "_line"]
        if extra:
            rep.add("warning", "extra-keys", f"{rid or '?'}: unexpected keys {extra}", ln)
        if not isinstance(rid, str) or not rid.strip():
            rep.add("error", "bad-id", "Rule has no string id.", ln)
            continue
        if rid in ids:
            rep.add("error", "duplicate-id",
                    f"{rid} already used at line {ids[rid]}. Ids are never reused.", ln)
        else:
            ids[rid] = ln
        if r.get("status") not in VALID_STATUS:
            rep.add("error", "bad-status",
                    f"{rid}: status {r.get('status')!r} is not 'active' or 'retired'.", ln)
        d = r.get("date")
        if not (isinstance(d, str) and DATE_RE.match(d)):
            rep.add("error", "bad-date", f"{rid}: date {d!r} is not YYYY-MM-DD.", ln)
        scope = r.get("scope")
        if client and scope == "PERSONAL":
            rep.add("error", "scope-mixing",
                    f"{rid}: scope PERSONAL found in a client ledger.", ln)
        if not client and scope != "PERSONAL":
            rep.add("error", "scope-mixing",
                    f"{rid}: scope {scope!r} found in the PERSONAL ledger.", ln)
        for k in ("rule", "source_correction", "context"):
            if k in r and not (isinstance(r[k], str) and r[k].strip()):
                rep.add("warning", "empty-field", f"{rid}: '{k}' is empty.", ln)

    scopes = sorted({str(r.get("scope")) for r in rules})
    if len(scopes) > 1:
        rep.add("warning", "mixed-scopes",
                f"Rules carry different scopes {scopes}; one ledger should hold one workspace.")
    if client and any(not sc.startswith("CLIENT") for sc in scopes):
        rep.add("warning", "client-scope",
                f"Client ledger has scope(s) not starting with 'CLIENT': {scopes}.")

    by_id = {r["id"]: r for r in rules if isinstance(r.get("id"), str)}
    superseded_by: dict[str, list[str]] = {}
    for r in rules:
        rid, sup, ln = r.get("id"), r.get("supersedes"), r["_line"]
        if sup is None:
            continue
        if not isinstance(sup, str):
            rep.add("error", "bad-supersedes",
                    f"{rid}: supersedes must be null or one rule id.", ln)
            continue
        if sup == rid:
            rep.add("error", "self-supersede", f"{rid} supersedes itself.", ln)
            continue
        if sup not in by_id:
            rep.add("error", "dangling-supersedes",
                    f"{rid} supersedes {sup}, which is not in this ledger.", ln)
            continue
        superseded_by.setdefault(sup, []).append(rid)
        if by_id[sup].get("status") != "retired":
            rep.add("error", "superseded-still-active",
                    f"{rid} supersedes {sup}, but {sup} is "
                    f"{by_id[sup].get('status')!r}, not 'retired'.", ln)
        if ln < by_id[sup]["_line"]:
            rep.add("warning", "order",
                    f"{rid} appears above {sup}, which it supersedes "
                    "(new rules are appended at the bottom).", ln)

    for sup, who in superseded_by.items():
        if len(who) > 1:
            rep.add("warning", "multi-supersede",
                    f"{sup} is superseded by more than one rule: {', '.join(who)}.",
                    by_id[sup]["_line"])
    for r in rules:
        rid = r.get("id")
        if r.get("status") == "retired" and rid not in superseded_by:
            rep.add("warning", "orphan-retired",
                    f"{rid} is retired but no rule names it in 'supersedes'.", r["_line"])

    active = [r.get("id") for r in rules if r.get("status") == "active"]
    retired = [r.get("id") for r in rules if r.get("status") == "retired"]
    if not rules:
        rep.add("warning", "empty-ledger", "Ledger has no rules.")
    elif not active:
        rep.add("warning", "empty-ledger", "Ledger has no active rules.")
    rep.data.update({
        "rules_total": len(rules),
        "active": active,
        "retired": retired,
        "supersession": {k: v for k, v in sorted(superseded_by.items())},
    })
    return rep


# ---------------------------------------------------------------------------
# SOP
# ---------------------------------------------------------------------------

HEADER_FIELDS = ["Version", "Mode", "Date", "Target Owner/Role"]
SECTIONS = [
    ("1", "Purpose & Scope"),
    ("2", "Prerequisites & Tools"),
    ("3", "Step-by-Step Procedure"),
    ("4", "Edge Cases & Stop/Escalation Rules"),
    ("4A", "Safety, Compliance & Escalation"),  # CLIENT only, when required
    ("5", "Gaps & Clarifying Questions [MISSING INFO]"),
]
H2_RE = re.compile(r"^##\s+(\S+?)\.\s+(.*?)\s*$")
H1_RE = re.compile(r"^#\s+\S")
MISSING_RE = re.compile(r"\[MISSING:\s*([^\]]*)\]")
SUGGESTED_RE = re.compile(r"\[SUGGESTED\s+—\s+VERIFY(?::\s*([^\]]*))?\]")
# Placeholders named as banned in the spec (section 3 + P-004).
BANNED_RES = [
    (re.compile(r"\[TBD\]|\bTBD\b"), "TBD"),
    (re.compile(r"\bTBC\b"), "TBC"),
    (re.compile(r"\?\?"), "??"),
]
# Any other ALL-CAPS bracket tag that is not one of the two allowed tags.
CAPS_TAG_RE = re.compile(r"\[([A-Z][A-Z0-9 _/—-]*)(?::[^\]]*)?\]")
ALLOWED_CAPS = {"MISSING", "SUGGESTED — VERIFY", "MISSING INFO"}
INLINE_CODE_RE = re.compile(r"`[^`]*`")
STEP_RE = re.compile(r"^(\d+)\.\s")
REF_RE = re.compile(r"\(ref:\s*([^)]*)\)")


# Section names a '(ref: ...)' may use instead of 'Section N'.
SECTION_ALIASES = {
    "purpose": "1", "prerequisites": "2", "procedure": "3",
    "edge cases": "4", "safety": "4A",
}


def parse_ref(ref: str):
    """Parse '(ref: Step 22, 4A)', '(ref: Steps 8, 11, Section 4)',
    '(ref: Prerequisites, Step 5)' into (step numbers, section ids).

    Comma-separated pieces; a bare number continues the last 'Step(s)' label,
    a bare '4A' or section name counts as a section.
    """
    steps, secs, mode = set(), set(), None

    def add_steps(txt):
        for tok in re.split(r"\s+", txt.strip()):
            rng = re.split(r"[–-]", tok)
            if rng != [""] and all(x.isdigit() for x in rng):
                steps.update(range(int(rng[0]), int(rng[-1]) + 1))

    for piece in (p.strip() for p in re.split(r"[,;]", ref)):
        if not piece:
            continue
        m = re.match(r"(?i)steps?\s+(.*)$", piece)
        if m:
            add_steps(m.group(1)); mode = "step"; continue
        m = re.match(r"(?i)sections?\s+(\w+)\b", piece)
        if m:
            secs.add(m.group(1).upper()); mode = "section"; continue
        if re.fullmatch(r"(?i)4A", piece):
            secs.add("4A"); mode = "section"; continue
        if re.fullmatch(r"\d+(?:[–-]\d+)?", piece):
            if mode == "step":
                add_steps(piece)
            elif mode == "section":
                secs.add(piece)
            continue
        low = piece.lower()
        for name, sec in SECTION_ALIASES.items():
            if name in low:
                secs.add(sec); mode = "section"
                break
    return steps, secs


def strip_code(line: str) -> str:
    return INLINE_CODE_RE.sub(lambda m: " " * len(m.group(0)), line)


def lint_sop(path: str) -> Report:
    rep = Report(target=path)
    lines = read_text(path).splitlines()

    # Title + header table
    if not lines or not H1_RE.match(lines[0]):
        rep.add("error", "no-title", "First line is not a '# Title'.", 1)
    header = {}
    for i, ln in enumerate(lines):
        if ln.startswith("## "):
            break
        m = re.match(r"^\|\s*([^|]+?)\s*\|\s*([^|]*?)\s*\|\s*$", ln)
        if m and m.group(1) not in ("Field", "---"):
            header[m.group(1)] = (m.group(2), i + 1)
    for f in HEADER_FIELDS:
        if f not in header:
            rep.add("error", "header-field", f"Header field '{f}' missing.")
    mode = header.get("Mode", ("", None))[0]
    if mode and mode not in ("PERSONAL", "CLIENT"):
        rep.add("error", "header-mode", f"Mode {mode!r} is not PERSONAL or CLIENT.",
                header["Mode"][1])
    ver = header.get("Version", ("", None))
    if ver[0] and not re.fullmatch(r"v\d+\.\d+", ver[0]):
        rep.add("error", "header-version", f"Version {ver[0]!r} is not vN.N.", ver[1])
    date = header.get("Date", ("", None))
    if date[0] and not DATE_RE.match(date[0]):
        rep.add("error", "header-date", f"Date {date[0]!r} is not YYYY-MM-DD.", date[1])
    rep.data["header"] = {k: v[0] for k, v in header.items()}

    # Sections: presence, exact headings, order
    found = []  # (num, title, line_no)
    for i, ln in enumerate(lines):
        m = H2_RE.match(ln)
        if m:
            found.append((m.group(1), m.group(2), i + 1))
    found_nums = [n for n, _, _ in found]
    for num, title in SECTIONS:
        hits = [(t, l) for n, t, l in found if n == num]
        if not hits:
            if num == "4A":
                continue
            rep.add("error", "section-missing", f"Section '## {num}. {title}' missing.")
            continue
        if len(hits) > 1:
            rep.add("error", "section-duplicate", f"Section {num} appears more than once.",
                    hits[1][1])
        if hits[0][0] != title:
            rep.add("error", "section-heading",
                    f"Section {num} heading is '{hits[0][0]}', expected '{title}'.",
                    hits[0][1])
    expected_order = [n for n, _ in SECTIONS if n in found_nums]
    if [n for n in found_nums if n in expected_order] != expected_order:
        rep.add("error", "section-order", f"Sections out of order: {found_nums}.")
    has_4a = "4A" in found_nums
    if mode == "PERSONAL" and has_4a:
        rep.add("error", "4a-in-personal",
                "Section 4A appears in a PERSONAL SOP; Section 4 covers safety there.")
    if mode == "CLIENT" and not has_4a:
        rep.add("info", "4a-check",
                "CLIENT SOP has no Section 4A. Confirm it does not touch healthcare, "
                "food, physical operations or regulatory compliance.")

    # Map each line to its section, and each Section 3 line to its step number
    section_of, step_of = {}, {}
    cur_sec, cur_step = None, None
    for i, ln in enumerate(lines, 1):
        m = H2_RE.match(ln)
        if m:
            cur_sec, cur_step = m.group(1), None
        section_of[i] = cur_sec
        if cur_sec == "3":
            sm = STEP_RE.match(ln)
            if sm:
                cur_step = int(sm.group(1))
            step_of[i] = cur_step

    # Tags + banned placeholders
    missing_tags, suggested_tags = [], []
    for i, ln in enumerate(lines, 1):
        sec = section_of.get(i)
        for m in MISSING_RE.finditer(ln):
            what = m.group(1).strip()
            if not what:
                rep.add("error", "empty-missing", "[MISSING: ] does not say what is needed.", i)
            missing_tags.append({"line": i, "section": sec, "step": step_of.get(i),
                                 "text": what})
        for m in SUGGESTED_RE.finditer(ln):
            suggested_tags.append({"line": i, "section": sec, "step": step_of.get(i),
                                   "note": (m.group(1) or "").strip() or None})
        if re.search(r"\[MISSING\]", ln):
            rep.add("error", "bare-missing", "Bare [MISSING] tag; use [MISSING: <what is needed>].", i)
        if re.search(r"\[SUGGESTED[^\]]*\]", ln) and not SUGGESTED_RE.search(ln):
            rep.add("error", "bad-suggested",
                    "Malformed SUGGESTED tag; use [SUGGESTED — VERIFY] (em dash).", i)
        prose = strip_code(ln)
        for rx, name in BANNED_RES:
            if rx.search(prose):
                rep.add("error", "banned-placeholder",
                        f"Banned placeholder '{name}'; use [MISSING: <what is needed>].", i)
        for m in CAPS_TAG_RE.finditer(prose):
            base = m.group(1).strip()
            if base not in ALLOWED_CAPS and base not in ("TBD", "TBC"):
                rep.add("error", "unknown-tag",
                        f"Unknown tag [{base}...]; only [MISSING: ...] and "
                        "[SUGGESTED — VERIFY] are allowed.", i)

    # Decision points: bold, with at least two branches
    for i, ln in enumerate(lines, 1):
        if section_of.get(i) != "3":
            continue
        if re.search(r"\bDecision:", ln) and "**Decision:" not in ln:
            rep.add("error", "decision-not-bold", "Decision point is not bold.", i)
        if "**Decision:" in ln:
            branches = 0
            for nxt in lines[i:]:
                if STEP_RE.match(nxt) or nxt.startswith("## "):
                    break
                if re.match(r"^\s*-\s+\*\*If\b", nxt):
                    branches += 1
            if branches < 2:
                rep.add("error", "decision-branches",
                        f"Decision point has {branches} '**If ...:**' branch(es); needs both.", i)

    # Section 5 coverage, by '(ref: ...)' only. Wording is not compared.
    sec5_lines = [(i, ln) for i, ln in enumerate(lines, 1) if section_of.get(i) == "5"]
    if not sec5_lines:
        rep.add("error", "no-section-5", "Section 5 is missing, so gaps are not listed.")
    ref_steps, ref_sections, sugg_ref_steps = set(), set(), set()
    for i, ln in sec5_lines:
        if ln.startswith("## "):
            continue
        if ln.lstrip().startswith("- ") and not ln.lstrip().startswith("- [ ]"):
            rep.add("warning", "sec5-not-checkbox", "Section 5 item is not a '- [ ]' checkbox.", i)
        for rm in REF_RE.finditer(ln):
            nums, secs = parse_ref(rm.group(1))
            ref_steps |= nums
            ref_sections |= secs
            if SUGGESTED_RE.search(ln):
                sugg_ref_steps |= nums
    body = [t for t in missing_tags + suggested_tags if t["section"] not in ("5", None)]
    uncovered_steps, uncovered_secs, uncovered_sugg = {}, {}, {}
    if sec5_lines:  # if Section 5 is absent, no-section-5 already covers it
        for t in body:
            if t["section"] == "3" and t["step"] is not None:
                if t["step"] not in ref_steps:
                    uncovered_steps.setdefault(t["step"], t["line"])
            elif t["section"] != "3" and t["section"] not in ref_sections:
                uncovered_secs.setdefault(t["section"], t["line"])
        for t in suggested_tags:
            if (t["section"] == "3" and t["step"] is not None
                    and t["step"] not in sugg_ref_steps):
                uncovered_sugg.setdefault(t["step"], t["line"])
    for step, ln in sorted(uncovered_steps.items()):
        rep.add("warning", "sec5-coverage",
                f"Step {step} has tags but no Section 5 item with (ref: Step {step}).", ln)
    for sec, ln in sorted(uncovered_secs.items()):
        rep.add("warning", "sec5-coverage",
                f"Section {sec} has tags but no Section 5 item referencing Section {sec}.", ln)
    for step, ln in sorted(uncovered_sugg.items()):
        rep.add("warning", "sec5-suggested",
                f"[SUGGESTED — VERIFY] in Step {step} has no Section 5 item that "
                f"carries the tag and refs Step {step}.", ln)

    rep.data.update({
        "mode": mode or None,
        "sections_found": found_nums,
        "missing_tags": missing_tags,
        "suggested_tags": suggested_tags,
        "counts": {
            "missing_body": sum(1 for t in missing_tags if t["section"] != "5"),
            "suggested_body": sum(1 for t in suggested_tags if t["section"] != "5"),
            "section5_items": sum(1 for _, ln in sec5_lines if ln.lstrip().startswith("- [")),
        },
    })
    return rep


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------


def print_report(rep: Report, title: str, show_tags: bool):
    print(f"== {title}: {rep.target}")
    d = rep.data
    if "rules_total" in d:
        print(f"   workspace={d['workspace']} rules={d['rules_total']} "
              f"active={len(d['active'])} retired={len(d['retired'])}")
        print(f"   active:  {', '.join(d['active']) or '-'}")
        print(f"   retired: {', '.join(d['retired']) or '-'}")
        for old, new in d["supersession"].items():
            print(f"   {old} -> superseded by {', '.join(new)}")
    if "missing_tags" in d:
        c = d["counts"]
        print(f"   mode={d['mode']} sections={d['sections_found']}")
        print(f"   body tags: MISSING={c['missing_body']} SUGGESTED={c['suggested_body']}; "
              f"Section 5 items={c['section5_items']}")
        if show_tags:
            for label, key, txt in (("MISSING", "missing_tags", "text"),
                                    ("SUGGESTED", "suggested_tags", "note")):
                print(f"   -- open {label} tags (body only):")
                for t in d[key]:
                    if t["section"] == "5":
                        continue
                    where = f"S{t['section']}" + (f"/Step {t['step']}" if t["step"] else "")
                    extra = f": {t[txt]}" if t.get(txt) else ""
                    print(f"      L{t['line']:<4} {where:<12}{extra}")
    for f in rep.findings:
        loc = f"L{f.line}" if f.line else "-"
        print(f"   {f.level.upper():<7} {loc:<6} [{f.code}] {f.message}")
    print(f"   result: {rep.count('error')} error(s), {rep.count('warning')} warning(s)")


def emit(reports, args):
    if args.json:
        print(json.dumps([{"target": r.target,
                           "findings": [asdict(f) for f in r.findings],
                           "data": r.data} for r in reports],
                         indent=2, ensure_ascii=False))
    else:
        for title, r in reports_titles(reports):
            print_report(r, title, not args.no_tags)
            print()
    errors = sum(r.count("error") for r in reports)
    warns = sum(r.count("warning") for r in reports)
    return 1 if errors or (args.strict and warns) else 0


def reports_titles(reports):
    for r in reports:
        yield ("LEDGER" if "rules_total" in r.data else
               "SOP" if "missing_tags" in r.data else "CHECK"), r


def resolve_ledger(args):
    if args.client_ledger:
        return args.client_ledger, True
    return args.ledger or DEFAULT_PERSONAL_LEDGER, False


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="sop_lint.py",
        description="Read-only linter for Voice-to-SOP ledgers and draft SOPs.")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp):
        sp.add_argument("--json", action="store_true", help="machine-readable output")
        sp.add_argument("--strict", action="store_true", help="exit 1 on warnings too")
        sp.add_argument("--no-tags", action="store_true",
                        help="hide the per-tag listing (counts only)")

    def ledger_flags(sp):
        g = sp.add_mutually_exclusive_group()
        g.add_argument("--ledger", metavar="PATH",
                       help=f"PERSONAL ledger (default: {DEFAULT_PERSONAL_LEDGER})")
        g.add_argument("--client-ledger", metavar="PATH",
                       help="client ledger, used INSTEAD of the personal one")

    sp = sub.add_parser("ledger", help="validate a correction ledger")
    ledger_flags(sp); common(sp)
    sp = sub.add_parser("sop", help="lint a draft SOP")
    sp.add_argument("sop", metavar="SOP_PATH"); common(sp)
    sp = sub.add_parser("check", help="ledger + SOP + mode/scope match")
    sp.add_argument("sop", metavar="SOP_PATH"); ledger_flags(sp); common(sp)

    args = p.parse_args(argv)
    reports = []
    if args.cmd in ("ledger", "check"):
        path, client = resolve_ledger(args)
        reports.append(validate_ledger(path, client))
    if args.cmd in ("sop", "check"):
        reports.append(lint_sop(args.sop))
    if args.cmd == "check":
        led, sop = reports
        x = Report(target=f"{sop.target} vs {led.target}")
        mode, ws = sop.data.get("mode"), led.data["workspace"]
        if mode and mode != ws:
            x.add("error", "mode-ledger-mismatch",
                  f"SOP Mode is {mode} but the ledger is a {ws} ledger. "
                  "Use the ledger for the SOP's own workspace.")
        reports.append(x)
    return emit(reports, args)


if __name__ == "__main__":
    sys.exit(main())
