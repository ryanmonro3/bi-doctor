// Tests for the pure helpers in src/bidoctor/app/app.js (run in CI with Node.js).
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const h = require(path.join(__dirname, "..", "..", "src", "bidoctor", "app", "app.js"));

test("open findings in severity order, only those there are", () => {
  assert.equal(h.findingsText({ high: 2, medium: 3, low: 0 }), "2 high, 3 medium");
  assert.equal(h.findingsText({ info: 1, critical: 1 }), "1 critical, 1 info");
  assert.equal(h.findingsText({}), "none");
  assert.equal(h.findingsText(null), "none");
});

test("how long ago, in words", () => {
  assert.equal(h.agoText(null), "never");
  assert.equal(h.agoText(30), "just now");
  assert.equal(h.agoText(300), "5 min ago");
  assert.equal(h.agoText(3 * 3600), "3 h ago");
  assert.equal(h.agoText(3 * 86400), "3 days ago");
});

test("the monitor line and its level", () => {
  const now = 100000;
  assert.deepEqual(h.monitorText({ now, newest_sample: now - 240, monitor: { state: "running" } }),
    ["Monitor running · data 4 min ago", "ok"]);
  assert.equal(h.monitorText({ now, newest_sample: now - 3600, monitor: { state: "running" } })[1], "warn");
  assert.equal(h.monitorText({ now, newest_sample: now - 60, monitor: { state: "stopped" } })[1], "bad");
  assert.deepEqual(h.monitorText({ now, monitor: { state: "never", task_installed: false } }),
    ["Monitor not installed", "warn"]);
  assert.deepEqual(h.monitorText({ now, monitor: { state: "never", task_installed: true } }),
    ["Monitor has not run yet", "warn"]);
});

test("the view named in the address, or the dashboard", () => {
  assert.equal(h.viewFromHash("#findings"), "findings");
  assert.equal(h.viewFromHash("scan"), "scan");
  assert.equal(h.viewFromHash(""), "dashboard");
  assert.equal(h.viewFromHash("#7d"), "dashboard");
  assert.equal(h.viewFromHash("#<img>"), "dashboard");
  assert.deepEqual(h.VIEWS.map((v) => v[0]), ["dashboard", "findings", "reports", "scan", "setup", "notes"]);
});

test("links inside a report: other reports, a check's page, nothing else", () => {
  const daily = "daily/2026-12-09/daily.html";
  assert.deepEqual(h.reportLink(daily, "../../crashes/20261209-174120/crash.html"),
    { path: "crashes/20261209-174120/crash.html" });
  assert.deepEqual(h.reportLink("crashes/20261209-174120/crash.html", "../../daily/2026-12-09/daily.html#x"),
    { path: "daily/2026-12-09/daily.html" });
  assert.deepEqual(h.reportLink(daily, "https://github.com/ryanmonro3/bi-doctor/blob/main/docs/rules/NET-001.md"),
    { external: "https://github.com/ryanmonro3/bi-doctor/blob/main/docs/rules/NET-001.md" });
  for (const bad of ["../../../config/config.json", "../../dashboard/20261209-120000/dashboard.html",
    "javascript:alert(1)", "https://evil.example/", "http://github.com/x", "/api/status", "#top",
    "file:///C:/Windows/win.ini", "..\\..\\x", "../../crashes/20261209-174120/crash.json", "", null]) {
    assert.equal(h.reportLink(daily, bad), null, String(bad));
  }
});

test("local times on either clock", () => {
  const ts = new Date(2026, 11, 9, 16, 5).getTime() / 1000;
  assert.equal(h.whenText(ts, "24h"), "Dec 9, 16:05");
  assert.equal(h.whenText(ts, "12h"), "Dec 9, 4:05 PM");
  assert.equal(h.whenText(new Date(2026, 11, 9, 0, 30).getTime() / 1000, "12h"), "Dec 9, 12:30 AM");
  assert.equal(h.whenText(null, "24h"), "–");
});

test("findings: open first, then by severity, then most recently seen", () => {
  const list = [
    { key: "a", state: "resolved", severity: "high", last_seen: 9 },
    { key: "b", state: "open", severity: "low", last_seen: 9 },
    { key: "c", state: "open", severity: "high", last_seen: 1 },
    { key: "d", state: "open", severity: "high", last_seen: 5 },
  ];
  assert.deepEqual(h.sortFindings(list).map((f) => f.key), ["d", "c", "b", "a"]);
});

test("one report in the address opens the reports view", () => {
  assert.equal(h.viewFromHash("#report=daily%2F2026-12-09%2Fdaily.html"), "reports");
});


test("only bi-doctor's own GitHub pages open from a report", () => {
  assert.equal(h.reportLink("daily/2026-12-09/daily.html", "https://github.com/someone/else/blob/main/x.md"), null);
  assert.deepEqual(h.reportLink("x", "https://github.com/ryanmonro3/bi-doctor/blob/main/docs/rules/DB-001.md#how-to-fix"),
    { external: "https://github.com/ryanmonro3/bi-doctor/blob/main/docs/rules/DB-001.md#how-to-fix" });
});

test("the wrong-finding link carries only a check ID, and is followed like the docs links", () => {
  const base = "https://github.com/ryanmonro3/bi-doctor/issues/new?template=wrong-finding.yml";
  assert.equal(h.wrongFindingUrl("NET-001"), base + "&title=Wrong+finding%3A+NET-001");
  assert.equal(h.wrongFindingUrl("<script>"), base);
  assert.equal(h.wrongFindingUrl("Pool Cam"), base);
  assert.deepEqual(h.reportLink("scan-20261201-100000/findings.html", h.wrongFindingUrl("NET-001")),
    { external: h.wrongFindingUrl("NET-001") });
  assert.equal(h.reportLink("scan-20261201-100000/findings.html",
    "https://github.com/ryanmonro3/bi-doctor/issues/new?template=other.yml"), null);
});
test("usage text", () => {
  assert.equal(h.usageText({ rule_id: "NET-003", opened: 14, days_open: 62, muted_now: 4 }),
    "NET-003: opened 14 times, 62 days open in all, 4 muted now");
  assert.equal(h.usageText({ rule_id: "SEC-001", opened: 1, days_open: 0.5, muted_now: 0 }),
    "SEC-001: opened once, 0.5 days open in all");
  assert.equal(h.usageText({ rule_id: "SEC-002", opened: 2, days_open: 1, muted_now: 0 }),
    "SEC-002: opened 2 times, 1 day open in all");
});
