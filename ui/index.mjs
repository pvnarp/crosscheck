// Crosscheck dashboard page. Hand-written ES module, no JSX, no build step.
// The Crew host loads this file and renders its default export as a React component, so there is
// no mount(). "react" is a bare import the host provides. useAppApi from "@kirocrew/app-sdk" is not
// used: it is scoped to the permissions.api paths in app.json (empty here), and the backend is
// reached the documented way for a page, through the gateway reverse proxy at /apps/crosscheck/api/*
// (same origin, no CORS), which serves /api/ledger and /api/ledger/<task> in crosscheck/backend.py.
// All ledger text is passed as React text children, which React escapes. No raw HTML is ever set.
import { createElement as h, useEffect, useState } from "react";

const API_BASE = "/apps/crosscheck";

function show(value) {
  return value === undefined || value === null || value === "" ? "-" : String(value);
}

function credits(value) {
  return typeof value === "number" ? String(value) : "-";
}

function pick(object, key) {
  return object && typeof object === "object" ? object[key] : undefined;
}

async function getJson(path, signal) {
  const response = await fetch(API_BASE + path, { credentials: "same-origin", signal });
  if (!response.ok) throw new Error("API " + response.status);
  return response.json();
}

function message(err) {
  return err && err.message ? err.message : String(err);
}

// Load a path on mount and whenever it changes. Returns { data, error, loading }.
function useLedger(path) {
  const [state, setState] = useState({ data: null, error: null, loading: true });
  useEffect(() => {
    const controller = new AbortController();
    setState({ data: null, error: null, loading: true });
    getJson(path, controller.signal).then(
      (data) => setState({ data, error: null, loading: false }),
      (err) => {
        if (!controller.signal.aborted) setState({ data: null, error: message(err), loading: false });
      },
    );
    return () => controller.abort();
  }, [path]);
  return state;
}

function Table({ headers, rows }) {
  return h("table", null,
    h("thead", null, h("tr", null, headers.map((name) => h("th", { key: name }, name)))),
    h("tbody", null, rows.map((row, i) =>
      h("tr", { key: i }, row.map((cell, j) =>
        h("td", { key: j }, typeof cell === "object" && cell !== null ? cell : show(cell)))))));
}

function Section({ title, children }) {
  return h("section", null, h("h3", null, title), children);
}

function Empty({ text }) {
  return h("p", { className: "empty" }, text);
}

function RunList({ runs, open }) {
  if (!runs.length) {
    return h(Empty, { text: "No runs yet. Run Crosscheck on a spec and its tasks will appear here." });
  }
  const rows = runs.map((run) => [
    h("button", { type: "button", onClick: () => open(run.task_id) }, show(run.task_title || run.task_id)),
    pick(run, "outcome"),
    pick(run.gate, "status"),
    pick(run.verdict, "verdict"),
    credits(run.credits),
  ]);
  return h(Table, {
    headers: ["Task (newest first)", "Outcome", "Gate", "Verdict", "Kiro credits"],
    rows,
  });
}

function GateSection({ gate }) {
  if (!gate) return h(Section, { title: "Gate output tail" }, h(Empty, { text: "No gate result." }));
  return h(Section, { title: "Gate output tail" },
    h("p", null, "Round " + show(gate.round) + ", " + show(gate.status)
      + ", exit code " + show(gate.exit_code) + ", command " + show(gate.check_command)
      + (gate.reason ? ", reason " + gate.reason : "")),
    h("pre", null, gate.output_tail || "(no output)"));
}

function FindingsSection({ review }) {
  if (!review) return h(Section, { title: "Findings" }, h(Empty, { text: "No review recorded." }));
  const ids = Array.isArray(review.requirement_ids) && review.requirement_ids.length
    ? review.requirement_ids.join(", ") : "-";
  return h(Section, { title: "Findings" },
    h("p", null, "Round " + show(review.round) + ", verdict " + show(review.verdict)
      + ", harness (requested) " + show(review.harness) + ", model (requested) " + show(review.model)
      + ", requirements " + ids),
    h("pre", null, review.findings || "(no findings text)"));
}

function Run({ run }) {
  const steps = Array.isArray(run.steps) ? run.steps : [];
  const approval = run.approval;
  return h("div", { className: "run" },
    h("h2", null, show(run.task_title || run.task_id)),
    h("p", null, "Task " + show(run.task_id) + ", outcome " + show(run.outcome)
      + (run.reason ? " (" + run.reason + ")" : "") + ", branch " + show(run.branch)
      + ", reviewer requested: " + show(run.reviewer)),
    h(Section, { title: "Steps" }, steps.length
      ? h(Table, {
        headers: ["Step", "Round", "Harness (requested)", "Model (requested)", "Status", "Kiro credits"],
        rows: steps.map((s) => [s.step, s.round, s.harness, s.model, s.status, credits(s.credits)]),
      })
      : h(Empty, { text: "No steps recorded." })),
    h(GateSection, { gate: run.gate }),
    h(FindingsSection, { review: run.verdict }),
    h(Section, { title: "Approval" }, approval
      ? h("p", null, show(approval.decision) + " by " + show(approval.by) + " at " + show(approval.ts))
      : h(Empty, { text: "No approval decision." })));
}

function TaskView({ taskId, back }) {
  const { data, error, loading } = useLedger("/api/ledger/" + encodeURIComponent(taskId));
  const runs = Array.isArray(pick(data, "runs")) ? data.runs : [];
  const backButton = h("button", { type: "button", onClick: back }, "Back to tasks");
  if (loading) return h("div", null, backButton, h("p", null, "Loading..."));
  if (error) {
    return h("div", null, backButton,
      h("p", { className: "error" }, "Could not load the task: " + error));
  }
  return h("div", null, backButton,
    runs.length ? runs.map((run, i) => h(Run, { key: i, run })) : h(Empty, { text: "No runs for this task." }));
}

function ListView({ open }) {
  const { data, error, loading } = useLedger("/api/ledger");
  const runs = Array.isArray(pick(data, "runs")) ? data.runs : [];
  if (loading) return h("p", null, "Loading...");
  if (error) return h("p", { className: "error" }, "Could not load the ledger: " + error);
  const skipped = pick(data, "skipped");
  return h("div", null,
    h(RunList, { runs, open }),
    skipped ? h("p", null, skipped + " ledger line(s) skipped as unreadable.") : null);
}

export default function CrosscheckPage() {
  const [taskId, setTaskId] = useState(null);
  return h("div", { className: "crosscheck" },
    taskId === null ? h("h2", null, "Crosscheck") : null,
    taskId === null
      ? h(ListView, { open: setTaskId })
      : h(TaskView, { taskId, back: () => setTaskId(null) }));
}
