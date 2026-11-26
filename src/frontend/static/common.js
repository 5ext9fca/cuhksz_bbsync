const $ = (s) => document.querySelector(s);
const esc = (s) =>
  String(s ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;",
      })[c],
  );
const icon = (name) =>
  `<svg class="icon" aria-hidden="true"><use href="#i-${name}"/></svg>`;
const count = (n) => String(n).padStart(2, "0");

function parseUTC(s) {
  if (!s) return null;
  const d = new Date(s);
  return Number.isNaN(d.getTime()) ? null : d;
}
function fmt(due) {
  if (!due || Number.isNaN(due.getTime())) return "未设置截止时间";
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  })
    .format(due)
    .replace(/\//g, "/");
}
function courseShort(c) {
  const s = String(c || "");
  const m = s.match(/^[A-Z]{2,5}\d{3,4}[A-Z]?/);
  return m ? m[0] : s.split(":")[0] || "未分类课程";
}
function classify(due, now) {
  if (!due) return "calm";
  const h = (due - now) / 3600000;
  return h < 0 ? "ov" : h <= 24 ? "ur" : h <= 72 ? "soon" : "calm";
}
function rel(due, now) {
  if (!due) return { n: "时间待定", u: "" };
  const hours = (due - now) / 3600000;
  const h = Math.abs(hours);
  let n =
    h < 1
      ? `${Math.max(1, Math.ceil(h * 60))}分钟`
      : h < 48
        ? `${Math.ceil(h)}小时`
        : `${Math.ceil(h / 24)}天`;
  return { n, u: hours < 0 ? "已逾期" : "后截止" };
}
function deadlineStatus(due, now) {
  if (!due) return "时间待定";
  const r = rel(due, now);
  return due < now ? `逾期 ${r.n}` : `${r.n}后截止`;
}
function elapsedSince(date, now) {
  const seconds = Math.max(0, (now - date) / 1000);
  if (seconds < 60) return "刚刚";
  if (seconds < 3600) return `${Math.floor(seconds / 60)}分钟前`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}小时前`;
  return `${Math.floor(seconds / 86400)}天前`;
}

function themeNow() {
  return document.documentElement.getAttribute("data-theme") || "light";
}
function setThemeIcon() {
  const b = $("#themeBtn");
  b.innerHTML = icon(themeNow() === "dark" ? "sun" : "moon");
  const label =
    themeNow() === "dark" ? "切换到日间主题" : "切换到夜间主题";
  b.setAttribute("aria-label", label);
  b.title = label;
}
function toggleTheme() {
  const t = themeNow() === "dark" ? "light" : "dark";
  try {
    localStorage.setItem("bbsync-theme", t);
  } catch (_) {}
  document.documentElement.setAttribute("data-theme", t);
  setThemeIcon();
}
const BBHOST = "https://bb.cuhk.edu.cn";

async function request(url, options = {}) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 12000);
  try {
    const response = await fetch(url, {
      ...options,
      signal: controller.signal,
    });
    if (!response.ok) throw new Error("请求未能完成");
    const data = await response.json();
    if (options.method === "POST" && data.ok !== true) {
      const error = new Error("操作未能保存");
      error.responseData = data;
      throw error;
    }
    return data;
  } finally {
    clearTimeout(timeout);
  }
}

function toast(message) {
  const t = $("#toast");
  t.textContent = message;
  t.className = "toast show";
  clearTimeout(t._timer);
  t._timer = setTimeout(() => {
    t.className = "toast";
  }, 4200);
}
