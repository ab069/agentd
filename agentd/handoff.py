"""Cross-agent context continuity via STATE.md / HANDOFF.md."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path


def read_handoff_context(handoff_path: Path, max_chars: int = 4000) -> str:
    """Return a bounded snapshot of the workspace handoff file if present."""
    if not handoff_path.exists():
        return ""
    try:
        text = handoff_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + "\n... [truncated by agentd]"


def append_handoff_entry(
    handoff_path: Path,
    *,
    agent_name: str,
    task_id: str,
    prompt: str,
    status: str,
    exit_code: int | None,
    output_tail: str,
) -> None:
    """Append a concise run summary to the handoff log so future wakes retain memory."""
    handoff_path.parent.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    body = output_tail
    sep = "-" * 60
    if sep in body:
        body = body.split(sep, 1)[1]
    lines = [ln.strip() for ln in body.strip().splitlines() if ln.strip()]
    snippet = " ".join(lines[-3:])[:300]
    prompt_short = " ".join(prompt.strip().splitlines())[:160]

    header = ""
    if not handoff_path.exists():
        header = (
            "# Agent Handoff State\n\n"
            "> Managed by `agentd`. Every sub-agent reads this on wake and logs here before sleeping.\n\n"
            "## Run Log\n\n"
        )

    entry = (
        f"- **{ts}** · `{agent_name}` · task `{task_id}` · **{status.upper()}** "
        f"(exit={exit_code})\n"
        f"  - Prompt: {prompt_short}\n"
    )
    if snippet:
        entry += f"  - Summary: `{snippet}`\n"

    with handoff_path.open("a", encoding="utf-8") as fh:
        if header:
            fh.write(header)
        fh.write(entry)
