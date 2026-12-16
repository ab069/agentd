"""HTTP API and zero-dependency Jarvis Mission Control web dashboard for agentd."""

from __future__ import annotations

import json
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlparse

from . import __version__
from .supervisor import Supervisor


DASHBOARD_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>agentd — 24/7 AI Super-Agent Mission Control</title>
<style>
  :root {
    color-scheme: dark;
    --bg: #060911;
    --bg-elev: #0d1422;
    --card: rgba(17, 25, 40, 0.78);
    --border: rgba(148, 163, 184, 0.16);
    --border-hi: rgba(56, 189, 248, 0.45);
    --text: #eef4fc;
    --muted: #8b9bb8;
    --accent: #38bdf8;
    --violet: #a78bfa;
    --green: #22c55e;
    --amber: #f59e0b;
    --red: #f43f5e;
  }
  * { box-sizing: border-box; scrollbar-width: thin; scrollbar-color: rgba(148, 163, 184, 0.28) transparent; }
  ::-webkit-scrollbar { width: 8px; height: 8px; }
  ::-webkit-scrollbar-track { background: transparent; }
  ::-webkit-scrollbar-thumb { background: rgba(148, 163, 184, 0.25); border-radius: 999px; }
  ::-webkit-scrollbar-thumb:hover { background: rgba(148, 163, 184, 0.42); }
  body {
    margin: 0;
    min-height: 100vh;
    font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
    background:
      radial-gradient(900px 480px at 10% -10%, rgba(56, 189, 248, 0.14), transparent 60%),
      radial-gradient(700px 420px at 90% 0%, rgba(167, 139, 250, 0.12), transparent 55%),
      var(--bg);
    color: var(--text);
    padding: 20px 24px 48px;
  }
  .wrap { max-width: 1280px; margin: 0 auto; }

  /* Top Hero Header */
  header {
    display: flex; justify-content: space-between; align-items: center;
    flex-wrap: wrap; gap: 16px;
    padding: 16px 20px;
    background: var(--card);
    backdrop-filter: blur(12px);
    border: 1px solid var(--border);
    border-radius: 16px;
  }
  .brand { display: flex; align-items: center; gap: 14px; }
  .core-orb {
    width: 42px; height: 42px; border-radius: 50%;
    background: radial-gradient(circle at 35% 35%, #7dd3fc, #0284c7 65%, #082f49);
    box-shadow: 0 0 22px rgba(56, 189, 248, 0.45);
    position: relative;
  }
  .core-orb.active {
    background: radial-gradient(circle at 35% 35%, #86efac, #16a34a 65%, #052e16);
    box-shadow: 0 0 26px rgba(34, 197, 94, 0.65);
    animation: pulse 1.8s infinite ease-in-out;
  }
  @keyframes pulse {
    0%, 100% { transform: scale(1); opacity: 1; }
    50% { transform: scale(1.07); opacity: 0.88; }
  }
  h1 { margin: 0; font-size: 1.25rem; letter-spacing: -0.02em; display: flex; align-items: center; gap: 8px; }
  .sub { font-size: 0.8rem; color: var(--muted); margin-top: 2px; }
  .pill {
    font-size: 0.7rem; padding: 3px 9px; border-radius: 999px; font-weight: 700;
    background: rgba(56, 189, 248, 0.16); color: var(--accent); letter-spacing: 0.04em;
  }

  /* Gauges Row */
  .metrics {
    display: grid; grid-template-columns: repeat(4, minmax(140px, 1fr));
    gap: 12px; margin: 16px 0;
  }
  @media (max-width: 780px) { .metrics { grid-template-columns: repeat(2, 1fr); } }
  .metric {
    background: var(--card); border: 1px solid var(--border); border-radius: 14px;
    padding: 14px 16px;
  }
  .metric-label { font-size: 0.74rem; text-transform: uppercase; letter-spacing: 0.06em; color: var(--muted); }
  .metric-val { font-size: 1.45rem; font-weight: 800; margin: 4px 0 6px; letter-spacing: -0.02em; }
  .bar { height: 6px; border-radius: 999px; background: rgba(148, 163, 184, 0.15); overflow: hidden; }
  .bar-fill { height: 100%; border-radius: 999px; background: linear-gradient(90deg, var(--accent), var(--violet)); transition: width 0.35s ease; }

  /* Command Bar */
  .dispatch {
    display: flex; gap: 10px; margin: 16px 0 22px; flex-wrap: wrap;
    background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 10px;
  }
  .dispatch:focus-within { border-color: var(--border-hi); box-shadow: 0 0 0 3px rgba(56, 189, 248, 0.12); }
  input, select, button {
    background: rgba(6, 9, 17, 0.75); color: var(--text);
    border: 1px solid var(--border); border-radius: 10px;
    padding: 10px 13px; font-size: 0.9rem; outline: none;
  }
  input { flex: 1; min-width: 220px; border-color: transparent; background: transparent; }
  button { cursor: pointer; font-weight: 600; transition: transform 0.08s ease, background 0.15s ease; }
  button:active { transform: scale(0.97); }
  button.primary {
    background: linear-gradient(135deg, #38bdf8, #818cf8);
    color: #04101c; border: none; padding: 10px 18px;
  }
  button.primary:hover { filter: brightness(1.08); }
  button.sm { padding: 5px 11px; font-size: 0.76rem; border-radius: 8px; }
  button.danger { border-color: rgba(244, 63, 94, 0.45); color: #fda4af; }

  /* Layout */
  .main-grid { display: grid; grid-template-columns: 1fr 340px; gap: 18px; align-items: start; }
  @media (max-width: 980px) { .main-grid { grid-template-columns: 1fr; } }

  h2 {
    font-size: 0.8rem; text-transform: uppercase; letter-spacing: 0.09em;
    color: var(--muted); margin: 0 0 12px; display: flex; justify-content: space-between; align-items: center;
  }

  /* Agent Cards */
  .agents-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(270px, 1fr)); gap: 12px; margin-bottom: 22px; }
  .card {
    background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 15px;
    transition: border-color 0.2s ease, transform 0.15s ease;
  }
  .card.is-running { border-color: rgba(34, 197, 94, 0.55); box-shadow: 0 0 24px rgba(34, 197, 94, 0.12); }
  .card-top { display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 6px; }
  .agent-title { display: flex; align-items: center; gap: 8px; font-weight: 700; font-size: 1rem; }
  .dot { width: 9px; height: 9px; border-radius: 50%; background: #64748b; }
  .dot.running { background: var(--green); box-shadow: 0 0 10px var(--green); animation: pulse 1.2s infinite; }
  .dot.disabled { background: var(--red); }

  .badge { font-size: 0.68rem; padding: 3px 8px; border-radius: 999px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.04em; }
  .st-running { background: rgba(34, 197, 94, 0.2); color: #86efac; }
  .st-sleeping { background: rgba(100, 116, 139, 0.22); color: #cbd5e1; }
  .st-disabled { background: rgba(244, 63, 94, 0.18); color: #fda4af; }
  .st-done { background: rgba(34, 197, 94, 0.18); color: #86efac; }
  .st-queued { background: rgba(245, 158, 11, 0.22); color: #fcd34d; }
  .st-failed, .st-blocked { background: rgba(244, 63, 94, 0.22); color: #fda4af; }

  .desc { color: var(--muted); font-size: 0.82rem; line-height: 1.4; margin: 4px 0 8px; }
  .chips { display: flex; flex-wrap: wrap; gap: 5px; margin: 6px 0 10px; }
  .chip { font-size: 0.7rem; padding: 2px 7px; border-radius: 6px; background: rgba(148, 163, 184, 0.1); color: #cbd5e1; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
  .chip.cron { background: rgba(167, 139, 250, 0.16); color: #ddd6fe; }
  .actions { display: flex; gap: 6px; margin-top: 10px; flex-wrap: wrap; }

  /* Tasks Table */
  .panel { background: var(--card); border: 1px solid var(--border); border-radius: 14px; overflow: hidden; }
  table { width: 100%; border-collapse: collapse; font-size: 0.84rem; }
  th, td { text-align: left; padding: 10px 12px; border-bottom: 1px solid var(--border); }
  th { color: var(--muted); font-weight: 600; font-size: 0.72rem; text-transform: uppercase; letter-spacing: 0.05em; }
  tr:last-child td { border-bottom: none; }
  tr:hover td { background: rgba(148, 163, 184, 0.04); }

  /* Event Timeline */
  .timeline { max-height: 540px; overflow-y: auto; padding: 12px 14px; display: flex; flex-direction: column; gap: 10px; }
  .ev { font-size: 0.8rem; padding-left: 10px; border-left: 2px solid var(--border); }
  .ev.wake { border-color: var(--green); }
  .ev.sleep { border-color: var(--accent); }
  .ev.fail { border-color: var(--red); }
  .ev-top { display: flex; justify-content: space-between; color: var(--muted); font-size: 0.72rem; }
  .ev-msg { color: var(--text); margin-top: 2px; }

  /* Modal Log Viewer */
  .modal-bg {
    display: none; position: fixed; inset: 0; background: rgba(2, 6, 15, 0.78);
    backdrop-filter: blur(4px); z-index: 50; align-items: center; justify-content: center; padding: 20px;
  }
  .modal-bg.open { display: flex; }
  .modal {
    width: min(860px, 100%); background: #0a101d; border: 1px solid var(--border-hi);
    border-radius: 16px; padding: 18px; box-shadow: 0 24px 60px rgba(0, 0, 0, 0.65);
  }
  .modal-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }
  pre {
    background: #04070e; border: 1px solid var(--border); border-radius: 10px; padding: 14px;
    overflow: auto; max-height: 420px; font-size: 0.8rem; color: #dbeafe; white-space: pre-wrap; margin: 0;
  }
  .mono { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
  .toast {
    position: fixed; bottom: 20px; right: 20px; background: #0f172a; border: 1px solid var(--border-hi);
    color: var(--text); padding: 10px 16px; border-radius: 10px; font-size: 0.85rem;
    box-shadow: 0 10px 30px rgba(0, 0, 0, 0.5); opacity: 0; transform: translateY(8px);
    transition: all 0.2s ease; pointer-events: none; z-index: 60;
  }
  .toast.show { opacity: 1; transform: translateY(0); }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div class="brand">
      <div class="core-orb" id="coreOrb"></div>
      <div>
        <h1>agentd <span class="pill">24/7 SUPER-AGENT</span></h1>
        <div class="sub" id="subline">Sleep-to-zero orchestrator · wakes sub-agents on demand, sleeps them on idle</div>
      </div>
    </div>
    <div class="sub mono" id="uptimeLabel">uptime: --</div>
  </header>

  <section class="metrics">
    <div class="metric">
      <div class="metric-label">Active Sub-Agents</div>
      <div class="metric-val" id="mActive">0 / 0</div>
      <div class="bar"><div class="bar-fill" id="bActive" style="width:0%"></div></div>
    </div>
    <div class="metric">
      <div class="metric-label">Sleeping (0 RAM)</div>
      <div class="metric-val" id="mSleeping">0</div>
      <div class="sub">Ready to wake instantly</div>
    </div>
    <div class="metric">
      <div class="metric-label">Runs Today</div>
      <div class="metric-val" id="mRuns">0</div>
      <div class="sub">Crash-safe SQLite queue</div>
    </div>
    <div class="metric">
      <div class="metric-label">Daily Budget Ceiling</div>
      <div class="metric-val" id="mCost">$0.00</div>
      <div class="bar"><div class="bar-fill" id="bCost" style="width:0%"></div></div>
    </div>
  </section>

  <form class="dispatch" id="dispatchForm">
    <input id="promptInput" placeholder="Ask your 24/7 super-agent to do anything... (press '/' to focus)" required>
    <select id="agentSelect"><option value="">Auto-route (smart)</option></select>
    <button class="primary" type="submit">⚡ Wake & Dispatch</button>
  </form>

  <div class="main-grid">
    <div>
      <h2>Sub-Agent Pool <span class="mono" id="poolSummary"></span></h2>
      <div class="agents-grid" id="agentsGrid"></div>

      <h2>Task Queue & History</h2>
      <div class="panel">
        <table>
          <thead><tr><th>ID</th><th>Agent</th><th>Status</th><th>Trigger</th><th>Prompt</th><th></th></tr></thead>
          <tbody id="tasksBody"></tbody>
        </table>
      </div>
    </div>

    <div>
      <h2>Live Event Feed</h2>
      <div class="panel">
        <div class="timeline" id="eventsFeed"></div>
      </div>
    </div>
  </div>
</div>

<div class="modal-bg" id="logModal" onclick="if(event.target===this) closeLogs()">
  <div class="modal">
    <div class="modal-head">
      <strong>Task Logs · <span class="mono" id="logTitle"></span></strong>
      <div style="display:flex; gap:8px;">
        <button class="sm" onclick="copyLogs()">Copy</button>
        <button class="sm" onclick="closeLogs()">Close (Esc)</button>
      </div>
    </div>
    <pre id="logContent"></pre>
  </div>
</div>

<div class="toast" id="toast"></div>

<script>
const $ = id => document.getElementById(id);
let knownAgents = [];
let lastAgentsJson = '';
let lastTasksJson = '';
let lastEventsJson = '';
let toastTimer = null;

function notify(msg) {
  const el = $('toast');
  el.textContent = msg;
  el.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), 2400);
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

async function api(path, opts) {
  const res = await fetch(path, opts);
  return res.json();
}

async function refresh() {
  const data = await api('/api/status');
  const activePct = Math.min(100, (data.active_count / Math.max(1, data.max_concurrent)) * 100);
  const costPct = data.max_daily_cost_usd > 0
    ? Math.min(100, (data.usage.total_cost_usd / data.max_daily_cost_usd) * 100) : 0;
  const sleepingCount = data.agents.filter(a => a.status === 'sleeping').length;

  $('coreOrb').classList.toggle('active', data.active_count > 0);
  $('uptimeLabel').textContent = `uptime: ${Math.floor(data.uptime_s)}s · ${data.host}:${data.port}`;
  $('mActive').textContent = `${data.active_count} / ${data.max_concurrent}`;
  $('bActive').style.width = `${activePct}%`;
  $('mSleeping').textContent = sleepingCount;
  $('mRuns').textContent = data.usage.total_runs;
  $('mCost').textContent = `$${data.usage.total_cost_usd.toFixed(2)} / $${data.max_daily_cost_usd.toFixed(2)}`;
  $('bCost').style.width = `${costPct}%`;
  $('poolSummary').textContent = `${data.agents.length} registered`;

  const names = data.agents.map(a => a.name);
  if (JSON.stringify(names) !== JSON.stringify(knownAgents)) {
    knownAgents = names;
    const sel = $('agentSelect');
    const cur = sel.value;
    sel.innerHTML = '<option value="">Auto-route (smart)</option>' +
      names.map(n => `<option value="${escapeHtml(n)}">${escapeHtml(n)}</option>`).join('');
    sel.value = cur;
  }

  const agentsJson = JSON.stringify(data.agents);
  if (agentsJson !== lastAgentsJson) {
    lastAgentsJson = agentsJson;
    $('agentsGrid').innerHTML = data.agents.map(a => {
      const runPct = a.max_daily_runs > 0 ? Math.min(100, (a.daily_runs / a.max_daily_runs) * 100) : 0;
      const chips = [
        ...(a.routes || []).slice(0, 4).map(r => `<span class="chip">${escapeHtml(r)}</span>`),
        ...(a.cron ? [`<span class="chip cron">⏰ ${escapeHtml(a.cron)}</span>`] : []),
      ].join('');
      return `
        <div class="card ${a.status === 'running' ? 'is-running' : ''}">
          <div class="card-top">
            <div class="agent-title">
              <span class="dot ${a.status}"></span>
              <span>${escapeHtml(a.name)}</span>
            </div>
            <span class="badge st-${a.status}">${a.status}</span>
          </div>
          <div class="desc">${escapeHtml(a.description || a.role)}</div>
          <div class="chips">${chips || '<span class="chip">manual / default</span>'}</div>
          <div class="sub" style="margin-bottom:4px;">Today: ${a.daily_runs}/${a.max_daily_runs} · Total: ${a.total_runs}</div>
          <div class="bar"><div class="bar-fill" style="width:${runPct}%"></div></div>
          <div class="actions">
            ${a.enabled
              ? `<button class="sm" onclick="toggleAgent('${escapeHtml(a.name)}', false)">Power OFF</button>`
              : `<button class="sm primary" onclick="toggleAgent('${escapeHtml(a.name)}', true)">Power ON</button>`}
            ${a.status === 'running'
              ? `<button class="sm danger" onclick="sleepAgent('${escapeHtml(a.name)}')">Force Sleep</button>`
              : `<button class="sm" onclick="quickWake('${escapeHtml(a.name)}')">Quick Wake</button>`}
          </div>
        </div>
      `;
    }).join('');
  }

  const tasksJson = JSON.stringify(data.tasks);
  if (tasksJson !== lastTasksJson) {
    lastTasksJson = tasksJson;
    $('tasksBody').innerHTML = data.tasks.length ? data.tasks.map(t => `
      <tr>
        <td class="mono">${escapeHtml(t.id)}</td>
        <td class="mono">${escapeHtml(t.agent_name)}</td>
        <td><span class="badge st-${t.status}">${t.status}</span></td>
        <td>${escapeHtml(t.source)}</td>
        <td>${escapeHtml(t.prompt.slice(0, 75))}${t.prompt.length > 75 ? '…' : ''}</td>
        <td><button class="sm" onclick="viewLogs('${escapeHtml(t.id)}')">Logs</button></td>
      </tr>
    `).join('') : '<tr><td colspan="6" style="color:var(--muted); text-align:center; padding:22px;">No tasks yet — dispatch one above to wake a sub-agent.</td></tr>';
  }

  const eventsJson = JSON.stringify(data.events);
  if (eventsJson !== lastEventsJson) {
    lastEventsJson = eventsJson;
    $('eventsFeed').innerHTML = data.events.length ? data.events.map(e => {
      const cls = e.kind.includes('wake') ? 'wake' : e.kind.includes('sleep') ? 'sleep' : e.kind.includes('fail') || e.kind.includes('blocked') ? 'fail' : '';
      return `
        <div class="ev ${cls}">
          <div class="ev-top"><span class="mono">${escapeHtml(e.kind)}</span><span>${escapeHtml((e.ts || '').slice(11, 19))}</span></div>
          <div class="ev-msg">${escapeHtml(e.message)}</div>
        </div>
      `;
    }).join('') : '<div class="sub">Waiting for activity...</div>';
  }
}

async function toggleAgent(name, enable) {
  await api(`/api/agents/${name}/${enable ? 'enable' : 'disable'}`, {method: 'POST'});
  notify(`${name} turned ${enable ? 'ON' : 'OFF'}`);
  refresh();
}

async function sleepAgent(name) {
  await api(`/api/agents/${name}/sleep`, {method: 'POST'});
  notify(`Put ${name} back to sleep`);
  refresh();
}

function quickWake(name) {
  $('agentSelect').value = name;
  $('promptInput').focus();
  notify(`Target locked to ${name} — type a prompt`);
}

async function viewLogs(id) {
  const res = await api(`/api/tasks/${id}/logs`);
  $('logTitle').textContent = id;
  $('logContent').textContent = res.logs || '(no logs captured yet)';
  $('logModal').classList.add('open');
}

function closeLogs() { $('logModal').classList.remove('open'); }
function copyLogs() { navigator.clipboard?.writeText($('logContent').textContent || ''); notify('Logs copied'); }

$('dispatchForm').addEventListener('submit', async e => {
  e.preventDefault();
  const prompt = $('promptInput').value.trim();
  if (!prompt) return;
  const agent = $('agentSelect').value || null;
  const task = await api('/api/tasks', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({prompt, agent, source: 'dashboard'}),
  });
  $('promptInput').value = '';
  notify(`Dispatched ${task.id} -> ${task.agent_name}`);
  refresh();
});

document.addEventListener('keydown', e => {
  if (e.key === '/' && document.activeElement !== $('promptInput')) {
    e.preventDefault(); $('promptInput').focus();
  } else if (e.key === 'Escape') {
    closeLogs();
  }
});

refresh();
setInterval(refresh, 1800);
</script>
</body>
</html>
"""


def _make_handler(supervisor: Supervisor) -> type[BaseHTTPRequestHandler]:
    class AgentdHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return  # Keep daemon stdout clean

        def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
            raw = json.dumps(payload, indent=2).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _send_html(self, html: str, status: int = HTTPStatus.OK) -> None:
            raw = html.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                return {}
            body = self.rfile.read(length).decode("utf-8", errors="replace")
            return json.loads(body) if body.strip() else {}

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"

            if path == "/":
                self._send_html(DASHBOARD_HTML)
                return
            if path == "/api/health":
                self._send_json({"ok": True, "version": __version__})
                return
            if path == "/api/status":
                self._send_json(supervisor.get_status())
                return
            if path == "/api/tasks":
                self._send_json({"tasks": supervisor.store.list_tasks(limit=50)})
                return
            if path.startswith("/api/tasks/") and path.endswith("/logs"):
                parts = path.split("/")
                if len(parts) == 5:
                    task_id = parts[3]
                    try:
                        logs = supervisor.read_task_logs(task_id)
                        self._send_json({"task_id": task_id, "logs": logs})
                    except KeyError as exc:
                        self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
                    return
            self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/")

            if path == "/api/tasks":
                try:
                    body = self._read_json()
                    prompt = str(body.get("prompt", "")).strip()
                    if not prompt:
                        self._send_json(
                            {"error": "Field 'prompt' is required"},
                            HTTPStatus.BAD_REQUEST,
                        )
                        return
                    task = supervisor.submit_task(
                        prompt,
                        agent_name=body.get("agent") or None,
                        source=str(body.get("source", "api")),
                        priority=int(body.get("priority", 0)),
                    )
                    self._send_json(task, HTTPStatus.CREATED)
                except (KeyError, ValueError, RuntimeError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path.startswith("/api/agents/"):
                parts = path.split("/")
                if len(parts) == 5:
                    agent_name, action = parts[3], parts[4]
                    try:
                        if action == "enable":
                            supervisor.enable_agent(agent_name)
                            self._send_json({"agent": agent_name, "enabled": True})
                            return
                        if action == "disable":
                            supervisor.disable_agent(agent_name)
                            self._send_json({"agent": agent_name, "enabled": False})
                            return
                        if action == "sleep":
                            stopped = supervisor.sleep_agent(agent_name)
                            self._send_json({"agent": agent_name, "stopped": stopped})
                            return
                    except KeyError as exc:
                        self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
                        return

            self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

    return AgentdHandler


class DashboardServer:
    """Wrapper around ThreadingHTTPServer for clean background start/stop."""

    def __init__(self, supervisor: Supervisor, host: str, port: int) -> None:
        self.supervisor = supervisor
        self.httpd = ThreadingHTTPServer((host, port), _make_handler(supervisor))
        self.host = host
        self.port = self.httpd.server_address[1]
        self._thread: threading.Thread | None = None

    def start_background(self) -> None:
        self._thread = threading.Thread(
            target=self.httpd.serve_forever,
            kwargs={"poll_interval": 0.2},
            name="agentd-http",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)
