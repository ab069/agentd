# ⚡ agentd

**`systemd` for AI agents.** A 24/7 zero-dependency supervisor daemon that keeps specialist AI sub-agents **asleep (0 MB RAM, 0 tokens)** until a task arrives, **wakes the right sub-agent on demand**, enforces **concurrency & daily budget ceilings**, persists **handoff memory across wakes**, and **puts them back to sleep automatically**.

[![CI](https://github.com/ab069/agentd/actions/workflows/ci.yml/badge.svg)](https://github.com/ab069/agentd/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776ab.svg)](https://www.python.org/)
[![Zero Dependencies](https://img.shields.io/badge/dependencies-0%20(stdlib%20only)-22c55e.svg)](#why-agentd)

<p align="center">
  <img src="docs/dashboard.png" alt="agentd 24/7 Super-Agent Mission Control Web UI" width="100%">
</p>

---

## Why `agentd`?

Running multiple AI coding agents (`claude`, `codex`, `opencode`, `agy`, or custom scripts) 24/7 usually breaks in four ways:

1. **Idle agents burn RAM and tokens** when left open in terminal panes.
2. **One runaway loop can drain your API bill overnight** without hard daily run/cost caps.
3. **Turning an agent off wipes its context** unless every wake/sleep cycle writes to a shared handoff log.
4. **Terminal-pane orchestrators break on Windows** or require `tmux`, Go toolchains, or Docker.

`agentd` solves all four in a single **zero-dependency Python stdlib package** that runs identically on **Windows, macOS, and Linux**.

```text
                    ┌──────────────────────────────────────────┐
  CLI / Webhook ───▶│              agentd (24/7)               │◀─── Built-in Cron
  File Watcher  ───▶│  Router · Concurrency & Budget Ceilings  │◀─── MCP Server (stdio)
                    │  SQLite Crash-Safe Queue · Web Dashboard │
                    └──────┬─────────────┬──────────────┬──────┘
                           │ wake / sleep│              │
                     ┌─────▼─────┐ ┌─────▼─────┐  ┌─────▼─────┐
                     │   coder   │ │researcher │  │    ops    │
                     │ (claude)  │ │  (codex)  │  │  (script) │
                     │ SLEEPING  │ │  RUNNING  │  │ SLEEPING  │
                     └─────┬─────┘ └─────┬─────┘  └─────┬─────┘
                           └─────────────┴──────────────┘
                                         ▼
                             STATE.md (Shared Handoff)
```

---

## Features

- **Sleep-to-Zero Sub-Agent Pool:** Sub-agents consume **0 processes, 0 RAM, and 0 tokens** while idle. `agentd` wakes a sub-agent when work matches its routes and returns it to `SLEEPING` on completion.
- **Smart Task Routing:** Dispatch a prompt without naming an agent — `agentd` scores keyword and `/regex/` route rules to pick the right specialist (`coder`, `researcher`, `reviewer`, `ops`, etc.).
- **Hard 24/7 Guardrails:** Enforce `max_concurrent`, per-agent `timeout_s`, exponential retry backoff (`max_retries`), `max_daily_runs`, and `max_daily_cost_usd` ceilings.
- **4 Built-in Triggers:** CLI (`agentd submit`), HTTP webhooks (`POST /api/tasks`), 5-field cron schedules (`0 * * * *`), and file-change watchers (`watch_paths`).
- **Live Web Control Plane (`http://127.0.0.1:7777`):** Zero-build dark-mode dashboard to monitor sub-agents, toggle them **ON / OFF / Force Sleep**, dispatch tasks, and inspect logs from desktop or mobile (e.g. over Tailscale).
- **Zero-Amnesia Handoff (`STATE.md`):** Injects `AGENTD_HANDOFF_FILE` and `AGENTD_HANDOFF_CONTEXT` on every wake and appends a structured run summary before sleep (pairs seamlessly with [`ab069/agent-handoff`](https://github.com/ab069/agent-handoff)).
- **Native MCP Server (`agentd mcp`):** Control your 24/7 sub-agent fleet directly from Claude Code, Antigravity, Cursor, or Codex over stdio JSON-RPC 2.0.
- **Crash-Safe SQLite Queue:** Tasks, daily counters, and agent switches survive host reboots cleanly.

---

## Quickstart (30 seconds)

```bash
# 1. Install directly from GitHub (zero third-party dependencies)
pip install git+https://github.com/ab069/agentd.git

# 2. Scaffold agentd.toml in your project
agentd init

# 3. Start the 24/7 supervisor + live dashboard (http://127.0.0.1:7777)
agentd up
```

In another terminal:

```bash
# Auto-routed to `coder` (wakes -> runs -> logs to STATE.md -> sleeps)
agentd submit "Fix the flaky timezone test in tests/test_dates.py"

# Auto-routed to `researcher`
agentd submit "Compare SQLite WAL vs DuckDB for local telemetry"

# Inspect live status, turn sub-agents OFF/ON, or view logs
agentd status
agentd disable ops
agentd enable ops
agentd logs <task_id>
```

---

## Configuration (`agentd.toml`)

Drop in any CLI agent (`claude`, `codex`, `opencode`, `agy`, or custom Python/shell workers):

```toml
[daemon]
host = "127.0.0.1"
port = 7777
max_concurrent = 2
max_daily_cost_usd = 20.0
handoff_file = "STATE.md"
default_agent = "coder"

[agents.coder]
role = "engineer"
description = "Implements fixes and runs tests via Claude Code."
command = ["claude", "-p", "{prompt}"]
routes = ["fix", "bug", "implement", "refactor", "test", "/PR #\\d+/"]
timeout_s = 600
max_retries = 1
max_daily_runs = 40
est_cost_usd = 0.35

[agents.researcher]
role = "analyst"
description = "Deep research and doc synthesis via Codex CLI."
command = ["codex", "exec", "{prompt}"]
routes = ["research", "compare", "audit", "summarize", "docs"]
timeout_s = 300
max_daily_runs = 50
est_cost_usd = 0.15

[agents.watchdog]
role = "ops"
description = "Runs hourly repo health checks and watches src/ changes."
command = ["python", "scripts/health_check.py"]
cron = "0 * * * *"
cron_prompt = "Run hourly test suite and dependency check."
watch_paths = ["src"]
watch_prompt = "Source files changed; run fast verification."
max_daily_runs = 48
est_cost_usd = 0.0
```

Every sub-agent receives these environment variables on wake:
- `AGENTD_TASK_ID`
- `AGENTD_TASK_PROMPT`
- `AGENTD_AGENT_NAME` / `AGENTD_AGENT_ROLE`
- `AGENTD_HANDOFF_FILE` / `AGENTD_HANDOFF_CONTEXT`

---

## MCP Integration (Claude Code / Antigravity / Cursor)

Add `agentd` to your MCP client config so your primary AI assistant can spawn and manage background sub-agents natively:

```json
{
  "mcpServers": {
    "agentd": {
      "command": "agentd",
      "args": ["mcp", "--config", "/path/to/agentd.toml"]
    }
  }
}
```

Exposed MCP tools:
- `agentd_status` — Live daemon uptime, sub-agent states, budget usage, and recent tasks.
- `agentd_submit_task` — Dispatch a task (auto-routed or explicit agent).
- `agentd_toggle_agent` — Turn a sub-agent `enable`, `disable`, or force `sleep`.
- `agentd_get_logs` — Read stdout/stderr logs for any task ID.

---

## HTTP API

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/` | Live dark-mode Web Dashboard |
| `GET` | `/api/health` | Health check (`{"ok": true, "version": "..."}`) |
| `GET` | `/api/status` | Full supervisor, agent, budget, and task snapshot |
| `POST` | `/api/tasks` | Queue a task (`{"prompt": "...", "agent": null, "priority": 0}`) |
| `GET` | `/api/tasks/<id>/logs` | Fetch captured stdout/stderr logs |
| `POST` | `/api/agents/<name>/enable` | Turn a sub-agent ON |
| `POST` | `/api/agents/<name>/disable` | Turn a sub-agent OFF (and stop if running) |
| `POST` | `/api/agents/<name>/sleep` | Force a running sub-agent back to sleep |

---

## How `agentd` Compares

| Capability | `tmux` | Terminal Grids (`initech`) | **`agentd`** |
|---|---|---|---|
| Sleep-to-zero sub-agents (0 RAM when idle) | No | Manual suspend | **Automatic wake/sleep** |
| Smart task-to-agent routing | No | Manual send | **Built-in keyword & regex router** |
| Daily cost & run ceilings | No | No | **Built-in hard caps** |
| Built-in cron + file watcher + webhooks | No | Cron + watches | **All 4 built in** |
| Native MCP server | No | No | **Built-in (`agentd mcp`)** |
| Native Windows + macOS + Linux | Broken on Windows | Go binary | **Zero-dep Python stdlib** |

---

## License

MIT © [ab069](https://github.com/ab069)
