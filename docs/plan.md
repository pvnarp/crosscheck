# Crosscheck build plan

Written 2026-11-28 from the owner's go-ahead (`docs/decisions.md`) and the Crosscheck pick on the
scope page "Kiroween 2026: Kiro Crew app scope and the multi-model story". This plan is the brief
for Kiro's spec. Once Kiro writes the spec, the spec is the source of truth for what gets built.

## 1. Build the Crosscheck loop

Point Crosscheck at a repo with a Kiro spec. For the next open task in `tasks.md`:

1. A Kiro worker builds the task on a task branch, with the repo's steering and `AGENTS.md` loaded.
2. A script runs the repo's configured check command. It calls no model and costs no credits.
   Inside the container this is the offline unit tests. The landing gate (`local-ci/gate.sh`) stays
   on the Mac, after Claude Code commits the worker's changes, because it needs git history and Docker.
3. A review worker on another lab's harness (Codex, or Claude Code) reads the task, the requirements it
   cites and the diff, read only, and ends with `VERDICT: PASS` or `VERDICT: NEEDS_CHANGES`.
4. On `NEEDS_CHANGES`, Kiro fixes the findings, failing test first, and the gate and review run once more.
5. The merge waits for a person's approval. Nothing merges on its own.
6. A page shows a ledger per task: harness and model per step, Kiro credits, gate result, verdict
   and findings.

What the Nov 28 test and the Crew 0.13.1 docs add:

- Workers on another harness need the `session_harness` preview and a chat in Conductor mode.
- A saved Crew workflow can run the per-task loop: each `ctx.agent()` step takes
  `backend="kiro" | "codex" | "claude"`, and `ctx.approve()` is a human gate. If spike S2 passes,
  the loop is a workflow; otherwise the conductor dispatches workers with `session_create`.
- Crew ships Spec Builder (writes a spec) and Code Review Sage (reviews GitHub pull requests).
  Crosscheck differs: it runs an existing Kiro spec, gates each task, gets the review from a
  different lab's harness than the builder, and keeps one ledger across harnesses.

## 2. Answer "why route Codex and Claude through Kiro?"

Real reasons, each shown in the build, with its limit named beside it:

1. **Kiro holds the plan.** The reviewer gets the task and the requirements it cites from Kiro's
   spec, handed over by Kiro. Running Codex directly needs something outside Kiro to assemble that
   context. In Coldspot a Claude Code session on the Mac ran that outer loop, so the loop sat outside Kiro.
2. **One approval and audit surface.** Crew's approval modes, blocked commands, sensitive-path rules
   and Security Event Log cover every worker it starts. Native Crew runs under the owner's account with no
   process jail assumed (the 0.14.1 CLI help says `--no-jail` is a no-op on the public edition), and that
   isolation was not independently verified.
   Limit: Claude Code's own pre-approved tools skip Crew's approvals, so the Claude reviewer's allow
   list stays read only. Spike S1 checks this.
3. **One guard.** The guard is a Crew hook. Spike S3 records whether it fires for Codex and Claude
   workers too, and the writeup says what it found.
4. **One ledger across harnesses.** Crew's session tree records each worker's backend; Crosscheck's
   page joins that with credits, gate results and verdicts.
5. **Credits go to building.** Measured Nov 28: a Codex worker's 69k input tokens counted on the
   owner's ChatGPT plan, and the whole test cost 3.69 Kiro credits. Limit: running Codex directly
   also costs no Kiro credits. The gain is orchestration and audit, not price.
6. **An independent second opinion.** The reviewer is a different lab and harness and sees only the
   task, the requirements and the diff, never the builder's chat.

## 3. Prove the two untested routes first

Run before any build task, from one dashboard chat, about 15 credits in all:

- **S1, Claude Code worker:** the conductor starts a worker with `backend: "claude"` that writes one
  file. Check the session tree, the Claude session record, Claude's allow list and the Kiro credit delta.
- **S2, workflow step picks its harness:** a two-step workflow, one step on `kiro` and one on
  `codex` or `claude`. Check that each step ran on its harness.
- **S3, guard:** the interim guard blocks `git push` from a Kiro worker. Record whether it fires
  for Codex and Claude workers.

Fallbacks: if S1 fails, the reviewer is Codex only. If S2 fails, the conductor dispatches workers.

## 4. Rebuild the guard as a Crew hook

Crew ignored a repo `.kiro/hooks` file on Nov 28, so the guard ships with the app, as hooks on
Crosscheck's own agents or an installed `~/.kiro/crew/hooks.json` entry (the spec decides). It
blocks git writes (commit, push, reset, rebase, branch switches, any force flag), reads of the three
harness sign-in files, and writes outside the mounted repo. Until Kiro's guard lands, Claude Code
puts a minimal interim copy in the container's own Crew config, never in the repo.

## 5. Split the work

| Who | Does |
| --- | --- |
| Owner | Sign-ins, dashboard chats (from paste-ready steps), merge approvals, license, going public |
| Kiro | The spec (requirements, design, tasks), steering, agents, hooks, every spec task, the conductor |
| Claude Code | This bootstrap, gate, git and pull requests, review and gate fixes, credit readings, Linear |

## 6. Order and dates

1. Nov 28: bootstrap pull request, container, sign-ins.
2. Nov 28 to 29: Kiro writes the spec with `kiro-cli` in the container on Auto. Claude Code reviews it
   and sends findings back to Kiro once.
3. Plan and credit reading posted on IAC-520 before the first build run.
4. Spikes S1 to S3.
5. Nov 29 to Dec 1: the conductor builds the tasks in small groups, with a Codex or Claude review
   worker on each task. Claude Code gates, commits and merges.
6. Dec 1: Crosscheck runs its own last tasks end to end, and one run is recorded.
7. Dec 2: writeup, README, short clip, full-history secrets check, license, repo public, link added
   to the Devpost entry. Due Dec 3; hard cutoff Dec 4, 2:00 PM PT.

## 7. Spend 300 to 400 Kiro credits at most

- Baseline: re-read in the new container before the first Kiro run (2563.45 of 4000 used after the
  Nov 28 test).
- Split: spec about 40 to 80, spikes about 15, build about 180 to 250, demo runs about 40.
- Model: Auto (1.0x) unless a task needs more.
- A reading before and after every Kiro run. Stop and ask when the build has used 330 with work
  left, or when a projection passes 400.

## 8. Hard stops

Any spend beyond Kiro credits, new API keys, host installs, force push or history rewrite, a main
commit without Verified, and any secret in the repo, a log or a prompt.

## 9. Open for the owner

- License: Apache-2.0 suggested, matching Crew and the vendored seccomp profile.
- Repo settings: squash merge only and delete branch on merge (not yet set).
- Demo target: Crosscheck's own spec and a small sample spec, not Coldspot, so Coldspot stays unchanged.
- The dashboard listens on the Mac's localhost only, so dashboard steps need the Mac.
