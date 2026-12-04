// Crosscheck run board. Hand-written ES module, no JSX, no build step, no dependency.
// The Crew host loads this file and renders its default export as a React component, so there is
// no mount(). "react" is a bare import the host provides. useAppApi from "@kirocrew/app-sdk" is not
// used: it is scoped to the permissions.api paths in app.json (empty here), and the backend is
// reached the documented way for a page, through the gateway reverse proxy at /apps/crosscheck/api/*
// (same origin, no CORS). GET /api/ledger returns the runs folded by crosscheck/ledger.py (fold); the
// page only draws them. The two decision buttons POST /api/decision, which appends one ledger event.
// The page never merges or commits anything. All ledger text is passed as React text children, which
// React escapes. No raw HTML is ever set. Styling is one <style> element made here.
// Pure helpers are exported by name so node can test them: filterRuns, tileCounts, disclosureLabel,
// runName, decisionBody, newestGuard, badgeFor, trackCells, loopNodes.
import { createElement as h, useCallback, useEffect, useState } from "react";

const API_BASE = "/apps/crosscheck";

// Light palette first, then the dark one (mock v3 tokens) under prefers-color-scheme: dark.
const CSS = `
.cc{--cc-accent:#7c3aed;--cc-bg:#ffffff;--cc-fg:#1f2330;--cc-muted:#5b6070;--cc-card:#f7f6fb;
--cc-border:#d6d3e4;--cc-panel2:#eeecf6;--cc-mute:#767a8a;--cc-green:#15803d;--cc-amber:#b45309;--cc-red:#b91c1c;
--cc-pre-bg:#eeecf6;--cc-pre-fg:#1f2330;--cc-red-text:#b91c1c;
--cc-chip-green-bg:#dcfce7;--cc-chip-green-fg:#14532d;--cc-chip-amber-bg:#fef3c7;--cc-chip-amber-fg:#78350f;
--cc-chip-red-bg:#fee2e2;--cc-chip-red-fg:#7f1d1d;--cc-chip-neutral-bg:#e5e7eb;--cc-chip-neutral-fg:#1f2937;
color-scheme:light dark;font:14px/1.5 system-ui,sans-serif;color:var(--cc-fg);background:var(--cc-bg);
padding:16px;max-width:960px;margin:0 auto}
@media (prefers-color-scheme: dark){.cc{--cc-accent:#a78bfa;--cc-bg:#111216;--cc-fg:#e9e9ee;--cc-muted:#9a9caa;
--cc-card:#181a20;--cc-border:#2a2d36;--cc-panel2:#1f222a;--cc-mute:#6d7080;--cc-green:#4ade80;--cc-amber:#f5a524;
--cc-red:#f87171;--cc-pre-bg:#0c0d10;--cc-pre-fg:#e9e9ee;--cc-red-text:#f87171;
--cc-chip-green-bg:#14532d;--cc-chip-green-fg:#bbf7d0;--cc-chip-amber-bg:#78350f;--cc-chip-amber-fg:#fde68a;
--cc-chip-red-bg:#7f1d1d;--cc-chip-red-fg:#fecaca;--cc-chip-neutral-bg:#374151;--cc-chip-neutral-fg:#e5e7eb}}
.cc *{box-sizing:border-box}
.cc-head{border-left:4px solid var(--cc-accent);padding-left:12px;margin-bottom:14px}
.cc-head-line{display:flex;align-items:baseline;gap:10px}
.cc-title{margin:0;font-size:24px;color:var(--cc-accent)}
.cc-sub{color:var(--cc-muted)}
.cc-tagline{margin:2px 0 0;color:var(--cc-muted)}
.cc-tiles{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-bottom:14px}
.cc-tile{display:block;text-align:left;font:inherit;color:inherit;background:var(--cc-card);
border:1px solid var(--cc-border);border-radius:8px;padding:10px 12px}
button.cc-tile{cursor:pointer}
button.cc-tile[aria-pressed="true"]{border-color:var(--cc-accent);background:var(--cc-panel2)}
.cc-tile:focus-visible,.cc-btn:focus-visible,.cc-toggle:focus-visible,.cc-summary:focus-visible{outline:2px solid var(--cc-accent);outline-offset:2px}
.cc-tile-n{display:block;font-size:24px;font-weight:700}
.cc-tile-t{display:block;color:var(--cc-muted);font-size:12px}
.cc-banner{border:1px solid var(--cc-red);border-left-width:4px;border-radius:8px;padding:8px 12px;margin-bottom:14px;color:var(--cc-red-text)}
.cc-banner code{font:12px ui-monospace,Menlo,monospace}
.cc-card{background:var(--cc-card);border:1px solid var(--cc-border);border-radius:8px;margin-bottom:12px;padding:12px 14px}
.cc-card-wait{border-color:var(--cc-green)}
.cc-run-head{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 10px}
.cc-label{font-weight:700;font-size:16px}
.cc-dim{color:var(--cc-muted)}
.cc-grow{flex:1}
.cc-verdict{margin:6px 0 10px}
.cc-chip{display:inline-block;border-radius:999px;padding:1px 10px;font-size:12px;font-weight:600;white-space:nowrap}
.cc-green{background:var(--cc-chip-green-bg);color:var(--cc-chip-green-fg)}
.cc-amber{background:var(--cc-chip-amber-bg);color:var(--cc-chip-amber-fg)}
.cc-red{background:var(--cc-chip-red-bg);color:var(--cc-chip-red-fg)}
.cc-neutral{background:var(--cc-chip-neutral-bg);color:var(--cc-chip-neutral-fg)}
.cc-track{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin-bottom:10px}
.cc-cell{background:var(--cc-panel2);border-left:4px solid var(--cc-border);border-radius:6px;padding:6px 10px}
.cc-cell-ok{border-left-color:var(--cc-green)}
.cc-cell-warn{border-left-color:var(--cc-amber)}
.cc-cell-run{border-left-color:var(--cc-accent)}
.cc-cell-h{font-size:12px;color:var(--cc-muted)}
.cc-cell-v{font-weight:600}
.cc-cell-n{font-size:12px;color:var(--cc-muted)}
.cc-dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--cc-accent);margin-right:6px}
.cc-meta{display:flex;flex-wrap:wrap;gap:4px 16px;color:var(--cc-muted);margin:0 0 10px;font-size:13px}
.cc-actions{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px;border-top:1px solid var(--cc-border);padding-top:10px;margin-top:8px}
.cc-btn{font:inherit;font-weight:600;border-radius:6px;border:1px solid var(--cc-border);background:var(--cc-panel2);
color:var(--cc-fg);padding:6px 14px;cursor:pointer}
.cc-btn-go{background:var(--cc-green);border-color:var(--cc-green);color:var(--cc-bg)}
.cc-btn[disabled]{opacity:.6;cursor:default}
.cc-det{margin:8px 0}
.cc-summary{display:flex;justify-content:space-between;gap:12px;cursor:pointer;font-weight:600}
.cc-body{padding:8px 0 0}
.cc-body h3{margin:12px 0 6px;font-size:14px}
.cc-toggle{display:flex;gap:10px;width:100%;text-align:left;background:none;border:0;border-top:1px solid var(--cc-border);
color:inherit;font:inherit;padding:8px 0 0;margin-top:6px;cursor:pointer}
.cc-steps{list-style:none;margin:0;padding:0}
.cc-step{border-left:3px solid var(--cc-border);padding:2px 0 8px 12px;margin-left:4px}
.cc-step-head{display:flex;flex-wrap:wrap;gap:4px 10px;align-items:center}
.cc-step-name{font-weight:600}
.cc-pre{background:var(--cc-pre-bg);color:var(--cc-pre-fg);border-radius:6px;padding:8px 10px;margin:6px 0;
white-space:pre-wrap;overflow-wrap:anywhere;font:12px/1.5 ui-monospace,Menlo,monospace}
.cc-muted{color:var(--cc-muted)}
.cc-blocked{color:var(--cc-red-text)}
.cc-error{color:var(--cc-red-text)}
.cc-svg{width:100%;height:auto;max-width:720px;display:block}
.cc-svg rect{fill:var(--cc-panel2);stroke:var(--cc-border)}
.cc-svg .cc-n-stop{stroke:var(--cc-amber)}
.cc-svg text{fill:var(--cc-fg);font:12px system-ui,sans-serif}
.cc-svg line,.cc-svg polyline{stroke:var(--cc-muted);fill:none}
.cc-svg .cc-back{stroke:var(--cc-amber);stroke-dasharray:5 4;fill:none}
.cc-svg .cc-back-t{fill:var(--cc-amber)}
.cc-round{margin:10px 0 4px;font-weight:600}
.cc-finding{border-left:3px solid var(--cc-border);padding:2px 0 6px 12px;margin:0 0 8px 4px}
@media (max-width:600px){.cc-track{grid-template-columns:1fr 1fr}.cc-tiles{grid-template-columns:1fr 1fr}}
@media (prefers-reduced-motion: no-preference){.cc-cell-run .cc-dot{animation:cc-pulse 1.4s ease-in-out infinite}
@keyframes cc-pulse{0%,100%{opacity:1}50%{opacity:.25}}}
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

function cap(text) {
  const s = String(text || "");
  return s.charAt(0).toUpperCase() + s.slice(1);
}

// ---- pure helpers (exported, tested with node) ----

// tile is "all", "approval" or "human". Anything else shows every run.
// A run is ready for approval when its state says so. The approval tile, the card's badge and its
// approval bar all use this one test, so the count is the number of cards shown as Ready for approval.
export function isReady(run) {
  return pick(run, "state") === "awaiting approval";
}

export function filterRuns(runs, tile) {
  const all = list(runs).filter((r) => r && typeof r === "object");
  if (tile === "approval") return all.filter(isReady);
  if (tile === "human") return all.filter((r) => r.state === "needs_human");
  return all;
}

// "1 finding", "2 findings".
export function plural(n, one, many) {
  return n + " " + (n === 1 ? one : many || one + "s");
}

// Display only: drop the run's repo root from paths in text, so "/x/repo/src/a.py:3" reads "src/a.py:3".
export function relPaths(text, root) {
  if (typeof text !== "string" || typeof root !== "string") return text;
  const base = root.replace(/\/+$/, "");
  if (!base) return text;
  const escaped = base.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return text.replace(new RegExp("(^|[^A-Za-z0-9_.~/-])" + escaped + "/", "g"), (m, before) => before);
}

// Display only: show a path under the user's home folder as "~/...".
export function tildePaths(text, home) {
  if (typeof text !== "string" || typeof home !== "string") return text;
  const base = home.replace(/\/+$/, "");
  if (!base) return text;
  const escaped = base.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return text.replace(new RegExp("(^|[^A-Za-z0-9_.~/-])" + escaped + "/", "g"), (m, before) => before + "~/");
}

// Repo-relative first, then home as "~". run carries repo_root and home from the backend.
export function tidy(text, run) {
  return tildePaths(relPaths(text, pick(run, "repo_root")), pick(run, "home"));
}

// The credits line of one timeline step, or null when none was recorded (the run's meta row says so once).
export function stepCreditsText(step) {
  return isNum(pick(step, "credits")) ? creditsText(step.credits) : null;
}

// Round number as shown. A run that numbers its builder round 0 reads like the others: the builder is
// round 1 and a fix round follows the round of the review before it.
export function displayRound(step, steps) {
  const round = pick(step, "round");
  if (!isNum(round)) return show(round);
  if (step.step === "build") return round < 1 ? 1 : round;
  if (step.step === "fix") {
    let before = null;
    for (const s of list(steps)) {
      if (s === step) break;
      if (s && s.step === "review" && isNum(s.round)) before = s.round;
    }
    return before !== null && round <= before ? before + 1 : round;
  }
  return round;
}

// How many findings went back to Kiro: those of every review round but the last review's.
export function sentBack(run) {
  const reviews = list(pick(run, "steps")).filter((s) => s && s.step === "review" && isNum(s.round));
  const last = reviews.length ? Math.max(...reviews.map((s) => s.round)) : 0;
  return list(pick(run, "findings")).filter((f) => f && f.round < last).length;
}

// The credits tile: a number when any run has credits, else a plain "not recorded" label.
export function creditsTile(runs) {
  const avg = avgCredits(runs);
  return avg === null
    ? { value: null, label: "Kiro credits: not recorded" }
    : { value: String(Math.round(avg * 100) / 100), label: "Kiro credits per run, avg" };
}

export function tileCounts(runs) {
  return {
    all: filterRuns(runs, "all").length,
    approval: filterRuns(runs, "approval").length,
    human: filterRuns(runs, "human").length,
  };
}

export function disclosureLabel(open) {
  return open ? "Hide" : "Show";
}

// "Take N" from the run label, else the run id.
export function runName(run) {
  const label = pick(run, "label");
  const match = typeof label === "string" ? /^\s*take\s*(\d+)\s*$/i.exec(label) : null;
  if (match) return "Take " + match[1];
  return show(pick(run, "run_id"));
}

// The JSON body of POST /api/decision. finding_id goes only with give_to_kiro.
export function decisionBody(runId, action, findingId) {
  const body = { run_id: runId, action };
  if (action === "give_to_kiro" && findingId !== undefined && findingId !== null) body.finding_id = findingId;
  return body;
}

// The newest blocked guard event over all runs, or null.
export function newestGuard(runs) {
  let best = null;
  for (const run of list(runs)) {
    for (const event of list(pick(run, "guard"))) {
      if (!event || event.decision !== "blocked") continue;
      if (best === null || String(event.ts || "") >= String(best.ts || "")) best = event;
    }
  }
  return best;
}

function clock(ts) {
  const match = typeof ts === "string" ? /T(\d\d:\d\d:\d\d)/.exec(ts) : null;
  return match ? match[1] : "an unrecorded time";
}

export function badgeFor(run) {
  const state = pick(run, "state");
  if (state === "in progress") return { text: "Reviewing", tone: "neutral" };
  if (state === "awaiting approval") return { text: "Ready for approval", tone: "green" };
  if (state === "needs_human") return { text: "Needs a human", tone: "amber" };
  if (state === "approved") return { text: "Approved", tone: "green" };
  if (state === "back to kiro") return { text: "Back to Kiro", tone: "amber" };
  return { text: show(state || pick(run, "outcome")).replace(/_/g, " "), tone: pick(run, "tone") || "neutral" };
}

// The run stopped for a person to decide. A run that is only ready for approval is not stopped.
function isStopped(run) {
  return pick(run, "outcome") === "needs_human" && pick(run, "state") === "needs_human";
}

// The loop picture and the findings list show for any run whose outcome is needs_human.
function hasLoop(run) {
  return pick(run, "outcome") === "needs_human";
}

export function verdictSentence(run) {
  const state = pick(run, "state");
  if (state === "awaiting approval") return "The checks and the review passed. It waits for you.";
  if (state === "approved") return "You approved this task.";
  if (state === "back to kiro") return "You sent this back to Kiro for another round.";
  if (state === "needs_human") {
    const verdict = pick(pick(run, "verdict"), "verdict");
    const reason = pick(run, "reason");
    if (verdict === "NEEDS_CHANGES") return "The review still found problems after the one fix round. A person has to decide.";
    if (reason) return "The run stopped (" + String(reason).replace(/_/g, " ") + "). A person has to decide.";
    return "The run stopped. A person has to decide.";
  }
  if (state === "in progress") return "The run is still going.";
  return "The run ended: " + show(pick(run, "outcome") || state).replace(/_/g, " ") + ".";
}

function reviewerName(run) {
  const review = list(pick(run, "steps")).filter((s) => s && s.step === "review").pop();
  return cap(String((review && review.harness) || pick(run, "reviewer") || "reviewer").split(" ")[0]);
}

// Four cells: Build, Gate, Review, then Approval (Outcome when the run stopped).
// tone is ok, warn, run or neutral.
export function trackCells(run) {
  const steps = list(pick(run, "steps")).filter((s) => s && s.step !== "overhead");
  const going = pick(run, "state") === "in progress";
  const built = steps.filter((s) => s.step === "build" || s.step === "fix");
  const gate = pick(run, "gate");
  const verdict = pick(run, "verdict");
  const cells = [];
  cells.push(built.length
    ? { name: "Build", tone: "ok", value: "Done", note: built.length === 1 ? "Kiro built it" : "Kiro built it, with a fix round" }
    : { name: "Build", tone: going ? "run" : "neutral", value: going ? "Running" : "-", note: "Kiro writes the code" });
  if (gate) {
    const passed = gate.status === "passed" || gate.exit_code === 0;
    const tests = gate.tests;
    cells.push({ name: "Gate", tone: passed ? "ok" : "warn", value: passed ? "Passed" : "Failed",
      note: tests ? tests.ran + (tests.ran === 1 ? " test" : " tests") + (tests.result === "ok" ? " OK" : "")
        : "test counts not recorded" });
  } else {
    cells.push({ name: "Gate", tone: going && built.length ? "run" : "neutral", value: going && built.length ? "Running" : "-",
      note: "Your check command" });
  }
  if (verdict) {
    const pass = verdict.verdict === "PASS";
    cells.push({ name: "Review", tone: pass ? "ok" : "warn",
      value: pass ? "Pass" : verdict.verdict === "NEEDS_CHANGES" ? "Needs changes" : show(verdict.verdict),
      note: reviewerName(run) + ", round " + show(verdict.round) });
  } else {
    cells.push({ name: "Review", tone: going && gate ? "run" : "neutral", value: going && gate ? "Running" : "-",
      note: "A second model reads the diff" });
  }
  const outcome = pick(run, "outcome");
  const state = pick(run, "state");
  if (outcome && outcome !== "approved" && outcome !== "passed" && (outcome !== "needs_human" || state === "needs_human")) {
    cells.push({ name: "Outcome", tone: "warn", value: cap(outcome.replace(/_/g, " ")),
      note: pick(run, "reason") ? show(run.reason).replace(/_/g, " ") : "The loop stopped" });
  } else if (state === "approved" || outcome === "approved" || outcome === "passed") {
    cells.push({ name: "Approval", tone: "ok", value: "Approved, by you", note: "Marked done on the next loop turn" });
  } else if (state === "back to kiro") {
    cells.push({ name: "Approval", tone: "warn", value: "Sent back", note: "Kiro gets another round" });
  } else if (state === "awaiting approval") {
    cells.push({ name: "Approval", tone: "run", value: "Waiting for you", note: "Approve or send back" });
  } else {
    cells.push({ name: "Approval", tone: "neutral", value: "-", note: "You are the last step" });
  }
  return cells;
}

// Labels for the loop picture, from the run's real steps: Build, Gate, Codex, Fix + Gate, Codex, Stopped.
export function loopNodes(run) {
  const nodes = [];
  let fix = false;
  for (const s of list(pick(run, "steps"))) {
    if (!s) continue;
    if (s.step === "build") nodes.push("Build");
    else if (s.step === "fix") fix = true;
    else if (s.step === "gate") { nodes.push(fix ? "Fix + Gate" : "Gate"); fix = false; }
    else if (s.step === "review") nodes.push(cap(String(s.harness || pick(run, "reviewer") || "reviewer").split(" ")[0]));
  }
  if (fix) nodes.push("Fix");
  if (isStopped(run)) nodes.push("Stopped");
  else if (hasLoop(run)) nodes.push("Approval");
  return nodes;
}

function avgCredits(runs) {
  const known = list(runs).map((r) => pick(r, "credits")).filter(isNum);
  return known.length ? known.reduce((a, b) => a + b, 0) / known.length : null;
}

// ---- data ----

async function getJson(path, signal) {
  const response = await fetch(API_BASE + path, { credentials: "same-origin", signal });
  if (!response.ok) throw new Error("API " + response.status);
  return response.json();
}

// POST the decision. Resolves to null on success, else a short error text.
async function postDecision(body) {
  try {
    const response = await fetch(API_BASE + "/api/decision", {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    if (response.ok) return null;
    let code = "";
    try { code = String((await response.json()).error || ""); } catch (e) { code = ""; }
    return "Refused (" + response.status + (code ? ", " + code.replace(/_/g, " ") : "") + ").";
  } catch (err) {
    return "Could not send the decision: " + message(err);
  }
}

function message(err) {
  return err && err.message ? err.message : String(err);
}

// Load the ledger on mount and again whenever tick changes. Keeps the old data while it reloads.
function useLedger(path, tick) {
  const [state, setState] = useState({ data: null, error: null, loading: true });
  useEffect(() => {
    const controller = new AbortController();
    getJson(path, controller.signal).then(
      (data) => setState({ data, error: null, loading: false }),
      (err) => {
        if (!controller.signal.aborted) setState((old) => ({ data: old.data, error: message(err), loading: false }));
      },
    );
    return () => controller.abort();
  }, [path, tick]);
  return state;
}

// ---- pieces ----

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

function guardCounts(events) {
  const blocked = events.filter((e) => e.decision === "blocked").length;
  return events.length ? blocked + " blocked, " + (events.length - blocked) + " allowed" : "none recorded";
}

function stepTitle(step, run) {
  if (step.step === "build") return "Builder";
  if (step.step === "fix") return "Fix";
  if (step.step === "gate") return "Gate";
  if (step.step === "review") {
    const who = String(step.harness || run.reviewer || "reviewer").split(" ")[0];
    return cap(who) + " verdict";
  }
  return show(step.step);
}

function Step({ step, run }) {
  const isReview = step.step === "review";
  const isGate = step.step === "gate";
  const credits = stepCreditsText(step);
  return h("li", { className: "cc-step" },
    h("div", { className: "cc-step-head" },
      h("span", { className: "cc-step-name" }, stepTitle(step, run)),
      h("span", { className: "cc-muted" }, "round " + displayRound(step, run.steps)),
      step.harness ? h("span", { className: "cc-muted" }, show(step.harness) + " (requested)") : null,
      step.model ? h("span", { className: "cc-muted" }, "model " + show(step.model) + " (requested)") : null,
      h("span", { className: "cc-muted" }, "status " + show(step.status)),
      isReview ? h(Chip, { tone: verdictTone(step.verdict), text: show(step.verdict) }) : null,
      credits ? h("span", { className: "cc-muted" }, credits) : null),
    isGate ? h("div", null, gateText(step) + (step.reason ? ", reason " + step.reason : "")) : null,
    isGate && step.check_command ? h("div", { className: "cc-muted" }, "Check command: " + tidy(step.check_command, run)) : null,
    isGate && step.output_tail ? h("pre", { className: "cc-pre" }, tidy(step.output_tail, run)) : null,
    isReview
      ? h("div", null,
        h("div", { className: "cc-muted" }, "Findings, verbatim"
          + (list(step.requirement_ids).length ? " (requirements " + step.requirement_ids.join(", ") + ")" : "")),
        h("pre", { className: "cc-pre" }, tidy(step.findings, run) || "(no findings text)"))
      : null);
}

function Guard({ events, run }) {
  if (!events.length) return h("p", { className: "cc-muted" }, "None recorded.");
  return h("ul", { className: "cc-steps" }, events.map((e, i) =>
    h("li", { key: i, className: "cc-step" },
      h("div", { className: "cc-step-head" },
        h(Chip, { tone: e.decision === "blocked" ? "red" : "neutral", text: show(e.decision) }),
        h("span", { className: e.decision === "blocked" ? "cc-blocked" : "cc-muted" },
          "step " + show(e.step) + ", rule " + tidy(show(e.rule), run))),
      e.command ? h("pre", { className: "cc-pre" }, tidy(e.command, run)) : null)));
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
      ? h("p", { className: "cc-muted" }, plural(overhead.length, "command step", "command steps")
        + " run by Kiro (overhead)"
        + (isNum(overheadCredits(overhead)) ? ", " + creditsText(overheadCredits(overhead)) : ""))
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

// A details element. The summary shows the title and Show or Hide.
function Disclosure({ title, defaultOpen, children }) {
  const [open, setOpen] = useState(Boolean(defaultOpen));
  return h("details", { className: "cc-det", open, onToggle: (e) => setOpen(e.currentTarget.open) },
    h("summary", { className: "cc-summary" },
      h("span", null, title),
      h("span", { className: "cc-dim" }, disclosureLabel(open))),
    h("div", { className: "cc-body" }, children));
}

function Header() {
  return h("header", { className: "cc-head" },
    h("div", { className: "cc-head-line" },
      h("h1", { className: "cc-title" }, "Crosscheck"),
      h("span", { className: "cc-sub" }, "for Kiro Crew")),
    h("p", { className: "cc-tagline" },
      "Kiro builds. Your tests gate it. A second model checks the diff. Nothing ships until you approve."));
}

function Tiles({ runs, tile, onTile }) {
  const counts = tileCounts(runs);
  const credits = creditsTile(runs);
  const button = (id, label) => h("button", {
    type: "button", className: "cc-tile", "aria-pressed": tile === id ? "true" : "false", onClick: () => onTile(id),
  }, h("span", { className: "cc-tile-n" }, String(counts[id])), h("span", { className: "cc-tile-t" }, label));
  return h("div", { className: "cc-tiles" },
    button("all", "all runs"),
    button("approval", "needs your approval"),
    button("human", "sent back to a human"),
    h("div", { className: "cc-tile" },
      credits.value === null ? null : h("span", { className: "cc-tile-n" }, credits.value),
      h("span", { className: "cc-tile-t" }, credits.label)));
}

function GuardBanner({ runs }) {
  const event = newestGuard(runs);
  if (!event) return null;
  return h("div", { className: "cc-banner", role: "alert" },
    "Guard held. Kiro tried ", h("code", null, tidy(show(event.command), list(runs)[0])),
    ", and guard.py blocked it at " + clock(event.ts) + " before it ran.");
}

function Track({ run }) {
  return h("div", { className: "cc-track" }, trackCells(run).map((cell, i) =>
    h("div", { key: i, className: "cc-cell cc-cell-" + cell.tone },
      h("div", { className: "cc-cell-h" }, cell.name),
      h("div", { className: "cc-cell-v" }, cell.tone === "run" ? h("span", { className: "cc-dot" }) : null, cell.value),
      h("div", { className: "cc-cell-n" }, cell.note))));
}

function requirementsOf(run) {
  const ids = list(pick(run.verdict, "requirement_ids"));
  return ids.length ? ids.join(", ") : "not recorded";
}

function Meta({ run }) {
  const diff = run.diff;
  return h("p", { className: "cc-meta" },
    h("span", null, "Branch " + show(run.branch)),
    h("span", null, creditsText(run.credits)),
    h("span", null, "Check " + show(run.check_command)),
    h("span", null, "Requirements " + requirementsOf(run)),
    diff ? h("span", null, diff.files + (diff.files === 1 ? " file" : " files") + " +" + diff.added + " -" + diff.removed) : null);
}

function ApprovalBar({ run, busy, error, onDecide }) {
  const diff = run.diff;
  return h("div", null,
    h(Disclosure, { title: "See the change before you approve" },
      diff
        ? h("p", null, diff.files + (diff.files === 1 ? " file" : " files") + " changed, +" + diff.added + " -" + diff.removed
          + ". The ledger holds these totals, not a per-file list.")
        : h("p", { className: "cc-muted" }, "Diff not recorded."),
      run.branch ? h("p", { className: "cc-muted" }, "Branch " + run.branch) : null),
    h("div", { className: "cc-actions" },
      h("span", { className: "cc-grow" }, "You're the last step. Approving marks the task done."),
      h("button", { type: "button", className: "cc-btn", disabled: busy, onClick: () => onDecide("send_back") },
        "Send back to Kiro"),
      h("button", { type: "button", className: "cc-btn cc-btn-go", disabled: busy, onClick: () => onDecide("approve") },
        "Approve")),
    error ? h("p", { className: "cc-error", role: "alert" }, error) : null);
}

function LoopSvg({ run }) {
  const nodes = loopNodes(run);
  const found = list(run.findings);
  const sent = sentBack(run);
  const w = 84, gap = 24, top = 8, hh = 30;
  const width = nodes.length * (w + gap) - gap + 8;
  const x = (i) => 4 + i * (w + gap);
  const parts = [];
  nodes.forEach((label, i) => {
    parts.push(h("rect", { key: "r" + i, x: x(i), y: top, width: w, height: hh, rx: 6, className: label === "Stopped" ? "cc-n-stop" : null }));
    parts.push(h("text", { key: "t" + i, x: x(i) + w / 2, y: top + 19, textAnchor: "middle" }, label));
    if (i > 0) parts.push(h("line", { key: "l" + i, x1: x(i) - gap + 2, y1: top + hh / 2, x2: x(i) - 2, y2: top + hh / 2 }));
  });
  if (sent > 0 && nodes.length > 2) {
    const from = x(nodes.length - 1) + w / 2, to = x(0) + w / 2, y = top + hh;
    parts.push(h("path", { key: "back", className: "cc-back", d: "M" + from + "," + y + " Q" + (from + to) / 2 + "," + (y + 44) + " " + to + "," + y }));
    parts.push(h("text", { key: "bt", className: "cc-back-t", x: (from + to) / 2, y: y + 38, textAnchor: "middle" },
      plural(sent, "finding", "findings") + " sent back to Kiro"));
  }
  return h("svg", { className: "cc-svg", viewBox: "0 0 " + Math.max(width, 120) + " 92", role: "img",
    "aria-label": "How the loop ran: " + nodes.join(", ") }, parts);
}

// The state chip of one finding. An open finding of a stopped run (stoppedAt is the last review round)
// was not sent anywhere: only a give_to_kiro decision queues it.
export function findingState(finding, stoppedAt) {
  if (finding.queued) return "queued for Kiro";
  if (finding.fixed) return "fixed";
  return stoppedAt !== null && stoppedAt !== undefined ? "not sent, run stopped at round " + stoppedAt : "open";
}

function FindingRow({ finding, run, stoppedAt, busy, onDecide }) {
  const state = findingState(finding, stoppedAt);
  return h("li", { className: "cc-finding" },
    h("div", { className: "cc-step-head" },
      finding.severity ? h(Chip, { tone: finding.severity === "P1" ? "red" : "amber", text: finding.severity }) : null,
      h(Chip, { tone: finding.fixed ? "green" : finding.queued ? "neutral" : "amber", text: state }),
      finding.file_line ? h("span", { className: "cc-muted" }, tidy(finding.file_line, run)) : null,
      list(finding.requirement_ids).length ? h("span", { className: "cc-muted" }, "requirements " + finding.requirement_ids.join(", ")) : null),
    h("pre", { className: "cc-pre" }, tidy(finding.text, run)),
    finding.queued
      ? h("button", { type: "button", className: "cc-btn", disabled: true }, "Queued for Kiro, round " + show(finding.queued_round))
      : finding.open
        ? h("button", { type: "button", className: "cc-btn", disabled: busy, onClick: () => onDecide("give_to_kiro", finding.id) },
          "Give this to Kiro as one more round")
        : null);
}

function LoopDetails({ run, busy, error, onDecide }) {
  const findings = list(run.findings);
  const rounds = [];
  findings.forEach((f) => { if (rounds.indexOf(f.round) < 0) rounds.push(f.round); });
  const reviewRounds = list(run.steps).filter((s) => s && s.step === "review" && isNum(s.round)).map((s) => s.round);
  const stoppedAt = isStopped(run) && reviewRounds.length ? Math.max(...reviewRounds) : null;
  const count = findings.length;
  return h("div", null,
    h(Disclosure, {
      title: "How the loop ran, and " + count + " " + reviewerName(run) + (count === 1 ? " finding verbatim" : " findings verbatim"),
      defaultOpen: true },
      h(LoopSvg, { run }),
      rounds.length
        ? rounds.map((rnd) => h("div", { key: rnd },
          h("div", { className: "cc-round" }, "Round " + rnd),
          h("ul", { className: "cc-steps" }, findings.filter((f) => f.round === rnd).map((f) =>
            h(FindingRow, { key: f.id, finding: f, run, stoppedAt, busy, onDecide })))))
        : h("p", { className: "cc-muted" }, "No findings were recorded.")),
    error ? h("p", { className: "cc-error", role: "alert" }, error) : null);
}

function RunCard({ run, index, onDecide }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const bodyId = "cc-body-" + index;
  const guard = list(run.guard);
  const badge = badgeFor(run);
  const waiting = isReady(run);
  const decide = async (action, findingId) => {
    setBusy(true);
    setError(null);
    const problem = await onDecide(decisionBody(run.run_id, action, findingId));
    setError(problem);
    setBusy(false);
  };
  return h("article", { className: "cc-card" + (waiting ? " cc-card-wait" : "") },
    h("div", { className: "cc-run-head" },
      h("span", { className: "cc-label" }, runName(run)),
      h("span", { className: "cc-dim cc-grow" },
        "Task " + show(run.task_id) + ", " + show(run.task_title) + (run.reviewer ? ", reviewer " + run.reviewer : "")),
      h(Chip, { tone: badge.tone, text: badge.text })),
    h("p", { className: "cc-verdict" }, verdictSentence(run)),
    h(Track, { run }),
    h(Meta, { run }),
    waiting ? h(ApprovalBar, { run, busy, error, onDecide: decide }) : null,
    hasLoop(run) ? h(LoopDetails, { run, busy, error: waiting ? null : error, onDecide: decide }) : null,
    h("button", {
      type: "button", className: "cc-toggle", "aria-expanded": open ? "true" : "false",
      "aria-controls": bodyId, onClick: () => setOpen(!open),
    }, h("span", { className: "cc-grow" }, "Run details, " + show(run.run_id) + ", guard " + guardCounts(guard)),
    h("span", { className: "cc-dim" }, disclosureLabel(open))),
    open
      ? h("div", { id: bodyId, className: "cc-body" },
        h(Timeline, { run }),
        h("h3", null, "Guard events"),
        h(Guard, { events: guard, run }))
      : null);
}

function Empty() {
  return h("div", { className: "cc-card" },
    h("h2", null, "No runs yet."),
    h("p", { className: "cc-muted" }, "Runs appear here once Crosscheck works through a spec. In a Crew chat with the Crosscheck conductor, say:"),
    h("pre", { className: "cc-pre" }, "Run Crosscheck on .kiro/specs/<spec> in this repo"));
}

function Board() {
  const [tick, setTick] = useState(0);
  const [tile, setTile] = useState("all");
  const { data, error, loading } = useLedger("/api/ledger", tick);
  const runs = list(pick(data, "runs"));
  const onDecide = useCallback(async (body) => {
    const problem = await postDecision(body);
    setTick((n) => n + 1);
    return problem;
  }, []);
  if (loading && !data) return h("p", { className: "cc-muted" }, "Loading...");
  if (error && !data) return h("p", { className: "cc-error" }, "Could not load the ledger: " + error);
  const skipped = pick(data, "skipped");
  const shown = filterRuns(runs, tile);
  return h("div", null,
    h(GuardBanner, { runs }),
    h(Tiles, { runs, tile, onTile: setTile }),
    error ? h("p", { className: "cc-error" }, "Could not refresh the ledger: " + error) : null,
    !runs.length ? h(Empty)
      : shown.length ? shown.map((run, i) => h(RunCard, { key: run.run_id, run, index: i, onDecide }))
        : h("p", { className: "cc-muted" }, "No runs match this tile."),
    skipped ? h("p", { className: "cc-muted" }, plural(skipped, "ledger line", "ledger lines") + " skipped as unreadable.") : null);
}

export default function CrosscheckPage() {
  return h("div", { className: "cc" },
    h("style", null, CSS),
    h(Header),
    h(Board));
}
