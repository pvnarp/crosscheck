// Crosscheck dashboard page. Hand-written ES module, no build step, no framework.
// Reads the app backend through the gateway proxy (/apps/crosscheck/api/...), which reaches
// /api/ledger and /api/ledger/<task> in crosscheck/backend.py. All ledger text is set with textContent only.

const API_BASE = "/apps/crosscheck";

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (className) node.className = className;
  return node;
}

function show(value) {
  return value === undefined || value === null || value === "" ? "-" : String(value);
}

function credits(value) {
  return typeof value === "number" ? String(value) : "-";
}

function pick(object, key) {
  return object && typeof object === "object" ? object[key] : undefined;
}

// Pull the element to render into out of whatever the host hands to mount.
function findContainer(arg) {
  if (arg && typeof arg.appendChild === "function") return arg;
  for (const key of ["container", "el", "element", "root", "target"]) {
    const found = arg && arg[key];
    if (found && typeof found.appendChild === "function") return found;
  }
  throw new Error("crosscheck: mount needs a DOM element");
}

function makeGetter() {
  return async (path) => {
    const response = await fetch(API_BASE + path, { credentials: "same-origin" });
    if (!response.ok) throw new Error("API " + response.status);
    return response.json();
  };
}

function table(headers, rows) {
  const t = el("table");
  const head = el("tr");
  for (const h of headers) head.appendChild(el("th", h));
  t.appendChild(head);
  for (const row of rows) {
    const tr = el("tr");
    for (const cell of row) {
      const td = el("td");
      if (cell instanceof Node) td.appendChild(cell);
      else td.textContent = show(cell);
      tr.appendChild(td);
    }
    t.appendChild(tr);
  }
  return t;
}

function section(title, body) {
  const wrap = el("section");
  wrap.appendChild(el("h3", title));
  wrap.appendChild(body);
  return wrap;
}

function renderList(runs, open) {
  const frag = document.createDocumentFragment();
  if (!runs.length) {
    frag.appendChild(el("p", "No runs yet. Run Crosscheck on a spec and its tasks will appear here.", "empty"));
    return frag;
  }
  const rows = runs.map((run) => {
    const link = el("button", show(run.task_title || run.task_id));
    link.type = "button";
    link.addEventListener("click", () => open(run.task_id));
    return [
      link,
      pick(run, "outcome"),
      pick(run.gate, "status"),
      pick(run.verdict, "verdict"),
      credits(run.credits),
    ];
  });
  frag.appendChild(table(["Task (newest first)", "Outcome", "Gate", "Verdict", "Kiro credits"], rows));
  return frag;
}

function renderRun(run) {
  const wrap = el("div", null, "run");
  wrap.appendChild(el("h2", show(run.task_title || run.task_id)));
  wrap.appendChild(el("p", "Task " + show(run.task_id) + ", outcome " + show(run.outcome)
    + (run.reason ? " (" + run.reason + ")" : "") + ", branch " + show(run.branch)
    + ", reviewer requested: " + show(run.reviewer)));

  const steps = Array.isArray(run.steps) ? run.steps : [];
  wrap.appendChild(section("Steps", steps.length
    ? table(["Step", "Round", "Harness (requested)", "Model (requested)", "Status", "Kiro credits"],
        steps.map((s) => [s.step, s.round, s.harness, s.model, s.status, credits(s.credits)]))
    : el("p", "No steps recorded.", "empty")));

  const gate = run.gate;
  if (gate) {
    const box = el("div");
    box.appendChild(el("p", "Round " + show(gate.round) + ", " + show(gate.status)
      + ", exit code " + show(gate.exit_code) + ", command " + show(gate.check_command)
      + (gate.reason ? ", reason " + gate.reason : "")));
    box.appendChild(el("pre", gate.output_tail || "(no output)"));
    wrap.appendChild(section("Gate output tail", box));
  } else {
    wrap.appendChild(section("Gate output tail", el("p", "No gate result.", "empty")));
  }

  const review = run.verdict;
  if (review) {
    const box = el("div");
    box.appendChild(el("p", "Round " + show(review.round) + ", verdict " + show(review.verdict)
      + ", harness (requested) " + show(review.harness) + ", model (requested) " + show(review.model)
      + ", requirements " + (Array.isArray(review.requirement_ids) && review.requirement_ids.length
        ? review.requirement_ids.join(", ") : "-")));
    box.appendChild(el("pre", review.findings || "(no findings text)"));
    wrap.appendChild(section("Findings", box));
  } else {
    wrap.appendChild(section("Findings", el("p", "No review recorded.", "empty")));
  }

  const approval = run.approval;
  wrap.appendChild(section("Approval", el("p", approval
    ? show(approval.decision) + " by " + show(approval.by) + " at " + show(approval.ts)
    : "No approval decision.", approval ? undefined : "empty")));
  return wrap;
}

export function mount(arg) {
  const root = findContainer(arg);
  const get = makeGetter();
  const view = el("div", null, "crosscheck");
  root.appendChild(view);
  let alive = true;

  function paint(...nodes) {
    if (!alive) return;
    view.replaceChildren(...nodes);
  }

  async function showList() {
    paint(el("h2", "Crosscheck"), el("p", "Loading..."));
    try {
      const data = await get("/api/ledger");
      const runs = Array.isArray(data && data.runs) ? data.runs : [];
      const note = data && data.skipped ? el("p", data.skipped + " ledger line(s) skipped as unreadable.") : el("span");
      paint(el("h2", "Crosscheck"), renderList(runs, showTask), note);
    } catch (err) {
      paint(el("h2", "Crosscheck"), el("p", "Could not load the ledger: " + (err && err.message ? err.message : err), "error"));
    }
  }

  async function showTask(taskId) {
    const back = el("button", "Back to tasks");
    back.type = "button";
    back.addEventListener("click", showList);
    paint(back, el("p", "Loading..."));
    try {
      const data = await get("/api/ledger/" + encodeURIComponent(taskId));
      const runs = Array.isArray(data && data.runs) ? data.runs : [];
      paint(back, ...(runs.length ? runs.map(renderRun) : [el("p", "No runs for this task.", "empty")]));
    } catch (err) {
      paint(back, el("p", "Could not load the task: " + (err && err.message ? err.message : err), "error"));
    }
  }

  showList();
  return () => {
    alive = false;
    view.remove();
  };
}
