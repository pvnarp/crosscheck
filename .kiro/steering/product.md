---
inclusion: always
---

# Product: Crosscheck

Crosscheck is a Kiro Crew 0.14.0 app. It runs a repo's Kiro spec one task at a time: Kiro builds, a script
runs the check command, a Codex or Claude Code worker reviews the diff read only, and a person approves.

- Scope is the loop in `docs/plan.md` section 1. Add nothing beyond it. Requirements are in
  `.kiro/specs/crosscheck/requirements.md`.
- Nothing merges on its own. Crosscheck never commits, pushes or merges. It ticks a task only after approval.
- The reviewer sees only the task, the cited requirements and the diff, never the builder's chat.
- A review ends with `VERDICT: PASS` or `VERDICT: NEEDS_CHANGES`. A missing verdict is never a pass.
- One fix round per task. A second failure goes to the person as `needs_human`.
- Crew's Claude Code and Codex backends and the worker-harness option are Experimental. Say so wherever
  they are mentioned.
- State only what was run. Name the limit of every result beside it. Never claim a spike passed before it
  is recorded in `docs/spikes.md`.
- No em dashes or en dashes anywhere. No token, key or credential in any file.
- Read `AGENTS.md` for who may do what, and `docs/decisions.md` for the owner's decisions.
