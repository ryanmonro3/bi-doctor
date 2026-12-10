/* bi-doctor app: the page served by bidoctor.app (design: docs/design/0.4-app.md).
 *
 * The session token comes once in the page that answered the launch key, and is kept in
 * this tab's session storage (separate per port), then sent in a header with every
 * request; never in a cookie. Server data is only ever put into the page as text.
 * The dashboard is drawn by the dashboard page's own code (dashboard.js, inlined before
 * this file), fed with the document from /api/dashboard.
 * The pure helpers at the top are tested with Node.js (tests/js/app.test.js).
 */
(function (root) {
  "use strict";

  // ---------------------------------------------------------------- pure helpers

  var SEVERITIES = ["critical", "high", "medium", "low", "info"];
  var VIEWS = [
    ["dashboard", "📊 Dashboard"], ["findings", "🔎 Findings"], ["reports", "📄 Reports"],
    ["scan", "🔍 Scan"], ["setup", "⚙️ Setup"], ["notes", "📝 Notes"],
  ];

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

  /** The view named in the address ("#findings"), or the dashboard. */
  function viewFromHash(hash) {
    var name = String(hash || "").replace(/^#/, "");
    for (var i = 0; i < VIEWS.length; i++) if (VIEWS[i][0] === name) return name;
    return "dashboard";
  }

  var helpers = { findingsText: findingsText, agoText: agoText, monitorText: monitorText,
    viewFromHash: viewFromHash, VIEWS: VIEWS };
  if (typeof module !== "undefined" && module.exports) {
    module.exports = helpers; // Node.js tests: no page
    return;
  }

  // ---------------------------------------------------------------- the page

  var SESSION_HEADER = "X-BiDoctor-Session";
  var STORE_KEY = "bi-doctor-session";
  var DASHBOARD_EVERY = 5 * 60 * 1000; // the monitor saves its data every 5 minutes
  var boot = JSON.parse(document.getElementById("bd-boot").textContent);
  var token = boot.token || null;
  try {
    if (token) window.sessionStorage.setItem(STORE_KEY, token);
    else token = window.sessionStorage.getItem(STORE_KEY);
  } catch (e) { /* storage off: this load only */ }
  // The launch key has been used up; take it out of the address bar and the history.
  if (window.history && window.history.replaceState) window.history.replaceState(null, "", "/" + location.hash);

  function el(tag, attrs, text) {
    var e = document.createElement(tag);
    for (var k in attrs || {}) e.setAttribute(k, attrs[k]);
    if (text !== undefined) e.textContent = text;
    return e;
  }

  // Light or dark before anything is drawn: the same choice as the dashboard (kept in
  // this browser); the dashboard keeps it in step from then on.
  (function () {
    var choice = "auto";
    try { choice = window.localStorage.getItem("bi-doctor-theme") || "auto"; } catch (e) { /* default */ }
    var dark = choice === "dark" ||
      (choice !== "light" && window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches);
    document.documentElement.className = dark ? "dark" : "light";
  })();

  var statusLine = document.getElementById("bd-status");
  var nav = document.getElementById("app-nav");
  var dashHead = document.getElementById("dash-head");
  var dashMain = document.getElementById("bd-main");
  var view = document.getElementById("app-view");
  var START = "Open it again from Start > bi-doctor.";
  var current = null, dashLoaded = 0, dashLoading = false, stopped = false;
  var timers = [];

  function api(path) {
    var h = {};
    h[SESSION_HEADER] = token;
    return window.fetch(path, { headers: h, cache: "no-store", credentials: "omit" }).then(function (r) {
      if (r.status === 403) throw new Error("session");
      return r.json().then(function (body) {
        if (!r.ok) throw new Error((body && body.error) || "HTTP " + r.status);
        return body;
      }, function () { throw new Error("HTTP " + r.status); });
    });
  }

  function card(parent, title, text) {
    var box = el("div", { "class": "card msg" });
    box.appendChild(el("h2", {}, title));
    if (text) box.appendChild(el("p", {}, text));
    parent.appendChild(box);
    return box;
  }

  /** The app can no longer talk to its server: say why, and stop asking. */
  function lost(err) {
    if (stopped) return;
    stopped = true;
    timers.forEach(clearInterval);
    statusLine.textContent = "";
    nav.textContent = "";
    dashHead.style.display = "none";
    dashMain.textContent = "";
    view.textContent = "";
    view.style.display = "";
    if (err && err.message === "session") {
      card(view, "This window is not connected", "Each bi-doctor window needs its own start, for safety. " + START);
    } else {
      card(view, "bi-doctor has stopped", "It closes 20 minutes after its window was last used. " + START);
    }
  }

  function isConnectionError(err) {
    return err && (err.message === "session" || err.name === "TypeError"); // fetch: no server
  }

  // ---- status header -------------------------------------------------------------

  function showStatus(st) {
    var m = monitorText(st);
    statusLine.textContent = "";
    statusLine.appendChild(el("span", { "class": "pill " + m[1] }, m[0]));
    var open = findingsText(st.findings);
    var bad = (st.findings.critical || 0) + (st.findings.high || 0) > 0;
    statusLine.appendChild(el("span", { "class": "pill " + (bad ? "bad" : open === "none" ? "ok" : "warn") },
      "Open findings: " + open));
    statusLine.appendChild(el("span", { "class": "ver" }, "bi-doctor " + st.version));
  }

  function refreshStatus() {
    api("/api/status").then(showStatus).catch(function (err) { if (isConnectionError(err)) lost(err); });
  }

  // ---- views ---------------------------------------------------------------------

  function drawNav() {
    nav.textContent = "";
    VIEWS.forEach(function (v) {
      var b = el("button", { type: "button", "class": v[0] === current ? "on" : "" }, v[1]);
      b.addEventListener("click", function () { show(v[0]); });
      nav.appendChild(b);
    });
    if (current === "dashboard") {
      var r = el("button", { type: "button", "class": "refresh", title: "Get the newest data now" }, "↻ Refresh");
      r.addEventListener("click", function () { loadDashboard(true); });
      nav.appendChild(r);
    }
  }

  function show(name) {
    if (stopped) return;
    current = name;
    if (location.hash !== "#" + name && window.history && window.history.replaceState) {
      window.history.replaceState(null, "", "/#" + name);
    }
    drawNav();
    var dash = name === "dashboard";
    dashHead.style.display = dash ? "" : "none";
    dashMain.style.display = dash ? "" : "none";
    view.style.display = dash ? "none" : "";
    if (dash) {
      if (Date.now() - dashLoaded >= DASHBOARD_EVERY) loadDashboard(false);
      return;
    }
    view.textContent = "";
    var label = VIEWS.filter(function (v) { return v[0] === name; })[0][1];
    card(view, label, "This part of the app is being built. Until then, the Start menu shortcuts do this job.");
  }

  function loadDashboard(manual) {
    if (dashLoading) return;
    dashLoading = true;
    if (!dashLoaded) {
      dashMain.textContent = "";
      card(dashMain, "Loading the dashboard", "Reading the monitor's record; this takes a few seconds.");
    }
    var started = Date.now();
    api("/api/dashboard").then(function (doc) {
      dashLoading = false;
      dashLoaded = Date.now();
      root.BiDoctorDashboard.show(doc);
    }).catch(function (err) {
      dashLoading = false;
      if (isConnectionError(err)) return lost(err);
      dashLoaded = started; // try again at the next round, not at once
      if (!manual && root.BiDoctorDashboard && dashMain.querySelector("section")) return; // keep what is shown
      dashMain.textContent = "";
      card(dashMain, "The dashboard could not be made", err.message);
    });
  }

  if (!token) {
    nav.textContent = "";
    dashHead.style.display = "none";
    dashMain.style.display = "none";
    card(view, boot.expired ? "This link has already been used" : "Not connected",
      (boot.expired ? "A bi-doctor link works once. " : "") + START);
  } else {
    refreshStatus();
    show(viewFromHash(location.hash));
    timers.push(setInterval(refreshStatus, 60000)); // also keeps the server from stopping
    timers.push(setInterval(function () { if (current === "dashboard") loadDashboard(false); }, DASHBOARD_EVERY));
  }
})(this);
