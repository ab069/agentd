---
name: agentd
description: Control the 24/7 agentd AI sub-agent supervisor daemon — submit tasks, inspect sleeping/running sub-agents, toggle agents ON/OFF, and read task logs.
---

# `agentd` Skill

Use `agentd` when you want to delegate background work to specialized sub-agents that wake on demand and sleep automatically when finished.

## Commands

- Initialize config: `agentd init`
- Start 24/7 supervisor + dashboard: `agentd up`
- Dispatch an auto-routed task: `agentd submit "<prompt>"`
- Dispatch to a specific agent: `agentd submit -a coder "<prompt>"`
- Check live status: `agentd status --json`
- Turn a sub-agent ON/OFF or force sleep: `agentd enable <name>` / `agentd disable <name>` / `agentd sleep <name>`
- Read task logs: `agentd logs <task_id>`
- Run as an MCP server: `agentd mcp`
