"""24/7 super-agent supervisor engine: dynamic wake/sleep, cron, file-watch, and guardrails."""

from __future__ import annotations

import os
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .config import AgentSpec, DaemonConfig
from .cron import CronSchedule
from .handoff import append_handoff_entry, read_handoff_context
from .router import route_task
from .store import StateStore


class Supervisor:
    """Always-on 24/7 supervisor that wakes sub-agents on demand and sleeps them on idle."""

    def __init__(self, config: DaemonConfig, base_dir: Path) -> None:
        self.config = config
        self.base_dir = base_dir.resolve()
        self.state_dir = config.resolve_state_dir(self.base_dir)
        self.logs_dir = self.state_dir / "logs"
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.handoff_path = config.resolve_handoff_file(self.base_dir)

        self.store = StateStore(self.state_dir / "agentd.db")
        self.store.sync_agents(
            {name: spec.enabled for name, spec in config.agents.items()}
        )

        self._stop_event = threading.Event()
        self._lock = threading.RLock()
        self._active_procs: dict[str, subprocess.Popen[str]] = {}
        self._active_threads: dict[str, threading.Thread] = {}
        self._started_at = time.monotonic()
        self._started_at_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        # Parse cron schedules upfront
        self._cron_schedules: dict[str, CronSchedule] = {}
        for name, spec in config.agents.items():
            if spec.cron.strip():
                self._cron_schedules[name] = CronSchedule.parse(spec.cron)
        self._last_cron_minute: str = ""

        # Initialize file watcher snapshots
        self._watch_snapshots: dict[str, dict[str, float]] = {}
        for name, spec in config.agents.items():
            if spec.watch_paths:
                self._watch_snapshots[name] = self._snapshot_paths(spec.watch_paths)

        self._loop_thread: threading.Thread | None = None

    # ── Lifecycle ───────────────────────────────────────────────────────

    def start_background(self) -> None:
        if self._loop_thread and self._loop_thread.is_alive():
            return
        self._stop_event.clear()
        self.store.log_event(
            "daemon.start",
            f"Supervisor started with {len(self.config.agents)} sub-agents "
            f"(max_concurrent={self.config.max_concurrent})",
        )
        self._loop_thread = threading.Thread(
            target=self._run_loop, name="agentd-supervisor", daemon=True
        )
        self._loop_thread.start()

    def stop(self, timeout_s: float = 5.0) -> None:
        self._stop_event.set()
        # Terminate any active sub-agent processes cleanly
        with self._lock:
            active = list(self._active_procs.items())
        for agent_name, proc in active:
            self._terminate_process(proc)
            self.store.log_event(
                "agent.sleep",
                "Sub-agent stopped during supervisor shutdown",
                agent_name=agent_name,
            )
        if self._loop_thread and self._loop_thread.is_alive():
            self._loop_thread.join(timeout=timeout_s)
        with self._lock:
            workers = list(self._active_threads.values())
        for worker in workers:
            if worker.is_alive():
                worker.join(timeout=timeout_s)
        self.store.log_event("daemon.stop", "Supervisor stopped")
        self.store.close()

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.tick()
            except Exception as exc:  # pragma: no cover - defensive guard
                self.store.log_event("daemon.error", f"Supervisor tick error: {exc}")
            self._stop_event.wait(self.config.poll_interval_s)

    # ── Public Actions ──────────────────────────────────────────────────

    def submit_task(
        self,
        prompt: str,
        *,
        agent_name: str | None = None,
        source: str = "cli",
        priority: int = 0,
    ) -> dict[str, Any]:
        disabled = self.store.get_disabled_agents()
        decision = route_task(
            self.config,
            prompt,
            explicit_agent=agent_name,
            disabled_agents=disabled,
        )
        spec = self.config.agents[decision.agent_name]
        task = self.store.enqueue_task(
            prompt=prompt,
            agent_name=decision.agent_name,
            route_reason=decision.reason,
            source=source,
            priority=priority,
            est_cost_usd=spec.est_cost_usd,
        )
        self.store.log_event(
            "task.queued",
            f"Queued via {source} -> {decision.agent_name} ({decision.reason})",
            agent_name=decision.agent_name,
            task_id=task["id"],
        )
        return task

    def enable_agent(self, agent_name: str) -> None:
        if agent_name not in self.config.agents:
            raise KeyError(f"Unknown agent '{agent_name}'")
        self.store.set_agent_enabled(agent_name, True)
        self.store.log_event("agent.enabled", "Sub-agent enabled", agent_name=agent_name)

    def disable_agent(self, agent_name: str) -> None:
        if agent_name not in self.config.agents:
            raise KeyError(f"Unknown agent '{agent_name}'")
        self.store.set_agent_enabled(agent_name, False)
        self.sleep_agent(agent_name)
        self.store.log_event("agent.disabled", "Sub-agent disabled", agent_name=agent_name)

    def sleep_agent(self, agent_name: str) -> bool:
        """Immediately put a running sub-agent to sleep (terminate process)."""
        if agent_name not in self.config.agents:
            raise KeyError(f"Unknown agent '{agent_name}'")
        with self._lock:
            proc = self._active_procs.get(agent_name)
        if proc is None:
            return False
        self._terminate_process(proc)
        self.store.log_event(
            "agent.sleep", "Sub-agent manually put to sleep", agent_name=agent_name
        )
        return True

    def get_status(self) -> dict[str, Any]:
        states_by_name = {s["name"]: s for s in self.store.get_agent_states()}
        usage = self.store.daily_usage()
        agents_view: list[dict[str, Any]] = []
        for name, spec in self.config.agents.items():
            st = states_by_name.get(name, {})
            agent_usage = usage["per_agent"].get(name, {"runs": 0, "cost": 0.0})
            agents_view.append(
                {
                    "name": name,
                    "role": spec.role,
                    "description": spec.description,
                    "status": st.get("status", "sleeping"),
                    "enabled": bool(st.get("enabled", 1)),
                    "active_task_id": st.get("active_task_id"),
                    "pid": st.get("pid"),
                    "routes": spec.routes,
                    "cron": spec.cron,
                    "watch_paths": spec.watch_paths,
                    "daily_runs": agent_usage["runs"],
                    "max_daily_runs": spec.max_daily_runs,
                    "total_runs": st.get("total_runs", 0),
                    "total_failures": st.get("total_failures", 0),
                    "last_wake_at": st.get("last_wake_at"),
                    "last_sleep_at": st.get("last_sleep_at"),
                }
            )
        return {
            "started_at": self._started_at_iso,
            "uptime_s": round(time.monotonic() - self._started_at, 1),
            "host": self.config.host,
            "port": self.config.port,
            "max_concurrent": self.config.max_concurrent,
            "active_count": len(self._active_procs),
            "max_daily_cost_usd": self.config.max_daily_cost_usd,
            "usage": usage,
            "agents": agents_view,
            "tasks": self.store.list_tasks(limit=30),
            "events": self.store.list_events(limit=30),
        }

    def read_task_logs(self, task_id: str, max_bytes: int = 65536) -> str:
        task = self.store.get_task(task_id)
        if not task:
            raise KeyError(f"Task '{task_id}' not found")
        log_path = Path(task["log_path"]) if task.get("log_path") else None
        if not log_path or not log_path.exists():
            return ""
        data = log_path.read_text(encoding="utf-8", errors="replace")
        if len(data) > max_bytes:
            return "... [older logs truncated]\n" + data[-max_bytes:]
        return data

    # ── Core Tick (Triggers + Dispatch) ─────────────────────────────────

    def tick(self) -> None:
        self._check_cron_triggers()
        self._check_watch_triggers()
        self._dispatch_ready_tasks()

    def _check_cron_triggers(self) -> None:
        if not self._cron_schedules:
            return
        now = datetime.now()
        minute_key = now.strftime("%Y-%m-%d %H:%M")
        if minute_key == self._last_cron_minute:
            return
        self._last_cron_minute = minute_key
        disabled = self.store.get_disabled_agents()
        for name, schedule in self._cron_schedules.items():
            if name in disabled:
                continue
            if schedule.matches(now):
                spec = self.config.agents[name]
                prompt = spec.cron_prompt or f"Scheduled cron run ({spec.cron})"
                self.submit_task(prompt, agent_name=name, source="cron")

    def _snapshot_paths(self, watch_paths: list[str]) -> dict[str, float]:
        snap: dict[str, float] = {}
        for rel in watch_paths:
            target = Path(rel)
            if not target.is_absolute():
                target = self.base_dir / target
            if target.is_file():
                try:
                    snap[str(target)] = target.stat().st_mtime
                except OSError:
                    pass
            elif target.is_dir():
                for root, dirs, files in os.walk(target):
                    # Skip hidden/state directories
                    dirs[:] = [
                        d for d in dirs if not d.startswith(".") and d != "__pycache__"
                    ]
                    for fname in files:
                        fpath = Path(root) / fname
                        try:
                            snap[str(fpath)] = fpath.stat().st_mtime
                        except OSError:
                            pass
        return snap

    def _check_watch_triggers(self) -> None:
        if not self._watch_snapshots:
            return
        disabled = self.store.get_disabled_agents()
        for name, prev in list(self._watch_snapshots.items()):
            if name in disabled:
                continue
            spec = self.config.agents[name]
            curr = self._snapshot_paths(spec.watch_paths)
            changed = [
                p for p, mt in curr.items() if prev.get(p) != mt
            ] + [p for p in prev if p not in curr]
            if changed:
                self._watch_snapshots[name] = curr
                preview = ", ".join(Path(p).name for p in changed[:5])
                self.submit_task(
                    f"{spec.watch_prompt} Changed: {preview}",
                    agent_name=name,
                    source="watch",
                )

    def _dispatch_ready_tasks(self) -> None:
        with self._lock:
            busy = set(self._active_procs.keys())
            slots = self.config.max_concurrent - len(busy)
        if slots <= 0:
            return

        disabled = self.store.get_disabled_agents()
        usage = self.store.daily_usage()
        ready = self.store.fetch_ready_tasks(busy | disabled, limit=slots)

        for task in ready:
            agent_name = task["agent_name"]
            spec = self.config.agents.get(agent_name)
            if spec is None:
                self.store.mark_task_finished(
                    task["id"],
                    status="failed",
                    exit_code=-1,
                    error=f"Agent '{agent_name}' no longer in config",
                )
                continue

            # Guardrail 1: Daily cost ceiling
            if (
                self.config.max_daily_cost_usd > 0
                and usage["total_cost_usd"] + spec.est_cost_usd
                > self.config.max_daily_cost_usd
            ):
                self.store.mark_task_finished(
                    task["id"],
                    status="blocked",
                    exit_code=None,
                    error=(
                        f"Daily budget ceiling reached "
                        f"(${usage['total_cost_usd']:.2f}/${self.config.max_daily_cost_usd:.2f})"
                    ),
                )
                self.store.log_event(
                    "budget.blocked",
                    "Task blocked by daily cost ceiling",
                    agent_name=agent_name,
                    task_id=task["id"],
                )
                continue

            # Guardrail 2: Per-agent daily run ceiling
            agent_runs = usage["per_agent"].get(agent_name, {}).get("runs", 0)
            if spec.max_daily_runs > 0 and agent_runs >= spec.max_daily_runs:
                self.store.mark_task_finished(
                    task["id"],
                    status="blocked",
                    exit_code=None,
                    error=f"Agent daily run limit reached ({agent_runs}/{spec.max_daily_runs})",
                )
                self.store.log_event(
                    "limit.blocked",
                    "Task blocked by per-agent daily run limit",
                    agent_name=agent_name,
                    task_id=task["id"],
                )
                continue

            # Wake the sub-agent in its own worker thread
            worker = threading.Thread(
                target=self._run_subagent_task,
                args=(spec, task),
                name=f"agentd-worker-{agent_name}-{task['id']}",
                daemon=True,
            )
            with self._lock:
                self._active_threads[agent_name] = worker
            worker.start()

    # ── Sub-Agent Execution (Wake -> Run -> Handoff -> Sleep) ───────────

    def _build_command(self, spec: AgentSpec, task: dict[str, Any]) -> list[str]:
        replacements = {
            "{prompt}": task["prompt"],
            "{task_id}": task["id"],
            "{agent}": spec.name,
            "{handoff_file}": str(self.handoff_path),
        }
        cmd: list[str] = []
        for token in spec.command:
            out = token
            for k, v in replacements.items():
                out = out.replace(k, v)
            cmd.append(out)
        return cmd

    def _run_subagent_task(self, spec: AgentSpec, task: dict[str, Any]) -> None:
        task_id = task["id"]
        log_file = self.logs_dir / f"{task_id}_{spec.name}.log"
        cwd = Path(spec.cwd)
        if not cwd.is_absolute():
            cwd = self.base_dir / cwd
        cwd.mkdir(parents=True, exist_ok=True)

        env = os.environ.copy()
        env.update(spec.env)
        env["AGENTD_TASK_ID"] = task_id
        env["AGENTD_TASK_PROMPT"] = task["prompt"]
        env["AGENTD_AGENT_NAME"] = spec.name
        env["AGENTD_AGENT_ROLE"] = spec.role
        env["AGENTD_HANDOFF_FILE"] = str(self.handoff_path)
        env["AGENTD_HANDOFF_CONTEXT"] = read_handoff_context(self.handoff_path)

        cmd = self._build_command(spec, task)
        self.store.mark_task_running(task_id, str(log_file))
        self.store.log_event(
            "agent.wake",
            f"Waking {spec.name} for task {task_id}",
            agent_name=spec.name,
            task_id=task_id,
        )

        exit_code: int | None = None
        error_msg = ""
        timed_out = False
        proc: subprocess.Popen[str] | None = None

        try:
            with log_file.open("w", encoding="utf-8", errors="replace") as lf:
                lf.write(f"[agentd] task={task_id} agent={spec.name} cmd={cmd}\n")
                lf.write(f"[agentd] prompt={task['prompt']}\n")
                lf.write("-" * 60 + "\n")
                lf.flush()

                proc = subprocess.Popen(
                    cmd,
                    cwd=str(cwd),
                    env=env,
                    stdout=lf,
                    stderr=subprocess.STDOUT,
                    text=True,
                )
                with self._lock:
                    self._active_procs[spec.name] = proc
                self.store.mark_agent_running(spec.name, task_id, proc.pid)

                try:
                    exit_code = proc.wait(timeout=spec.timeout_s)
                except subprocess.TimeoutExpired:
                    timed_out = True
                    self._terminate_process(proc)
                    exit_code = -1
                    error_msg = f"Timed out after {spec.timeout_s}s"
                    lf.write(f"\n[agentd] {error_msg}\n")
        except Exception as exc:
            exit_code = -1
            error_msg = str(exc)
            log_file.write_text(f"[agentd] Launch error: {exc}\n", encoding="utf-8")
        finally:
            with self._lock:
                if self._active_procs.get(spec.name) is proc:
                    self._active_procs.pop(spec.name, None)

        # Decide final status or retry with exponential backoff
        succeeded = exit_code == 0 and not timed_out
        attempt_num = int(task.get("attempts", 0)) + 1

        if succeeded:
            final_status = "done"
            self.store.mark_task_finished(task_id, status="done", exit_code=0)
            self.store.mark_agent_sleeping(spec.name, failed=False)
            self.store.log_event(
                "agent.sleep",
                f"{spec.name} completed task {task_id} and went back to sleep",
                agent_name=spec.name,
                task_id=task_id,
            )
        elif attempt_num <= spec.max_retries and not self._stop_event.is_set():
            backoff = spec.retry_backoff_s * (2 ** (attempt_num - 1))
            next_run = (
                datetime.now(timezone.utc) + timedelta(seconds=backoff)
            ).strftime("%Y-%m-%dT%H:%M:%SZ")
            final_status = "retrying"
            self.store.mark_task_finished(
                task_id,
                status="queued",
                exit_code=exit_code,
                error=error_msg or f"Exited with code {exit_code}",
                next_run_at=next_run,
            )
            self.store.mark_agent_sleeping(spec.name, failed=True)
            self.store.log_event(
                "task.retry",
                f"Retrying task {task_id} in {backoff:.1f}s (attempt {attempt_num}/{spec.max_retries + 1})",
                agent_name=spec.name,
                task_id=task_id,
            )
        else:
            final_status = "failed"
            self.store.mark_task_finished(
                task_id,
                status="failed",
                exit_code=exit_code,
                error=error_msg or f"Exited with code {exit_code}",
            )
            self.store.mark_agent_sleeping(spec.name, failed=True)
            self.store.log_event(
                "task.failed",
                f"Task {task_id} failed (exit={exit_code}): {error_msg}",
                agent_name=spec.name,
                task_id=task_id,
            )

        # Persist summary to handoff file so next wake has context
        output_tail = ""
        if log_file.exists():
            output_tail = log_file.read_text(encoding="utf-8", errors="replace")[-1000:]
        append_handoff_entry(
            self.handoff_path,
            agent_name=spec.name,
            task_id=task_id,
            prompt=task["prompt"],
            status=final_status,
            exit_code=exit_code,
            output_tail=output_tail,
        )

    @staticmethod
    def _terminate_process(proc: subprocess.Popen[str]) -> None:
        if proc.poll() is not None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=3.0)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
