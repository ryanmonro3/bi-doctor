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
