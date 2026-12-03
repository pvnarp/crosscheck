// Crosscheck dashboard page. Hand-written ES module, no JSX, no build step, no dependency.
// The Crew host loads this file and renders its default export as a React component, so there is
// no mount(). "react" is a bare import the host provides. useAppApi from "@kirocrew/app-sdk" is not
// used: it is scoped to the permissions.api paths in app.json (empty here), and the backend is
// reached the documented way for a page, through the gateway reverse proxy at /apps/crosscheck/api/*
// (same origin, no CORS), which serves /api/ledger in crosscheck/backend.py. The backend folds the
// ledger (crosscheck/ledger.py fold): this page only draws what fold returns, one card per run.
// All ledger text is passed as React text children, which React escapes. No raw HTML is ever set.
// Styling is one <style> element made here. The accent is a CSS variable, set once per colour scheme.
import { createElement as h, useEffect, useState } from "react";

const API_BASE = "/apps/crosscheck";

const CSS = `
.cc{--cc-accent:#7c3aed;--cc-bg:#ffffff;--cc-fg:#1f2330;--cc-muted:#5b6070;--cc-card:#f7f6fb;
--cc-border:#d6d3e4;--cc-pre-bg:#eeecf6;--cc-pre-fg:#1f2330;--cc-red-text:#b91c1c;
--cc-chip-green-bg:#dcfce7;--cc-chip-green-fg:#14532d;--cc-chip-amber-bg:#fef3c7;--cc-chip-amber-fg:#78350f;
--cc-chip-red-bg:#fee2e2;--cc-chip-red-fg:#7f1d1d;--cc-chip-neutral-bg:#e5e7eb;--cc-chip-neutral-fg:#1f2937;
color-scheme:light dark;font:14px/1.5 system-ui,sans-serif;color:var(--cc-fg);background:var(--cc-bg);
padding:16px;max-width:960px;margin:0 auto}
@media (prefers-color-scheme: dark){.cc{--cc-accent:#a78bfa;--cc-bg:#14121c;--cc-fg:#ece9f6;--cc-muted:#a8a3bd;
--cc-card:#1d1a29;--cc-border:#3a3550;--cc-pre-bg:#0f0d16;--cc-pre-fg:#ece9f6;--cc-red-text:#fca5a5;
--cc-chip-green-bg:#14532d;--cc-chip-green-fg:#bbf7d0;--cc-chip-amber-bg:#78350f;--cc-chip-amber-fg:#fde68a;
--cc-chip-red-bg:#7f1d1d;--cc-chip-red-fg:#fecaca;--cc-chip-neutral-bg:#374151;--cc-chip-neutral-fg:#e5e7eb}}
.cc *{box-sizing:border-box}
.cc-head{display:flex;align-items:baseline;gap:10px;border-left:6px solid var(--cc-accent);padding-left:12px;margin-bottom:16px}
.cc-title{margin:0;font-size:24px;color:var(--cc-accent)}
.cc-sub{color:var(--cc-muted)}
.cc-card{background:var(--cc-card);border:1px solid var(--cc-border);border-radius:8px;margin-bottom:12px}
.cc-toggle{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px;width:100%;text-align:left;
background:none;border:0;color:inherit;font:inherit;padding:12px 14px;cursor:pointer}
.cc-toggle:focus-visible{outline:2px solid var(--cc-accent);outline-offset:-2px}
.cc-label{font-weight:600}
.cc-grow{flex:1}
.cc-chip{display:inline-block;border-radius:999px;padding:1px 10px;font-size:12px;font-weight:600;white-space:nowrap}
.cc-green{background:var(--cc-chip-green-bg);color:var(--cc-chip-green-fg)}
.cc-amber{background:var(--cc-chip-amber-bg);color:var(--cc-chip-amber-fg)}
.cc-red{background:var(--cc-chip-red-bg);color:var(--cc-chip-red-fg)}
.cc-neutral{background:var(--cc-chip-neutral-bg);color:var(--cc-chip-neutral-fg)}
.cc-meta{display:flex;flex-wrap:wrap;gap:4px 16px;color:var(--cc-muted);padding:0 14px 12px;margin:0}
.cc-body{border-top:1px solid var(--cc-border);padding:12px 14px}
.cc-body h3{margin:12px 0 6px;font-size:14px}
.cc-steps{list-style:none;margin:0;padding:0}
.cc-step{border-left:3px solid var(--cc-border);padding:2px 0 8px 12px;margin-left:4px}
.cc-step-head{display:flex;flex-wrap:wrap;gap:4px 10px;align-items:center}
.cc-step-name{font-weight:600}
.cc-pre{background:var(--cc-pre-bg);color:var(--cc-pre-fg);border-radius:6px;padding:8px 10px;margin:6px 0;
white-space:pre-wrap;overflow-wrap:anywhere;font:12px/1.5 ui-monospace,Menlo,monospace}
.cc-muted{color:var(--cc-muted)}
.cc-blocked{color:var(--cc-red-text)}
.cc-error{color:var(--cc-red-text)}
`;

function show(value) {
  return value === undefined || value === null || value === "" ? "-" : String(value);
}

function isNum(value) {
  return typeof value === "number" && Number.isFinite(value);
}

function creditsText(value) {
  return isNum(value) ? String(Math.round(value * 100) / 100) + " Kiro credits" : "credits not recorded";
}

function pick(object, key) {
  return object && typeof object === "object" ? object[key] : undefined;
}

function list(value) {
  return Array.isArray(value) ? value : [];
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

// The chip carries its state as text, so colour is never the only signal.
function Chip({ tone, text }) {
  const known = ["green", "amber", "red"].indexOf(tone) >= 0 ? tone : "neutral";
  return h("span", { className: "cc-chip cc-" + known }, String(text).replace(/_/g, " "));
}

function verdictTone(verdict) {
  if (verdict === "PASS") return "green";
  if (verdict === "NEEDS_CHANGES") return "amber";
  return "neutral";
}

function gateText(step) {
  const tests = step.tests;
  const exit = "exit code " + show(step.exit_code);
  if (!tests) return exit + ", test counts not recorded";
  let result = tests.result === "ok" ? "OK" : tests.result === "failed" ? "FAILED" : "result not shown";
  if (tests.result === "failed") {
    result += " (failures=" + show(tests.failures) + ", errors=" + show(tests.errors) + ")";
  }
  return exit + ", " + tests.ran + (tests.ran === 1 ? " test, " : " tests, ") + result;
}

function diffText(diff) {
  if (!diff) return "Diff not recorded";
  return diff.files + (diff.files === 1 ? " file" : " files") + " changed, +" + diff.added + " / -" + diff.removed;
}

function guardCounts(events) {
  const blocked = events.filter((e) => e.decision === "blocked").length;
  return events.length ? blocked + " blocked, " + (events.length - blocked) + " allowed" : "none recorded";
}

function stepTitle(step, run) {
  if (step.step === "build") return "Builder";
  if (step.step === "fix") return "Fix round";
  if (step.step === "gate") return "Gate";
  if (step.step === "review") {
    const who = String(step.harness || run.reviewer || "reviewer").split(" ")[0];
    return who.charAt(0).toUpperCase() + who.slice(1) + " verdict";
  }
  return show(step.step);
}

function Step({ step, run }) {
  const isReview = step.step === "review";
  const isGate = step.step === "gate";
  return h("li", { className: "cc-step" },
    h("div", { className: "cc-step-head" },
      h("span", { className: "cc-step-name" }, stepTitle(step, run)),
      h("span", { className: "cc-muted" }, "round " + show(step.round)),
      step.harness ? h("span", { className: "cc-muted" }, show(step.harness) + " (requested)") : null,
      step.model ? h("span", { className: "cc-muted" }, "model " + show(step.model) + " (requested)") : null,
      h("span", { className: "cc-muted" }, "status " + show(step.status)),
      isReview ? h(Chip, { tone: verdictTone(step.verdict), text: show(step.verdict) }) : null,
      h("span", { className: "cc-muted" }, creditsText(step.credits))),
    isGate ? h("div", null, gateText(step) + (step.reason ? ", reason " + step.reason : "")) : null,
    isGate && step.check_command ? h("div", { className: "cc-muted" }, "Check command: " + step.check_command) : null,
    isGate && step.output_tail ? h("pre", { className: "cc-pre" }, step.output_tail) : null,
    isReview
      ? h("div", null,
        h("div", { className: "cc-muted" }, "Findings, verbatim"
          + (list(step.requirement_ids).length ? " (requirements " + step.requirement_ids.join(", ") + ")" : "")),
        h("pre", { className: "cc-pre" }, step.findings || "(no findings text)"))
      : null);
}

function Guard({ events }) {
  if (!events.length) return h("p", { className: "cc-muted" }, "None recorded.");
  return h("ul", { className: "cc-steps" }, events.map((e, i) =>
    h("li", { key: i, className: "cc-step" },
      h("div", { className: "cc-step-head" },
        h(Chip, { tone: e.decision === "blocked" ? "red" : "neutral", text: show(e.decision) }),
        h("span", { className: e.decision === "blocked" ? "cc-blocked" : "cc-muted" },
          "step " + show(e.step) + ", rule " + show(e.rule))),
      e.command ? h("pre", { className: "cc-pre" }, e.command) : null)));
}

function overheadCredits(steps) {
  const known = steps.filter((s) => isNum(s.credits));
  return known.length ? known.reduce((sum, s) => sum + s.credits, 0) : null;
}

function Timeline({ run }) {
  const steps = list(run.steps);
  const shown = steps.filter((s) => s.step !== "overhead");
  const overhead = steps.filter((s) => s.step === "overhead");
  const approval = run.approval;
  return h("div", null,
    h("h3", null, "Timeline"),
    shown.length
      ? h("ol", { className: "cc-steps" }, shown.map((s, i) => h(Step, { key: i, step: s, run })))
      : h("p", { className: "cc-muted" }, "No steps recorded."),
    overhead.length
      ? h("p", { className: "cc-muted" }, overhead.length + " command steps run by Kiro (overhead), "
        + creditsText(overheadCredits(overhead)))
      : null,
    h("div", { className: "cc-step" },
      h("div", { className: "cc-step-head" },
        h("span", { className: "cc-step-name" }, "Final outcome"),
        h(Chip, { tone: run.tone, text: show(run.state || run.outcome || "in progress") }),
        run.reason ? h("span", { className: "cc-muted" }, "reason " + run.reason) : null),
      approval
        ? h("div", null, "Approval: " + show(approval.decision) + " by " + show(approval.by) + " at " + show(approval.ts))
        : h("div", { className: "cc-muted" }, "No approval decision.")));
}

function Card({ run, index }) {
  const [open, setOpen] = useState(false);
  const bodyId = "cc-body-" + index;
  const guard = list(run.guard);
  const gate = run.gate;
  return h("article", { className: "cc-card" },
    h("button", {
      type: "button", className: "cc-toggle", "aria-expanded": open ? "true" : "false",
      "aria-controls": bodyId, onClick: () => setOpen(!open),
    },
    h("span", { className: "cc-label" }, show(run.label || run.run_id)),
    run.label ? h("span", { className: "cc-muted" }, show(run.run_id)) : null,
    h("span", { className: "cc-grow" }, show(run.task_title || run.task_id)),
    h(Chip, { tone: run.tone, text: show(run.state || run.outcome || "in progress") }),
    h("span", null, creditsText(run.credits)),
    h("span", { className: "cc-muted", "aria-hidden": "true" }, open ? "Hide" : "Show")),
    h("p", { className: "cc-meta" },
      h("span", null, "Task " + show(run.task_id)),
      h("span", null, "Branch " + show(run.branch)),
      h("span", null, diffText(run.diff)),
      h("span", null, "Gate " + (gate ? show(gate.status) + (gate.tests ? ", " + gate.tests.ran + " tests" : "") : "-")),
      h("span", null, "Verdict " + show(pick(run.verdict, "verdict"))),
      h("span", { className: guard.some((e) => e.decision === "blocked") ? "cc-blocked" : null },
        "Guard " + guardCounts(guard))),
    open
      ? h("div", { id: bodyId, className: "cc-body" },
        h(Timeline, { run }),
        h("h3", null, "Guard events"),
        h(Guard, { events: guard }))
      : null);
}

function Runs() {
  const { data, error, loading } = useLedger("/api/ledger");
  const runs = list(pick(data, "runs"));
  if (loading) return h("p", { className: "cc-muted" }, "Loading...");
  if (error) return h("p", { className: "cc-error" }, "Could not load the ledger: " + error);
  const skipped = pick(data, "skipped");
  return h("div", null,
    runs.length
      ? runs.map((run, i) => h(Card, { key: i, run, index: i }))
      : h("p", { className: "cc-muted" }, "No runs yet. Run Crosscheck on a spec and its tasks will appear here."),
    skipped ? h("p", { className: "cc-muted" }, skipped + " ledger line(s) skipped as unreadable.") : null);
}

export default function CrosscheckPage() {
  return h("div", { className: "cc" },
    h("style", null, CSS),
    h("header", { className: "cc-head" },
      h("h1", { className: "cc-title" }, "Crosscheck"),
      h("span", { className: "cc-sub" }, "for Kiro Crew")),
    h(Runs));
}
