# Crosscheck: instructions for every agent

Crosscheck is a Kiro Crew app, built for the Best Kiro Crew App bonus of Kiroween 2026. Kiro runs a
repo's Kiro spec task by task, another lab's agent harness reviews each task, and a person approves
every merge. Owner: Pavan Aripakula (pvnarp). The build plan is `docs/plan.md`; owner decisions are in
`docs/decisions.md`. Read both before substantial work.

1. **Kiro builds.** Kiro writes all spec text, steering, hooks and agents, and builds every spec task,
   driven from a Crew dashboard chat in Conductor mode. Claude Code wrote the bootstrap (container,
   gate, git hooks) and writes review fixes, gate fixes and small follow-ups. Claude Code never edits
   `.kiro/specs`.
2. **`.kiro/` is always committed.** Never ignore `.kiro` or any folder under it. Crew does not run a
   repo's `.kiro/hooks`, so the guard ships as a Crew hook (see `docs/plan.md`).
3. **Runs in containers.** Kiro Crew runs as the native macOS app, so there is no Crew container
   (IAC-726). Workers run tests with `python3 -m unittest` from the repo root. From the Mac, repo commands
   such as tests run in the `dev` service (`docker compose run --rm dev <command>`), which has no sign-ins
   and carries the image build (`docker compose build dev`).
   Only git and the gate run on the Mac, and nothing is installed there. No container mounts the
   Docker socket. Pin exact versions. In the containers the repo is mounted at `/work/crosscheck`. The
   scripts find their root from where they live, so a Mac checkout works too (IAC-720).
4. **Gate every landing on main.** Workers edit files on a task branch; Claude Code commits them, then
   runs `bash local-ci/gate.sh` on the Mac on that clean committed head and acts on its exit code.
   The gate's own tests are `bash local-ci/gate.test.sh`. Wire the app's tests into
   `local-ci/app-test.sh` in the same change that adds the first app code.
5. **Git.** One Linear issue, one branch, one pull request, squash merged so main shows Verified.
   Never force push or rewrite history. Stage by explicit path. Every commit is authored as Pavan
   Aripakula with `36963345+pvnarp@users.noreply.github.com`, with no Co-authored-by or tool trailers
   (`.githooks/commit-msg` refuses them). Subjects are imperative, about 50 characters, and end with
   the Linear id in parentheses. Agents in the container never commit or push.
6. **Secrets.** Kiro, Claude Code and Codex sign in with the owner's own accounts, inside the
   Kiro, Claude Code and Codex sign in with the owner's own accounts, and their sign-ins live only in the
   native apps' own home folders: never in the repo, a log, a
   prompt or a commit. No API keys. Run `git config core.hooksPath .githooks` once per clone so the
   pre-commit secret scan runs.
7. **Tests.** Every non-trivial change has tests. Never edit or delete a test to make it pass; stop
   and say why it looks wrong.
8. **Private until submission.** The repo goes public only at submission, after a secrets check of
   the full history. No employer, customer or colleague names, internal URLs or private data.
9. **Writing.** No em dashes or en dashes anywhere. Never say a thing ran, passed or was verified
   unless it did, and name the limits of any result beside it. Mark Experimental Crew features as such.
10. **Credits.** The build has 300 to 400 Kiro credits. Stop and ask the owner before passing 400.
    Any spend beyond Kiro credits is a hard stop.
