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
    if (name.indexOf("report=") === 0) return "reports"; // one report: #report=<path>
    for (var i = 0; i < VIEWS.length; i++) if (VIEWS[i][0] === name) return name;
    return "dashboard";
  }

  // The report files the app opens, as the server allows them (routes.REPORT_PATHS).
  var REPORT_PATHS = [/^scan-\d{8}-\d{6}\/findings\.html$/, /^daily\/\d{4}-\d{2}-\d{2}\/daily\.html$/,
    /^crashes\/\d{8}-\d{6}\/crash\.html$/];
  var DOCS = /^https:\/\/github\.com\/ryanmonro3\/bi-doctor\/[\w.\-\/#]*$/; // bi-doctor's own pages
  // The issue form for a wrong finding: only the check ID may be in the title.
  var ISSUE_BASE = "https://github.com/ryanmonro3/bi-doctor/issues/new?template=wrong-finding.yml";
  var ISSUE = /^https:\/\/github\.com\/ryanmonro3\/bi-doctor\/issues\/new\?template=wrong-finding\.yml(&title=[\w+%.\-]*)?$/;
  function wrongFindingUrl(ruleId) {
    return /^[A-Z]{2,4}-\d{3}$/.test(String(ruleId)) ? ISSUE_BASE + "&title=Wrong+finding%3A+" + ruleId : ISSUE_BASE;
  }
  /** "NET-003: opened 14 times, 62 days open in all, 4 muted now". */
  function usageText(r) {
    var parts = ["opened " + (r.opened === 1 ? "once" : r.opened + " times"),
      r.days_open + (r.days_open === 1 ? " day" : " days") + " open in all"];
    if (r.muted_now) parts.push(r.muted_now + " muted now");
    return r.rule_id + ": " + parts.join(", ");
  }

  /** Where a link inside a report goes: {path} for another report (relative to the one
   * shown), {external} for a check's page on GitHub, or null (not followed). */
  function reportLink(current, href) {
    href = String(href || "");
    if (DOCS.test(href) || ISSUE.test(href)) return { external: href };
    if (!href || /^[a-z][a-z0-9+.\-]*:/i.test(href) || href[0] === "/" || href[0] === "#" ||
        href.indexOf("\\") >= 0) return null;
    var parts = String(current || "").split("/");
    parts.pop(); // the folder of the report shown
    var segs = href.split("#")[0].split("?")[0].split("/");
    for (var i = 0; i < segs.length; i++) {
      if (segs[i] === "..") { if (!parts.length) return null; parts.pop(); }
      else if (segs[i] !== "." && segs[i] !== "") parts.push(segs[i]);
    }
    var path = parts.join("/");
    for (var j = 0; j < REPORT_PATHS.length; j++) if (REPORT_PATHS[j].test(path)) return { path: path };
    return null;
  }

  /** A local time: "Dec 9, 4:31 PM" (12 h) or "Dec 9, 16:31" (24 h). */
  function whenText(ts, clock) {
    if (!ts) return "–";
    var d = new Date(ts * 1000);
    var m = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][d.getMonth()];
    var h = d.getHours(), mm = ("0" + d.getMinutes()).slice(-2);
    var hm = clock === "12h" ? (h % 12 || 12) + ":" + mm + " " + (h < 12 ? "AM" : "PM") : ("0" + h).slice(-2) + ":" + mm;
    return m + " " + d.getDate() + ", " + hm;
  }

  var SEV_RANK = { critical: 0, high: 1, medium: 2, low: 3, info: 4 };

  /** Open first, then by severity, then the most recently seen. */
  function sortFindings(list) {
    return list.slice().sort(function (a, b) {
      var oa = a.state === "open" ? 0 : 1, ob = b.state === "open" ? 0 : 1;
      if (oa !== ob) return oa - ob;
      var sa = SEV_RANK[a.severity] === undefined ? 9 : SEV_RANK[a.severity];
      var sb = SEV_RANK[b.severity] === undefined ? 9 : SEV_RANK[b.severity];
      if (sa !== sb) return sa - sb;
      return (b.last_seen || 0) - (a.last_seen || 0);
    });
  }

  var helpers = { findingsText: findingsText, agoText: agoText, monitorText: monitorText,
    viewFromHash: viewFromHash, VIEWS: VIEWS, reportLink: reportLink, whenText: whenText,
    sortFindings: sortFindings, wrongFindingUrl: wrongFindingUrl, usageText: usageText };
  if (typeof module !== "undefined" && module.exports) {
    module.exports = helpers; // Node.js tests: no page
    return;
  }

  // ---------------------------------------------------------------- the page

  var SESSION_HEADER = "X-BiDoctor-Session";
  var ACTIVE_HEADER = "X-BiDoctor-Active"; // someone used the page in the last minute
  var lastUse = Date.now();
  ["keydown", "mousedown", "wheel", "touchstart", "mousemove"].forEach(function (k) {
    window.addEventListener(k, function () { lastUse = Date.now(); }, { passive: true, capture: true });
  });
  function inUse() { return document.visibilityState !== "hidden" && Date.now() - lastUse < 60000; }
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
  var current = null, dashLoaded = 0, dashLoading = false, stopped = false, clock = "24h";
  var pendingReport = null; // a report named in the address (#report=<path>)
  var timers = [];

  function api(path) {
    var h = {};
    h[SESSION_HEADER] = token;
    if (inUse()) h[ACTIVE_HEADER] = "1";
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
    clock = st.clock === "12h" ? "12h" : "24h";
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
    if (name === "findings") return findingsView();
    if (name === "scan") return scanView();
    if (name === "setup") return setupView();
    if (name === "notes") return notesView();
    if (name === "reports") {
      if (pendingReport) { var p = pendingReport; pendingReport = null; return openReport(p); }
      return reportsView();
    }
    var label = VIEWS.filter(function (v) { return v[0] === name; })[0][1];
    card(view, label, "This page is not available.");
  }

  function failed(err) {
    if (isConnectionError(err)) return lost(err);
    view.textContent = "";
    card(view, "Something went wrong", err.message);
  }

  function buttons(parent, items, on, pick) {
    var g = el("span", { "class": "group" });
    items.forEach(function (it) {
      var b = el("button", { type: "button", "class": it[0] === on ? "on" : "" }, it[1]);
      b.addEventListener("click", function () { pick(it[0]); });
      g.appendChild(b);
    });
    parent.appendChild(g);
  }

  // ---- findings ------------------------------------------------------------------

  var findingsFilter = "open";
  var newestScan = null;

  function findingsView() {
    card(view, "Loading the findings");
    api("/api/findings").then(function (data) {
      if (current !== "findings") return;
      view.textContent = "";
      var head = el("section", { "class": "vhead" });
      head.appendChild(el("h2", {}, "🔎 Findings"));
      var src = data.source === "monitor"
        ? "From the monitor, which checks every 15 minutes. "
        : "From the latest scan (the monitor is not running). ";
      src += data.scan ? "The details come from the scan of " + whenText(Date.parse(data.scan.finished) / 1000, clock) +
        "; run a new scan for the latest." : "Run a scan to see what each finding means and how to fix it.";
      head.appendChild(el("p", { "class": "intro" }, src));
      newestScan = data.scan ? data.scan.folder : null;
      var all = sortFindings(data.findings);
      var open = all.filter(function (f) { return f.state === "open"; });
      var bar = el("div", { "class": "fbar" });
      buttons(bar, [["open", "Open (" + open.length + ")"],
        ["resolved", "Resolved, last 30 days (" + (all.length - open.length) + ")"], ["all", "All"]],
        findingsFilter, function (v) { findingsFilter = v; findingsView(); });
      head.appendChild(bar);
      view.appendChild(head);
      var shown = all.filter(function (f) {
        return findingsFilter === "all" || (findingsFilter === "open") === (f.state === "open");
      });
      if (!shown.length) card(view, findingsFilter === "open" ? "Nothing open" : "Nothing here", "");
      shown.forEach(function (f) { view.appendChild(findingCard(f)); });
      if (data.usage && data.usage.length) {
        var more = el("details", { "class": "usage" });
        more.appendChild(el("summary", {}, "How often each check opened (last 30 days)"));
        var ul = el("ul");
        data.usage.slice(0, 15).forEach(function (r) { ul.appendChild(el("li", {}, usageText(r))); });
        more.appendChild(ul);
        view.appendChild(more);
      }
    }).catch(failed);
  }

  function findingCard(f) {
    var box = el("div", { "class": "fcard " + (f.state === "open" ? "open" : "resolved") });
    var top = el("button", { type: "button", "class": "ftop", "aria-expanded": "false" });
    top.appendChild(el("span", { "class": "sevpill " + (f.severity || "info") }, f.severity || "info"));
    top.appendChild(el("span", { "class": "ftitle" }, f.title || f.rule_id || f.key));
    if (f.subject) top.appendChild(el("span", { "class": "fsub" }, f.subject));
    top.appendChild(el("span", { "class": "fid" }, f.rule_id || ""));
    box.appendChild(top);
    var meta = [];
    if (f.first_seen) meta.push("first seen " + whenText(f.first_seen, clock));
    if (f.last_seen) meta.push("last seen " + whenText(f.last_seen, clock));
    if (f.state !== "open" && f.resolved_at) meta.push("resolved " + whenText(f.resolved_at, clock));
    if (f.times_opened > 1) meta.push("came back " + (f.times_opened - 1) + "×");
    if (f.muted) meta.push("muted");
    if (meta.length) box.appendChild(el("div", { "class": "fmeta" }, meta.join(" · ")));
    if (f.held) box.appendChild(el("div", { "class": "fmeta held" }, "Kept open: " + f.held));
    var body = el("div", { "class": "fbody" });
    body.style.display = "none";
    var t = f.text;
    if (t) {
      if (t.summary) body.appendChild(el("p", {}, t.summary));
      [["Evidence", t.evidence], ["How to fix", t.fix]].forEach(function (part) {
        if (!part[1] || !part[1].length) return;
        body.appendChild(el("div", { "class": "flabel" }, part[0]));
        var ul = el("ul");
        part[1].forEach(function (line) { ul.appendChild(el("li", {}, String(line))); });
        body.appendChild(ul);
      });
      if (t.scan && newestScan && t.scan !== newestScan && t.finished) {
        body.appendChild(el("p", { "class": "fmeta" }, "Details from the scan of " +
          whenText(Date.parse(t.finished) / 1000, clock) + " (the newest scan did not find it)."));
      }
      if (t.docs && DOCS.test(String(t.docs))) {
        body.appendChild(el("a", { href: String(t.docs), target: "_blank", rel: "noopener noreferrer" },
          "About this check (opens GitHub)"));
        body.appendChild(document.createTextNode(" · "));
      }
    } else {
      body.appendChild(el("p", { "class": "intro" }, "Not in the latest scan, so there are no details yet. " +
        "A new scan describes it and says how to fix it."));
    }
    // Only the check's ID goes into the link, nothing from the finding.
    body.appendChild(el("a", { href: wrongFindingUrl(f.rule_id), target: "_blank", rel: "noopener noreferrer" },
      "Was this finding wrong? (opens GitHub)"));
    box.appendChild(body);
    top.addEventListener("click", function () {
      var openNow = body.style.display === "none";
      body.style.display = openNow ? "" : "none";
      top.setAttribute("aria-expanded", openNow ? "true" : "false");
    });
    return box;
  }

  // ---- scan ----------------------------------------------------------------------

  var scanNetwork = 60; // seconds of network test; 0 skips it
  var scanTimer = null;

  function post(path, body) {
    var h = { "Content-Type": "application/json" };
    h[SESSION_HEADER] = token;
    return window.fetch(path, { method: "POST", headers: h, body: JSON.stringify(body || {}),
      cache: "no-store", credentials: "omit" }).then(function (r) {
      if (r.status === 403) throw new Error("session");
      return r.json().then(function (b) {
        if (!r.ok) { var e = new Error((b && b.error) || "HTTP " + r.status); e.body = b; throw e; }
        return b;
      });
    });
  }

  function scanView() {
    api("/api/scan").then(function (data) {
      if (current !== "scan") return;
      drawScan(data.scan);
      if (data.scan && data.scan.running) followScan();
    }).catch(failed);
  }

  function followScan() {
    if (scanTimer) return;
    scanTimer = setInterval(function () {
      api("/api/scan").then(function (data) {
        var s = data.scan;
        if (!s || !s.running) { clearInterval(scanTimer); scanTimer = null; refreshStatus(); }
        if (current === "scan") drawScan(s);
      }).catch(function (err) {
        clearInterval(scanTimer); scanTimer = null;
        if (isConnectionError(err)) lost(err);
      });
    }, 1000);
  }

  function drawScan(s) {
    view.textContent = "";
    var head = el("section", { "class": "vhead" });
    head.appendChild(el("h2", {}, "🔍 Scan"));
    head.appendChild(el("p", { "class": "intro" }, "Checks Blue Iris, Windows and the cameras, and writes a report. " +
      "It reads settings and logs and changes nothing. Most of the time is the network test, which pings each " +
      "camera, the router and the internet."));
    view.appendChild(head);
    var running = s && s.running;
    var bar = el("div", { "class": "fbar" });
    if (!running) {
      bar.appendChild(el("span", { "class": "flab" }, "Network test:"));
      buttons(bar, [[30, "30 s"], [60, "1 min"], [120, "2 min"], [0, "Skip"]], scanNetwork, function (v) {
        scanNetwork = v; drawScan(s);
      });
      var go = el("button", { type: "button", "class": "primary" }, "Start the scan");
      go.addEventListener("click", function () {
        go.disabled = true;
        post("/api/scan", scanNetwork ? { seconds: scanNetwork } : { network: false }).then(function (data) {
          drawScan(data.scan);
          followScan();
        }).catch(function (err) {
          if (isConnectionError(err)) return lost(err);
          if (err.body && err.body.scan) { drawScan(err.body.scan); followScan(); return; } // one already runs
          go.disabled = false;
          view.appendChild(el("p", { "class": "err" }, err.message));
        });
      });
      bar.appendChild(go);
    } else {
      var secs = Math.round(Date.now() / 1000 - s.started);
      bar.appendChild(el("span", { "class": "pill warn" }, "Running · " + Math.floor(secs / 60) + ":" +
        ("0" + secs % 60).slice(-2)));
      var stop = el("button", { type: "button" }, "Stop");
      stop.addEventListener("click", function () { stop.disabled = true; post("/api/scan/stop").catch(failed); });
      bar.appendChild(stop);
    }
    view.appendChild(bar);
    if (!s) return;
    if (!running) {
      var ok = s.code === 0;
      var done = el("div", { "class": "fbar" });
      done.appendChild(el("span", { "class": "pill " + (ok ? "ok" : "bad") }, s.stopped ? "Stopped" : ok
        ? "Finished " + whenText(s.finished, clock) : "The scan failed (exit code " + s.code + ")"));
      if (s.report) {
        var open = el("button", { type: "button", "class": "primary" }, "Open the report");
        open.addEventListener("click", function () { pendingReport = s.report; show("reports"); });
        done.appendChild(open);
        var fd = el("button", { type: "button" }, "See the findings");
        fd.addEventListener("click", function () { show("findings"); });
        done.appendChild(fd);
      }
      view.appendChild(done);
    }
    var out = el("pre", { "class": "scanlog" });
    out.textContent = s.lines.join("\n");
    view.appendChild(out);
    out.scrollTop = out.scrollHeight;
  }

  // ---- setup ---------------------------------------------------------------------

  function setupView(saved) {
    api("/api/setup").then(function (data) {
      if (current === "setup") drawSetup(data, saved);
    }).catch(failed);
  }

  function drawSetup(data, saved) {
    view.textContent = "";
    var head = el("section", { "class": "vhead" });
    head.appendChild(el("h2", {}, "⚙️ Setup"));
    head.appendChild(el("p", { "class": "intro" }, "What bi-doctor cannot find out by itself. Saved in " +
      "bi-doctor's own settings; nothing in Blue Iris is changed."));
    view.appendChild(head);
    var form = el("div", { "class": "form" });
    var conns = {};

    form.appendChild(el("h3", {}, "1. How is each camera connected?"));
    form.appendChild(el("p", { "class": "intro" }, "Wi-Fi and wired cameras drop for different reasons, " +
      "so the checks treat them differently."));
    if (!data.cameras.length) form.appendChild(el("p", { "class": "intro" }, "No cameras found in Blue Iris's settings."));
    data.cameras.forEach(function (c) {
      conns[c.key] = data.connections[c.key] || "unknown";
      var row = el("div", { "class": "frow" });
      row.appendChild(el("span", { "class": "fname" }, c.name));
      if (c.address) row.appendChild(el("span", { "class": "fsub" }, c.address));
      var g = el("span", { "class": "group" });
      [["wired", "🔌 Wired"], ["wifi", "📶 Wi-Fi"], ["unknown", "Not set"]].forEach(function (o) {
        var b = el("button", { type: "button", "class": conns[c.key] === o[0] ? "on" : "" }, o[1]);
        b.addEventListener("click", function () {
          conns[c.key] = o[0];
          Array.prototype.forEach.call(g.children, function (x) { x.className = ""; });
          b.className = "on";
        });
        g.appendChild(b);
      });
      row.appendChild(g);
      form.appendChild(row);
    });

    form.appendChild(el("h3", {}, "2. Where is this PC?"));
    form.appendChild(el("p", { "class": "intro" }, "Used to tell day from night (dawn and dusk). A US ZIP code, " +
      "or outside the US latitude, longitude from a map app. The ZIP code is looked up on this PC, not online."));
    var loc = data.location, now = "Not set";
    if (loc) now = loc.zip ? "ZIP " + loc.zip + " (about " + loc.latitude + ", " + loc.longitude + ")"
      : loc.latitude + ", " + loc.longitude + (loc.source === "blue-iris" ? " (from Blue Iris)" : "");
    else if (data.blue_iris_location) now = "Not set; Blue Iris has " + data.blue_iris_location.latitude + ", " +
      data.blue_iris_location.longitude + ", used if you leave this empty";
    form.appendChild(el("p", { "class": "fmeta" }, "Now: " + now));
    var locIn = el("input", { type: "text", "class": "tin", placeholder: "ZIP code, or 40.71, -74.01",
      maxlength: "60", "aria-label": "ZIP code or latitude, longitude" });
    form.appendChild(locIn);

    form.appendChild(el("h3", {}, "3. Clock"));
    var clk = data.clock;
    var cg = el("span", { "class": "group" });
    [["24h", "24 hours (14:05)"], ["12h", "12 hours (2:05 PM)"]].forEach(function (o) {
      var b = el("button", { type: "button", "class": clk === o[0] ? "on" : "" }, o[1]);
      b.addEventListener("click", function () {
        clk = o[0];
        Array.prototype.forEach.call(cg.children, function (x) { x.className = ""; });
        b.className = "on";
      });
      cg.appendChild(b);
    });
    form.appendChild(cg);
    form.appendChild(el("p", { "class": "fmeta" }, "Reports and this app use it at once; the monitor's own " +
      "findings and daily reports from its next start (when Windows restarts)."));

    var bar = el("div", { "class": "fbar" });
    var save = el("button", { type: "button", "class": "primary" }, "Save");
    var msg = el("span", { "class": saved ? "pill ok" : "" }, saved ? "Saved" : "");
    save.addEventListener("click", function () {
      save.disabled = true;
      msg.className = ""; msg.textContent = "";
      post("/api/setup", { connections: conns, location: locIn.value, clock: clk }).then(function (d) {
        clock = d.clock;
        dashLoaded = 0; // the dashboard shows the new tags and clock next time
        drawSetup(d, true);
      }).catch(function (err) {
        if (isConnectionError(err)) return lost(err);
        save.disabled = false;
        msg.className = "err"; msg.textContent = err.message;
      });
    });
    bar.appendChild(save);
    bar.appendChild(msg);
    form.appendChild(bar);
    view.appendChild(form);
  }

  // ---- notes ---------------------------------------------------------------------

  function notesView() {
    api("/api/notes").then(function (data) {
      if (current === "notes") drawNotes(data);
    }).catch(failed);
  }

  function drawNotes(data, error) {
    view.textContent = "";
    var head = el("section", { "class": "vhead" });
    head.appendChild(el("h2", {}, "📝 Notes"));
    head.appendChild(el("p", { "class": "intro" }, "A note goes on the monitor's timeline, for example " +
      "\"moved the Wi-Fi access point\", so you can match a change to what happened next."));
    view.appendChild(head);
    var form = el("div", { "class": "form" });
    if (!data.monitor) {
      form.appendChild(el("p", { "class": "intro" }, "Notes need the monitor: install it with bidoctor monitor install in an administrator window."));
      view.appendChild(form);
      return;
    }
    var txt = el("textarea", { "class": "tin", rows: "3", maxlength: "1000", placeholder: "What changed?",
      "aria-label": "Note" });
    form.appendChild(txt);
    var bar = el("div", { "class": "fbar" });
    bar.appendChild(el("span", { "class": "flab" }, "When:"));
    var when = el("input", { type: "datetime-local", "class": "tin short", "aria-label": "When (leave empty for now)" });
    bar.appendChild(when);
    bar.appendChild(el("span", { "class": "fmeta" }, "empty: now"));
    var add = el("button", { type: "button", "class": "primary" }, "Add note");
    add.addEventListener("click", function () {
      add.disabled = true;
      post("/api/notes", { text: txt.value, time: when.value }).then(function (d) {
        dashLoaded = 0; // the note shows on the dashboard's timeline next time
        drawNotes(d);
      }).catch(function (err) {
        if (isConnectionError(err)) return lost(err);
        add.disabled = false;
        msg.className = "err"; msg.textContent = err.message;
      });
    });
    bar.appendChild(add);
    var msg = el("span", { "class": error ? "err" : "" }, error || "");
    bar.appendChild(msg);
    form.appendChild(bar);
    view.appendChild(form);
    view.appendChild(el("h3", {}, "Recent notes (30 days)"));
    if (!data.notes.length) view.appendChild(el("p", { "class": "intro" }, "None yet."));
    var ul = el("ul", { "class": "notes" });
    data.notes.forEach(function (n) {
      var li = el("li");
      li.appendChild(el("span", { "class": "rwhen" }, whenText(n.ts, clock) + "  "));
      li.appendChild(document.createTextNode(n.text));
      ul.appendChild(li);
    });
    view.appendChild(ul);
  }

  // ---- reports -------------------------------------------------------------------

  var reportsFilter = "all";
  var KIND_LABEL = { scan: "🔍 Scan report", daily: "📅 Daily report", crash: "💥 Crash page" };

  function reportsView() {
    card(view, "Loading the reports");
    api("/api/reports").then(function (data) {
      if (current !== "reports") return;
      view.textContent = "";
      var head = el("section", { "class": "vhead" });
      head.appendChild(el("h2", {}, "📄 Reports"));
      head.appendChild(el("p", { "class": "intro" }, "Scan reports, the monitor's daily reports and crash pages, " +
        "newest first."));
      var bar = el("div", { "class": "fbar" });
      buttons(bar, [["all", "All"], ["scan", "Scans"], ["daily", "Daily"], ["crash", "Crashes"]], reportsFilter,
        function (v) { reportsFilter = v; reportsView(); });
      head.appendChild(bar);
      view.appendChild(head);
      var list = data.reports.filter(function (r) { return reportsFilter === "all" || r.kind === reportsFilter; });
      if (!list.length) card(view, "No reports yet", "Run a scan, or wait for the monitor's first daily report.");
      var ul = el("div", { "class": "rlist" });
      list.forEach(function (r) {
        var b = el("button", { type: "button", "class": "ritem" });
        b.appendChild(el("span", { "class": "rkind" }, KIND_LABEL[r.kind] || r.kind));
        b.appendChild(el("span", { "class": "rwhen" }, r.kind === "daily"
          ? new Date(r.ts * 1000).toDateString() : whenText(r.ts, clock)));
        b.addEventListener("click", function () { openReport(r.path); });
        ul.appendChild(b);
      });
      view.appendChild(ul);
    }).catch(failed);
  }

  /** The report with its own rule against scripts, as well as the frame's sandbox. */
  function noScripts(html) {
    var meta = "<meta http-equiv='Content-Security-Policy' content=\"script-src 'none'; object-src 'none'\">";
    var i = html.search(/<head[^>]*>/i);
    if (i < 0) return meta + html;
    var j = html.indexOf(">", i) + 1;
    return html.slice(0, j) + meta + html.slice(j);
  }

  /** A report inside the app: in a frame that runs no scripts, with its links to other
   * reports followed here and links to a check's GitHub page opened in a new tab. */
  function openReport(path) {
    api("/api/report?path=" + encodeURIComponent(path)).then(function (data) {
      if (current !== "reports") return;
      view.textContent = "";
      var bar = el("div", { "class": "fbar" });
      var back = el("button", { type: "button", "class": "back" }, "← Reports");
      back.addEventListener("click", reportsView);
      bar.appendChild(back);
      bar.appendChild(el("span", { "class": "intro" }, data.path));
      view.appendChild(bar);
      var frame = el("iframe", { "class": "report", sandbox: "allow-same-origin",
        title: "Report" });
      frame.srcdoc = noScripts(data.html);
      frame.addEventListener("load", function () {
        var d = frame.contentDocument;
        if (!d) return;
        frame.style.height = Math.max(400, d.documentElement.scrollHeight + 20) + "px";
        d.addEventListener("click", function (evt) {
          var a = evt.target && evt.target.closest ? evt.target.closest("a") : null;
          if (!a) return;
          evt.preventDefault();
          var to = reportLink(data.path, a.getAttribute("href"));
          if (to && to.path) openReport(to.path);
          else if (to && to.external) window.open(to.external, "_blank", "noopener,noreferrer");
        });
      });
      view.appendChild(frame);
    }).catch(failed);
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
    var one = /^#report=(.+)$/.exec(location.hash);
    if (one) {
      try {
        // "x" as the current report: the path is taken as given, then checked.
        var to = reportLink("x", decodeURIComponent(one[1]));
        if (to && to.path) pendingReport = to.path;
      } catch (e) { /* not a report address */ }
    }
    show(viewFromHash(location.hash));
    timers.push(setInterval(refreshStatus, 60000)); // also keeps the server from stopping
    timers.push(setInterval(function () { if (current === "dashboard") loadDashboard(false); }, DASHBOARD_EVERY));
  }
})(this);
