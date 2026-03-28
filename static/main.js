document.addEventListener("DOMContentLoaded", function () {
  var body = document.body;
  var pollMode = body ? body.getAttribute("data-poll") : null;
  var POLL_INTERVAL_MS = 300 * 1000; // 5 minutes

  // ── Toast ─────────────────────────────────────────────────────────────────
  var _toastEl = null;
  var _toastTimer = null;

  function showToast(msg) {
    if (!_toastEl) {
      _toastEl = document.createElement("div");
      _toastEl.style.cssText =
        "position:fixed;bottom:1rem;right:1rem;z-index:200;" +
        "transition:opacity 0.2s;opacity:0;pointer-events:none;max-width:22rem;";
      _toastEl.className =
        "bg-gray-900 text-white text-sm rounded-lg px-4 py-3 shadow-lg";
      document.body.appendChild(_toastEl);
    }
    _toastEl.textContent = msg;
    _toastEl.style.opacity = "1";
    if (_toastTimer) clearTimeout(_toastTimer);
    _toastTimer = setTimeout(function () {
      _toastEl.style.opacity = "0";
    }, 3000);
  }

  // ── Event-pill popover ────────────────────────────────────────────────────
  var _popover = null;

  function hidePopover() {
    if (_popover) {
      _popover.remove();
      _popover = null;
    }
  }

  document.addEventListener("click", hidePopover);

  window.toggleEventMenu = function (clickEvt, btn) {
    clickEvt.stopPropagation();

    // Toggle: if already open, close and return
    if (_popover) {
      hidePopover();
      return;
    }

    var pill = btn.closest("[data-event-id]");
    var eventId = pill.getAttribute("data-event-id");
    var title = pill.getAttribute("data-title-val");
    var isIgnored = pill.getAttribute("data-ignored") === "true";

    var pop = document.createElement("div");
    pop.style.cssText = "position:fixed;z-index:100;";
    pop.className =
      "bg-white border border-gray-200 rounded-lg shadow-lg py-1 text-sm min-w-max";

    var actionBtn = document.createElement("button");
    actionBtn.className =
      "block w-full text-left px-4 py-2 text-gray-700 hover:bg-gray-50 whitespace-nowrap";
    actionBtn.textContent = isIgnored
      ? "Remove ignore keyword"
      : "Mark as unimportant";

    actionBtn.onclick = function (e) {
      e.stopPropagation();
      hidePopover();
      if (isIgnored) {
        unignoreEvent(eventId, title, pill);
      } else {
        ignoreEvent(eventId, title, pill);
      }
    };
    pop.appendChild(actionBtn);

    // Position below button; flip above if near the bottom of the viewport
    var rect = btn.getBoundingClientRect();
    var approxPopoverHeight = 40;
    if (window.innerHeight - rect.bottom > approxPopoverHeight) {
      pop.style.top = (rect.bottom + 4) + "px";
    } else {
      pop.style.top = (rect.top - approxPopoverHeight - 4) + "px";
    }
    pop.style.left = Math.min(rect.left, window.innerWidth - 190) + "px";

    document.body.appendChild(pop);
    _popover = pop;
  };

  // ── Pill ignore / unignore ────────────────────────────────────────────────
  function applyIgnoredStyle(pill, ignored) {
    pill.setAttribute("data-ignored", ignored ? "true" : "false");
    var titleEl = pill.querySelector("[data-role='title']");
    var labelEl = pill.querySelector("[data-role='ignored-label']");
    if (ignored) {
      pill.style.opacity = "0.45";
      pill.style.backgroundColor = "rgb(243 244 246)";  // gray-100
      pill.style.borderColor = "rgb(229 231 235)";       // gray-200
      pill.style.color = "rgb(156 163 175)";             // gray-400
      pill.style.borderLeft = "";                        // remove conflict border
      if (titleEl) titleEl.style.textDecoration = "line-through";
      if (labelEl) labelEl.style.display = "";
    } else {
      pill.style.opacity = "";
      pill.style.backgroundColor = "";
      pill.style.borderColor = "";
      pill.style.color = "";
      if (titleEl) titleEl.style.textDecoration = "";
      if (labelEl) labelEl.style.display = "none";
    }
  }

  function ignoreEvent(eventId, title, pill) {
    fetch("/api/event/ignore", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ event_id: eventId, title: title }),
    })
      .then(function (res) { return res.json(); })
      .then(function (data) {
        if (data.ok) {
          applyIgnoredStyle(pill, true);
          showToast(
            "\u2018" + data.keyword_added +
            "\u2019 added \u2014 events with this word will be ignored"
          );
          setTimeout(pollCalendar, 3200);
        }
      })
      .catch(function (err) { console.warn("Ignore failed:", err); });
  }

  function unignoreEvent(eventId, title, pill) {
    fetch("/api/event/unignore", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ event_id: eventId, title: title }),
    })
      .then(function (res) { return res.json(); })
      .then(function (data) {
        if (data.ok) {
          applyIgnoredStyle(pill, false);
          showToast("Keyword removed \u2014 events with this word will appear again");
          setTimeout(pollCalendar, 3200);
        }
      })
      .catch(function (err) { console.warn("Unignore failed:", err); });
  }

  // ── Calendar conflict polling ─────────────────────────────────────────────
  function updateCalendarConflicts(conflictEventIds) {
    document.querySelectorAll("[data-event-id]").forEach(function (pill) {
      var id = pill.getAttribute("data-event-id");
      var isIgnored = pill.getAttribute("data-ignored") === "true";
      if (!isIgnored && conflictEventIds.indexOf(id) !== -1) {
        pill.style.borderLeft = "3px solid rgb(239, 68, 68)";
      } else {
        pill.style.borderLeft = "";
      }
    });
  }

  function pollCalendar() {
    fetch("/api/conflicts")
      .then(function (res) {
        if (!res.ok) throw new Error("Non-OK: " + res.status);
        return res.json();
      })
      .then(function (data) {
        var ids = [];
        (data.conflicts || []).forEach(function (c) {
          ids.push(c.event_a.id);
          ids.push(c.event_b.id);
        });
        updateCalendarConflicts(ids);
      })
      .catch(function (err) { console.warn("Calendar poll failed:", err); });
  }

  // Exit early on pages that don't use polling (home, settings, etc.)
  if (!pollMode) return;

  // ── Calendar page ─────────────────────────────────────────────────────────
  if (pollMode === "calendar") {
    pollCalendar();
    setInterval(pollCalendar, POLL_INTERVAL_MS);
    return;
  }

  // ── Dashboard page ────────────────────────────────────────────────────────
  if (pollMode !== "true") return;

  var lastCount = null;

  function updateCount(count) {
    var el = document.getElementById("conflict-count");
    if (el) el.textContent = count;
  }

  function notifyChange(count) {
    if (!("Notification" in window)) return;

    function send() {
      new Notification("Conflict Tracker", {
        body:
          "Conflict count changed: now " +
          count +
          " conflict" +
          (count !== 1 ? "s" : ""),
        icon: "/static/icon.png",
      });
    }

    if (Notification.permission === "granted") {
      send();
    } else if (Notification.permission !== "denied") {
      Notification.requestPermission().then(function (permission) {
        if (permission === "granted") send();
      });
    }
  }

  function poll() {
    fetch("/api/conflicts")
      .then(function (res) {
        if (!res.ok) throw new Error("Non-OK response: " + res.status);
        return res.json();
      })
      .then(function (data) {
        var count = data.conflicts ? data.conflicts.length : 0;
        updateCount(count);
        if (lastCount !== null && count !== lastCount) {
          notifyChange(count);
        }
        lastCount = count;
      })
      .catch(function (err) { console.warn("Poll failed:", err); });
  }

  if ("Notification" in window && Notification.permission === "default") {
    Notification.requestPermission();
  }
  poll();
  setInterval(poll, POLL_INTERVAL_MS);
});
