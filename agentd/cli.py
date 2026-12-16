"""Command-line interface for agentd — systemd for AI agents."""

from __future__ import annotations

import argparse
import json
import signal
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import __version__
from .config import init_workspace, load_config
from .mcp_server import MCPServer
from .router import route_task
from .server import DashboardServer
from .store import StateStore
from .supervisor import Supervisor


def _api_request(
    host: str,
    port: int,
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    url = f"http://{host}:{port}{path}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data else {},
    )
    try:
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError):
        return None


def _resolve_config_path(raw: str | None) -> Path:
    if raw:
        return Path(raw).resolve()
    cwd = Path.cwd()
    for name in ("agentd.toml", "agentd.json"):
        candidate = cwd / name
        if candidate.exists():
            return candidate
    return cwd / "agentd.toml"


def _cmd_init(args: argparse.Namespace) -> int:
    target = Path(args.dir).resolve()
    try:
        cfg_path = init_workspace(target, force=args.force)
    except FileExistsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"Initialized agentd workspace at {cfg_path}")
    print("Next steps:")
    print("  1. Review agentd.toml (swap commands to claude/codex/agy when ready)")
    print("  2. Start the 24/7 supervisor:  agentd up")
    print("  3. Dispatch a task:            agentd submit \"Fix failing tests\"")
    return 0


def _cmd_up(args: argparse.Namespace) -> int:
    cfg_path = _resolve_config_path(args.config)
    config = load_config(cfg_path)
    if args.host:
        config.host = args.host
    if args.port:
        config.port = args.port

    supervisor = Supervisor(config, cfg_path.parent)
    server = DashboardServer(supervisor, config.host, config.port)
    supervisor.start_background()
    server.start_background()

    print(
        f"agentd v{__version__} running 24/7 supervisor "
        f"(agents={len(config.agents)}, max_concurrent={config.max_concurrent})"
    )
    print(f"Dashboard & API: http://{server.host}:{server.port}")
    print("Press Ctrl+C to stop cleanly.")

    stop_flag = False

    def _handle_sig(_signum: int, _frame: Any) -> None:
        nonlocal stop_flag
        stop_flag = True

    signal.signal(signal.SIGINT, _handle_sig)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_sig)

    try:
        while not stop_flag:
            time.sleep(0.25)
    finally:
        print("\nShutting down agentd...")
        server.stop()
        supervisor.stop()
    return 0


def _cmd_submit(args: argparse.Namespace) -> int:
    cfg_path = _resolve_config_path(args.config)
    config = load_config(cfg_path)
    prompt = " ".join(args.prompt).strip()
    if not prompt:
        print("error: prompt cannot be empty", file=sys.stderr)
        return 1

    res = _api_request(
        config.host,
        config.port,
        "POST",
        "/api/tasks",
        {
            "prompt": prompt,
            "agent": args.agent,
            "source": "cli",
            "priority": args.priority,
        },
    )
    if res is None:
        # Offline queue directly into SQLite so it executes as soon as `agentd up` starts
        store = StateStore(config.resolve_state_dir(cfg_path.parent) / "agentd.db")
        try:
            store.sync_agents({n: s.enabled for n, s in config.agents.items()})
            decision = route_task(
                config,
                prompt,
                explicit_agent=args.agent,
                disabled_agents=store.get_disabled_agents(),
            )
            spec = config.agents[decision.agent_name]
            res = store.enqueue_task(
                prompt=prompt,
                agent_name=decision.agent_name,
                route_reason=decision.reason,
                source="cli",
                priority=args.priority,
                est_cost_usd=spec.est_cost_usd,
            )
        finally:
            store.close()

    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(
            f"Queued task {res['id']} -> agent '{res['agent_name']}' "
            f"({res.get('route_reason', '')})"
        )
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    cfg_path = _resolve_config_path(args.config)
    config = load_config(cfg_path)
    live = _api_request(config.host, config.port, "GET", "/api/status")
    if live is None:
        store = StateStore(config.resolve_state_dir(cfg_path.parent) / "agentd.db")
        try:
            store.sync_agents({n: s.enabled for n, s in config.agents.items()})
            data = {
                "daemon_online": False,
                "usage": store.daily_usage(),
                "agents": store.get_agent_states(),
                "tasks": store.list_tasks(limit=10),
            }
        finally:
            store.close()
    else:
        data = {"daemon_online": True, **live}

    if args.json:
        print(json.dumps(data, indent=2))
        return 0

    state_label = "ONLINE" if data["daemon_online"] else "OFFLINE"
    usage = data["usage"]
    print(
        f"agentd [{state_label}] · today runs: {usage['total_runs']} · "
        f"est cost: ${usage['total_cost_usd']:.2f}"
    )
    print("\nSub-Agents:")
    for ag in data["agents"]:
        enabled_tag = "ON" if ag.get("enabled", True) else "OFF"
        print(
            f"  - {ag['name']:<14} status={ag.get('status', 'sleeping'):<10} "
            f"switch={enabled_tag:<3} runs={ag.get('total_runs', 0)}"
        )
    if data["tasks"]:
        print("\nRecent Tasks:")
        for t in data["tasks"][:8]:
            print(
                f"  - {t['id']} [{t['status']:<8}] ({t['agent_name']}) "
                f"{t['prompt'][:70]}"
            )
    return 0


def _cmd_toggle(args: argparse.Namespace, action: str) -> int:
    cfg_path = _resolve_config_path(args.config)
    config = load_config(cfg_path)
    if args.agent not in config.agents:
        print(f"error: unknown agent '{args.agent}'", file=sys.stderr)
        return 1
    live = _api_request(
        config.host, config.port, "POST", f"/api/agents/{args.agent}/{action}", {}
    )
    if live is None and action in ("enable", "disable"):
        store = StateStore(config.resolve_state_dir(cfg_path.parent) / "agentd.db")
        try:
            store.sync_agents({n: s.enabled for n, s in config.agents.items()})
            store.set_agent_enabled(args.agent, action == "enable")
        finally:
            store.close()
    print(f"Agent '{args.agent}': {action} applied.")
    return 0


def _cmd_logs(args: argparse.Namespace) -> int:
    cfg_path = _resolve_config_path(args.config)
    config = load_config(cfg_path)
    live = _api_request(
        config.host, config.port, "GET", f"/api/tasks/{args.task_id}/logs"
    )
    if live is not None and "logs" in live:
        print(live["logs"], end="")
        return 0
    store = StateStore(config.resolve_state_dir(cfg_path.parent) / "agentd.db")
    try:
        task = store.get_task(args.task_id)
        if not task:
            print(f"error: task '{args.task_id}' not found", file=sys.stderr)
            return 1
        lp = Path(task["log_path"]) if task.get("log_path") else None
        if lp and lp.exists():
            print(lp.read_text(encoding="utf-8", errors="replace"), end="")
        else:
            print("(no logs yet)")
        return 0
    finally:
        store.close()


def _cmd_mcp(args: argparse.Namespace) -> int:
    cfg_path = _resolve_config_path(args.config)
    server = MCPServer(cfg_path)
    server.serve_stdio()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agentd",
        description="systemd for AI agents — 24/7 zero-dependency supervisor daemon.",
    )
    parser.add_argument(
        "--version", action="version", version=f"agentd {__version__}"
    )
    parser.add_argument(
        "-c", "--config", help="Path to agentd.toml or agentd.json"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Scaffold agentd.toml in a workspace")
    p_init.add_argument("dir", nargs="?", default=".", help="Target directory")
    p_init.add_argument("--force", action="store_true", help="Overwrite existing config")

    p_up = sub.add_parser("up", help="Start the 24/7 supervisor daemon + web dashboard")
    p_up.add_argument("--host", help="Override bind host")
    p_up.add_argument("--port", type=int, help="Override HTTP dashboard port")

    p_sub = sub.add_parser("submit", help="Dispatch a task (auto-routed to best sub-agent)")
    p_sub.add_argument("prompt", nargs="+", help="Task prompt")
    p_sub.add_argument("-a", "--agent", help="Explicit sub-agent name")
    p_sub.add_argument("-p", "--priority", type=int, default=0, help="Task priority")
    p_sub.add_argument("--json", action="store_true", help="Output JSON")

    p_stat = sub.add_parser("status", help="Show supervisor & sub-agent status")
    p_stat.add_argument("--json", action="store_true", help="Output JSON")

    p_en = sub.add_parser("enable", help="Turn a sub-agent ON")
    p_en.add_argument("agent", help="Sub-agent name")

    p_dis = sub.add_parser("disable", help="Turn a sub-agent OFF")
    p_dis.add_argument("agent", help="Sub-agent name")

    p_slp = sub.add_parser("sleep", help="Force a running sub-agent back to sleep")
    p_slp.add_argument("agent", help="Sub-agent name")

    p_logs = sub.add_parser("logs", help="View logs for a task ID")
    p_logs.add_argument("task_id", help="Task ID")

    sub.add_parser("mcp", help="Run stdio MCP server for Claude Code / Antigravity / Cursor")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "init":
        return _cmd_init(args)
    if args.command == "up":
        return _cmd_up(args)
    if args.command == "submit":
        return _cmd_submit(args)
    if args.command == "status":
        return _cmd_status(args)
    if args.command == "enable":
        return _cmd_toggle(args, "enable")
    if args.command == "disable":
        return _cmd_toggle(args, "disable")
    if args.command == "sleep":
        return _cmd_toggle(args, "sleep")
    if args.command == "logs":
        return _cmd_logs(args)
    if args.command == "mcp":
        return _cmd_mcp(args)
    return 1
