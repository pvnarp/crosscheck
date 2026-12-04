<p align="center">
  <img src="docs/images/crosscheck-readme-header.png" width="100%"
       alt="Crosscheck banner: the Crosscheck mark and name, and the line: Kiro builds each task. A second model reviews it.">
</p>

# Crosscheck

Crosscheck is a Kiro Crew app that runs a repo's Kiro spec one task at a time. For each task a Kiro worker builds it, a script runs the repo's check command, and a worker on another lab's harness (Codex or Claude Code) reviews the diff against the task, read only. Nothing is marked done until a person approves it, and a ledger records which harness and model did each step.

<p align="center">
  <a href="https://kiro.dev"><img alt="Built with Kiro" src="https://img.shields.io/badge/Built_with-Kiro-7B3FE4?style=for-the-badge"></a>
  <a href="https://github.com/kirodotdev/KiroCrew"><img alt="A Kiro Crew app, Crew 0.14.1" src="https://img.shields.io/badge/Kiro_Crew_app-0.14.1-7B3FE4?style=for-the-badge"></a>
  <a href="https://kiroween.devpost.com"><img alt="Kiroween 2026: Best Kiro Crew App" src="https://img.shields.io/badge/Kiroween_2026-Best_Kiro_Crew_App-2B2D42?style=for-the-badge"></a>
</p>
<p align="center">
  <a href="LICENSE"><img alt="License: Apache 2.0" src="https://img.shields.io/badge/License-Apache_2.0-1F6FEB"></a>
  <a href="#what-is-experimental"><img alt="Codex and Claude Code backends: Experimental" src="https://img.shields.io/badge/Codex_and_Claude_backends-Experimental-B8860B"></a>
  <a href="https://github.com/pvnarp/coldspot"><img alt="Built alongside Coldspot" src="https://img.shields.io/badge/Built_alongside-Coldspot-0A7D5C"></a>
  <!-- VIDEO_URL: demo video badge goes here -->
</p>

**Kiro builds each task. A second model reviews it.**

**Built with Kiro, for Kiro.** Kiro wrote the spec and the steering in [`.kiro/`](.kiro) and the agents in [`agents/`](agents), outside `.kiro/`, and the app itself runs on Kiro Crew with Kiro as the only builder.

<p align="center"><img src="docs/img/run-board-4-current.png" width="85%" alt="Crosscheck's run board in Kiro Crew: a red banner says the guard held when Kiro tried python3 -m unittest; tiles count 3 runs, 0 waiting for approval and 1 sent back to a human; the first run card shows Build done with a fix round, Gate passed with 8 tests, Review pass from Codex in round 2, Approval approved, and the loop Build, Gate, Codex, Fix plus Gate, Codex, Approval with 1 finding sent back to Kiro, quoted verbatim."></p>

## How it works

1. **Pick.** Crosscheck reads `tasks.md` and takes the first open task.
2. **Build.** A Kiro worker (`crosscheck-builder`) builds it on the task branch the owner checked out, test first.
3. **Gate.** A script runs the repo's check command. It calls no model.
4. **Review.** A Codex or Claude Code worker (`crosscheck-reviewer`) reads the diff against the task and its requirements, read only, and ends with a verdict.
5. **One fix round.** If the verdict asks for changes, Kiro fixes them once, and the gate and the review run again.
6. **Approve.** A person approves before anything is marked done. Crosscheck never commits, pushes or merges.
7. **Record.** The ledger records each step's harness, model, gate result and verdict, and the run board shows it.

The loop runs as a Crew workflow (`workflows/crosscheck_loop.py`), started by the conductor agent (`crosscheck-conductor`), which is also the fallback if the workflow route is not available.

### The run board

The Crosscheck page in Crew is a run board: one card per run, with a track of the steps, the reviewer's findings quoted verbatim, the gate's test counts, the diff summary and the guard events. A run that waits for a person gets an approval bar with two buttons. **Approve** records the approval. **Send back to Kiro** sends the reviewer's findings back as one more round. Each button appends one `decision` line to the ledger, and the loop acts on it at its next turn. The tiles filter the board.

<p align="center"><img src="docs/img/run-board-5-sent-back.png" width="85%" alt="The run board filtered to runs sent back to a human: run-12-1-e2e needs a human after Codex still asked for changes in round 2. The loop picture shows 2 findings sent back to Kiro; round 1 lists two P2 findings, both fixed, and round 2 lists one P2 finding at src/wordfreq.py:18, queued for Kiro as round 3."></p>

## Why route Codex and Claude through Kiro

A Codex or Claude Code review is easy to run on its own. Crosscheck runs it inside Kiro Crew instead, because that keeps the plan, the approvals, the guard and the record in one place. Each reason has a limit, and [`docs/spikes.md`](docs/spikes.md) and [`docs/plan.md`](docs/plan.md) give the evidence.

1. **Kiro holds the plan.** The reviewer gets the task and the requirements it cites from Kiro's spec, handed over by Kiro.
2. **One approval and audit surface.** Crew's approval modes, blocked commands and Security Event Log cover every worker it starts. Limit: Claude Code's own pre-approved tools skip Crew's approvals, so the Claude reviewer's allow list stays read only.
3. **One guard, with a gap.** Each of the three agent files carries the guard as a `preToolUse` hook. Limit: Crew's Claude Code and Codex harnesses (Experimental) do not run spec `preToolUse` hooks, so the guard is not in force for the reviewer on those harnesses, and a spec hook that crashes or times out in Crew only warns.
4. **One ledger across harnesses.** Crew's session tree records each worker's backend, and Crosscheck's page joins that with the gate results and verdicts. Limit: Crew 0.14.1 gives no per-step credit figure, so credits show "not recorded" unless one was written.
5. **Credits go to building.** A Codex worker's tokens count on the owner's own ChatGPT plan, not on Kiro credits. Limit: running Codex directly also costs no Kiro credits, so the gain is orchestration and audit, not price.
6. **An independent second opinion.** The reviewer is a different lab and harness and sees only the task, the requirements and the diff, never the builder's chat.

## What one real run looked like

On 2026-12-04 the loop ran end to end in Crew 0.14.1 through the app's own workflow script (the conductor passed it with comments and docstrings removed, and that the rest was identical was not checked), on a copy of the sample repo, task 1 "Tokenize", with Codex as the reviewer (run `run-20261204135610`, recorded in [`docs/spikes.md`](docs/spikes.md)):

| Step | Outcome |
| --- | --- |
| Build (Kiro) | ok |
| Gate 1 | exit 0, 7 tests |
| Review 1 (Codex) | needs changes: one P2 finding, `isdecimal()` drops `²` (requirement 1.2) |
| Fix (Kiro) | `isdigit()`, plus a superscript test |
| Gate 2 | exit 0, 8 tests |
| Review 2 (Codex) | pass, "No findings." |
| Approve | Crew's workflow approval gate was not available, so the run ended `needs_human` |

The builder tried `python3 -m unittest` itself twice, and both calls were blocked under a deny rule in Kiro's permissions file, so only the gate ran the tests. The conductor chat cost about 5.44 Kiro credits. Not seen in that run: a person answering a Crew approval gate, and a merge.

## How Kiro built Crosscheck

| Kiro feature | What it did here | Where |
| --- | --- | --- |
| Spec | One spec with 16 requirements, a design and the task list Crosscheck itself runs. | [`.kiro/specs/crosscheck/`](.kiro/specs/crosscheck) |
| Steering | Product, structure and tech files that keep every session on the same rules. | [`.kiro/steering/`](.kiro/steering) |
| Custom agents | The builder, the read-only reviewer and the conductor, each with the guard hook. | [`agents/`](agents) |
| Kiro Crew | Runs the loop: workers, approvals, the session tree and the run board page. | [`app.json`](app.json), [`workflows/`](workflows) |
| Spikes early in the build | Three spikes tested the Claude Code worker, the per-step harness and the guard, before the rest of the app code. | [`docs/spikes.md`](docs/spikes.md) |

**Other AI tools.** Kiro did most of the building. Claude Code wrote some of the fixes, and OpenAI Codex ran a read-only review of each pull request before I merged it. Inside the app, Codex and Claude Code are the reviewers by design.

## Install the app in Crew

Kiro Crew runs as the native macOS app. Sign in to Kiro, Claude Code and Codex with your own accounts; Crosscheck reads no API keys.

1. `kirocrew app install <git URL>`
2. Trust the app in Crew's App Store or Settings. Its backend is third-party code, so Crew asks first.
3. `kirocrew app enable crosscheck`
4. Edit the guard roots. Each agent file runs `python3 '{APP_ROOT}/crosscheck/guard.py' --root <repo> --also-root <other repo>`, and the committed roots are the owner's Mac paths. Set them to your own checkouts in all three files.
5. Add the app folder and the target repo to Crew's `agent.subagent_cwd_allowed_roots`. Without them, Crew refuses the workflow's first step (`WorkflowSpawnRefused`).
6. List the target repo's ledger in `<Crew home>/apps/crosscheck/data/ledgers.txt`, one absolute path per line, so the run board finds it.

After changing the repo, run `kirocrew app update crosscheck`, because the installed copy is separate from your checkout. The workflow needs an explicit `app_dir` argument (the installed app's absolute path), which the conductor passes; without it the run ends `needs_human` (`app_dir_required`) before running a command.

## The guard

The guard denies git writes (commit, push, merge, force flags and the like), any read or write of the Kiro, Claude Code or Codex sign-in files, and and file writes outside its roots by the edit tools, a shell redirect or `tee`. If it cannot parse a call or hits an error, it denies the call (fails closed). It expands a glob operand within a budget and denies past it, because Crew's spec hook timeout is 30 seconds.

Limits: the shell checks are pattern based, so a command built at run time can get past them. Other shell commands that write, such as `touch`, `cp`, `mv`, `rm` and `mkdir`, are not denied outside the roots yet (a known gap, recorded in `docs/decisions.md`). It stops ordinary mistakes; it is not a sandbox.

## What is experimental

Crew's Claude Code and Codex backends and its worker-harness option (the `session_harness` feature preview) are Experimental in Crew 0.14.1. Crosscheck depends on them for the review step, and every requirement that does names its fallback.

## Limits

- One fix round per task, then a person decides.
- Crosscheck does not commit, push or merge. The owner lands changes outside it, behind the landing gate.
- The guard is not in force on the Claude Code and Codex harnesses (see above).
- A decision from the run board is acted on at the next loop turn, not at once. The page cannot answer a Crew workflow approval gate (no app API for it was found), so the ledger line is the route.
- Not tested, from `docs/spikes.md`: "Whether the guard fires for Codex is not shown."
- Not tested, from `docs/spikes.md`: "Not tested: whether `ctx.approve` pauses for a person."

## Try it on the sample

`examples/sample/` holds a small repo with a three-task spec (`wordfreq`: tokenize, count, top N), offline tests and a check command, `python3 -m unittest discover`. It is a folder of this repo, not a repo of its own, so copy it out, make it a git repo on a task branch, add it to the allowed roots and `ledgers.txt` as in the install steps, and ask the conductor to run the loop on it. That is how the run above was made.

## Run the tests

Repo commands run in the `dev` service, which has no sign-ins. Needs Docker (tested on OrbStack, Apple silicon).

    docker compose build dev
    docker compose run --rm dev python3 -m unittest
    bash local-ci/gate.sh

## Layout

| Path | What it holds |
| --- | --- |
| `.kiro/` | Kiro's spec and steering. Always committed. |
| `app.json` | The Crew app manifest, so `kirocrew app install <git URL>` finds it. |
| `agents/` | The builder, reviewer and conductor agent definitions, each with the guard hook. |
| `crosscheck/` | Python standard library modules: guard, gate step, review, ledger, stop hook, the page backend and the rest. |
| `ui/` | The run board page. |
| `workflows/` | The Crew workflow that runs the loop. |
| `examples/` | The sample repo and spec. |
| `container/` | The `dev` image (Kiro Crew 0.14.0 by digest, Node, Claude Code, Codex, ACP adapters) and Crew's seccomp profile. The container no longer runs Crew. |
| `local-ci/` | The gate, its tests and the secret scan. |
| `docs/` | The plan, the spikes, the owner's decisions and the run board screenshots. |

## Sister project

<a href="https://github.com/pvnarp/coldspot">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/coldspot-wordmark-dark.svg">
    <img src="docs/images/coldspot-wordmark-light.svg" height="40" alt="Coldspot">
  </picture>
</a>

[Coldspot](https://github.com/pvnarp/coldspot) is the main Kiroween 2026 entry: it tests a spreadsheet's formulas against rules you set and shows the smallest breaking input it found, on the cell that breaks. Live at [coldspot-app.netlify.app](https://coldspot-app.netlify.app).

## License

Apache 2.0. See [`LICENSE`](LICENSE). `container/kirocrew-seccomp.json` is copied from Kiro Crew (Apache 2.0, Amazon); see `container/NOTICE`.

Crosscheck is not affiliated with or endorsed by Amazon Web Services, the Kiro team, OpenAI or Anthropic.

Solo entry by Pavan Aripakula for Kiroween 2026, Best Kiro Crew App bonus.
