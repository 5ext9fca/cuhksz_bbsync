let pageActive = true;
let pageEpoch = 0;

$("#themeBtn").addEventListener("click", toggleTheme);
$("#scanBtn").addEventListener("click", scanController.start);
$("#retryBtn").addEventListener("click", () =>
  $("#retryBtn").dataset.action === "scan" ? scanController.start() : load(),
);
$("#board").addEventListener("click", (event) => {
  const button = event.target.closest("button[data-action]");
  if (!button || button.disabled) return;
  const key = button.dataset.key;
  if (button.dataset.action === "done")
    toggle(key, button.dataset.done === "true");
  else if (button.dataset.action === "hide") hide(key, true);
  else if (button.dataset.action === "restore") hide(key, false);
  else if (button.dataset.action === "scan") scanController.start();
});

$("#viewNav").addEventListener("click", browseClick);
$("#browsePanel").addEventListener("click", browseClick);
$("#browsePanel").addEventListener("change", (event) => {
  if (event.target.id === "courseFilter") {
    courseFilter = event.target.value;
    showBrowse();
  }
});
refreshQueue();
setThemeIcon();
load();
setInterval(async () => {
  if (pageActive && !document.hidden && !scanController.active) await load();
}, 60000);
window.addEventListener("pagehide", () => {
  pageActive = false;
  pauseRefresh();
});
window.addEventListener("pageshow", (event) => {
  pageActive = true;
  if (event.persisted) {
    resumeRefresh();
  }
});
document.addEventListener("visibilitychange", () => {
  if (document.hidden) pauseRefresh();
  else if (pageActive) resumeRefresh();
});

function pauseRefresh() {
  ++pageEpoch;
  ++LOAD_SEQUENCE;
  ++browseVersion;
  clearTimeout(queueTimer);
  queueLoading = false;
  scanController.pause();
}
function resumeRefresh() {
  refreshQueue();
  load();
  if (view !== "tasks") showBrowse();
}
