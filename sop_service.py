#!/usr/bin/env python3
"""sop_service.py: call sop_lint from Python and get a structured result.

    from sop_service import run_check
    result = run_check(r"C:\\path with spaces\\my_sop.md",
                       ledger_path=r"C:\\path with spaces\\correction_ledger.md")

run_check() never raises for lint problems or bad input. It returns:

    {
      "ok":        bool  True only when exit_code == 0
      "exit_code": int   0 clean, 1 errors found, 2 missing/unreadable file
                         or bad usage (same codes as the sop_lint CLI)
      "errors":    list  error findings   (dicts, see below)
      "warnings":  list  warning findings (dicts, see below)
      "stdout":    str   everything sop_lint printed to stdout (its --json report)
      "stderr":    str   everything sop_lint printed to stderr (e.g. "STOP: ...")
    }

Each finding is {"target", "code", "message", "line"}, where target is the
file (or "SOP vs ledger" pair) the finding belongs to and line may be None.

Which sop_lint command runs:
    no ledger given        -> `sop SOP_PATH`                    (SOP only)
    ledger_path            -> `check SOP_PATH --ledger PATH`
    client_ledger_path     -> `check SOP_PATH --client-ledger PATH`
    both                   -> exit_code 2, like the CLI (ledgers are never mixed)

Like sop_lint, this module is read-only: it never writes to any SOP or ledger.
sop_lint.py itself is used unchanged. Standard library only. Python 3.8+.
"""

from __future__ import annotations

import io
import json
import os
import sys
import traceback
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

# Import sop_lint from the folder this file lives in, whatever the current
# working directory is.
_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import sop_lint  # noqa: E402

__all__ = ["run_check"]


def _exit_code(code) -> int:
    """Map a SystemExit code to an int the way the interpreter would."""
    if code is None:
        return 0
    if isinstance(code, int):
        return code
    return 1  # sys.exit("message") exits 1


def _findings(stdout: str):
    """Split sop_lint's --json report into (errors, warnings)."""
    errors, warnings = [], []
    try:
        reports = json.loads(stdout)
    except ValueError:
        return errors, warnings  # nothing (or no JSON) printed, e.g. exit 2
    if not isinstance(reports, list):
        return errors, warnings
    for rep in reports:
        target = rep.get("target")
        for f in rep.get("findings", []):
            item = {"target": target, "code": f.get("code"),
                    "message": f.get("message"), "line": f.get("line")}
            if f.get("level") == "error":
                errors.append(item)
            elif f.get("level") == "warning":
                warnings.append(item)
    return errors, warnings


def run_check(sop_path, ledger_path=None, client_ledger_path=None) -> dict:
    """Lint one SOP (and optionally a ledger) and return a result dict.

    Paths may be str or pathlib.Path, including Windows paths with spaces.
    """
    argv = ["check" if (ledger_path or client_ledger_path) else "sop",
            os.fspath(sop_path), "--json"]
    if ledger_path:
        argv += ["--ledger", os.fspath(ledger_path)]
    if client_ledger_path:
        argv += ["--client-ledger", os.fspath(client_ledger_path)]

    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = sop_lint.main(argv)
        except SystemExit as exc:  # read_text() STOP, argparse usage errors
            code = _exit_code(exc.code)
        except Exception:  # unexpected crash: report it, don't raise
            traceback.print_exc()
            code = 2

    stdout, stderr = out.getvalue(), err.getvalue()
    code = _exit_code(code)
    errors, warnings = _findings(stdout)
    return {"ok": code == 0, "exit_code": code, "errors": errors,
            "warnings": warnings, "stdout": stdout, "stderr": stderr}


if __name__ == "__main__":
    # Quick manual use: python sop_service.py SOP [--ledger P | --client-ledger P]
    import argparse
    ap = argparse.ArgumentParser(description="Print run_check() as JSON.")
    ap.add_argument("sop")
    ap.add_argument("--ledger")
    ap.add_argument("--client-ledger")
    a = ap.parse_args()
    res = run_check(a.sop, a.ledger, a.client_ledger)
    print(json.dumps({k: v for k, v in res.items() if k != "stdout"},
                     indent=2, ensure_ascii=False))
    sys.exit(res["exit_code"])
