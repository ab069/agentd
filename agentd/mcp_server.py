"""Zero-dependency stdio JSON-RPC 2.0 MCP server for agentd."""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, TextIO

from . import __version__
from .config import DaemonConfig, load_config
from .router import route_task
from .store import StateStore


TOOLS = [
    {
        "name": "agentd_status",
        "description": "Get live status of the 24/7 agentd supervisor, all sub-agents (sleeping/running/disabled), daily budget usage, and recent tasks.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "agentd_submit_task",
        "description": "Dispatch a task to agentd. Automatically wakes the best matching sub-agent and puts it back to sleep when done.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Task instructions for the sub-agent."},
                "agent": {"type": "string", "description": "Optional explicit sub-agent name; omit to auto-route."},
                "priority": {"type": "integer", "description": "Higher priority tasks run first (default 0)."},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "agentd_toggle_agent",
        "description": "Turn a sub-agent ON (enable), OFF (disable), or force-sleep a running sub-agent.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "agent": {"type": "string", "description": "Sub-agent name."},
                "action": {
                    "type": "string",
                    "enum": ["enable", "disable", "sleep"],
                    "description": "Lifecycle action to apply.",
                },
            },
            "required": ["agent", "action"],
        },
    },
    {
        "name": "agentd_get_logs",
        "description": "Read stdout/stderr logs for a specific agentd task ID.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "Task ID returned by agentd_submit_task."},
            },
            "required": ["task_id"],
        },
    },
]


class MCPServer:
    """Stdio MCP server that proxies to a live agentd daemon or falls back to SQLite."""

    def __init__(self, config_path: Path) -> None:
        self.config_path = config_path.resolve()
        self.base_dir = self.config_path.parent
        self.config: DaemonConfig = load_config(self.config_path)
        self.api_base = f"http://{self.config.host}:{self.config.port}"

    def _http_call(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> dict[str, Any] | None:
        url = f"{self.api_base}{path}"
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

    def _open_store(self) -> StateStore:
        state_dir = self.config.resolve_state_dir(self.base_dir)
        store = StateStore(state_dir / "agentd.db")
        store.sync_agents({n: s.enabled for n, s in self.config.agents.items()})
        return store

    def call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "agentd_status":
            live = self._http_call("GET", "/api/status")
            if live is not None:
                return {"daemon_online": True, **live}
            store = self._open_store()
            try:
                return {
                    "daemon_online": False,
                    "agents": store.get_agent_states(),
                    "usage": store.daily_usage(),
                    "tasks": store.list_tasks(limit=20),
                }
            finally:
                store.close()

        if name == "agentd_submit_task":
            prompt = str(args.get("prompt", "")).strip()
            if not prompt:
                raise ValueError("'prompt' is required")
            agent = args.get("agent") or None
            priority = int(args.get("priority", 0))
            live = self._http_call(
                "POST",
                "/api/tasks",
                {"prompt": prompt, "agent": agent, "source": "mcp", "priority": priority},
            )
            if live is not None:
                return live
            store = self._open_store()
            try:
                decision = route_task(
                    self.config,
                    prompt,
                    explicit_agent=agent,
                    disabled_agents=store.get_disabled_agents(),
                )
                spec = self.config.agents[decision.agent_name]
                return store.enqueue_task(
                    prompt=prompt,
                    agent_name=decision.agent_name,
                    route_reason=decision.reason,
                    source="mcp",
                    priority=priority,
                    est_cost_usd=spec.est_cost_usd,
                )
            finally:
                store.close()

        if name == "agentd_toggle_agent":
            agent = str(args["agent"])
            action = str(args["action"])
            if action not in ("enable", "disable", "sleep"):
                raise ValueError(f"Unsupported action '{action}'")
            live = self._http_call("POST", f"/api/agents/{agent}/{action}", {})
            if live is not None:
                return live
            store = self._open_store()
            try:
                if action in ("enable", "disable"):
                    store.set_agent_enabled(agent, action == "enable")
                return {"agent": agent, "action": action, "daemon_online": False}
            finally:
                store.close()

        if name == "agentd_get_logs":
            task_id = str(args["task_id"])
            live = self._http_call("GET", f"/api/tasks/{task_id}/logs")
            if live is not None:
                return live
            store = self._open_store()
            try:
                task = store.get_task(task_id)
                if not task:
                    raise KeyError(f"Task '{task_id}' not found")
                lp = Path(task["log_path"]) if task.get("log_path") else None
                logs = lp.read_text(encoding="utf-8", errors="replace") if lp and lp.exists() else ""
                return {"task_id": task_id, "logs": logs}
            finally:
                store.close()

        raise ValueError(f"Unknown tool: {name}")

    def handle_request(self, req: dict[str, Any]) -> dict[str, Any] | None:
        method = req.get("method", "")
        req_id = req.get("id")
        params = req.get("params") or {}

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "agentd", "version": __version__},
                },
            }
        if method == "notifications/initialized":
            return None
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
        if method == "tools/call":
            tool_name = params.get("name", "")
            tool_args = params.get("arguments") or {}
            try:
                result = self.call_tool(tool_name, tool_args)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [
                            {"type": "text", "text": json.dumps(result, indent=2)}
                        ]
                    },
                }
            except Exception as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "isError": True,
                        "content": [{"type": "text", "text": str(exc)}],
                    },
                }
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def serve_stdio(
        self, stdin: TextIO = sys.stdin, stdout: TextIO = sys.stdout
    ) -> None:
        for line in stdin:
            line = line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError:
                continue
            resp = self.handle_request(req)
            if resp is not None:
                stdout.write(json.dumps(resp) + "\n")
                stdout.flush()
