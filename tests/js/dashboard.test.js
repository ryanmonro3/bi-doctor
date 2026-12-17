// Tests for the pure helpers in src/bidoctor/dashboard/dashboard.js (run in CI with
// `node --test tests/js/dashboard.test.js`). The page code is not loaded: the file exports its helpers
// to Node and stops there.
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const h = require(path.join(__dirname, "..", "..", "src", "bidoctor", "dashboard", "dashboard.js"));

test("extent ignores nulls and non-numbers", () => {
  assert.deepEqual(h.extent([[null, 3, 1], [undefined, 7, NaN]]), [1, 7]);
  assert.equal(h.extent([[null], []]), null);
});

test("segments split at gaps and never bridge them", () => {
  assert.deepEqual(h.segments([1, 2, null, null, 5, 6, null], 0, 7), [[0, 2], [4, 6]]);
  assert.deepEqual(h.segments([1, 2, 3], 1, 3), [[1, 3]]);
  assert.deepEqual(h.segments([null, null], 0, 2), []);
});

test("nice ticks are round and cover the range", () => {
  assert.deepEqual(h.niceTicks(0, 100, 4), [0, 25, 50, 75, 100]);
  assert.deepEqual(h.niceTicks(0, 1, 2), [0, 0.5, 1]);
  assert.equal(h.niceMax(0), 1);
  assert.ok(h.niceMax(93) >= 93 && h.niceMax(93) <= 100);
});

test("time ticks fall on local hours, also across a clock change", () => {
  const base = Date.UTC(2026, 10, 1, 0, 0, 0) / 1000; // 1 Nov 2026 00:00 UTC
  // A zone at UTC-4 until 06:00 UTC, then UTC-5 (US Eastern, the end of daylight saving).
  const offset = (ts) => (ts < base + 6 * 3600 ? -4 : -5) * 3600;
  const { step, ticks } = h.timeTicks(base, base + 12 * 3600, 12, offset);
  assert.equal(step, 3600);
  ticks.forEach((t) => assert.equal(((t + offset(t)) % 3600 + 3600) % 3600, 0));
  const day = h.timeTicks(base, base + 30 * 86400, 8, () => 0);
  assert.equal(day.step, 7 * 86400);
});

test("numbers are short", () => {
  assert.equal(h.fmtNum(null), "–");
  assert.equal(h.fmtNum(0), "0");
  assert.equal(h.fmtNum(15), "15");
  assert.equal(h.fmtNum(15.175), "15.2");
  assert.equal(h.fmtNum(2.5), "2.5");
  assert.equal(h.fmtNum(3), "3");
  assert.equal(h.fmtNum(0.0123), "0.012");
  assert.equal(h.fmtNum(0.00073), "<0.01");
  assert.equal(h.fmtTick(0.0025), "0.0025");
  assert.equal(h.fmtTick(50), "50");
  assert.equal(h.fmtNum(12345), "12,345");
});

test("units: bytes per second as Mbit/s, MB as GB", () => {
  assert.deepEqual(h.display("B/s"), { unit: "Mbit/s", k: 8 / 1e6 });
  assert.equal(h.display("MB").unit, "GB");
  assert.deepEqual(h.display("%"), { unit: "%", k: 1 });
  assert.deepEqual(h.scaled([1e6, null], 8 / 1e6), [8, null]);
});

test("index range and zoom stay inside the range", () => {
  const r = { from: 0, to: 1440 * 60, step: 60, points: 1440 };
  assert.deepEqual(h.indexRange(r, 600, 1200), [10, 20]);
  assert.deepEqual(h.indexRange(r, -100, 1e9), [0, 1440]);
  assert.deepEqual(h.clampView(100, 110, r, 600), [0, 600]); // widened, then kept inside
  assert.deepEqual(h.clampView(86000, 90000, r, 600), [82400, 86400]);
});

test("outage bands pair a camera going down with it coming back", () => {
  const ev = [
    { ts: 10, kind: "camera_down", subject: "camera:a" },
    { ts: 20, kind: "camera_down", subject: "camera:b" },
    { ts: 30, kind: "camera_up", subject: "camera:a" },
    { ts: 40, kind: "camera_down", subject: "camera:a" },
    { ts: 50, kind: "camera_down_ended", subject: "camera:a" },
    { ts: 60, kind: "camera_down", subject: "camera:a" },
  ];
  assert.deepEqual(h.outageBands(ev, "camera:a", 100), [[10, 30], [40, 50], [60, 100]]);
  assert.deepEqual(h.outageBands(ev, "camera:b", 100), [[20, 100]]);
});

test("hour-of-day profile and counts use the local hour", () => {
  const r = { from: 0, to: 48 * 3600, step: 3600, points: 48 };
  const values = Array.from({ length: 48 }, (_, i) => (i % 24 === 9 ? 10 : 0));
  const hourOf = (ts) => Math.floor(ts / 3600) % 24;
  const prof = h.hourProfile(r, values, 0, 48 * 3600, hourOf);
  assert.equal(prof[9], 10);
  assert.equal(prof[3], 0);
  const counts = h.countByHour([9 * 3600, 9 * 3600 + 5, 33 * 3600, 3600], hourOf);
  assert.equal(counts[9], 3);
  assert.equal(counts[1], 1);
});

test("value at a time, and gaps read as null", () => {
  const r = { from: 0, to: 300, step: 60, points: 5 };
  assert.equal(h.valueAt(r, [1, null, 3, 4, 5], 130), 3);
  assert.equal(h.valueAt(r, [1, null, 3, 4, 5], 61), null);
  assert.equal(h.valueAt(r, [1, null, 3, 4, 5], 999), null);
});

test("only relative report links are allowed", () => {
  assert.ok(h.safeHref("../daily/2026-12-01/daily.html"));
  assert.ok(!h.safeHref("javascript:alert(1)"));
  assert.ok(!h.safeHref("JavaScript:alert(1)"));
  assert.ok(!h.safeHref("https://example.com/"));
  assert.ok(!h.safeHref("file:///C:/x"));
  assert.ok(!h.safeHref("/etc/passwd"));
  assert.ok(!h.safeHref("\\\\server\\share"));
  assert.ok(!h.safeHref(""));
  assert.ok(!h.safeHref(null));
});

test("stats: mean, lowest and highest of the values in view", () => {
  const s = h.stats([1, null, 3, 8, undefined, 2], 0, 5);
  assert.equal(s.mean, 4);
  assert.equal(s.max, 8);
  assert.equal(s.min, 1);
  assert.equal(s.n, 3);
  assert.equal(h.stats([null, null], 0, 2).mean, null);
});

test("overlap counts only the part of each stretch inside the period", () => {
  assert.equal(h.overlap([[0, 100], [150, 300]], 50, 200), 100);
  assert.equal(h.overlap([[0, 10]], 20, 30), 0);
  assert.equal(h.overlap([], 0, 10), 0);
});

test("worst hour is the hour with the highest value", () => {
  const p = Array.from({ length: 24 }, () => 1);
  p[9] = 7;
  p[13] = null;
  assert.equal(h.worstHour(p), 9);
  assert.equal(h.worstHour(Array.from({ length: 24 }, () => null)), null);
});

test("the offset in force at a time, across a clock change", () => {
  const offs = [[0, -14400], [1000, -18000]];
  assert.equal(h.offsetAt(offs, -50), -14400); // before the list: its first offset
  assert.equal(h.offsetAt(offs, 999), -14400);
  assert.equal(h.offsetAt(offs, 1000), -18000);
  assert.equal(h.offsetAt([], 5), null);
  assert.equal(h.offsetAt(undefined, 5), null);
});

test("findings seen in a period: by severity, then most recently seen", () => {
  const order = { high: 0, medium: 1, low: 2, info: 3 };
  const f = [
    { key: "a", severity: "low", last_seen: 900, state: "open" },
    { key: "b", severity: "high", last_seen: 500, state: "resolved" },
    { key: "c", severity: "high", last_seen: 950, state: "open" },
    { key: "d", severity: "medium", last_seen: 100, state: "resolved" }, // too old
    { key: "e", severity: "medium", last_seen: 50, state: "open", held: "no log" }, // held: listed
  ];
  assert.deepEqual(h.findingsSeen(f, 400, order).map((x) => x.key), ["c", "b", "e", "a"]);
  assert.deepEqual(h.findingsSeen(f, 2000, order).map((x) => x.key), ["e"]);
});

test("times and hours on a 24-hour or a 12-hour clock", () => {
  assert.equal(h.clockText(14, 5, "24h"), "14:05");
  assert.equal(h.clockText(7, 0, "24h"), "07:00");
  assert.equal(h.clockText(14, 5, "12h"), "2:05 PM");
  assert.equal(h.clockText(0, 30, "12h"), "12:30 AM");
  assert.equal(h.clockText(12, 0, "12h"), "12:00 PM");
  assert.deepEqual([0, 6, 12, 21].map((x) => h.hourText(x, "24h")), ["00", "06", "12", "21"]);
  assert.deepEqual([0, 6, 12, 21].map((x) => h.hourText(x, "12h")), ["12a", "6a", "12p", "9p"]);
});

test("gauge geometry: a half circle from the left, over the top, to the right", () => {
  const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-9, a + " vs " + b);
  const [x0, y0] = h.gaugePoint(100, 100, 50, 0);
  near(x0, 50); near(y0, 100);
  const [xm, ym] = h.gaugePoint(100, 100, 50, 0.5);
  near(xm, 100); near(ym, 50);
  const [x1, y1] = h.gaugePoint(100, 100, 50, 1.7); // clamped to the end
  near(x1, 150); near(y1, 100);
  assert.equal(h.gaugeArc(100, 100, 50, 0, 1), "M50.00 100.00 A50 50 0 0 1 150.00 100.00");
});

test("gauge levels, highest of several series, last value in a range", () => {
  assert.equal(h.level(null, 80, 90), "none");
  assert.equal(h.level(79.9, 80, 90), "ok");
  assert.equal(h.level(80, 80, 90), "warn");
  assert.equal(h.level(95, 80, 90), "bad");
  assert.deepEqual(h.pointwiseMax([[1, null, 3, null], [2, 5, null, null]]), [2, 5, 3, null]);
  assert.deepEqual(h.pointwiseMax([[1, 2], null]), [1, 2]);
  assert.equal(h.lastValue([1, 2, null, 4, null], 0, 5), 4);
  assert.equal(h.lastValue([1, 2, null, 4, null], 0, 3), 2);
  assert.equal(h.lastValue([null, null], 0, 2), null);
});

test("theme: auto follows Windows, a choice wins", () => {
  assert.equal(h.themeOf("auto", true), "dark");
  assert.equal(h.themeOf("auto", false), "light");
  assert.equal(h.themeOf("light", true), "light");
  assert.equal(h.themeOf("dark", false), "dark");
  assert.equal(h.themeOf("purple", false), "light");
});
test("bursts: marks close together become one, with counts by label", () => {
  const b = h.bursts([[100, "a"], [130, "a"], [160, "b"], [2000, "a"]], 600);
  assert.equal(b.length, 2);
  assert.deepEqual(b[0], { from: 100, to: 160, count: 3, labels: { a: 2, b: 1 } });
  assert.deepEqual(b[1], { from: 2000, to: 2000, count: 1, labels: { a: 1 } });
  assert.deepEqual(h.bursts([], 600), []);
});
test("trend rows: only what moved, worse first, the biggest change first", () => {
  const rows = [
    { subject: "camera:a", verdict: "same", change_pct: 2, direction: "flat" },
    { subject: "camera:b", verdict: "better", change_pct: -60, direction: "down" },
    { subject: "camera:c", verdict: "worse", change_pct: 30, direction: "up" },
    { subject: "camera:d", verdict: "worse", change_pct: null, direction: "up" },
    { subject: "camera:e", verdict: "worse", change_pct: 120, direction: "up" },
    { subject: "camera:f", verdict: "changed", change_pct: 10, direction: "up" },
  ];
  assert.deepEqual(h.trendOrder(rows).map((r) => r.subject),
    ["camera:d", "camera:e", "camera:c", "camera:f", "camera:b"]);
  assert.deepEqual(h.trendOrder(undefined), []);
  assert.equal(h.trendChange({ direction: "up" }), "↑ new"); // a document without change_pct
});
test("trend change text: arrow and percent, or new", () => {
  assert.equal(h.trendChange({ direction: "up", change_pct: 35 }), "↑ +35%");
  assert.equal(h.trendChange({ direction: "down", change_pct: -20 }), "↓ -20%");
  assert.equal(h.trendChange({ direction: "up", change_pct: null }), "↑ new");
});
test("change summary: counts, the window, crashes, and too soon", () => {
  const rows = [{ verdict: "worse" }, { verdict: "worse" }, { verdict: "better" }];
  assert.equal(h.changeSummary({ window_days: 7, rows: rows, same: 20, crashes_before: 0, crashes_after: 0 }),
    "2 worse, 1 better, 20 about the same (7 days each side)");
  assert.equal(h.changeSummary({ window_days: 3, rows: [], same: 5, crashes_before: 1, crashes_after: 3 }),
    "5 about the same (3 days each side); crashes: 1 before, 3 after");
  assert.equal(h.changeSummary({ window_days: 1, rows: [], same: 0 }), "Not enough days of data on both sides to say (2 are needed).");
});

test("camera health: findings and the last day's stream losses", () => {
  const open = (key, severity, muted = false) => ({ key, severity, muted, spans: [[100, null]] });
  const now = 1_000_000;
  const loss = (n, subject = "camera:a", ts = now - 100) =>
    Array.from({ length: n }, () => ({ kind: "stream_loss", subject, ts }));
  assert.deepEqual(h.cameraHealth("camera:a", [], [], now), { state: "normal", reasons: [] });
  assert.equal(h.cameraHealth("camera:a", [open("NET-001@camera:a", "high")], [], now).state, "critical");
  assert.equal(h.cameraHealth("camera:a", [open("NET-003@camera:a", "medium")], [], now).state, "warning");
  assert.equal(h.cameraHealth("camera:a", [open("NET-003@camera:a", "low")], [], now).state, "normal");
  assert.equal(h.cameraHealth("camera:a", [open("NET-001@camera:a", "high", true)], [], now).state, "normal");
  assert.equal(h.cameraHealth("camera:a", [open("NET-001@camera:b", "high")], [], now).state, "normal");
  assert.equal(h.cameraHealth("camera:a", [], loss(9), now).state, "normal");
  const w = h.cameraHealth("camera:a", [], loss(10), now);
  assert.deepEqual(w, { state: "warning", reasons: ["10 stream losses in 24 hours"] });
  assert.equal(h.cameraHealth("camera:a", [], loss(20, "camera:a", now - 90000), now).state, "normal");
  const closed = { key: "NET-001@camera:a", severity: "high", muted: false, spans: [[100, 200]] };
  assert.equal(h.cameraHealth("camera:a", [closed], [], now).state, "normal");
});
test("PC uptime: when it started, from the last number, and how long to now", () => {
  // Hourly values 0..: a point every 60 s from t=1000; the last number (index 2) is 5 hours
  // at t=1120, so Windows started at 1120 - 18000 = -16880.
  const u = h.uptimeNow([4.99, 5, 5.0, null], 1000, 60, 2000);
  assert.equal(u.since, 1120 - 5 * 3600);
  assert.equal(u.seconds, 2000 - u.since);
  assert.equal(h.uptimeNow([null, null], 0, 60, 100), null);
  assert.equal(h.uptimeNow([], 0, 60, 100), null);
});
test("Blue Iris running: since its last start, not after a stop", () => {
  const ev = (kind, ts) => ({ kind, ts, subject: "" });
  assert.deepEqual(h.runningSince([ev("bi_started", 100), ev("bi_started", 500)], 900),
    { since: 500, seconds: 400 });
  assert.deepEqual(h.runningSince([ev("bi_started", 100), ev("bi_restarted_after_crash", 700)], 900),
    { since: 700, seconds: 200 });
  assert.equal(h.runningSince([ev("bi_started", 100), ev("bi_stopped", 300)], 900), null);
  assert.deepEqual(h.runningSince([ev("bi_stopped", 100), ev("bi_started", 100)], 900),
    { since: 100, seconds: 800 }); // a restart logs both in the same second
  assert.equal(h.runningSince([], 900), null);
  assert.equal(h.runningSince(undefined, 900), null);
});
