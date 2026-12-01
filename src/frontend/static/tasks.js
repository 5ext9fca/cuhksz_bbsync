let taskState = null;

let loadSequence = 0;
let loadError = false;

const saving = new Set();
const openGroups = new Set();

function jumpUrl(t) {
  const cid = t.course_id || String(t.entity_key || "").split(":")[1] || "";
  const c = encodeURIComponent(cid);
  return t.content_id
    ? `${BBHOST}/webapps/assignment/uploadAssignment?content_id=${encodeURIComponent(t.content_id)}&course_id=${c}&mode=view`
    : `${BBHOST}/webapps/gradebook/do/student/viewGrades?course_id=${c}`;
}
function rowMain(t) {
  const due = parseUTC(t.due_utc);
  return `<div class="main"><a class="name" data-focus="link:${esc(t.entity_key)}" href="${esc(jumpUrl(t))}" target="_blank" rel="noopener noreferrer" title="在 Blackboard 查看：${esc(t.name)}">${esc(t.name)}</a><div class="meta"><span class="chip" title="${esc(t.course || t.course_id)}">${esc(courseShort(t.course || t.course_id))}</span><span class="meta-note mobile-date">${esc(fmt(due))}</span></div></div>`;
}
function rowDate(t) {
  const due = parseUTC(t.due_utc);
  if (!due)
    return '<div class="due">时间待定<small>未设置截止日期</small></div>';
  const parts = fmt(due).split(" ");
  return `<div class="due">${esc(parts[0])}<small>${esc(parts.slice(1).join(" "))} 截止</small></div>`;
}
function hideButton(t) {
  return `<button class="del" type="button" data-action="hide" data-key="${esc(t.entity_key)}" data-focus="hide:${esc(t.entity_key)}" title="隐藏此任务，可在已隐藏中恢复" aria-label="隐藏 ${esc(t.name)}" ${saving.has(t.entity_key) ? "disabled" : ""}>${icon("trash")}</button>`;
}
function taskRow(t, i) {
  const due = parseUTC(t.due_utc);
  const status = t.done ? "已完成" : deadlineStatus(due, Date.now());
  return `<article class="task ${t.done ? "done" : classify(due, Date.now())} ${saving.has(t.entity_key) ? "is-saving" : ""}"><button class="check" type="button" role="checkbox" aria-checked="${!!t.done}" aria-label="${t.done ? "标记未完成" : "标记完成"}：${esc(t.name)}" data-action="done" data-key="${esc(t.entity_key)}" data-done="${!t.done}" data-focus="done:${esc(t.entity_key)}" ${saving.has(t.entity_key) ? "disabled" : ""}><span class="check-shape">${icon("check")}</span></button>${rowMain(t)}${rowDate(t)}<span class="status">${esc(status)}</span>${hideButton(t)}</article>`;
}
function pendingRow(t, i) {
  const waited = Number.isFinite(t.waited_days)
    ? `${t.waited_days}天待批改`
    : "等待批改";
  return `<article class="task pending ${saving.has(t.entity_key) ? "is-saving" : ""}"><span class="row-symbol">${icon("clock")}</span>${rowMain(t)}${rowDate(t)}<span class="status" title="${t.waited_days >= 14 ? "已等待较久，可向老师确认批改进度" : "已提交，等待老师批改"}">${esc(waited)}${t.waited_days >= 14 ? "<small>可向老师确认</small>" : ""}</span>${hideButton(t)}</article>`;
}
function hiddenRow(t, i) {
  return `<article class="task hidden-task ${saving.has(t.entity_key) ? "is-saving" : ""}"><span class="row-symbol">${icon("trash")}</span>${rowMain(t)}${rowDate(t)}<button class="restore" type="button" data-action="restore" data-key="${esc(t.entity_key)}" data-focus="restore:${esc(t.entity_key)}" aria-label="恢复 ${esc(t.name)}" ${saving.has(t.entity_key) ? "disabled" : ""}>${icon("restore")}恢复</button></article>`;
}
function group(id, label, items, row) {
  if (!items.length) return "";
  return `<details class="disclosure" id="${id}" ${openGroups.has(id) ? "open" : ""}><summary>${icon("chevron")}<span>${label}</span><span class="count">${count(items.length)}</span></summary><div class="list">${items.map(row).join("")}</div></details>`;
}
function notice(message, kind = "error", retry = true, action = "load") {
  const box = $("#notice");
  box.className = `notice ${kind}`;
  box.hidden = !message;
  $("#noticeText").textContent = message;
  $("#retryBtn").hidden = !retry;
  $("#retryBtn").dataset.action = action;
  $("#retryBtn").textContent = action === "scan" ? "重新扫描" : "重新连接";
}
function restoreFocus(focusKey) {
  const target = Array.from(document.querySelectorAll("[data-focus]")).find(
    (el) => el.getAttribute("data-focus") === focusKey,
  );
  if (target && !target.disabled) {
    const parent = target.closest("details");
    if (parent) {
      parent.open = true;
      openGroups.add(parent.id);
    }
    target.focus({ preventScroll: true });
  } else if (!target) $("#boardHeading")?.focus({ preventScroll: true });
}
function render() {
  if (!taskState) return;
  for (const d of document.querySelectorAll("details.disclosure")) {
    if (d.open) openGroups.add(d.id);
    else openGroups.delete(d.id);
  }
  const active = document.activeElement;
  const focusKey = active?.getAttribute?.("data-focus");
  const focusSummary =
    active?.tagName === "SUMMARY" ? active.parentElement?.id : null;
  const now = Date.now(),
    tasks = taskState.tasks.slice();
  const dateOrder = (t) => parseUTC(t.due_utc)?.getTime() ?? Infinity;
  const todo = tasks
    .filter((t) => !t.done)
    .sort((a, b) => dateOrder(a) - dateOrder(b));
  const done = tasks
    .filter((t) => t.done)
    .sort((a, b) => dateOrder(b) - dateOrder(a));
  const pend = taskState.pending || [],
    hidden = taskState.hidden || [];
  $("#metrics").innerHTML = [
    ["待完成", todo.length],
    ["待批改", pend.length],
    ["已完成", done.length],
  ]
    .map(
      ([name, n]) =>
        `<div class="metric"><dt>${name}</dt><dd>${count(n)}</dd></div>`,
    )
    .join("");
  const next =
    todo.find((t) => dateOrder(t) >= now && dateOrder(t) !== Infinity) ||
    todo[0];
  const focus = $("#deadline");
  focus.hidden = !next;
  if (next) {
    const due = parseUTC(next.due_utc);
    const label = due && due < now ? "优先关注" : "下一项截止";
    focus.setAttribute("aria-label", label);
    focus.innerHTML = `<span class="deadline-symbol">${icon("calendar")}</span><div><p class="deadline-label">${label}</p><div class="deadline-name"><span>${esc(courseShort(next.course || next.course_id))}</span>${esc(next.name)}</div></div><div class="deadline-time">${esc(deadlineStatus(due, now))}<small>${esc(fmt(due))}</small></div>`;
  }
  const last = parseUTC(taskState.last_scan);
  const stale = last && now - last > 12 * 3600000;
  let html = `<div class="section-heading"><h2 id="boardHeading" tabindex="-1">待完成<span class="count">${count(todo.length)}</span></h2><span class="sort-label">按截止时间排序</span></div>`;
  if (todo.length)
    html += `<div class="list">${todo.map(taskRow).join("")}</div>`;
  else if (!taskState.last_scan)
    html += `<div class="empty"><span class="empty-symbol">${icon("calendar")}</span><h3>从第一次同步开始</h3><p>扫描 Blackboard，将课程与作业整理到这里。</p><button class="scan" type="button" data-action="scan" ${scanController.active ? "disabled" : ""}>${icon("refresh")}${scanController.active ? "扫描中" : "扫描课程"}</button></div>`;
  else
    html += `<div class="empty"><span class="empty-symbol">${icon("check")}</span><h3>暂时没有待完成的作业</h3><p>${stale ? "当前缓存中没有待完成的作业，请扫描确认最新情况。" : pend.length ? "已提交的作业，可以在下方查看批改进度。" : "清单已整理好，留一点时间给自己。"}</p></div>`;
  html += `<div class="groups">${group("pw", "已提交 · 待批改", pend, pendingRow)}${group("dw", "已完成", done, taskRow)}${group("hw", "已隐藏", hidden, hiddenRow)}</div>`;
  $("#board").innerHTML = html;
  $("#board").setAttribute("aria-busy", "false");
  $("#lastScan").textContent = last
    ? `上次扫描 · ${elapsedSince(last, now)}`
    : "尚未扫描";
  $("#demoLabel").hidden = !taskState.demo;
  if (!loadError && !scanController.renderNotice()) {
    if (stale)
      notice(
        "清单超过 12 小时未更新；当前记录可能不完整，建议扫描一次。",
        "warning",
        false,
      );
    else notice("");
  }
  if (focusKey) restoreFocus(focusKey);
  else if (focusSummary) {
    document
      .getElementById(focusSummary)
      ?.querySelector("summary")
      ?.focus({ preventScroll: true });
  }
}

async function load() {
  const seq = ++loadSequence;
  try {
    const [data, scan, report] = await Promise.all(
      ["/api/tasks", "/api/scan", "/api/runs/latest"].map((url) =>
        request(url, { cache: "no-store" }),
      ),
    );
    if (
      !data ||
      !["tasks", "pending", "hidden"].every(
        (group) =>
          Array.isArray(data[group]) &&
          data[group].every(
            (row) =>
              row &&
              typeof row === "object" &&
              !Array.isArray(row) &&
              typeof row.entity_key === "string" &&
              row.entity_key.length > 0 &&
              typeof row.name === "string",
          ),
      )
    )
      throw new Error("清单暂不可用");
    if (seq !== loadSequence) return false;
    const previousScan = taskState?.last_scan;
    taskState = { ...data, scan };
    renderOnlineReport(report);
    if (previousScan !== data.last_scan) browseView.refresh();
    loadError = false;
    scanController.observe(scan);
    render();
    return true;
  } catch (_) {
    if (seq !== loadSequence) return false;
    loadError = true;
    notice(
      taskState
        ? "连接暂时中断，当前显示上次读取的清单。"
        : "暂时无法连接看板，请确认本机 bbsync 看板仍在运行。",
    );
    if (!taskState) {
      $("#board").setAttribute("aria-busy", "false");
      $("#board").innerHTML =
        `<div class="empty"><span class="empty-symbol">${icon("restore")}</span><h3>清单暂时无法载入</h3><p>重新连接后，你的课程任务会出现在这里。</p></div>`;
      $("#lastScan").textContent = "连接暂不可用";
    }
    return false;
  }
}
async function mutate(path, key, payload, message) {
  if (!taskState || saving.has(key)) return;
  const active = document.activeElement;
  const focusKey =
    active?.getAttribute?.("data-key") === key
      ? active.getAttribute("data-focus")
      : null;
  saving.add(key);
  render();
  try {
    await request(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ entity_key: key, ...payload }),
    });
    if (await load()) toast(message);
    else toast("操作已保存，清单暂时无法刷新，请重新连接。");
  } catch (_) {
    toast("操作未能确认，请重试。清单未作更改。");
  } finally {
    saving.delete(key);
    const activeNow = document.activeElement;
    const shouldRestore =
      focusKey &&
      (!activeNow ||
        activeNow === document.body ||
        activeNow.getAttribute?.("data-focus") === focusKey);
    render();
    if (shouldRestore) {
      const destination = taskState.hidden.some((t) => t.entity_key === key)
        ? `restore:${key}`
        : taskState.pending.some((t) => t.entity_key === key)
          ? `link:${key}`
          : focusKey.startsWith("restore:")
            ? `link:${key}`
            : focusKey;
      restoreFocus(destination);
    }
  }
}
async function toggle(key, done) {
  await mutate(
    "/api/done",
    key,
    { done },
    done ? "已标记完成，可在“已完成”中撤销。" : "已恢复为待完成。",
  );
}
async function hide(key, h) {
  await mutate(
    "/api/hide",
    key,
    { hidden: h },
    h ? "已隐藏，可在“已隐藏”中恢复。" : "已恢复到任务清单。",
  );
}

function renderOnlineReport(report) {
  const summary = $("#onlineSummary");
  if (!summary) return;
  const states = {
    running: "进行中",
    failed: "失败",
    ok: "成功",
    success: "成功",
    partial: "部分完成",
    interrupted: "已中断",
  };
  const labels = {
    columns: "作业与成绩",
    announcements: "公告",
    contents: "课件目录",
  };
  const time = (value) => (value ? fmt(parseUTC(value)) : "暂无记录");
  const details = [],
    issues = [];
  summary.textContent = report
    ? `最近${{ daemon: "定时同步", sync: "同步", scan: "扫描", pull: "附件下载" }[report.kind] || "同步"} · ${states[report.state] || report.state} · ${time(report.started_at)}${report.finished_at ? " → " + time(report.finished_at) : ""}`
    : "暂无同步记录";
  for (const item of report?.dimensions || []) {
    const title = `${item.course} · ${labels[item.dimension] || item.dimension}`;
    details.push(`${title} · 数据更新于 ${time(item.updated)}`);
    if (item.error)
      issues.push(`${title}读取失败，上次成功：${time(item.updated)}`);
  }
  for (const item of report?.downloads || []) {
    if (item.failed)
      issues.push(
        `${item.course_code} · 附件整理失败，上次成功：${time(item.last_success)}`,
      );
  }
  if (report?.message) {
    if (report.state === "failed") issues.push(report.message);
    else details.push(report.message);
  }
  $("#onlineDimensions").textContent = details.join("\n");
  $("#onlineIssues").textContent = issues.join("\n");
}

let taskTimer;
const taskView = {
  invalidate() {
    return ++loadSequence;
  },
  current(sequence) {
    return sequence === loadSequence;
  },
  observeScan(scan) {
    if (taskState) taskState = { ...taskState, scan };
  },
  get snapshot() {
    return taskState;
  },
  startTimer() {
    clearInterval(taskTimer);
    taskTimer = setInterval(async () => {
      if (pageActive && !document.hidden && !scanController.active)
        await load();
    }, 60000);
  },
  pause() {
    clearInterval(taskTimer);
    this.invalidate();
  },
};
