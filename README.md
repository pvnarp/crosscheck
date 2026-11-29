# Crosscheck

A [Kiro Crew](https://github.com/kirodotdev/KiroCrew) app that runs a repo's Kiro spec task by task.
For each task, a Kiro worker builds it, a script runs the repo's gate, and a worker on another
lab's harness (Codex or Claude Code) reviews the diff against the task, read only. A person approves
every merge, and a ledger records which harness and model did each step.

**Status:** in development for Kiroween 2026. The app is not built yet; `docs/plan.md` is the plan.
Crew's Claude Code and Codex backends and its worker-harness option are Experimental.

## Run the container

Needs Docker (tested on OrbStack, Apple silicon). Nothing else is installed on the host.

    docker compose up -d crew

Sign in inside the container, each with your own account (no API keys):

    docker compose exec crew kiro-cli login --license free --use-device-flow
    docker compose exec crew claude auth login --claudeai
    docker compose exec crew codex login --device-auth

Open the dashboard with a short-lived link:

    docker compose exec crew kirocrew token --ttl 1h

## Layout

- `container/`: the image (Kiro Crew 0.13.1 by digest, Node, Claude Code, Codex, ACP adapters) and
  Crew's seccomp profile.
- `.kiro/`: Kiro's spec, steering and agents.
- `local-ci/`: the gate (`gate.sh`, run on the Mac), its tests (`gate.test.sh`) and the secret
  scan. `.githooks/`: commit-msg and pre-commit hooks.
- `compose.yaml`: the `crew` gateway, and a `dev` service for repo commands, which has no sign-ins.
- `docs/`: the plan and the owner's decisions.

## License

Apache-2.0: see `LICENSE`. `container/kirocrew-seccomp.json` is copied from Kiro Crew; see `container/NOTICE`.
