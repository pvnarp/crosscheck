# Owner decisions

Newest first. Each entry gives the date and the owner's words.

## 2026-11-28: Start Crosscheck (IAC-520)

After the Nov 28 Crew test came back GO, the owner said: "Start Crosscheck (IAC-520). Go-ahead to
spend roughly 300 to 400 Kiro credits on the build; if it looks like it will pass 400, stop and tell
me before going further."

- **Repo:** "Separate repo for the Crew bonus, created private; it goes public only at submission
  after a secrets check."
- **Container:** "Everything runs in an OrbStack container (new one from the kirocrew 0.13.1 image
  still on disk); nothing installed on the host."
- **Who builds:** "Kiro does the crucial work: specs, spec tasks, and Crew orchestration through a
  dashboard chat in Conductor mode with the session_harness preview. Fixes, review follow-ups and
  gate failures go to you, not Kiro, to save credits."
- **Guard and spikes:** "Rebuild the guard as a Crew hook, since Crew ignores repo .kiro/hooks.
  Cover the two untested conditions early: a Claude Code worker and a workflow step that picks its
  harness."
- **Story:** "The app's story: why route Codex and Claude through Kiro instead of running them
  directly, answered with real reasons."
- **Hard stops:** "any spend beyond Kiro credits, new API keys, host installs, force-push or history
  rewrite, missing Verified, secrets."
