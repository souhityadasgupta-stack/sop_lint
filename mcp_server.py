from pathlib import Path
import tempfile
from mcp.server.mcpserver import MCPServer
import sop_service

mcp = MCPServer("sop-lint")


def _clean_path(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned if cleaned else None


@mcp.tool()
def lint_sop_file(
    sop_path: str,
    ledger_path: str | None = None,
    client_ledger_path: str | None = None,
) -> dict:
    """Lint an SOP file on disk and return the dictionary result from sop_service.run_check."""
    result = sop_service.run_check(
        sop_path.strip(),
        ledger_path=_clean_path(ledger_path),
        client_ledger_path=_clean_path(client_ledger_path),
    )
    return {
        "sop_path": sop_path.strip(),
        "result": result,
    }


@mcp.tool()
def lint_sop_markdown(
    markdown_text: str,
    filename: str = "sop_input.md",
    ledger_path: str | None = None,
    client_ledger_path: str | None = None,
) -> dict:
    """Write markdown_text to a temporary .md file and lint it using sop_service.run_check."""
    safe_name = Path(filename).name or "sop_input.md"
    if not safe_name.endswith(".md"):
        safe_name = f"{safe_name}.md"

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_sop = Path(tmpdir) / safe_name
        tmp_sop.write_text(markdown_text, encoding="utf-8")
        result = sop_service.run_check(
            str(tmp_sop),
            ledger_path=_clean_path(ledger_path),
            client_ledger_path=_clean_path(client_ledger_path),
        )

    return {
        "source_filename": safe_name,
        "result": result,
    }


if __name__ == "__main__":
    mcp.run()