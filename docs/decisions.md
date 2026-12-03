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

## 2026-11-28: License and the submission rule (IAC-695)

The owner said: "License: Apache-2.0 for crosscheck. The Kiroween rules require the main submission
repo to be "public and open source by including an open source license file" detectable in the
About section; check coldspot meets that too before submission."

- Crosscheck ships the Apache-2.0 text as `LICENSE`. The text matches Crew's own license and the
  seccomp profile vendored from Crew (see `container/NOTICE`).
- Coldspot already has a `LICENSE` that GitHub detects as GPL-3.0. Its repo is still private and
  must be made public before submission.

## 2026-12-02: Configurable root, native Crew (IAC-720)

The owner ordered that Kiro Crew now runs as the native macOS app and the Docker Crew is being retired, so
Crosscheck must run from the Mac checkout and still work in the dev container at /work/crosscheck.

- The root of the guard, the stop hook and the ledger defaults to the repo the scripts live in. --root
  overrides it. The guard takes --also-root DIR (repeatable) so one Crew hook can also guard Coldspot.
- Agent files use commands relative to the session cwd. The installed hook uses the absolute guard path.
- The crew service stays in compose.yaml until the local compose.override.yaml is removed.

### Review fix round 1 (IAC-720)

- Agent hooks no longer use paths relative to the session cwd, which run a target repo's own scripts. The
  agents carry no preToolUse guard: the owner's native Crew hook guards every tool call with explicit roots.
  The reviewer keeps its stop hook as `python3 {APP_ROOT}/crosscheck/stop_hook.py --root {APP_DATA}`. Crew
  fills both placeholders at registration, so the trusted installed copy runs and the retry counts live in the
  app data folder, not in the installed copy or the target repo. The stop hook uses its root only for those
  counts and fails open.
- Sign-in checks ignore letter case when the home filesystem does (probed, never assumed on Linux).
- The workflow requires `app_dir`; a missing one ends `needs_human` with reason `app_dir_required`.
- The native hook is global. `--only-in-roots --session-map PATH` (opt-in) allows a call only when Crew's
  session map puts the session's cwd outside every root and outside any worktree of a root. The event cwd of
  a stored hook is the gateway's and is never trusted. Cost: a brand-new session not yet in the map is guarded
  until the map has it, and a session outside the roots is not guarded at all, even if it writes into a root.
  The owner's command is
  `python3 /Users/pvnarp/Documents/Projects/crosscheck/crosscheck/guard.py --also-root /Users/pvnarp/Documents/Projects/hackathon-kiroween-2026 --only-in-roots --session-map /Users/pvnarp/.kiro/crew/session_map.json`.

### Review fix round 2 (IAC-720)

- Scope comes from the session, not the event: see the round 1 entry above for the flag, now with
  `--session-map`. `install_guard --only-in-roots` always adds `--session-map` (default
  `<home>/.kiro/crew/session_map.json`), so the scope flag is never installed without its map.
- On a case-insensitive filesystem, sign-in paths and roots fold with NFD, casefold, NFD, and an existing path
  is also compared with `os.path.samefile` against each existing sign-in path. Case-sensitive stays exact.
- The stop hook command is `python3 "{APP_ROOT}/crosscheck/stop_hook.py" --root "{APP_DATA}"`. Crew runs
  hook commands with `/bin/sh -c`, so the rendered paths need shell quotes.
