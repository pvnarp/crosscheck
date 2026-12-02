<p align="center">
  <img src="docs/images/crosscheck-readme-header.png" width="100%"
       alt="Crosscheck banner: the Crosscheck mark and name, and the line: Kiro builds each task. A second model reviews it.">
</p>

# Crosscheck

Crosscheck is a Kiro Crew app that runs a repo's Kiro spec one task at a time. For each task a Kiro worker builds it, a script runs the repo's check command, and a worker on another lab's harness (Codex or Claude Code) reviews the diff against the task, read only. Nothing merges until a person says yes, and a ledger records which harness and model did each step.

<p align="center">
  <a href="https://kiro.dev"><img alt="Built with Kiro" src="https://img.shields.io/badge/Built_with-Kiro-7B3FE4?style=for-the-badge"></a>
  <a href="https://github.com/kirodotdev/KiroCrew"><img alt="A Kiro Crew app, Crew 0.13.1" src="https://img.shields.io/badge/Kiro_Crew_app-0.13.1-7B3FE4?style=for-the-badge"></a>
  <a href="https://kiroween.devpost.com"><img alt="Kiroween 2026: Best Kiro Crew App" src="https://img.shields.io/badge/Kiroween_2026-Best_Kiro_Crew_App-2B2D42?style=for-the-badge"></a>
</p>
<p align="center">
  <a href="LICENSE"><img alt="License: Apache 2.0" src="https://img.shields.io/badge/License-Apache_2.0-1F6FEB"></a>
  <a href="#what-is-experimental"><img alt="Codex and Claude Code backends: Experimental" src="https://img.shields.io/badge/Codex_and_Claude_backends-Experimental-B8860B"></a>
  <a href="https://github.com/pvnarp/coldspot"><img alt="Built alongside Coldspot" src="https://img.shields.io/badge/Built_alongside-Coldspot-0A7D5C"></a>
  <!-- PENDING demo video: <a href="DEMO_VIDEO_URL"><img alt="Demo video" src="https://img.shields.io/badge/Demo_video-watch-C4302B"></a> -->
  <!-- PENDING Devpost project page: <a href="DEVPOST_PROJECT_URL"><img alt="Devpost entry" src="https://img.shields.io/badge/Devpost-our_entry-003E54"></a> -->
</p>

**Kiro builds each task. A second model reviews it.**

**Built with Kiro, for Kiro.** Kiro wrote the spec and the steering in [`.kiro/`](.kiro) and the agents in [`agents/`](agents), outside `.kiro/`, Kiro CLI runs the gate and the pull request flow, and the app itself runs on Kiro Crew with Kiro as the only builder.

## Why route Codex and Claude through Kiro

A Codex or Claude Code review is easy to run on its own. Crosscheck runs it inside Kiro Crew instead, because that keeps the plan, the approvals, the guard and the record in one place. Each reason has a limit, and the [writeup](docs/writeup.md) gives the evidence for both.

1. **Kiro holds the plan.** The reviewer gets the task and the requirements it cites from Kiro's spec, handed over by Kiro.
2. **One approval and audit surface.** Crew's approval modes, blocked commands and Security Event Log cover every worker it starts. Limit: Claude Code's own pre-approved tools skip Crew's approvals, so the Claude reviewer's allow list stays read only.
3. **One guard.** The guard is a Crew hook, but spike S3 failed (`docs/spikes.md`), so it is not shown to cover every worker. What is recorded: it ran for the Kiro worker (hook trace rows for both test commands), but the denial there came from Crew's own rule. On Claude Code it allowed a git publish dry-run, because the shell call reached the hook with no command to read. Codex never ran a shell command, and "Whether the guard fires for Codex is not shown." Unit tests now deny the Claude Code case (IAC-697), but "None of this has been replayed through live Crew dispatch yet."
4. **One ledger across harnesses.** Crew's session tree records each worker's backend, and Crosscheck's page joins that with credits, gate results and verdicts.
5. **Credits go to building.** A Codex worker's tokens count on the owner's own Codex plan, not on Kiro credits. Limit: running Codex directly also costs no Kiro credits, so the gain is orchestration and audit, not price.
6. **An independent second opinion.** The reviewer is a different lab and harness and sees only the task, the requirements and the diff, never the builder's chat.

<!-- PENDING screenshot: <p align="center"><img src="docs/images/screenshot-dashboard.png" width="80%" alt="Crosscheck's dashboard page in Kiro Crew: one task with its builder, gate result, review verdict and approval, and the harness and model for each step."></p> -->

## How it works

1. **Pick.** Crosscheck reads `tasks.md` and takes the first open task.
2. **Build.** A Kiro worker (`crosscheck-builder`) builds it on the task branch the owner checked out, test first.
3. **Gate.** A script runs the repo's check command. It calls no model.
4. **Review.** A Codex or Claude Code worker (`crosscheck-reviewer`) reads the diff against the task and its requirements, read only, and ends with a verdict.
5. **One fix round.** If the verdict asks for changes, Kiro fixes them once, and the gate and the review run again.
6. **Approve.** A person approves before anything is marked done. Crosscheck never commits, pushes or merges.
7. **Record.** The ledger records each step's harness, model, gate result and verdict, and the dashboard page shows it.

The loop runs as a Crew workflow, with a Conductor-mode fallback (`crosscheck-conductor`) if the workflow route is not available.

## How Kiro built Crosscheck

| Kiro feature | What it did here | Where |
| --- | --- | --- |
| Spec | One spec with 14 requirements, a design and the task list Crosscheck itself runs. | [`.kiro/specs/crosscheck/`](.kiro/specs/crosscheck) |
| Steering | Product, structure and tech files that keep every session on the same rules. | [`.kiro/steering/`](.kiro/steering) |
| Custom agents | The builder, the read-only reviewer and the conductor fallback. | [`agents/`](agents) |
| Kiro Crew | Runs the loop: workers, approvals, the guard hook, the session tree and the dashboard page. | [`app.json`](app.json), [`workflows/`](workflows) |
| Kiro CLI | Since 2026-11-30, runs the gate and the whole pull request flow (branch, commit, push, review, merge). | [`local-ci/`](local-ci) |
| Spikes early in the build | Three spikes tested the Claude Code worker, the per-step harness and the guard. They ran after task 1's guard, before the rest of the app code. | [`docs/spikes.md`](docs/spikes.md) |

**Other AI tools.** Kiro did most of the building. Claude Code wrote some of the fixes, and OpenAI Codex ran a read-only review of each pull request before I merged it. Inside the app, Codex and Claude Code are the reviewers by design.

## Run it

Needs Docker (tested on OrbStack, Apple silicon). Nothing else is installed on the host.

    git clone https://github.com/pvnarp/crosscheck.git
    cd crosscheck
    docker compose up -d crew

Sign in inside the container, each with your own account (no API keys):

    docker compose exec crew kiro-cli login --license free --use-device-flow
    docker compose exec crew claude auth login --claudeai
    docker compose exec crew codex login --device-auth

Open the dashboard with a short-lived link:

    docker compose exec crew kirocrew token --ttl 1h

## Install the app in Crew

Run these in order. The app's backend is third-party code, so Crew asks you to trust it before it can be enabled.

1. `kirocrew app install <git URL>`
2. Trust the app in Crew's App Store or Settings.
3. `kirocrew app enable crosscheck`
4. `python3 -m crosscheck.install_guard`

After changing the repo, run `kirocrew app update crosscheck`, because the installed copy is separate from the mounted repo.

**This version supports only the repo mounted at `/work/crosscheck` in the crew container.** The guard and stop hook commands use that path. Installed anywhere else, the hooks cannot start, and the guard then denies every tool call (it fails closed).

## The guard

The guard is a `preToolUse` Crew hook on each of Crosscheck's agents. It denies git writes (commit, push, merge, force flags and the like), any read or write of the Kiro, Claude Code or Codex sign-in files, and any file write outside `/work/crosscheck`. If it cannot parse a call or hits an error, it denies the call (fails closed). `python3 -m crosscheck.install_guard` also adds it to Crew's Hooks page and keeps the entries already there.

Limit: the shell checks are pattern based, so a command built at run time can get past them. It stops ordinary mistakes; it is not a sandbox.

## What is experimental

Crew's Claude Code and Codex backends and its worker-harness option (the `session_harness` feature preview) are Experimental in Crew 0.13.1. Crosscheck depends on them for the review step, and every requirement that does names its fallback.

## Limits

- Supports only the repo mounted at `/work/crosscheck` (see above).
- One fix round per task, then a person decides.
- Crosscheck does not commit, push or merge. The owner lands changes outside it, behind the landing gate.
- Not tested, from `docs/spikes.md`: "Whether the guard fires for Codex is not shown."
- Not tested, from `docs/spikes.md`: "None of this has been replayed through live Crew dispatch yet."
- Not tested, from `docs/spikes.md`: "Not tested: whether `ctx.approve` pauses for a person."
- Not tested, from `docs/spikes.md`: "Not tested: saving a script to the Workflows library and running it."

## Try it on the sample

`examples/` holds a small repo with a three-task spec, offline tests and a check command, so you can run the loop without your own project. <!-- PENDING: the exact commands from task 11, as they stand in the merged README. -->

## Layout

| Path | What it holds |
| --- | --- |
| `.kiro/` | Kiro's spec and steering. Always committed. |
| `app.json` | The Crew app manifest, so `kirocrew app install <git URL>` finds it. |
| `agents/` | The builder, reviewer and conductor agent definitions. |
| `crosscheck/` | Python standard library modules: guard, gate step, review, stop hook, install_guard and the rest. |
| `workflows/` | The Crew workflow that runs the loop. |
| `examples/` | The sample repo and spec. |
| `container/` | The image (Kiro Crew 0.13.1 by digest, Node, Claude Code, Codex, ACP adapters) and Crew's seccomp profile. |
| `local-ci/` | The gate, its tests and the secret scan. |
| `docs/` | The plan, the spikes, the writeup and the owner's decisions. |

## Sister project

<a href="https://github.com/pvnarp/coldspot">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/coldspot-wordmark-dark.svg">
    <img src="docs/images/coldspot-wordmark-light.svg" height="40" alt="Coldspot">
  </picture>
</a>

[Coldspot](https://github.com/pvnarp/coldspot) is the main Kiroween 2026 entry: it tests a spreadsheet's formulas against rules you set and shows the smallest breaking input it found, on the cell that breaks.

## License

Apache 2.0. See [`LICENSE`](LICENSE). `container/kirocrew-seccomp.json` is copied from Kiro Crew v0.13.1 (Apache 2.0, Amazon); see `container/NOTICE`.

Crosscheck is not affiliated with or endorsed by Amazon Web Services, the Kiro team, OpenAI or Anthropic.

Solo entry by Pavan Aripakula for Kiroween 2026, Best Kiro Crew App bonus.
