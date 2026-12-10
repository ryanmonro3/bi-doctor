/* bi-doctor app: the page served by bidoctor.app (design: docs/design/0.4-app.md).
 *
 * The session token comes once in the page that answered the launch key, and is kept in
 * this tab's session storage (separate per port), then sent in a header with every
 * request; never in a cookie. Server data is only ever put into the page as text.
 * The pure helpers at the top are tested with Node.js (tests/js/app.test.js).
 */
(function (root) {
  "use strict";

  // ---------------------------------------------------------------- pure helpers

  var SEVERITIES = ["critical", "high", "medium", "low", "info"];

  /** "2 high, 3 medium" (only the severities that have findings), or "none". */
  function findingsText(counts) {
    var parts = [];
    SEVERITIES.forEach(function (s) {
      var n = (counts || {})[s] || 0;
      if (n > 0) parts.push(n + " " + s);
    });
    return parts.length ? parts.join(", ") : "none";
  }

  /** How long ago, in words: "just now", "5 min ago", "3 h ago", "2 days ago". */
  function agoText(seconds) {
    if (seconds === null || seconds === undefined || !isFinite(seconds)) return "never";
    if (seconds < 90) return "just now";
    if (seconds < 5400) return Math.round(seconds / 60) + " min ago";
    if (seconds < 2 * 86400) return Math.round(seconds / 3600) + " h ago";
    return Math.round(seconds / 86400) + " days ago";
  }

  /** The monitor line: [text, level] with level "ok", "warn" or "bad". */
  function monitorText(st) {
    var m = (st && st.monitor) || {};
    var age = st && st.newest_sample ? st.now - st.newest_sample : null;
    if (m.state === "running") {
      // Samples are saved every 5 minutes; much older data means something is stuck.
      if (age !== null && age > 20 * 60) return ["Monitor running, but its newest data is from " + agoText(age), "warn"];
      return ["Monitor running · data " + agoText(age), "ok"];
    }
    if (m.state === "stopped") return ["Monitor stopped · data " + agoText(age), "bad"];
    if (m.task_installed === false) return ["Monitor not installed", "warn"];
    return ["Monitor has not run yet", "warn"];
  }

  var helpers = { findingsText: findingsText, agoText: agoText, monitorText: monitorText };
  if (typeof module !== "undefined" && module.exports) {
    module.exports = helpers; // Node.js tests: no page
    return;
  }

  // ---------------------------------------------------------------- the page

  var SESSION_HEADER = "X-BiDoctor-Session";
  var STORE_KEY = "bi-doctor-session";
  var boot = JSON.parse(document.getElementById("bd-boot").textContent);
  var token = boot.token || null;
  try {
    if (token) window.sessionStorage.setItem(STORE_KEY, token);
    else token = window.sessionStorage.getItem(STORE_KEY);
  } catch (e) { /* storage off: this load only */ }
  // The launch key has been used up; take it out of the address bar and the history.
  if (window.history && window.history.replaceState) window.history.replaceState(null, "", "/");

  function el(tag, attrs, text) {
    var e = document.createElement(tag);
    for (var k in attrs || {}) e.setAttribute(k, attrs[k]);
    if (text !== undefined) e.textContent = text;
    return e;
  }

  // Light or dark: the same choice as the dashboard page (kept in this browser).
  function applyTheme() {
    var choice = "auto";
    try { choice = window.localStorage.getItem("bi-doctor-theme") || "auto"; } catch (e) { /* default */ }
    var dark = choice === "dark" ||
      (choice !== "light" && window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches);
    document.documentElement.className = dark ? "dark" : "light";
  }
  applyTheme();

  var main = document.getElementById("bd-main");
  var statusLine = document.getElementById("bd-status");

  function message(title, text) {
    main.textContent = "";
    var box = el("div", { "class": "card msg" });
    box.appendChild(el("h2", {}, title));
    box.appendChild(el("p", {}, text));
    main.appendChild(box);
  }

  function api(path) {
    return window.fetch(path, { headers: (function () { var h = {}; h[SESSION_HEADER] = token; return h; })(),
      cache: "no-store", credentials: "omit" }).then(function (r) {
      if (r.status === 403) throw new Error("session");
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    });
  }

  var START = "Open it again from Start > bi-doctor.";

  function showStatus(st) {
    var m = monitorText(st);
    statusLine.textContent = "";
    var a = el("span", { "class": "pill " + m[1] }, m[0]);
    statusLine.appendChild(a);
    var open = findingsText(st.findings);
    var bad = (st.findings.critical || 0) + (st.findings.high || 0) > 0;
    statusLine.appendChild(el("span", { "class": "pill " + (bad ? "bad" : open === "none" ? "ok" : "warn") },
      "Open findings: " + open));
    statusLine.appendChild(el("span", { "class": "ver" }, "bi-doctor " + st.version));
  }

  function refresh() {
    api("/api/status").then(function (st) {
      showStatus(st);
      if (!main.firstChild || main.getAttribute("data-view") !== "home") {
        main.textContent = "";
        main.setAttribute("data-view", "home");
        var box = el("div", { "class": "card" });
        box.appendChild(el("h2", {}, "bi-doctor"));
        box.appendChild(el("p", {}, "The dashboard, findings, reports, scans, setup and notes will be here. " +
          "This window stays connected while it is open; bi-doctor stops 20 minutes after you close it."));
        main.appendChild(box);
      }
    }).catch(function (err) {
      if (err && err.message === "session") {
        message("This window is not connected", "Each bi-doctor window needs its own start, for safety. " + START);
      } else {
        statusLine.textContent = "";
        message("bi-doctor has stopped", "It closes 20 minutes after its window was last used. " + START);
      }
      clearInterval(timer);
    });
  }

  var timer = null;
  if (!token) {
    message(boot.expired ? "This link has already been used" : "Not connected",
      (boot.expired ? "A bi-doctor link works once. " : "") + START);
  } else {
    refresh();
    timer = setInterval(refresh, 60000);
  }
})(this);
