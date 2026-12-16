"""Integration tests for the 24/7 supervisor lifecycle, guardrails, and handoff."""

from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path

from agentd.config import AgentSpec, DaemonConfig
from agentd.supervisor import Supervisor


class TestSupervisorLifecycle(unittest.TestCase):
    def _wait_task_status(
        self, sup: Supervisor, task_id: str, expected: set[str], timeout: float = 10.0
    ) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            task = sup.store.get_task(task_id)
            if task and task["status"] in expected:
                return task
            time.sleep(0.05)
        raise AssertionError(f"Task {task_id} did not reach {expected}")

    def test_wake_run_handoff_and_auto_sleep(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg = DaemonConfig(
                max_concurrent=2,
                poll_interval_s=0.05,
                agents={
                    "coder": AgentSpec(
                        name="coder",
                        command=[
                            sys.executable,
                            "-c",
                            "import os; print('HELLO_FROM_SUBAGENT', os.environ['AGENTD_TASK_PROMPT'])",
                        ],
                        routes=["fix", "code"],
                        est_cost_usd=0.25,
                    )
                },
            )
            sup = Supervisor(cfg, base)
            sup.start_background()
            try:
                task = sup.submit_task("Fix parser bug")
                done = self._wait_task_status(sup, task["id"], {"done"})
                self.assertEqual(done["exit_code"], 0)

                logs = sup.read_task_logs(task["id"])
                self.assertIn("HELLO_FROM_SUBAGENT Fix parser bug", logs)

                # Sub-agent automatically returns to SLEEPING
                status = sup.get_status()
                self.assertEqual(status["agents"][0]["status"], "sleeping")
                self.assertEqual(status["agents"][0]["total_runs"], 1)

                # Handoff STATE.md written automatically
                handoff = (base / "STATE.md").read_text(encoding="utf-8")
                self.assertIn("Fix parser bug", handoff)
                self.assertIn("DONE", handoff)
            finally:
                sup.stop()

    def test_daily_budget_ceiling_blocks_task(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg = DaemonConfig(
                max_daily_cost_usd=0.50,
                poll_interval_s=0.05,
                agents={
                    "expensive": AgentSpec(
                        name="expensive",
                        command=[sys.executable, "-c", "print('ok')"],
                        est_cost_usd=0.40,
                    )
                },
            )
            sup = Supervisor(cfg, base)
            sup.start_background()
            try:
                t1 = sup.submit_task("Run 1", agent_name="expensive")
                self._wait_task_status(sup, t1["id"], {"done"})

                t2 = sup.submit_task("Run 2", agent_name="expensive")
                blocked = self._wait_task_status(sup, t2["id"], {"blocked"})
                self.assertIn("budget ceiling", blocked["error"].lower())
            finally:
                sup.stop()

    def test_file_watcher_triggers_subagent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            watched = base / "watched"
            watched.mkdir()
            cfg = DaemonConfig(
                poll_interval_s=0.05,
                agents={
                    "watcher": AgentSpec(
                        name="watcher",
                        command=[sys.executable, "-c", "print('WATCH_TRIGGERED')"],
                        watch_paths=["watched"],
                        watch_prompt="File changed!",
                    )
                },
            )
            sup = Supervisor(cfg, base)
            sup.start_background()
            try:
                (watched / "hello.txt").write_text("change", encoding="utf-8")
                deadline = time.monotonic() + 5.0
                found = None
                while time.monotonic() < deadline:
                    tasks = sup.store.list_tasks(limit=5)
                    if tasks and tasks[0]["status"] == "done":
                        found = tasks[0]
                        break
                    time.sleep(0.05)
                self.assertIsNotNone(found)
                self.assertEqual(found["source"], "watch")
            finally:
                sup.stop()


if __name__ == "__main__":
    unittest.main()
