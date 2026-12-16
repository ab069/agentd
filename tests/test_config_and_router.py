"""Unit tests for config loading, fallback TOML parser, and smart routing."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agentd.config import _fallback_parse_toml, init_workspace, load_config
from agentd.router import route_task


class TestConfigAndRouter(unittest.TestCase):
    def test_init_and_load_toml(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = init_workspace(Path(tmp))
            cfg = load_config(cfg_path)
            self.assertEqual(cfg.port, 7777)
            self.assertEqual(cfg.max_concurrent, 2)
            self.assertIn("coder", cfg.agents)
            self.assertIn("researcher", cfg.agents)
            self.assertIn("ops", cfg.agents)

    def test_fallback_toml_parser(self) -> None:
        sample = """
        [daemon]
        port = 8888
        max_daily_cost_usd = 12.5

        [agents.alpha]
        command = ["python", "-c", "print('hi')"]
        routes = ["bug", "fix"]
        enabled = true
        """
        parsed = _fallback_parse_toml(sample)
        self.assertEqual(parsed["daemon"]["port"], 8888)
        self.assertEqual(parsed["daemon"]["max_daily_cost_usd"], 12.5)
        self.assertEqual(parsed["agents"]["alpha"]["routes"], ["bug", "fix"])
        self.assertTrue(parsed["agents"]["alpha"]["enabled"])

    def test_smart_routing_and_disabled_skip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(init_workspace(Path(tmp)))
            d1 = route_task(cfg, "Please investigate and compare Redis vs SQLite")
            self.assertEqual(d1.agent_name, "researcher")

            d2 = route_task(cfg, "Fix the failing unit test")
            self.assertEqual(d2.agent_name, "coder")

            # Explicit override
            d3 = route_task(cfg, "Fix the failing unit test", explicit_agent="ops")
            self.assertEqual(d3.agent_name, "ops")
            self.assertEqual(d3.reason, "explicit")

            # Disabled agent is skipped during auto-routing
            d4 = route_task(
                cfg,
                "Please investigate and compare Redis vs SQLite",
                disabled_agents={"researcher"},
            )
            self.assertNotEqual(d4.agent_name, "researcher")


if __name__ == "__main__":
    unittest.main()
