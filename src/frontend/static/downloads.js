const transferNames = {
  waiting: "等待中",
  downloading: "下载中",
  copying: "复制中",
  done: "已下载",
  copied: "已复制",
  failed: "失败",
  interrupted: "已中断",
};
function formatBytes(bytes) {
  if (bytes < 1024) return bytes + " B";
  if (bytes < 1048576) return (bytes / 1024).toFixed(1) + " KiB";
  return (bytes / 1048576).toFixed(1) + " MiB";
}
let queueTimer,
  queueLoading = false;
async function refreshQueue() {
  clearTimeout(queueTimer);
  if (!pageActive || document.hidden || queueLoading) return;
  const sequence = ++queueSequence;
  queueLoading = true;
  let delay = 5000;
  try {
    const { items } = await request("/api/downloads", { cache: "no-store" });
    if (sequence !== queueSequence) return;
    const rows = items.map((item) => {
      let detail = transferNames[item.state] || "";
      if (["downloading", "copying", "waiting"].includes(item.state))
        delay = 1000;
      if (item.state === "downloading") {
        detail += " · " + formatBytes(item.written);
        if (item.total > 0)
          detail +=
            " / " +
            formatBytes(item.total) +
            " (" +
            Math.floor((100 * item.written) / item.total) +
            "%)";
      }
      if (item.error) detail += " · " + item.error;
      return `<div class="transfer"><strong>${esc(item.filename)}</strong><small>${esc(item.course)}</small><span>${esc(detail)}</span></div>`;
    });
    $("#downloadRows").innerHTML = rows.join("") || "暂无下载记录";
    $("#downloadError").textContent = "";
  } catch {
    if (sequence !== queueSequence) return;
    $("#downloadError").textContent = "下载队列刷新失败，稍后自动重试。";
  } finally {
    if (sequence !== queueSequence) return;
    queueLoading = false;
    if (pageActive && !document.hidden)
      queueTimer = setTimeout(refreshQueue, delay);
  }
}

let queueSequence = 0;
const downloadView = {
  pause() {
    ++queueSequence;
    clearTimeout(queueTimer);
    queueLoading = false;
  },
};
