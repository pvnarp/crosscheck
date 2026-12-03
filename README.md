# Crosscheck

A [Kiro Crew](https://github.com/kirodotdev/KiroCrew) app that runs a repo's Kiro spec task by task.
For each task, a Kiro worker builds it, a script runs the repo's gate, and a worker on another
lab's harness (Codex or Claude Code) reviews the diff against the task, read only. A person approves
every merge, and a ledger records which harness and model did each step.

**Status:** in development for Kiroween 2026. The app is not built yet; `docs/plan.md` is the plan.
Crew's Claude Code and Codex backends and its worker-harness option are Experimental.

## Run it

Kiro Crew runs as the native macOS app (the Docker Crew is retired). Run Crew from this checkout, for
example `/Users/pvnarp/Documents/Projects/crosscheck`. The scripts find their root from where they live,
so the same checkout works at any path. Run the tests with `python3 -m unittest` from the repo root, or
in the dev container with `docker compose run --rm dev python3 -m unittest discover` (the repo is at
`/work/crosscheck` there).

The guard denies writes outside its root, which is the repo the script lives in. `--root DIR` overrides
it, and `--also-root DIR` (repeatable) allows more repo roots, for example a Coldspot checkout beside this
one. `python3 -m crosscheck.install_guard [--also-root DIR]... [--only-in-roots] [--session-map PATH]` writes the Crew hook with
the absolute path of this checkout's `guard.py`.

The native Crew hook is global and Crew cannot scope a hook to one workspace, and the event cwd of a stored hook
is the gateway's cwd (`/` for the native gateway), not the session's. So the owner installs it with
`--only-in-roots --session-map`, which scopes by the session cwd that the gateway keeps in
`~/.kiro/crew/session_map.json` (keyed by `session_key`). The command is:

    python3 /Users/pvnarp/Documents/Projects/crosscheck/crosscheck/guard.py --also-root /Users/pvnarp/Documents/Projects/hackathon-kiroween-2026 --only-in-roots --session-map /Users/pvnarp/.kiro/crew/session_map.json

`install_guard --only-in-roots` always adds `--session-map` (default `<home>/.kiro/crew/session_map.json`,
override with `--session-map PATH`, which must be absolute). A call is allowed without further checks only
when the event's `session_key` is in the map and its absolute, existing, traversable `cwd` resolves outside the
root and every `--also-root`, and is not a checkout or git worktree whose git common dir is inside one of them
(a Crew worker worktree of Crosscheck or Coldspot stays guarded wherever it lives). Everything else stays
guarded: no key, an unknown key, a missing or malformed map, a relative, missing or unreadable map cwd.
Without `--session-map` the flag never exempts. When the map gives a session cwd it also replaces the event
cwd as the base for relative tool paths. The cost: a brand-new session not yet in the map, in any workspace,
is guarded until the map has it, and a session outside the roots is not guarded at all, even if it writes into
a root. Without the flags nothing changes.

The agent files carry no tool guard, because that hook would run a script relative to the session cwd. The
reviewer keeps a stop hook that runs `python3 "{APP_ROOT}/crosscheck/stop_hook.py" --root "{APP_DATA}"`. Crew
fills in both placeholders when it registers the agents and runs the command with `/bin/sh -c`, so the paths
are double quoted and may hold spaces. The installed copy runs and its retry counts stay in the app data folder.

The workflow needs an explicit `app_dir` argument (the absolute path of the installed Crosscheck app). The
conductor must pass it. Without it the workflow ends `needs_human` (`app_dir_required`) before running a command.

## Run the container (legacy)

The `crew` service in `compose.yaml` is the retired Docker Crew. It stays until the local
`compose.override.yaml` is removed. Needs Docker (tested on OrbStack, Apple silicon).

    docker compose up -d crew

Sign in inside the container, each with your own account (no API keys):

    docker compose exec crew kiro-cli login --license free --use-device-flow
    docker compose exec crew claude auth login --claudeai
    docker compose exec crew codex login --device-auth

Open the dashboard with a short-lived link:

    docker compose exec crew kirocrew token --ttl 1h

## Layout

- `container/`: the image (Kiro Crew 0.14.0 by digest, Node, Claude Code, Codex, ACP adapters) and
  Crew's seccomp profile.
- `.kiro/`: Kiro's spec, steering and agents.
- `local-ci/`: the gate (`gate.sh`, run on the Mac), its tests (`gate.test.sh`) and the secret
  scan. `.githooks/`: commit-msg and pre-commit hooks.
- `compose.yaml`: the retired `crew` gateway, and a `dev` service for repo commands, which has no sign-ins.
- `docs/`: the plan and the owner's decisions.

## License

Apache-2.0: see `LICENSE`. `container/kirocrew-seccomp.json` is copied from Kiro Crew; see `container/NOTICE`.
