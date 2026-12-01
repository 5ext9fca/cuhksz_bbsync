let serverStatus = { state: "idle" };
let report = null;
let holdTasks = false,
  releaseTasks;
let poll,
  requests = [];
const tasks = {
  tasks: [
    {
      entity_key: "col:c:hw",
      name: "Original",
      course_id: "c",
      course: "CS",
      due_utc: "2099-01-01T00:00:00Z",
      done: false,
    },
  ],
  pending: [],
  hidden: [],
  last_scan: "2026-01-01T00:00:00Z",
  summary: "",
};
const timer = window.setTimeout.bind(window);
window.setTimeout = (fn, ms, ...args) => {
  if (ms === 3000) {
    poll = fn;
    return -1;
  }
  return timer(fn, ms, ...args);
};
window.fetch = async (url, options = {}) => {
  requests.push([url, options.method || "GET"]);
  let payload;
  if (url === "/api/tasks") {
    payload = structuredClone(tasks);
    if (holdTasks) {
      holdTasks = false;
      await new Promise((resolve) => {
        releaseTasks = resolve;
      });
    }
  } else if (url === "/api/scan" && options.method === "POST") {
    serverStatus = { state: "running", id: "one", message: "running" };
    payload = { ok: true, scan: serverStatus };
  } else if (url === "/api/scan") payload = serverStatus;
  else if (url === "/api/runs/latest") payload = report;
  else if (url === "/api/done") return new Response("{}", { status: 404 });
  else payload = { items: [], synced: true };
  return new Response(JSON.stringify(payload));
};

// Exercise the loaded application.
(async () => {
  const output = document.createElement("output");
  output.id = "result";
  document.body.append(output);
  function check(condition, msg) {
    if (!condition) throw Error(msg);
  }
  try {
    await load();
    holdTasks = true;
    const late = load();
    await scanController.start();
    releaseTasks();
    await late;
    check(scanController.active, "late idle response replaced active job");
    document.querySelector('[data-value="courses"]').click();
    requests = [];
    await poll();
    check(
      requests.length === 1 && requests[0][0] === "/api/scan",
      "poll read unrelated views",
    );
    const realNow = Date.now;
    Date.now = () => realNow() + 17 * 60000;
    await poll();
    check(
      !scanController.active && document.body.textContent.includes("16 分钟"),
      "missing timeout",
    );
    Date.now = realNow;
    serverStatus = { state: "succeeded", id: "one" };
    report = {
      kind: "scan",
      state: "ok",
      started_at: tasks.last_scan,
      message: "Latest scan completed",
    };
    await load();
    check(
      document
        .querySelector("#onlineDimensions")
        .textContent.includes(report.message),
      "stale report",
    );
    document.querySelector('[data-value="tasks"]').click();
    await toggle("col:c:hw", true);
    check(
      !taskState.tasks[0].done &&
        document.querySelector("#toast").textContent.includes("重试"),
      "failed write",
    );
    output.textContent = "passed";
  } catch (error) {
    output.textContent = error.stack;
  }
})();
