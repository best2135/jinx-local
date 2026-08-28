(function () {
  "use strict";

  var HANDSHAKE_CONTRACT_VERSION = 1;
  var EXPECTED_API_VERSION = "0.1.0";
  var EXPECTED_RUNTIME_MANIFEST_VERSION = "desktop-v1";
  var COMPONENT_NAMES = ["api", "ollama", "comfyui"];
  var CAPABILITY_NAMES = ["chat", "image", "video"];
  var COMPONENT_STATUSES = ["healthy", "degraded", "unavailable"];
  var CAPABILITY_STATUSES = ["supported", "limited", "unavailable"];

  var statusIcon = document.getElementById("status-icon");
  var statusLabel = document.getElementById("status-label");
  var statusDetail = document.getElementById("status-detail");
  var retry = document.getElementById("retry");
  var logs = document.getElementById("logs");
  var logOutput = document.getElementById("log-output");
  var compatibility = document.getElementById("compatibility");
  var compatibilitySummary = document.getElementById("compatibility-summary");
  var componentList = document.getElementById("component-list");
  var capabilityList = document.getElementById("capability-list");
  var tauri = window.__TAURI__;
  var handshakeInFlight = false;
  var handshakeRequestId = 0;

  function invoke(command) {
    if (!tauri || !tauri.core || !tauri.core.invoke) {
      return Promise.reject(new Error("Jinx desktop bridge is unavailable"));
    }
    return tauri.core.invoke(command);
  }

  function setVisible(element, visible) {
    element.classList.toggle("hidden", !visible);
  }

  function setState(state, label, detail, showRetry) {
    statusIcon.classList.remove("ready", "error");
    if (state === "ready") {
      statusIcon.classList.add("ready");
      statusIcon.textContent = "✓";
    } else if (state === "failed" || state === "incompatible") {
      statusIcon.classList.add("error");
      statusIcon.textContent = state === "incompatible" ? "≠" : "!";
    } else if (state === "degraded") {
      statusIcon.textContent = "~";
    } else {
      statusIcon.textContent = "…";
    }
    statusLabel.textContent = label;
    statusDetail.textContent = detail;
    setVisible(retry, showRetry);
  }

  function safeDetail(value, token) {
    if (typeof value !== "string") return "";
    var detail = value;
    if (token) detail = detail.split(token).join("[redacted]");
    return detail.slice(0, 160);
  }

  function isRecord(value) {
    return value !== null && typeof value === "object" && !Array.isArray(value);
  }

  function includes(values, value) {
    return values.indexOf(value) !== -1;
  }

  function validateLoopbackEndpoint(endpoint) {
    if (!isRecord(endpoint) || typeof endpoint.baseUrl !== "string" || typeof endpoint.accessToken !== "string") {
      throw { kind: "failed", message: "The local runtime endpoint is unavailable." };
    }
    if (!endpoint.accessToken || endpoint.accessToken.length < 32) {
      throw { kind: "failed", message: "The local runtime endpoint is unavailable." };
    }
    try {
      var url = new URL(endpoint.baseUrl);
      var loopback = url.hostname === "127.0.0.1" || url.hostname === "localhost";
      var port = Number(url.port);
      if (
        url.protocol !== "http:" ||
        !loopback ||
        !Number.isInteger(port) ||
        port < 1 ||
        port > 65535 ||
        url.pathname !== "/" ||
        url.search ||
        url.hash ||
        url.username ||
        url.password
      ) {
        throw new Error("not loopback");
      }
    } catch {
      throw { kind: "failed", message: "The local runtime endpoint is unavailable." };
    }
  }

  function validateHandshake(payload, token) {
    if (!isRecord(payload) || payload.contract_version !== HANDSHAKE_CONTRACT_VERSION) {
      throw {
        kind: "incompatible",
        message: "This desktop and local runtime use different handshake contracts.",
      };
    }
    if (payload.api_version !== EXPECTED_API_VERSION) {
      throw {
        kind: "incompatible",
        message: "This desktop and local backend API are not a compatible pair.",
      };
    }
    if (payload.runtime_manifest_version !== EXPECTED_RUNTIME_MANIFEST_VERSION) {
      throw {
        kind: "incompatible",
        message: "This desktop and local runtime manifest are not a compatible pair.",
      };
    }

    var components = {};
    for (var componentIndex = 0; componentIndex < COMPONENT_NAMES.length; componentIndex += 1) {
      var componentName = COMPONENT_NAMES[componentIndex];
      var component = payload.components && payload.components[componentName];
      if (!isRecord(component) || !includes(COMPONENT_STATUSES, component.status)) {
        throw {
          kind: "incompatible",
          message: "The local runtime returned an invalid component contract.",
        };
      }
      components[componentName] = {
        status: component.status,
        detail: safeDetail(component.detail, token),
      };
    }

    var capabilities = {};
    for (var capabilityIndex = 0; capabilityIndex < CAPABILITY_NAMES.length; capabilityIndex += 1) {
      var capabilityName = CAPABILITY_NAMES[capabilityIndex];
      var capability = payload.capabilities && payload.capabilities[capabilityName];
      if (!isRecord(capability) || !includes(CAPABILITY_STATUSES, capability.status)) {
        throw {
          kind: "incompatible",
          message: "The local runtime returned an invalid capability contract.",
        };
      }
      capabilities[capabilityName] = {
        status: capability.status,
        reason: safeDetail(capability.reason, token),
      };
    }

    var allComponentsHealthy = COMPONENT_NAMES.every(function (name) {
      return components[name].status === "healthy";
    });
    var allCapabilitiesSupported = CAPABILITY_NAMES.every(function (name) {
      return capabilities[name].status === "supported";
    });
    return {
      state: allComponentsHealthy && allCapabilitiesSupported ? "ready" : "degraded",
      components: components,
      capabilities: capabilities,
    };
  }

  function titleFor(name) {
    return name.charAt(0).toUpperCase() + name.slice(1);
  }

  function appendStatusItem(list, name, entry, detailKey) {
    var item = document.createElement("li");
    item.className = "status-item";

    var dot = document.createElement("span");
    dot.className = "status-dot " + entry.status;
    dot.setAttribute("aria-hidden", "true");

    var copy = document.createElement("span");
    copy.textContent = titleFor(name) + " · " + entry.status;
    var detail = entry[detailKey];
    if (detail) {
      var detailNode = document.createElement("span");
      detailNode.className = "status-item-detail";
      detailNode.textContent = detail;
      copy.appendChild(detailNode);
    }

    item.appendChild(dot);
    item.appendChild(copy);
    list.appendChild(item);
  }

  function renderCompatibility(result) {
    componentList.replaceChildren();
    capabilityList.replaceChildren();
    COMPONENT_NAMES.forEach(function (name) {
      appendStatusItem(componentList, name, result.components[name], "detail");
    });
    CAPABILITY_NAMES.forEach(function (name) {
      appendStatusItem(capabilityList, name, result.capabilities[name], "reason");
    });
    compatibilitySummary.textContent =
      result.state === "ready" ? "All checked capabilities are available." : "Some local capabilities need attention.";
    setVisible(compatibility, true);
  }

  function renderRuntimeStatus(status) {
    var phase = status && status.phase ? status.phase : "starting";
    var tail = status && Array.isArray(status.logTail) ? status.logTail : [];

    logOutput.textContent = tail.join("\n");
    setVisible(logs, tail.length > 0 || phase === "error");
    setVisible(compatibility, false);

    if (phase === "error") {
      setState(
        "failed",
        "Jinx needs attention",
        "The managed runtime could not start. Review Runtime details or retry.",
        true,
      );
      return;
    }
    if (phase === "ready") {
      setState(
        "checking",
        "Checking local compatibility",
        "Verifying the API, runtime manifest, and available capabilities.",
        false,
      );
      beginHandshake();
      return;
    }
    setState(
      "starting",
      "Starting local AI",
      "Checking the managed runtime. This usually takes a few seconds.",
      false,
    );
  }

  function renderHandshake(result) {
    renderCompatibility(result);
    if (result.state === "ready") {
      setState(
        "ready",
        "Local AI ready",
        "Your managed runtime is compatible and listening on this machine.",
        false,
      );
    } else {
      setState(
        "degraded",
        "Local AI ready with limits",
        "The runtime is compatible, but some capabilities are unavailable.",
        true,
      );
    }
  }

  function beginHandshake() {
    if (handshakeInFlight) return;
    handshakeInFlight = true;
    var requestId = ++handshakeRequestId;

    invoke("desktop_runtime_endpoint")
      .then(function (endpoint) {
        validateLoopbackEndpoint(endpoint);
        return fetch(endpoint.baseUrl + "/desktop/handshake/v1", {
          method: "GET",
          headers: { "X-Internal-Secret": endpoint.accessToken },
          cache: "no-store",
        }).then(function (response) {
          if (!response.ok) {
            throw { kind: "failed", message: "The local runtime rejected the startup handshake." };
          }
          return response.json().catch(function () {
            throw { kind: "incompatible", message: "The local runtime returned an invalid handshake." };
          }).then(function (payload) {
            return { payload: payload, token: endpoint.accessToken };
          });
        });
      })
      .then(function (result) {
        if (requestId !== handshakeRequestId) return;
        handshakeInFlight = false;
        renderHandshake(validateHandshake(result.payload, result.token));
      })
      .catch(function (error) {
        if (requestId !== handshakeRequestId) return;
        handshakeInFlight = false;
        var kind = error && error.kind === "incompatible" ? "incompatible" : "failed";
        var message =
          kind === "incompatible"
            ? error.message
            : "The managed runtime could not be verified. Review Runtime details or retry.";
        setVisible(compatibility, false);
        setState(kind, kind === "incompatible" ? "Runtime needs repair" : "Jinx needs attention", message, true);
      });
  }

  function refresh() {
    return invoke("runtime_status")
      .then(renderRuntimeStatus)
      .catch(function () {
        setState(
          "failed",
          "Jinx needs attention",
          "The desktop runtime status is unavailable. Retry startup.",
          true,
        );
      });
  }

  retry.addEventListener("click", function () {
    retry.disabled = true;
    handshakeRequestId += 1;
    handshakeInFlight = false;
    setVisible(compatibility, false);
    setState("starting", "Restarting local AI", "Stopping the managed runtime and trying once again.", false);
    invoke("runtime_restart")
      .then(refresh)
      .catch(function () {
        setState("failed", "Jinx needs attention", "The managed runtime could not be restarted. Try again.", true);
      })
      .finally(function () {
        retry.disabled = false;
      });
  });

  if (tauri && tauri.event && tauri.event.listen) {
    tauri.event.listen("runtime-status", function (event) {
      renderRuntimeStatus(event.payload);
    });
  }

  refresh();
})();
