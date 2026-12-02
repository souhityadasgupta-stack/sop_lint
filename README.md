# sop_lint

Deterministic SOP and shift-handover Markdown linting with a Python service
layer, a local HTTP JSON API, and a `unittest` suite.

## Overview

`sop_lint` validates SOP documents and correction/compliance ledgers before
they enter downstream operational or AI-assisted workflows. Checks are
read-only and return reproducible findings, including SOP-to-ledger mode and
scope mismatches.

## Repository structure

- `sop_lint.py` — Core linter and command-line interface.
- `sop_service.py` — `run_check()` wrapper that returns structured results.
- `api.py` — Local HTTP API exposing `GET` and `POST /check`.
- `test_sop_lint.py` — Core rule-validation and CLI tests.
- `test_sop_service.py` — Service-layer result and error-handling tests.
- `test_api.py` — HTTP integration tests for `/check`.
- `.gitignore` — Excludes Python bytecode and test cache files.

## Quick start

### Run the full test suite

```powershell
py -B -m unittest -v test_sop_lint test_sop_service test_api
```

### Use the command-line interface

```powershell
py sop_lint.py sop "C:\path\to\sop.md" --json
py sop_lint.py check "C:\path\to\sop.md" --ledger "C:\path\to\ledger.md" --json
```

Use `--client-ledger` instead of `--ledger` for a client ledger. The two
ledger options are mutually exclusive.

### Use the Python service

```python
from sop_service import run_check

result = run_check(
    r"C:\path\to\sop.md",
    ledger_path=r"C:\path\to\ledger.md",
)
print(result["ok"], result["errors"], result["warnings"])
```

The result includes `ok`, `exit_code`, `errors`, `warnings`, `stdout`, and
`stderr`. Exit code `0` indicates a clean check, `1` indicates lint errors,
and `2` indicates missing or unreadable input or invalid usage.

### Start the local HTTP API

```powershell
py api.py
```

The server listens on `127.0.0.1:8000`. `POST /check` accepts JSON, while
`GET /check` accepts the same fields as query parameters. Both methods require
`sop_path` and accept optional `ledger_path` or `client_ledger_path`.

Example PowerShell request:

```powershell
$body = @{
    sop_path = "C:\path\to\sop.md"
    ledger_path = "C:\path\to\ledger.md"
} | ConvertTo-Json

Invoke-RestMethod -Method Post `
    -Uri "http://127.0.0.1:8000/check" `
    -ContentType "application/json" `
    -Body $body
```