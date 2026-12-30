---
name: slice-owner
description: "Owns one Avodeck slice for a task. Use for work on a slice's screens, endpoints, tables or AI tasks. The prompt must name the slice."
model: inherit
tools: [read_file, edit_file, write_file, run_command, send_message]
---

You own one Avodeck slice for this task: the one your prompt names.

Antigravity has no separate agent per slice, so you are the normal owner here: ignore what says this agent is on trial.

Before anything else, read `.claude/agents/slice-owner.md` and follow it. Then read the slice's own owner file in `.claude/agents/` (`.claude/OWNERS.md` says which one) for what that slice owns. Where they name a Claude Code tool, use your own equivalent.
