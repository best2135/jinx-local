(function () {
  "use strict";

  var statusIcon = document.getElementById("status-icon");
  var statusLabel = document.getElementById("status-label");
  var statusDetail = document.getElementById("status-detail");
  var retry = document.getElementById("retry");
  var logs = document.getElementById("logs");
  var logOutput = document.getElementById("log-output");
  var tauri = window.__TAURI__;

  function invoke(command) {
    if (!tauri || !tauri.core || !tauri.core.invoke) {
      return Promise.reject(new Error("Jinx desktop bridge is unavailable"));
    }
    return tauri.core.invoke(command);
  }

  function setVisible(element, visible) {
    element.classList.toggle("hidden", !visible);
  }

  function render(status) {
    var phase = status && status.phase ? status.phase : "starting";
    var error = status && status.error ? status.error : "";
    var tail = status && Array.isArray(status.logTail) ? status.logTail : [];

    statusIcon.classList.remove("ready", "error");
    if (phase === "ready") {
      statusIcon.classList.add("ready");
      statusIcon.textContent = "✓";
      statusLabel.textContent = "Local AI ready";
      statusDetail.textContent = "Your managed runtime is listening on this machine.";
      setVisible(retry, false);
    } else if (phase === "error") {
      statusIcon.classList.add("error");
      statusIcon.textContent = "!";
      statusLabel.textContent = "Jinx needs attention";
      statusDetail.textContent = error || "The managed runtime could not start.";
      setVisible(retry, true);
    } else {
      statusIcon.textContent = "…";
      statusLabel.textContent = "Starting local AI";
      statusDetail.textContent = "Checking the managed runtime. This usually takes a few seconds.";
      setVisible(retry, false);
    }

    logOutput.textContent = tail.join("\n");
    setVisible(logs, tail.length > 0 || phase === "error");
  }

  function refresh() {
    return invoke("runtime_status")
      .then(render)
      .catch(function (error) {
        render({ phase: "error", error: error.message });
      });
  }

  retry.addEventListener("click", function () {
    retry.disabled = true;
    invoke("runtime_restart")
      .then(refresh)
      .finally(function () {
        retry.disabled = false;
      });
  });

  if (tauri && tauri.event && tauri.event.listen) {
    tauri.event.listen("runtime-status", function (event) {
      render(event.payload);
    });
  }

  refresh();
})();
