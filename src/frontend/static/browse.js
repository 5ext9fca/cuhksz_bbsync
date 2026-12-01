const views = {
  tasks: "课程任务",
  courses: "课程",
  announcements: "公告",
  schedule: "日程",
};
let view = "tasks",
  courseFilter = "",
  directory = [],
  openCourse = "",
  browseVersion = 0;
const beijingDay = (date) =>
  new Date(date.getTime() + 8 * 3600000).toISOString().slice(0, 10);
let day = beijingDay(new Date());
const control = (action, value, label, extra = "") =>
  `<button type="button" data-browse="${action}" data-value="${esc(value)}" ${extra}>${esc(label)}</button>`;
function contentType(handler) {
  const type = (handler || "")
    .split("/")
    .at(-1)
    .replace(/^x-bb-/, "");
  return (
    {
      document: "文档",
      file: "文件",
      assignment: "作业",
      externallink: "链接",
      test: "测验",
    }[type] || type
  );
}
function monthGrid(items) {
  const month = day.slice(0, 7);
  const start = new Date(month + "-01T00:00:00Z");
  const end = new Date(
    Date.UTC(start.getUTCFullYear(), start.getUTCMonth() + 1, 0),
  );
  const days = new Map();
  for (const item of items) {
    const key = beijingDay(new Date(item.due));
    if (!days.has(key)) days.set(key, []);
    days.get(key).push(item);
  }
  let cells = Array.from("一二三四五六日", (x) => `<small>${x}</small>`).join(
    "",
  );
  cells += "<span></span>".repeat((start.getUTCDay() + 6) % 7);
  for (let d = 1; d <= end.getUTCDate(); d++) {
    const key = month + "-" + count(d);
    const n = days.get(key)?.length;
    cells += control(
      "day",
      key,
      n ? d + " · " + n + "项" : d,
      `aria-pressed="${key === day}"`,
    );
  }
  const rows = (days.get(day) || []).map(
    (item) =>
      `<p><strong>${esc(item.name)}</strong> · ${esc(item.course)} · ${esc(fmt(parseUTC(item.due)))}${item.done ? " · 已完成" : ""}</p>`,
  );
  return `<div class="browse-tools">${control("month", -1, "上月")}<strong>${month}</strong>${control("month", 1, "下月")}${control("today", "", "今天")}</div>
    <div class="month-grid">${cells}</div><h3>${day}</h3>${rows.join("") || "当天没有截止项目"}`;
}
let lastBrowseResult;
async function showBrowse() {
  const version = ++browseVersion;
  const panel = $("#browsePanel");
  const current = view;
  document.title = "bbsync · " + views[current];
  $("#taskView").hidden = current !== "tasks";
  panel.hidden = current === "tasks";
  for (const button of document.querySelectorAll("#viewNav button"))
    button.setAttribute(
      "aria-pressed",
      String(button.dataset.value === current),
    );
  if (panel.hidden) return;
  const selection = JSON.stringify([
    current,
    openCourse,
    directory,
    courseFilter,
    day,
  ]);
  try {
    const roster = await request("/api/courses");
    if (version !== browseVersion) return;
    const courses = roster.items;
    if (!courses.some((c) => c.id === openCourse)) {
      openCourse = "";
      directory = [];
    }
    if (!courses.some((c) => c.id === courseFilter)) courseFilter = "";
    let html = `<h1>${views[current]}</h1>`;
    const empty = roster.synced ? "暂无记录" : "扫描更新后可查看完整数据";
    if (current === "courses" && !openCourse) {
      html +=
        courses
          .map((c) =>
            control(
              "course",
              c.id,
              c.name === c.code ? c.name : c.name + " · " + c.code,
              'class="course-row"',
            ),
          )
          .join("") || empty;
    } else {
      const contents = current === "courses";
      const params = new URLSearchParams({
        course: contents ? openCourse : courseFilter,
        parent: directory.at(-1)?.id || "",
        month: day.slice(0, 7),
      });
      const { items } = await request(
        "/api/" + (contents ? "contents" : current) + "?" + params,
      );
      if (version !== browseVersion) return;
      if (contents) {
        const course = courses.find((c) => c.id === openCourse);
        html +=
          '<div class="browse-tools">' +
          control("root", "", "全部课程") +
          control("up", 0, course.name || course.code) +
          directory.map((node, i) => control("up", i + 1, node.name)).join("") +
          "</div>";
        html +=
          items
            .map((i) =>
              i.folder
                ? control("folder", i.id, i.title, 'class="course-row"')
                : `<p class="browse-row"><strong>${esc(i.title)}</strong> · ${esc(contentType(i.handler) || "内容")}</p>`,
            )
            .join("") || empty;
      } else {
        html +=
          '<label>课程 <select id="courseFilter"><option value="">全部课程</option>' +
          courses
            .map(
              (c) =>
                `<option value="${esc(c.id)}" ${c.id === courseFilter ? "selected" : ""}>${esc(c.name || c.code)}</option>`,
            )
            .join("") +
          "</select></label>";
        if (current === "schedule")
          html +=
            (!roster.synced && !items.length ? empty : "") + monthGrid(items);
        else
          html +=
            items
              .map(
                (i) =>
                  `<details class="browse-row"><summary><strong>${esc(i.title)}</strong> · ${esc(i.course)} · ${esc(i.created ? fmt(parseUTC(i.created)) : "")}</summary><p class="announcement-body">${esc(i.body)}</p></details>`,
              )
              .join("") || empty;
      }
    }
    lastBrowseResult = { selection, html };
    panel.innerHTML = html;
  } catch {
    if (version === browseVersion)
      panel.innerHTML =
        (lastBrowseResult?.selection === selection
          ? lastBrowseResult.html
          : "") +
        "读取失败。" +
        control("retry", "", "重试");
  }
}
function browseClick(event) {
  const b = event.target.closest("[data-browse]");
  if (!b) return;
  const value = b.dataset.value;
  switch (b.dataset.browse) {
    case "view":
      view = value;
      break;
    case "course":
      openCourse = value;
      directory = [];
      break;
    case "root":
      openCourse = "";
      directory = [];
      break;
    case "up":
      directory = directory.slice(0, Number(value));
      break;
    case "folder":
      directory.push({ id: value, name: b.textContent });
      break;
    case "day":
      day = value;
      break;
    case "today":
      day = beijingDay(new Date());
      break;
    case "month": {
      const date = new Date(day.slice(0, 7) + "-01T00:00:00Z");
      date.setUTCMonth(date.getUTCMonth() + Number(value));
      day = date.toISOString().slice(0, 10);
      break;
    }
  }
  $("#browsePanel").textContent = "正在读取…";
  showBrowse();
}

const browseView = {
  pause() {
    ++browseVersion;
  },
  refresh() {
    if (view !== "tasks") return showBrowse();
  },
  filter(value) {
    courseFilter = value;
    return showBrowse();
  },
};
