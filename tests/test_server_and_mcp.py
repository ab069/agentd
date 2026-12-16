"""Integration tests for the HTTP Dashboard/API, MCP Server, and CLI."""

from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

from agentd.cli import main as cli_main
from agentd.config import AgentSpec, DaemonConfig, init_workspace
from agentd.mcp_server import MCPServer
from agentd.server import DashboardServer
from agentd.supervisor import Supervisor


class TestServerMcpAndCli(unittest.TestCase):
    def test_dashboard_http_api_and_toggle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg = DaemonConfig(
                host="127.0.0.1",
                port=0,
                poll_interval_s=0.05,
                agents={
                    "coder": AgentSpec(
                        name="coder",
                        command=[sys.executable, "-c", "print('API_TASK_OK')"],
                        routes=["code"],
                    )
                },
            )
            sup = Supervisor(cfg, base)
            srv = DashboardServer(sup, "127.0.0.1", 0)
            sup.start_background()
            srv.start_background()
            try:
                base_url = f"http://127.0.0.1:{srv.port}"
                # HTML Mission Control UI loads
                with urllib.request.urlopen(base_url + "/") as resp:
                    html = resp.read().decode("utf-8")
                    self.assertIn("24/7 SUPER-AGENT", html)

                # Submit task over HTTP API
                req = urllib.request.Request(
                    base_url + "/api/tasks",
                    data=json.dumps({"prompt": "code review"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req) as resp:
                    task = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(task["agent_name"], "coder")

                # Wait for task completion and check logs endpoint
                deadline = time.monotonic() + 8.0
                while time.monotonic() < deadline:
                    with urllib.request.urlopen(base_url + "/api/status") as resp:
                        st = json.loads(resp.read().decode("utf-8"))
                    if st["tasks"] and st["tasks"][0]["status"] == "done":
                        break
                    time.sleep(0.05)

                with urllib.request.urlopen(
                    f"{base_url}/api/tasks/{task['id']}/logs"
                ) as resp:
                    logs_payload = json.loads(resp.read().decode("utf-8"))
                self.assertIn("API_TASK_OK", logs_payload["logs"])

                # Disable & re-enable agent via API
                dis_req = urllib.request.Request(
                    base_url + "/api/agents/coder/disable", data=b"{}", method="POST"
                )
                with urllib.request.urlopen(dis_req) as resp:
                    self.assertFalse(json.loads(resp.read().decode("utf-8"))["enabled"])
            finally:
                srv.stop()
                sup.stop()

    def test_mcp_server_protocol_and_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg_path = init_workspace(base)
            # Test CLI submit & status in offline mode
            rc = cli_main(["-c", str(cfg_path), "submit", "Fix bug in auth", "--json"])
            self.assertEqual(rc, 0)
            rc = cli_main(["-c", str(cfg_path), "status", "--json"])
            self.assertEqual(rc, 0)

            # Test MCP JSON-RPC protocol
            mcp = MCPServer(cfg_path)
            init_resp = mcp.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
            self.assertEqual(init_resp["result"]["serverInfo"]["name"], "agentd")

            tools_resp = mcp.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            tool_names = [t["name"] for t in tools_resp["result"]["tools"]]
            self.assertIn("agentd_submit_task", tool_names)
            self.assertIn("agentd_toggle_agent", tool_names)

            call_resp = mcp.handle_request(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "agentd_submit_task",
                        "arguments": {"prompt": "Research caching strategies"},
                    },
                }
            )
            payload = json.loads(call_resp["result"]["content"][0]["text"])
            self.assertEqual(payload["agent_name"], "researcher")


if __name__ == "__main__":
    unittest.main()
