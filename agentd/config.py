"""Configuration loading, validation, and workspace scaffolding for agentd."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 fallback
    tomllib = None  # type: ignore[assignment]


@dataclass
class AgentSpec:
    """Declarative specification for a managed sub-agent."""

    name: str
    command: list[str]
    role: str = "worker"
    description: str = ""
    cwd: str = "."
    env: dict[str, str] = field(default_factory=dict)
    routes: list[str] = field(default_factory=list)
    enabled: bool = True
    timeout_s: int = 300
    max_retries: int = 1
    retry_backoff_s: float = 5.0
    max_daily_runs: int = 100
    est_cost_usd: float = 0.0
    cron: str = ""
    cron_prompt: str = ""
    watch_paths: list[str] = field(default_factory=list)
    watch_prompt: str = "Files changed in watched path. Inspect and act."


@dataclass
class DaemonConfig:
    """Top-level configuration for the 24/7 agentd supervisor."""

    host: str = "127.0.0.1"
    port: int = 7777
    max_concurrent: int = 2
    max_daily_cost_usd: float = 25.0
    poll_interval_s: float = 0.5
    state_dir: str = ".agentd"
    handoff_file: str = "STATE.md"
    default_agent: str = ""
    agents: dict[str, AgentSpec] = field(default_factory=dict)

    def resolve_state_dir(self, base_dir: Path) -> Path:
        p = Path(self.state_dir)
        return p if p.is_absolute() else (base_dir / p)

    def resolve_handoff_file(self, base_dir: Path) -> Path:
        p = Path(self.handoff_file)
        return p if p.is_absolute() else (base_dir / p)


def _strip_toml_comment(line: str) -> str:
    in_quotes = False
    quote_char = ""
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_quotes and quote_char == '"':
            escaped = True
            continue
        if ch in ('"', "'"):
            if not in_quotes:
                in_quotes = True
                quote_char = ch
            elif ch == quote_char:
                in_quotes = False
                quote_char = ""
        elif ch == "#" and not in_quotes:
            return line[:idx]
    return line


def _parse_toml_value(raw: str) -> Any:
    val = raw.strip()
    if not val:
        return ""
    if val == "true":
        return True
    if val == "false":
        return False
    if (val.startswith('"') and val.endswith('"')) or (
        val.startswith("'") and val.endswith("'")
    ):
        if val.startswith('"'):
            return json.loads(val)
        return val[1:-1]
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        # Split on commas outside quotes
        items: list[Any] = []
        buf: list[str] = []
        in_q = False
        q_ch = ""
        esc = False
        for ch in inner:
            if esc:
                buf.append(ch)
                esc = False
                continue
            if ch == "\\" and in_q and q_ch == '"':
                buf.append(ch)
                esc = True
                continue
            if ch in ('"', "'"):
                if not in_q:
                    in_q = True
                    q_ch = ch
                elif ch == q_ch:
                    in_q = False
                    q_ch = ""
                buf.append(ch)
            elif ch == "," and not in_q:
                token = "".join(buf).strip()
                if token:
                    items.append(_parse_toml_value(token))
                buf = []
            else:
                buf.append(ch)
        token = "".join(buf).strip()
        if token:
            items.append(_parse_toml_value(token))
        return items
    if val.startswith("{") and val.endswith("}"):
        inner = val[1:-1].strip()
        if not inner:
            return {}
        result: dict[str, Any] = {}
        for pair in inner.split(","):
            if "=" not in pair:
                continue
            k, v = pair.split("=", 1)
            result[k.strip().strip('"').strip("'")] = _parse_toml_value(v)
        return result
    if re.fullmatch(r"-?\d+", val):
        return int(val)
    if re.fullmatch(r"-?\d+\.\d+", val):
        return float(val)
    return val


def _fallback_parse_toml(text: str) -> dict[str, Any]:
    """Minimal TOML subset parser for Python 3.10 environments without tomllib."""
    root: dict[str, Any] = {}
    current = root
    for raw_line in text.splitlines():
        line = _strip_toml_comment(raw_line).strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            header = line[1:-1].strip()
            parts = [p.strip().strip('"').strip("'") for p in header.split(".")]
            target = root
            for part in parts:
                target = target.setdefault(part, {})
            current = target
            continue
        if "=" in line:
            k, v = line.split("=", 1)
            current[k.strip().strip('"').strip("'")] = _parse_toml_value(v)
    return root


def _load_raw_config(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        return json.loads(text)
    if tomllib is not None:
        return tomllib.loads(text)
    return _fallback_parse_toml(text)


def load_config(path: Path) -> DaemonConfig:
    """Load and validate a DaemonConfig from agentd.toml or agentd.json."""
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")

    raw = _load_raw_config(path)
    daemon_raw = raw.get("daemon", raw)
    agents_raw = raw.get("agents", {})

    agents: dict[str, AgentSpec] = {}
    for name, spec_data in agents_raw.items():
        if not isinstance(spec_data, dict):
            continue
        cmd = spec_data.get("command")
        if isinstance(cmd, str):
            cmd_list = [cmd]
        elif isinstance(cmd, list) and all(isinstance(x, str) for x in cmd):
            cmd_list = list(cmd)
        else:
            raise ValueError(f"Agent '{name}' must define 'command' as a list of strings")

        agents[name] = AgentSpec(
            name=name,
            command=cmd_list,
            role=str(spec_data.get("role", "worker")),
            description=str(spec_data.get("description", "")),
            cwd=str(spec_data.get("cwd", ".")),
            env={str(k): str(v) for k, v in spec_data.get("env", {}).items()},
            routes=[str(r) for r in spec_data.get("routes", [])],
            enabled=bool(spec_data.get("enabled", True)),
            timeout_s=int(spec_data.get("timeout_s", 300)),
            max_retries=int(spec_data.get("max_retries", 1)),
            retry_backoff_s=float(spec_data.get("retry_backoff_s", 5.0)),
            max_daily_runs=int(spec_data.get("max_daily_runs", 100)),
            est_cost_usd=float(spec_data.get("est_cost_usd", 0.0)),
            cron=str(spec_data.get("cron", "")),
            cron_prompt=str(spec_data.get("cron_prompt", "")),
            watch_paths=[str(p) for p in spec_data.get("watch_paths", [])],
            watch_prompt=str(
                spec_data.get(
                    "watch_prompt",
                    "Files changed in watched path. Inspect and act.",
                )
            ),
        )

    default_agent = str(daemon_raw.get("default_agent", ""))
    if not default_agent and agents:
        default_agent = next(iter(agents.keys()))

    return DaemonConfig(
        host=str(daemon_raw.get("host", "127.0.0.1")),
        port=int(daemon_raw.get("port", 7777)),
        max_concurrent=max(1, int(daemon_raw.get("max_concurrent", 2))),
        max_daily_cost_usd=float(daemon_raw.get("max_daily_cost_usd", 25.0)),
        poll_interval_s=max(0.05, float(daemon_raw.get("poll_interval_s", 0.5))),
        state_dir=str(daemon_raw.get("state_dir", ".agentd")),
        handoff_file=str(daemon_raw.get("handoff_file", "STATE.md")),
        default_agent=default_agent,
        agents=agents,
    )


DEFAULT_TOML_TEMPLATE = """# agentd.toml — systemd for AI agents
# Docs: https://github.com/ab069/agentd

[daemon]
host = "127.0.0.1"
port = 7777
max_concurrent = 2
max_daily_cost_usd = 25.0
poll_interval_s = 0.5
state_dir = ".agentd"
handoff_file = "STATE.md"
default_agent = "coder"

# Each sub-agent stays SLEEPING (0 RAM, 0 tokens) until a matching task,
# cron schedule, webhook, file change, or MCP call wakes it up.
# Use `{prompt}` in `command` to inject the task prompt, or read the
# `AGENTD_TASK_PROMPT` and `AGENTD_HANDOFF_FILE` environment variables.

[agents.coder]
role = "engineer"
description = "Writes code, fixes bugs, and runs tests on demand."
# Swap to ["claude", "-p", "{prompt}"] or ["codex", "exec", "{prompt}"] when ready:
command = ["python", "-c", "import os; print('[coder] Completed:', os.environ.get('AGENTD_TASK_PROMPT', ''))"]
routes = ["fix", "bug", "implement", "refactor", "test", "code", "pr"]
timeout_s = 600
max_retries = 1
max_daily_runs = 50
est_cost_usd = 0.25

[agents.researcher]
role = "analyst"
description = "Investigates issues, docs, and benchmarks without touching code."
command = ["python", "-c", "import os; print('[researcher] Summary for:', os.environ.get('AGENTD_TASK_PROMPT', ''))"]
routes = ["research", "investigate", "compare", "audit", "docs", "summarize"]
timeout_s = 300
max_retries = 1
max_daily_runs = 50
est_cost_usd = 0.10

[agents.ops]
role = "watchdog"
description = "Scheduled health check & housekeeping worker."
command = ["python", "-c", "import os; print('[ops] Health check OK:', os.environ.get('AGENTD_TASK_PROMPT', ''))"]
routes = ["deploy", "health", "monitor", "cleanup", "backup"]
cron = "0 * * * *"
cron_prompt = "Run hourly repository and environment health check."
timeout_s = 120
max_retries = 0
max_daily_runs = 48
est_cost_usd = 0.02
"""


def init_workspace(target_dir: Path, force: bool = False) -> Path:
    """Scaffold agentd.toml and .agentd/ directory in target_dir."""
    target_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = target_dir / "agentd.toml"
    if cfg_path.exists() and not force:
        raise FileExistsError(f"{cfg_path} already exists (use --force to overwrite)")
    cfg_path.write_text(DEFAULT_TOML_TEMPLATE, encoding="utf-8")
    (target_dir / ".agentd").mkdir(exist_ok=True)
    return cfg_path
