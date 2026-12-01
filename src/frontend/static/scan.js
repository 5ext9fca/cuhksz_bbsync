const scanController = (() => {
  let scanActive = false;

  let scanTimer = null;
  let watchedScanId = null;
  let scanWaitStarted = null;
  let expiredScanId = null;
  let changedScanStatus = null;
  let scanNotice = "";
  let scanNoticeKind = "warning";
  let scanNoticeAction = "load";
  let scanPollInFlight = false;
  let scanRequestPending = false;

  const SCAN_WAIT_LIMIT = 16 * 60000;

  function setScanBusy(busy) {
    scanActive = busy;
    const b = $("#scanBtn");
    b.disabled = busy;
    b.classList.toggle("spin", busy);
    b.setAttribute("aria-busy", String(busy));
    $("#scanTxt").textContent = busy ? "扫描中" : "扫描更新";
    for (const button of document.querySelectorAll('[data-action="scan"]')) {
      button.disabled = busy;
      button.innerHTML = `${icon("refresh")}${busy ? "扫描中" : "扫描课程"}`;
      button.setAttribute("aria-busy", String(busy));
    }
  }
  function validScanStatus(scan) {
    return (
      scan &&
      ["idle", "running", "succeeded", "partial", "failed"].includes(
        scan.state,
      ) &&
      (scan.state === "idle" ||
        scan.state === "failed" ||
        (typeof scan.id === "string" && scan.id.length > 0))
    );
  }
  function stopScanPolling() {
    clearTimeout(scanTimer);
    scanTimer = null;
  }
  function scanWaitExpired() {
    if (
      scanWaitStarted === null ||
      Date.now() - scanWaitStarted < SCAN_WAIT_LIMIT
    )
      return false;
    expiredScanId = watchedScanId;
    stopScanPolling();
    setScanBusy(false);
    scanNotice =
      "等待扫描结果已超过 16 分钟，暂时无法确认是否完成。清单会定期重新连接，也可点击重新连接查看。";
    scanNoticeKind = "warning";
    scanNoticeAction = "load";
    notice(scanNotice, scanNoticeKind);
    return true;
  }
  function scheduleScanPoll() {
    if (
      !scanActive ||
      scanTimer !== null ||
      scanPollInFlight ||
      !pageActive ||
      document.hidden
    )
      return;
    scanTimer = setTimeout(async () => {
      scanTimer = null;
      if (!scanActive || !pageActive || document.hidden || scanWaitExpired())
        return;
      scanPollInFlight = true;
      const seq = taskView.invalidate();
      const epoch = pageEpoch;
      try {
        const scan = await request("/api/scan", { cache: "no-store" });
        if (!taskView.current(seq) || epoch !== pageEpoch) return;
        taskView.observeScan(scan);
        syncScanStatus(scan);
        if (scan?.state !== "running") await load();
        else if (scanNotice)
          notice(scanNotice, scanNoticeKind, false, scanNoticeAction);
      } catch (_) {
        if (taskView.current(seq) && epoch === pageEpoch)
          notice("连接暂时中断，当前显示上次读取的清单。");
      } finally {
        scanPollInFlight = false;
        scheduleScanPoll();
      }
    }, 3000);
  }
  function syncScanStatus(scan) {
    scanNoticeAction = "load";
    if (!validScanStatus(scan)) {
      stopScanPolling();
      setScanBusy(false);
      scanNotice =
        "当前看板服务未提供扫描状态。请重启本机 bbsync 看板，再查看或发起扫描。";
      scanNoticeKind = "warning";
      return;
    }
    const statusKey = `${scan.state}:${scan.id ?? ""}`;
    // Adopt the latest running operation; a different terminal record cannot
    // establish how the previously watched operation ended.
    if (
      watchedScanId &&
      scan.id !== watchedScanId &&
      scan.state !== "running"
    ) {
      stopScanPolling();
      setScanBusy(false);
      watchedScanId = null;
      scanWaitStarted = null;
      expiredScanId = null;
      changedScanStatus = statusKey;
      scanNotice = "扫描记录已变化，之前结果无法确认；当前显示最新清单。";
      scanNoticeKind = "warning";
      return;
    }
    if (scan.state === "running") {
      if (scan.id === expiredScanId) return;
      changedScanStatus = null;
      if (watchedScanId !== scan.id || scanWaitStarted === null) {
        watchedScanId = scan.id;
        scanWaitStarted = Date.now();
      }
      if (!pageActive) return;
      setScanBusy(true);
      scanNotice = `${scan.message || "正在扫描课程。"} 清单会自动更新，下方保留上次读取的记录。`;
      scanNoticeKind = "warning";
      if (!scanWaitExpired()) scheduleScanPoll();
      return;
    }
    const completedRequest = watchedScanId && scan.id === watchedScanId;
    stopScanPolling();
    setScanBusy(false);
    watchedScanId = null;
    scanWaitStarted = null;
    expiredScanId = null;
    if (changedScanStatus === statusKey) return;
    changedScanStatus = null;
    scanNotice =
      scan.state === "failed"
        ? scan.message || "扫描未能完成，请检查登录状态后重试。"
        : scan.state === "partial"
          ? scan.message || "扫描部分完成，仍有课程无法读取，请稍后重试。"
          : "";
    scanNoticeKind = scan.state === "failed" ? "error" : "warning";
    if (scan.state === "failed" || scan.state === "partial")
      scanNoticeAction = "scan";
    if (completedRequest && scan.state === "succeeded")
      toast(scan.message || "扫描已完成，清单已更新。");
  }
  async function doScan() {
    if (scanActive) return;
    if (taskView.snapshot && !validScanStatus(taskView.snapshot.scan)) {
      syncScanStatus(taskView.snapshot.scan);
      notice(scanNotice, scanNoticeKind);
      return;
    }
    const epoch = pageEpoch;
    taskView.invalidate();
    setScanBusy(true);
    scanRequestPending = true;
    if (scanNotice) notice(scanNotice, scanNoticeKind, false, scanNoticeAction);
    try {
      const result = await request("/api/scan", { method: "POST" });
      if (epoch !== pageEpoch) return;
      taskView.invalidate();
      watchedScanId = null;
      scanWaitStarted = null;
      expiredScanId = null;
      syncScanStatus(result.scan);
    } catch (error) {
      if (epoch !== pageEpoch) return;
      taskView.invalidate();
      stopScanPolling();
      setScanBusy(false);
      if (validScanStatus(error.responseData?.scan))
        syncScanStatus(error.responseData.scan);
      else {
        scanNotice =
          "暂时无法确认扫描请求，请稍后重新连接查看；当前清单未作更改。";
        scanNoticeKind = "error";
        scanNoticeAction = "load";
      }
    } finally {
      if (epoch !== pageEpoch) return;
      scanRequestPending = false;
      if (scanNotice)
        notice(scanNotice, scanNoticeKind, !scanActive, scanNoticeAction);
    }
  }

  return {
    start: doScan,
    observe(scan) {
      if (!scanRequestPending) syncScanStatus(scan);
    },
    get active() {
      return scanActive;
    },
    renderNotice() {
      if (scanNotice)
        notice(scanNotice, scanNoticeKind, !scanActive, scanNoticeAction);
      return Boolean(scanNotice);
    },
    pause() {
      scanRequestPending = false;
      stopScanPolling();
      setScanBusy(false);
    },
    setBusy: setScanBusy,
  };
})();
