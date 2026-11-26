let pageActive = true;

$("#themeBtn").addEventListener("click", toggleTheme);
$("#scanBtn").addEventListener("click", doScan);
$("#retryBtn").addEventListener("click", () =>
  $("#retryBtn").dataset.action === "scan" ? doScan() : load(),
);
$("#board").addEventListener("click", (event) => {
  const button = event.target.closest("button[data-action]");
  if (!button || button.disabled) return;
  const key = button.dataset.key;
  if (button.dataset.action === "done")
    toggle(key, button.dataset.done === "true");
  else if (button.dataset.action === "hide") hide(key, true);
  else if (button.dataset.action === "restore") hide(key, false);
  else if (button.dataset.action === "scan") doScan();
});

$("#viewNav").addEventListener("click", browseClick);
$("#browsePanel").addEventListener("click", browseClick);
$("#browsePanel").addEventListener("change", event => {
  if (event.target.id === "courseFilter") { courseFilter=event.target.value; showBrowse(); }
});
refreshQueue();
setThemeIcon();
load();
setInterval(async () => {
  if (pageActive && !document.hidden) await load();
}, 60000);
window.addEventListener("pagehide", () => {
  clearTimeout(queueTimer);
  pageActive = false;
  stopScanPolling();
  setScanBusy(false);
});
window.addEventListener("pageshow", (event) => {
  pageActive = true;
  if (event.persisted) {
    refreshQueue();
    load();
  }
});
document.addEventListener("visibilitychange", () => {
  refreshQueue();
  if (document.hidden) stopScanPolling();
  else if (pageActive) load();
});
