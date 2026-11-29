---
inclusion: always
---

# Structure: Crosscheck

The repo root is the app root: `app.json` lives there so `kirocrew app install <git URL>` finds it.

- `app.json`: manifest. `agents/`: builder, reviewer and conductor agent specs.
- `crosscheck/`: stdlib Python modules (guard, repo, install_guard, tasks_file, gate_step, review, stop_hook,
  ledger, cli, backend). One module per concern, each with a matching `tests/test_<module>.py`.
- `workflows/crosscheck_loop.py`: the per-task loop. `ui/index.mjs`: the dashboard page.
- `tests/`: a package (`__init__.py`). `examples/sample/`: a small sample repo with its own spec.
- `.kiro/specs/crosscheck/`: this app's spec. `.kiro/steering/`: these files. Always committed.
- `.crosscheck/`: runtime ledger, spike notes and the end-to-end sample repo (`.crosscheck/e2e/sample`, made
  by Claude Code), git-ignored. Never put source there.
- `local-ci/`: landing gate (`gate.sh`, run on the Mac) and `app-test.sh`. `container/`: the image.
- `docs/`: `plan.md`, `decisions.md`, `spikes.md`, `writeup.md`.

Conventions:
- New code goes in `crosscheck/`; non-model steps are `python3 -m crosscheck.cli <command>` (JSON in, JSON
  out) so the workflow and the conductor fallback share them.
- Name tasks and requirements by number in commit-free notes, for example `_Requirements: 4.3_`.
