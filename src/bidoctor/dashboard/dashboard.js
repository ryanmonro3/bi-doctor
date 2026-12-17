/* bi-doctor dashboard: draws the embedded bi-doctor/dashboard document (schema 1).
 *
 * No libraries and nothing loaded from elsewhere. Data from the document is only ever
 * put into the page as text (textContent) or SVG attributes, never as HTML.
 * The pure helpers at the top are tested with Node.js (tests/js/dashboard.test.js).
 */
(function (root) {
  "use strict";

  // ---------------------------------------------------------------- pure helpers

  var HOUR = 3600, DAY = 86400;

  /** [min, max] of the non-null numbers in several arrays, or null if there are none. */
  function extent(arrays) {
    var lo = Infinity, hi = -Infinity;
    for (var a = 0; a < arrays.length; a++) {
      var arr = arrays[a] || [];
      for (var i = 0; i < arr.length; i++) {
        var v = arr[i];
        if (v === null || v === undefined || !isFinite(v)) continue;
        if (v < lo) lo = v;
        if (v > hi) hi = v;
      }
    }
    return lo === Infinity ? null : [lo, hi];
  }

  /** Runs of consecutive non-null values in values[i0..i1): [[start, end], ...], end exclusive.
   * A null is a gap: lines are never drawn across it. */
  function segments(values, i0, i1) {
    var out = [], start = -1;
    for (var i = i0; i < i1; i++) {
      var ok = values[i] !== null && values[i] !== undefined;
      if (ok && start < 0) start = i;
      if (!ok && start >= 0) { out.push([start, i]); start = -1; }
    }
    if (start >= 0) out.push([start, i1]);
    return out;
  }

  /** About n round tick values covering [lo, hi]. */
  function niceTicks(lo, hi, n) {
    if (!(hi > lo)) return [lo];
    var raw = (hi - lo) / Math.max(n, 1);
    var mag = Math.pow(10, Math.floor(Math.log(raw) / Math.LN10));
    var step = mag;
    var steps = [1, 2, 2.5, 5, 10];
    for (var s = 0; s < steps.length; s++) {
      if (steps[s] * mag >= raw) { step = steps[s] * mag; break; }
    }
    var out = [];
    for (var t = Math.ceil(lo / step) * step; t <= hi + step * 1e-9; t += step) {
      out.push(Math.round(t / step) * step);
    }
    return out;
  }

  /** The upper end of a y axis: a round number at or above hi (0 stays 1). */
  function niceMax(hi) {
    if (!(hi > 0)) return 1;
    var t = niceTicks(0, hi, 4);
    var top = t[t.length - 1];
    return top >= hi ? top : top + (t.length > 1 ? t[1] - t[0] : top);
  }

  /** Time ticks between from and to (UTC seconds) at a step that gives at most maxTicks,
   * aligned to local clock hours. offset(ts) gives the local UTC offset in seconds. */
  function timeTicks(from, to, maxTicks, offset) {
    var steps = [HOUR, 2 * HOUR, 3 * HOUR, 6 * HOUR, 12 * HOUR, DAY, 2 * DAY, 7 * DAY];
    var step = steps[steps.length - 1];
    for (var s = 0; s < steps.length; s++) {
      if ((to - from) / steps[s] <= maxTicks) { step = steps[s]; break; }
    }
    var out = [];
    var off = offset ? offset(from) : 0;
    var t = Math.ceil((from + off) / step) * step - off;
    for (; t <= to; t += step) {
      var o = offset ? offset(t) : 0;
      out.push(t + (off - o)); // keep ticks on local hours across a clock change
    }
    return { step: step, ticks: out };
  }

  /** A short number: 3 significant figures, no exponent for ordinary values. */
  function fmtNum(v) {
    if (v === null || v === undefined || !isFinite(v)) return "–";
    var a = Math.abs(v);
    if (a === 0) return "0";
    if (a >= 1000) return Math.round(v).toLocaleString("en-US");
    if (a >= 100) return v.toFixed(0);
    if (a >= 10) return v.toFixed(1).replace(/\.0$/, "");
    if (a >= 1) return v.toFixed(2).replace(/0$/, "").replace(/\.0$/, "");
    if (a < 0.01) return v < 0 ? "-<0.01" : "<0.01"; // a few lost pings in a week, not 0
    return v.toPrecision(2);
  }

  /** An axis label: like fmtNum, but small round values are shown exactly. */
  function fmtTick(v) {
    var a = Math.abs(v);
    return a > 0 && a < 0.01 ? String(Number(v.toPrecision(2))) : fmtNum(v);
  }

  /** How a stored unit is shown: bytes per second as Mbit/s, MB as GB. */
  var UNITS = {
    "B/s": { unit: "Mbit/s", k: 8 / 1e6 },
    "MB": { unit: "GB", k: 1 / 1024 },
  };

  function display(unit) {
    return UNITS[unit] || { unit: unit || "", k: 1 };
  }

  function scaled(values, k) {
    if (!values || k === 1) return values;
    var out = new Array(values.length);
    for (var i = 0; i < values.length; i++) out[i] = values[i] === null ? null : values[i] * k;
    return out;
  }

  /** Indexes [i0, i1) of a range's grid that fall inside the view [vFrom, vTo). */
  function indexRange(range, vFrom, vTo) {
    var i0 = Math.max(0, Math.floor((vFrom - range.from) / range.step));
    var i1 = Math.min(range.points, Math.ceil((vTo - range.from) / range.step));
    return [i0, Math.max(i0, i1)];
  }

  /** Keep a zoomed view inside the range and at least minSpan seconds wide. */
  function clampView(vFrom, vTo, range, minSpan) {
    var a = Math.min(vFrom, vTo), b = Math.max(vFrom, vTo);
    if (b - a < minSpan) { var mid = (a + b) / 2; a = mid - minSpan / 2; b = mid + minSpan / 2; }
    if (a < range.from) { b += range.from - a; a = range.from; }
    if (b > range.to) { a -= b - range.to; b = range.to; }
    return [Math.max(a, range.from), Math.min(b, range.to)];
  }

  /** Outages of one camera as [from, to] bands: camera_down until camera_up or
   * camera_down_ended (or the end, if still down). Events are sorted by time. */
  function outageBands(events, subject, end) {
    var out = [], down = null;
    for (var i = 0; i < events.length; i++) {
      var e = events[i];
      if (e.subject !== subject) continue;
      if (e.kind === "camera_down" && down === null) down = e.ts;
      else if ((e.kind === "camera_up" || e.kind === "camera_down_ended") && down !== null) {
        out.push([down, e.ts]);
        down = null;
      }
    }
    if (down !== null) out.push([down, end]);
    return out;
  }

  /** Per local hour of the day (0-23): the mean of a series' values in [vFrom, vTo).
   * hourOf(ts) gives the local hour. */
  function hourProfile(range, values, vFrom, vTo, hourOf) {
    var sum = [], cnt = [];
    for (var h = 0; h < 24; h++) { sum.push(0); cnt.push(0); }
    for (var i = 0; i < range.points; i++) {
      var ts = range.from + i * range.step;
      var v = values[i];
      if (ts < vFrom || ts >= vTo || v === null || v === undefined) continue;
      var hr = hourOf(ts);
      sum[hr] += v; cnt[hr] += 1;
    }
    return sum.map(function (s, k) { return cnt[k] ? s / cnt[k] : null; });
  }

  /** How many of the timestamps fall in each local hour of the day. */
  function countByHour(timestamps, hourOf) {
    var out = [];
    for (var h = 0; h < 24; h++) out.push(0);
    for (var i = 0; i < timestamps.length; i++) out[hourOf(timestamps[i])] += 1;
    return out;
  }

  /** The value of values at time t on a range's grid, or null. */
  function valueAt(range, values, t) {
    var i = Math.floor((t - range.from) / range.step);
    if (i < 0 || i >= range.points) return null;
    var v = values[i];
    return v === undefined ? null : v;
  }

  /** Mean and largest of the non-null values in values[i0..i1), and how many there were. */
  function stats(values, i0, i1) {
    var sum = 0, n = 0, max = null, min = null;
    for (var i = i0; i < i1; i++) {
      var v = values[i];
      if (v === null || v === undefined || !isFinite(v)) continue;
      sum += v; n += 1;
      if (max === null || v > max) max = v;
      if (min === null || v < min) min = v;
    }
    return { mean: n ? sum / n : null, max: max, min: min, n: n };
  }

  /** Seconds of the stretches [[a, b], ...] that fall inside [from, to). */
  function overlap(stretches, from, to) {
    var total = 0;
    for (var i = 0; i < stretches.length; i++) {
      var a = Math.max(from, stretches[i][0]), b = Math.min(to, stretches[i][1]);
      if (b > a) total += b - a;
    }
    return total;
  }

  /** The hour of the day (0-23) with the largest value in a 24-value profile, or null. */
  function worstHour(profile) {
    var best = null;
    for (var h = 0; h < profile.length; h++) {
      if (profile[h] !== null && (best === null || profile[h] > profile[best])) best = h;
    }
    return best;
  }

  /** A clock time: "14:05" (24h) or "2:05 PM" (12h). */
  function clockText(h, m, clock) {
    var mm = ("0" + m).slice(-2);
    if (clock === "12h") return (h % 12 || 12) + ":" + mm + " " + (h < 12 ? "AM" : "PM");
    return ("0" + h).slice(-2) + ":" + mm;
  }

  /** An hour of the day as an axis label: "06" (24h) or "6a" (12h). */
  function hourText(h, clock) {
    if (clock === "12h") return (h % 12 || 12) + (h < 12 ? "a" : "p");
    return ("0" + h).slice(-2);
  }

  /** A point on a gauge: fraction f (0 to 1) of a half circle from the left, over the top,
   * to the right, centred on (cx, cy) with radius r. */
  function gaugePoint(cx, cy, r, f) {
    var a = Math.PI * (1 - Math.max(0, Math.min(1, f)));
    return [cx + r * Math.cos(a), cy - r * Math.sin(a)];
  }

  /** SVG path of a gauge arc from fraction f0 to f1. */
  function gaugeArc(cx, cy, r, f0, f1) {
    var p0 = gaugePoint(cx, cy, r, f0), p1 = gaugePoint(cx, cy, r, f1);
    return "M" + p0[0].toFixed(2) + " " + p0[1].toFixed(2) + " A" + r + " " + r + " 0 0 1 " +
      p1[0].toFixed(2) + " " + p1[1].toFixed(2);
  }

  /** "ok", "warn" or "bad" for a value against two limits; "none" without a value. */
  function level(value, warn, bad) {
    if (value === null || value === undefined) return "none";
    return value >= bad ? "bad" : value >= warn ? "warn" : "ok";
  }

  /** The highest of several arrays at each index (nulls ignored; null where all are). */
  function pointwiseMax(arrays) {
    var n = Math.max.apply(null, arrays.map(function (a) { return a ? a.length : 0; }).concat([0]));
    var out = [];
    for (var i = 0; i < n; i++) {
      var best = null;
      arrays.forEach(function (a) {
        var v = a ? a[i] : null;
        if (typeof v === "number" && (best === null || v > best)) best = v;
      });
      out.push(best);
    }
    return out;
  }

  /** The last number in values[i0..i1), or null. */
  function lastValue(values, i0, i1) {
    for (var i = Math.min(i1, values.length) - 1; i >= Math.max(0, i0); i--) {
      if (typeof values[i] === "number") return values[i];
    }
    return null;
  }

  /** Marks [[ts, label], ...] (sorted by time) grouped into bursts: a mark less than
   * ``within`` seconds after the one before joins its burst. Each burst is
   * {from, to, count, labels: {label: count}}. */
  function bursts(marks, within) {
    var out = [];
    marks.forEach(function (m) {
      var b = out[out.length - 1];
      if (!b || m[0] - b.to > within) {
        b = { from: m[0], to: m[0], count: 0, labels: {} };
        out.push(b);
      }
      b.to = m[0];
      b.count += 1;
      b.labels[m[1]] = (b.labels[m[1]] || 0) + 1;
    });
    return out;
  }

  /** The theme to draw: "dark" or "light", from the choice ("auto", "light", "dark") and,
   * for "auto", whether Windows (the browser) prefers dark. */
  function themeOf(choice, prefersDark) {
    if (choice === "dark" || choice === "light") return choice;
    return prefersDark ? "dark" : "light";
  }

  /** The UTC offset (seconds) in force at ts, from [[from_ts, offset], ...] sorted by time;
   * null when the list is empty. */
  function offsetAt(offsets, ts) {
    if (!offsets || !offsets.length) return null;
    var off = offsets[0][1];
    for (var i = 0; i < offsets.length && offsets[i][0] <= ts; i++) off = offsets[i][1];
    return off;
  }

  /** Which findings to list for a period: seen at or after the cutoff, or still open but
   * not checked lately (held). Sorted by severity, then most recently seen. */
  function findingsSeen(findings, cutoff, order) {
    return findings.filter(function (f) {
      return (f.last_seen !== undefined && f.last_seen >= cutoff) || (f.held && f.state === "open");
    }).sort(function (a, b) {
      return ((order[a.severity] !== undefined ? order[a.severity] : 9) -
        (order[b.severity] !== undefined ? order[b.severity] : 9)) || (b.last_seen - a.last_seen);
    });
  }

  /** A link target the page may use: a relative path, no scheme, no leading slash. */
  function safeHref(href) {
    return typeof href === "string" && href.length > 0 && !/^[a-z][a-z0-9+.-]*:/i.test(href) &&
      href.charAt(0) !== "/" && href.charAt(0) !== "\\";
  }

  /** Trend rows that moved (not "same"), worse first, then changed, then better; within a
   * group the biggest relative change first (a new value, with no earlier one, counts as
   * the biggest). */
  function trendOrder(rows) {
    var rank = { worse: 0, changed: 1, better: 2 };
    return (rows || []).filter(function (r) { return rank[r.verdict] !== undefined; })
      .sort(function (a, b) {
        var size = function (r) { return r.change_pct == null ? Infinity : Math.abs(r.change_pct); };
        return (rank[a.verdict] - rank[b.verdict]) || (size(b) - size(a)) ||
          (a.subject < b.subject ? -1 : a.subject > b.subject ? 1 : 0);
      });
  }
  /** "+35%" or "new" (it was zero before), with the arrow. */
  function trendChange(r) {
    var arrow = r.direction === "up" ? "↑" : r.direction === "down" ? "↓" : "→";
    var pct = r.change_pct == null ? "new" : (r.change_pct > 0 ? "+" : "") + r.change_pct + "%";
    return arrow + " " + pct;
  }
  /** "2 worse, 1 better, 20 about the same", or why there is nothing to say yet. */
  function changeSummary(c) {
    if (!c.window_days || c.window_days < 2) return "Not enough days of data on both sides to say (2 are needed).";
    var n = function (v) { return c.rows.filter(function (r) { return r.verdict === v; }).length; };
    var parts = [];
    if (n("worse")) parts.push(n("worse") + " worse");
    if (n("better")) parts.push(n("better") + " better");
    if (n("changed")) parts.push(n("changed") + " changed");
    parts.push(c.same + " about the same");
    var s = parts.join(", ") + " (" + c.window_days + " days each side)";
    if (c.crashes_before || c.crashes_after) {
      s += "; crashes: " + c.crashes_before + " before, " + c.crashes_after + " after";
    }
    return s;
  }
  var HEALTH_LOSSES_24H = 10; // stream losses in a day that make a camera a warning
  /** A camera's health from its open findings (not muted) and its last 24 hours: critical
   * with a high finding, warning with a medium one or HEALTH_LOSSES_24H stream losses,
   * otherwise normal. Returns {state, reasons}. */
  function cameraHealth(subject, findings, events, now) {
    var open = (findings || []).filter(function (f) {
      return !f.muted && String(f.key || "").slice(-("@" + subject).length) === "@" + subject &&
        (f.spans || []).some(function (sp) { return sp[1] === null; });
    });
    var losses = (events || []).filter(function (e) {
      return e.kind === "stream_loss" && e.subject === subject && e.ts >= now - 86400 && e.ts <= now;
    }).length;
    var high = open.filter(function (f) { return f.severity === "high" || f.severity === "critical"; }).length;
    var medium = open.filter(function (f) { return f.severity === "medium"; }).length;
    var reasons = [];
    if (open.length) reasons.push(open.length + (open.length === 1 ? " open finding" : " open findings"));
    if (losses) reasons.push(losses + (losses === 1 ? " stream loss" : " stream losses") + " in 24 hours");
    var state = high ? "critical" : (medium || losses >= HEALTH_LOSSES_24H) ? "warning" : "normal";
    return { state: state, reasons: reasons };
  }
  /** When the PC started and how long it has been up, from the uptime series (hours since
   * Windows started, one value per ``step`` seconds from ``from``): the last number says
   * when it started, and the time since then runs to ``newest``. Null without a number. */
  function uptimeNow(values, from, step, newest) {
    for (var i = values.length - 1; i >= 0; i--) {
      if (typeof values[i] === "number") {
        var since = from + i * step - values[i] * 3600;
        return { since: since, seconds: Math.max(0, newest - since) };
      }
    }
    return null;
  }
  /** How long Blue Iris has been running: from its latest start (also one after a crash),
   * unless a stop came after it. Null when it is not running or no start is known. */
  function runningSince(events, newest) {
    var start = null, stop = null;
    (events || []).forEach(function (e) {
      var started = e.kind === "bi_started" || e.kind === "bi_restarted_after_crash";
      if (started && (start === null || e.ts > start)) start = e.ts;
      if (e.kind === "bi_stopped" && (stop === null || e.ts > stop)) stop = e.ts;
    });
    if (start === null || (stop !== null && stop > start)) return null;
    return { since: start, seconds: Math.max(0, newest - start) };
  }
  var helpers = {
    uptimeNow: uptimeNow, runningSince: runningSince, cameraHealth: cameraHealth, changeSummary: changeSummary, trendOrder: trendOrder, trendChange: trendChange,
    extent: extent, segments: segments, niceTicks: niceTicks, niceMax: niceMax,
    timeTicks: timeTicks, fmtNum: fmtNum, fmtTick: fmtTick, display: display, scaled: scaled,
    indexRange: indexRange, clampView: clampView, outageBands: outageBands,
    hourProfile: hourProfile, countByHour: countByHour, valueAt: valueAt, safeHref: safeHref,
    stats: stats, overlap: overlap, worstHour: worstHour, offsetAt: offsetAt,
    findingsSeen: findingsSeen, clockText: clockText, hourText: hourText,
    gaugePoint: gaugePoint, gaugeArc: gaugeArc, level: level, pointwiseMax: pointwiseMax,
    lastValue: lastValue, themeOf: themeOf, bursts: bursts,
  };

  if (typeof module !== "undefined" && module.exports) {
    module.exports = helpers; // Node.js tests: no page
    return;
  }

  // ---------------------------------------------------------------- the page

  // The page file has the document embedded; the app (bidoctor.app) passes it to show().
  var dataEl = document.getElementById("bd-data");
  var doc = dataEl ? JSON.parse(dataEl.textContent) : null;
  var SVGNS = "http://www.w3.org/2000/svg";
  // Chart colours for each theme; the page's own colours are CSS variables (page.py).
  var PALETTES = {
    light: {
      blue: "#2563eb", purple: "#7c3aed", teal: "#0d9488", amber: "#d97706", red: "#dc2626",
      green: "#16a34a", gray: "#6b7280", slate: "#64748b", band: "rgba(37,99,235,0.14)",
      p95: "#93c5fd", lossFill: "rgba(220,38,38,0.30)", lossLine: "#dc2626",
      lossBar: "rgba(220,38,38,0.55)", outage: "rgba(220,38,38,0.12)",
      gap: "rgba(107,114,128,0.16)", grid: "#eef0f3", axis: "#9ca3af", cursor: "#111827",
      plot: "#ffffff", sel: "rgba(37,99,235,0.18)", areaBlue: "rgba(37,99,235,0.25)",
      laneA: "#f9fafb", laneB: "#f3f4f6", track: "#e5e7eb", needle: "#111827",
    },
    dark: {
      blue: "#60a5fa", purple: "#a78bfa", teal: "#2dd4bf", amber: "#fbbf24", red: "#f87171",
      green: "#4ade80", gray: "#94a3b8", slate: "#94a3b8", band: "rgba(96,165,250,0.18)",
      p95: "#3d5f91", lossFill: "rgba(248,113,113,0.30)", lossLine: "#f87171",
      lossBar: "rgba(248,113,113,0.6)", outage: "rgba(248,113,113,0.14)",
      gap: "rgba(148,163,184,0.14)", grid: "#1e293b", axis: "#475569", cursor: "#e2e8f0",
      plot: "#0f1729", sel: "rgba(96,165,250,0.22)", areaBlue: "rgba(96,165,250,0.3)",
      laneA: "#131c2e", laneB: "#172033", track: "#1e293b", needle: "#f1f5f9",
    },
  };
  var C = PALETTES.light;
  var SEVERITY = { high: "#dc2626", medium: "#ea580c", low: "#2563eb", info: "#6b7280" };
  var SEV_ORDER = { high: 0, medium: 1, low: 2, info: 3 };
  function lanes() { return [
    { name: "Blue Iris", kinds: { crash: [C.red, "Crash"], bi_started: [C.blue, "Started"],
      bi_restarted_after_crash: [C.red, "Started after a crash"], bi_stopped: [C.gray, "Stopped"],
      web_unreachable: [C.amber, "Web server stopped answering"], web_back: [C.teal, "Web server answering again"] } },
    { name: "Changes and notes", kinds: { settings: [C.slate, "Settings changed"],
      note: [C.purple, "Note"] } },
    { name: "Findings", kinds: { finding_opened: [C.amber, "Finding opened"],
      finding_resolved: [C.teal, "Finding resolved"] } },
    { name: "Windows and log", kinds: { boot: [C.gray, "Windows started"],
      unexpected_shutdown: [C.red, "Unexpected shutdown"], hardware_error: [C.red, "Hardware error"],
      display_reset: [C.amber, "Graphics driver reset"], db_issue: [C.red, "Database errors"], clock_jump: [C.amber, "PC clock changed"],
      log_gap: [C.gray, "Possible gap in the Blue Iris log"] } },
  ]; }

  var state = { range: "24h", view: null, camera: "all", sel: null, expanded: null,
    findWindow: 86400, clock: doc && doc.clock === "12h" ? "12h" : "24h", theme: savedTheme() };
  /** The light/dark choice saved in this browser ("auto" if none, or storage is off). */
  function savedTheme() {
    try {
      var t = window.localStorage.getItem("bi-doctor-theme");
      return t === "light" || t === "dark" ? t : "auto";
    } catch (e) { return "auto"; }
  }

  var darkQuery = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;

  function applyTheme() {
    var t = themeOf(state.theme, darkQuery && darkQuery.matches);
    C = PALETTES[t];
    document.documentElement.className = t;
  }

  var specs = {}; // chart key -> its spec in the current render, for the large view
  var hooks = [];
  var main = document.getElementById("bd-main");
  var tip = el("div", { "class": "tip" });
  document.body.appendChild(tip);

  function el(tag, attrs, text) {
    var e = document.createElement(tag);
    for (var k in attrs || {}) e.setAttribute(k, attrs[k]);
    if (text !== undefined) e.textContent = text;
    return e;
  }

  function svg(tag, attrs, text) {
    var e = document.createElementNS(SVGNS, tag);
    for (var k in attrs || {}) e.setAttribute(k, attrs[k]);
    if (text !== undefined) e.textContent = text;
    return e;
  }

  function name(subject) {
    return doc.names[subject] || subject.split(":").slice(1).join(":") || subject;
  }

  var TZ = (doc && doc.timezone) || {};

  /** The Blue Iris PC's UTC offset at ts (from the document), or this browser's. */
  function offset(ts) {
    var off = offsetAt(TZ.offsets, ts);
    return off === null ? -new Date(ts * 1000).getTimezoneOffset() * 60 : off;
  }

  /** A Date whose UTC fields are the Blue Iris PC's local time at ts. */
  function local(ts) { return new Date((ts + offset(ts)) * 1000); }

  function hourOf(ts) { return local(ts).getUTCHours(); }


  function two(n) { return ("0" + n).slice(-2); }

  function fmtTime(ts, withDate) {
    var d = local(ts);
    var hm = clockText(d.getUTCHours(), d.getUTCMinutes(), state.clock);
    if (!withDate) return hm;
    return d.toLocaleDateString(undefined, { day: "numeric", month: "short", timeZone: "UTC" }) + " " + hm;
  }

  function fmtDuration(s) {
    if (s < 90) return Math.round(s) + " s";
    if (s < 5400) return Math.round(s / 60) + " min";
    if (s < 2 * DAY) return fmtNum(s / 3600) + " h";
    return fmtNum(s / DAY) + " days";
  }

  /** The name of the longest range in the document (the one with the most history). */
  function longestRange() {
    return Object.keys(doc.ranges).sort(function (a, b) {
      return (doc.ranges[b].to - doc.ranges[b].from) - (doc.ranges[a].to - doc.ranges[a].from);
    })[0];
  }
  function range() { return doc.ranges[state.range]; }

  function view() { var r = range(); return state.view || [r.from, r.to]; }

  function find(subject, metric, source) {
    var list = range().series;
    for (var i = 0; i < list.length; i++) {
      var s = list[i];
      if (s.subject === subject && s.metric === metric && (!source || s.source === source)) return s;
    }
    return null;
  }

  function subjects(prefix) {
    var seen = {}, out = [];
    range().series.forEach(function (s) {
      if (s.subject.indexOf(prefix) === 0 && !seen[s.subject]) { seen[s.subject] = 1; out.push(s.subject); }
    });
    return out.sort(function (a, b) { return name(a).toLowerCase() < name(b).toLowerCase() ? -1 : 1; });
  }

  function cameras() {
    var all = subjects("camera:");
    return state.camera === "all" ? all : all.filter(function (c) { return c === state.camera; });
  }

  function eventsOf(kinds, subject) {
    var v = view();
    return doc.events.filter(function (e) {
      return kinds.indexOf(e.kind) >= 0 && (subject === undefined || e.subject === subject) &&
        e.ts >= v[0] && e.ts < v[1];
    });
  }

  function gaps() { return doc.coverage.monitor_gaps || []; }

  function viewStats(s, field) {
    if (!s) return null;
    var r = range(), v = view(), idx = indexRange(r, v[0], v[1]);
    var k = display(s.unit).k;
    return stats(scaled(s[field || "values"], k), idx[0], idx[1]);
  }

  // ---- the hover box ---------------------------------------------------------------

  function showTip(evt, title, rows) {
    tip.textContent = "";
    tip.appendChild(el("div", { "class": "tiptime" }, title));
    rows.forEach(function (r) {
      var row = el("div", { "class": "tiprow" });
      var sw = el("span", { "class": "sw" });
      sw.style.background = r.color;
      row.appendChild(sw);
      row.appendChild(el("span", { "class": "tiplabel" }, r.label));
      row.appendChild(el("span", { "class": "tipval" }, r.value));
      tip.appendChild(row);
    });
    tip.style.display = "block";
    var x = evt.clientX + 16, y = evt.clientY + 14;
    var w = tip.offsetWidth, h = tip.offsetHeight;
    if (x + w > window.innerWidth - 8) x = evt.clientX - w - 16;
    if (y + h > window.innerHeight - 8) y = evt.clientY - h - 14;
    tip.style.left = x + "px";
    tip.style.top = y + "px";
  }

  function hideTip() { tip.style.display = "none"; }

  // ---- one chart ------------------------------------------------------------------

  var M = { l: 52, r: 14, t: 10, b: 24 };

  /** spec: {title, unit, desc, height, max, ref: {value, label},
   *   lines: [{s, field, label, color, area, band, p95, k}],
   *   ticks: [ts], tickLabel, tickColor, bands: [[a, b]], bandLabel} */
  function chart(parent, spec) {
    var r = range(), v = view();
    var box = el("div", { "class": "chart" });
    parent.appendChild(box);
    var lines = spec.lines.filter(function (l) { return l.s && l.s[l.field || "values"]; });
    var unit = spec.unit !== undefined ? spec.unit : (lines[0] ? display(lines[0].s.unit).unit : "");
    var key = (lines[0] ? lines[0].s.subject + "/" + lines[0].s.metric + "/" : "") + spec.title;
    var head = el("div", { "class": "chead" });
    head.appendChild(el("h4", {}, spec.title + (unit ? " (" + unit + ")" : "")));
    var right = el("span", { "class": "cright" });
    var readout = el("span", { "class": "cval" }, "");
    right.appendChild(readout);
    if (!spec.large) {
      specs[key] = spec;
      var xb = el("button", { type: "button", "class": "xbtn", title: "Show this chart large" }, "Expand");
      xb.addEventListener("click", function () { state.expanded = key; openLarge(); });
      right.appendChild(xb);
    }
    head.appendChild(right);
    box.appendChild(head);
    if (spec.desc) box.appendChild(el("p", { "class": "cdesc" }, spec.desc));

    var W = Math.max(280, box.clientWidth), H = spec.height || 150;
    var w = W - M.l - M.r, h = H - M.t - M.b;
    var idx = indexRange(r, v[0], v[1]);
    var arrays = [];
    lines.forEach(function (l) {
      var k = display(l.s.unit).k * (l.k || 1);
      l.vals = scaled(l.s[l.field || "values"], k);
      l.lo = l.band && l.s.min ? scaled(l.s.min, k) : null;
      l.hi = l.band && l.s.max ? scaled(l.s.max, k) : null;
      l.p95v = l.p95 && l.s.p95 ? scaled(l.s.p95, k) : null;
      l.color = l.color || C.blue;
      arrays.push(l.vals.slice(idx[0], idx[1]));
      if (l.hi) arrays.push(l.hi.slice(idx[0], idx[1]));
      if (l.p95v) arrays.push(l.p95v.slice(idx[0], idx[1]));
    });
    var ex = extent(arrays);
    var top = spec.max !== undefined ? spec.max :
      niceMax(ex ? Math.max(ex[1], spec.ref ? spec.ref.value : 0) : 1);
    var s = svg("svg", { width: W, height: H, viewBox: "0 0 " + W + " " + H, role: "img" });
    s.appendChild(svg("title", {}, spec.title));
    function x(ts) { return M.l + (ts - v[0]) / (v[1] - v[0]) * w; }
    function y(val) { return M.t + h - Math.max(0, Math.min(val, top)) / top * h; }
    function xi(i) { return x(r.from + (i + 0.5) * r.step); }
    function shade(a, b, color) {
      var x0 = Math.max(M.l, x(a)), x1 = Math.min(M.l + w, x(b));
      if (x1 > x0) s.appendChild(svg("rect", { x: x0, y: M.t, width: Math.max(1, x1 - x0), height: h, fill: color }));
    }
    s.appendChild(svg("rect", { x: M.l, y: M.t, width: w, height: h, fill: C.plot }));
    var hasGap = overlap(gaps(), v[0], v[1]) > 0;
    gaps().forEach(function (g) { shade(g[0], g[1], C.gap); });
    (spec.bands || []).forEach(function (b) { shade(b[0], b[1], C.outage); });
    niceTicks(0, top, 3).forEach(function (tv) {
      s.appendChild(svg("line", { x1: M.l, x2: M.l + w, y1: y(tv), y2: y(tv), stroke: C.grid }));
      s.appendChild(svg("text", { x: M.l - 6, y: y(tv) + 4, "text-anchor": "end", "class": "tick" }, fmtTick(tv)));
    });
    var tt = timeTicks(v[0], v[1], Math.max(2, Math.floor(w / 110)), offset);
    tt.ticks.forEach(function (ts) {
      s.appendChild(svg("line", { x1: x(ts), x2: x(ts), y1: M.t, y2: M.t + h, stroke: C.grid }));
      s.appendChild(svg("text", { x: x(ts), y: H - 6, "text-anchor": "middle", "class": "tick" },
        fmtTime(ts, tt.step >= DAY || hourOf(ts) === 0)));
    });
    s.appendChild(svg("line", { x1: M.l, x2: M.l + w, y1: M.t + h, y2: M.t + h, stroke: C.axis }));
    if (spec.ref && spec.ref.value < top) {
      s.appendChild(svg("line", { x1: M.l, x2: M.l + w, y1: y(spec.ref.value), y2: y(spec.ref.value),
        stroke: C.amber, "stroke-dasharray": "5 4", "stroke-width": 1.5 }));
    }
    function path(vals, color, width, fill) {
      segments(vals, idx[0], idx[1]).forEach(function (seg) {
        if (seg[1] - seg[0] === 1) {
          s.appendChild(svg("circle", { cx: xi(seg[0]), cy: y(vals[seg[0]]), r: 2, fill: color }));
          return;
        }
        var d = "";
        for (var i = seg[0]; i < seg[1]; i++) d += (i === seg[0] ? "M" : "L") + xi(i).toFixed(1) + "," + y(vals[i]).toFixed(1);
        if (fill) {
          s.appendChild(svg("path", { d: d + "L" + xi(seg[1] - 1).toFixed(1) + "," + y(0) +
            "L" + xi(seg[0]).toFixed(1) + "," + y(0) + "Z", fill: fill, stroke: "none" }));
        }
        s.appendChild(svg("path", { d: d, fill: "none", stroke: color, "stroke-width": width,
          "stroke-linejoin": "round" }));
      });
    }
    lines.forEach(function (l) {
      if (l.lo && l.hi) {
        segments(l.vals, idx[0], idx[1]).forEach(function (seg) {
          var up = "", dn = "";
          for (var i = seg[0]; i < seg[1]; i++) {
            var px = xi(i).toFixed(1);
            up += (i === seg[0] ? "M" : "L") + px + "," + y(l.hi[i] === null ? l.vals[i] : l.hi[i]).toFixed(1);
            dn = "L" + px + "," + y(l.lo[i] === null ? l.vals[i] : l.lo[i]).toFixed(1) + dn;
          }
          s.appendChild(svg("path", { d: up + dn + "Z", fill: C.band, stroke: "none" }));
        });
      }
      if (l.p95v) path(l.p95v, C.p95, 1.2);
      path(l.vals, l.color, l.area ? 1.2 : 1.8, l.area ? l.fill || C.lossFill : null);
    });
    (spec.ticks || []).forEach(function (ts) {
      if (ts < v[0] || ts > v[1]) return;
      s.appendChild(svg("line", { x1: x(ts), x2: x(ts), y1: M.t + h - 9, y2: M.t + h,
        stroke: spec.tickColor || C.red, "stroke-width": 1.5 }));
    });
    if (!ex) {
      s.appendChild(svg("text", { x: M.l + w / 2, y: M.t + h / 2, "text-anchor": "middle", "class": "empty" },
        "No data in this period"));
    }
    var cur = svg("line", { y1: M.t, y2: M.t + h, stroke: C.cursor, "stroke-width": 1, visibility: "hidden" });
    s.appendChild(cur);
    var sel = svg("rect", { y: M.t, height: h, fill: C.sel, visibility: "hidden" });
    s.appendChild(sel);
    var hit = svg("rect", { x: M.l, y: M.t, width: w, height: h, fill: "transparent", "class": "hit" });
    s.appendChild(hit);
    box.appendChild(s);

    // legend
    var leg = el("div", { "class": "legend" });
    function item(kind, color, label) {
      var it = el("span", { "class": "li" });
      var sw = el("span", { "class": "sw " + kind });
      sw.style.background = kind === "line" ? "none" : color;
      if (kind === "line" || kind === "dash") sw.style.borderColor = color;
      it.appendChild(sw);
      it.appendChild(document.createTextNode(label));
      leg.appendChild(it);
    }
    lines.forEach(function (l) {
      item(l.area ? "area" : "line", l.area ? l.fill || C.lossFill : l.color, l.label || spec.title);
      if (l.lo && l.hi) item("area", C.band, "lowest to highest in each " + fmtDuration(r.step));
      if (l.p95v) item("line", C.p95, "95th percentile (the slowest 1 in 20)");
    });
    if (spec.ticks && spec.ticks.length) item("tick", spec.tickColor || C.red, spec.tickLabel || "event");
    if (spec.bands && spec.bands.length && overlap(spec.bands, v[0], v[1]) > 0) item("area", C.outage, spec.bandLabel || "");
    if (spec.ref) item("dash", C.amber, spec.ref.label);
    if (hasGap) item("area", C.gap, "monitor not recording");
    box.appendChild(leg);

    function tAt(evt) {
      var rect = s.getBoundingClientRect();
      var px = Math.max(0, Math.min(w, evt.clientX - rect.left - M.l));
      return v[0] + px / w * (v[1] - v[0]);
    }
    function rowsAt(t) {
      var out = [];
      lines.forEach(function (l) {
        out.push({ color: l.color, label: l.label || spec.title, value: fmtNum(valueAt(r, l.vals, t)) + " " + unit });
        if (l.lo && l.hi) {
          out.push({ color: C.band, label: "lowest – highest", value: fmtNum(valueAt(r, l.lo, t)) + " – " +
            fmtNum(valueAt(r, l.hi, t)) + " " + unit });
        }
        if (l.p95v) out.push({ color: C.p95, label: "95th percentile", value: fmtNum(valueAt(r, l.p95v, t)) + " " + unit });
      });
      return out;
    }
    hit.addEventListener("mousemove", function (evt) {
      var t = tAt(evt);
      setCursor(t);
      showTip(evt, fmtTime(t, true), rowsAt(t));
      if (state.sel) { state.sel.t1 = t; drawSel(); }
    });
    hit.addEventListener("mouseleave", function () { setCursor(null); hideTip(); });
    hit.addEventListener("mousedown", function (evt) {
      state.sel = { t0: tAt(evt), t1: tAt(evt), rect: sel };
      evt.preventDefault();
    });
    function drawSel() {
      var a = Math.min(state.sel.t0, state.sel.t1), b = Math.max(state.sel.t0, state.sel.t1);
      sel.setAttribute("x", x(a));
      sel.setAttribute("width", Math.max(1, x(b) - x(a)));
      sel.setAttribute("visibility", "visible");
    }
    var hook = function (t) {
      if (t === null || t < v[0] || t > v[1]) {
        cur.setAttribute("visibility", "hidden");
        readout.textContent = "";
        return;
      }
      cur.setAttribute("x1", x(t)); cur.setAttribute("x2", x(t));
      cur.setAttribute("visibility", "visible");
      readout.textContent = lines.length ? fmtTime(t) + "  " + fmtNum(valueAt(r, lines[0].vals, t)) + " " + unit : "";
    };
    hooks.push(hook);
    return hook;
  }

  // ---- one chart, large ------------------------------------------------------------

  var overlay = null, largeHook = null;

  /** Show the chart state.expanded names over the page, large, with the same hover and
   * zoom. It is rebuilt after every render, so a zoom or a new range keeps it open. */
  function openLarge() {
    closeLarge(true);
    var spec = specs[state.expanded];
    if (!spec) { state.expanded = null; return; }
    overlay = el("div", { "class": "overlay", role: "dialog", "aria-modal": "true" });
    var panel = el("div", { "class": "panel" });
    var bar = el("div", { "class": "pbar" });
    var group = el("span", { "class": "group" });
    Object.keys(doc.ranges).forEach(function (k) {
      var b = el("button", { type: "button" }, doc.ranges[k].label || k);
      if (state.range === k && !state.view) b.setAttribute("class", "on");
      b.addEventListener("click", function () { state.range = k; state.view = null; render(); });
      group.appendChild(b);
    });
    bar.appendChild(group);
    if (state.view) {
      var z = el("button", { type: "button", "class": "zoom" }, "Zoom out");
      z.addEventListener("click", function () { state.view = null; render(); });
      bar.appendChild(z);
    }
    bar.appendChild(el("span", { "class": "hint" }, "Drag across the chart to zoom in. Esc closes."));
    var close = el("button", { type: "button", "class": "close", title: "Close (Esc)" }, "\u2715");
    close.addEventListener("click", function () { closeLarge(); });
    bar.appendChild(close);
    panel.appendChild(bar);
    var body = el("div", { "class": "pbody" });
    var subject = state.expanded.split("/")[0];
    if (subject.indexOf(":") > 0 && subject.indexOf("process:") !== 0 && subject.indexOf("system:") !== 0) {
      body.appendChild(el("h3", { "class": "ptitle" }, name(subject)));
    }
    panel.appendChild(body);
    overlay.appendChild(panel);
    overlay.addEventListener("mousedown", function (evt) { if (evt.target === overlay) closeLarge(); });
    document.body.appendChild(overlay);
    document.body.classList.add("noscroll");
    var large = {};
    for (var k in spec) large[k] = spec[k];
    large.large = true;
    large.height = Math.max(320, Math.round(window.innerHeight * 0.62));
    largeHook = chart(body, large);
    close.focus();
  }

  function closeLarge(keepState) {
    if (overlay) { overlay.remove(); overlay = null; }
    if (largeHook) { hooks = hooks.filter(function (h) { return h !== largeHook; }); largeHook = null; }
    document.body.classList.remove("noscroll");
    hideTip();
    if (!keepState) state.expanded = null;
  }

  document.addEventListener("keydown", function (evt) {
    if (evt.key === "Escape" && overlay) closeLarge();
  });

  function setCursor(t) { hooks.forEach(function (f) { f(t); }); }

  document.addEventListener("mouseup", function () {
    if (!state.sel) return;
    var a = Math.min(state.sel.t0, state.sel.t1), b = Math.max(state.sel.t0, state.sel.t1);
    state.sel.rect.setAttribute("visibility", "hidden");
    state.sel = null;
    var r = range();
    if (b - a > 4 * r.step) { state.view = clampView(a, b, r, 4 * r.step); render(); }
  });

  // ---- building blocks -------------------------------------------------------------

  function section(title, intro) {
    var sec = el("section");
    sec.appendChild(el("h2", {}, title));
    if (intro) sec.appendChild(el("p", { "class": "intro" }, intro));
    main.appendChild(sec);
    return sec;
  }

  function tiles(parent, list) {
    var row = el("div", { "class": "tiles" });
    list.forEach(function (t) {
      var tile = el("div", { "class": "tile" + (t.bad ? " bad" : "") + (t.warn ? " warn" : "") });
      tile.appendChild(el("div", { "class": "tval" }, t.value));
      tile.appendChild(el("div", { "class": "tlabel" }, t.label));
      if (t.sub) tile.appendChild(el("div", { "class": "tsub" }, t.sub));
      row.appendChild(tile);
    });
    parent.appendChild(row);
  }

  function card(parent, title, badge, facts) {
    var c = el("div", { "class": "card" });
    var h = el("div", { "class": "cardhead" });
    h.appendChild(el("h3", {}, title));
    if (badge) {
      var cls = badge.toLowerCase().replace(/[^a-z]/g, "");
      var icon = cls === "wifi" ? "📶 " : cls === "wired" ? "🔌 " : "";
      h.appendChild(el("span", { "class": "badge " + cls }, icon + badge));
    }
    c.appendChild(h);
    if (facts && facts.length) {
      var f = el("div", { "class": "facts" });
      facts.forEach(function (x) {
        var it = el("span", { "class": "fact" });
        it.appendChild(el("b", {}, x[0]));
        it.appendChild(document.createTextNode(" " + x[1]));
        f.appendChild(it);
      });
      c.appendChild(f);
    }
    var g = el("div", { "class": "grid" });
    c.appendChild(g);
    parent.appendChild(c);
    return g;
  }

  // ---- sections --------------------------------------------------------------------

  function overview() {
    var v = view(), span = v[1] - v[0];
    var sec = section("📊 At a glance", "The period shown, from the monitor's record. Hover over any chart " +
      "for exact values; the cursor follows on every chart, so things that happen together line up.");
    var recorded = 1 - overlap(gaps(), v[0], v[1]) / span;
    var losses = eventsOf(["stream_loss"]);
    var byCam = {};
    losses.forEach(function (e) { byCam[e.subject] = (byCam[e.subject] || 0) + 1; });
    var worst = Object.keys(byCam).sort(function (a, b) { return byCam[b] - byCam[a]; })[0];
    var outs = 0, outSecs = 0;
    subjects("camera:").forEach(function (c) {
      outageBands(doc.events, c, range().to).forEach(function (b) {
        var o = overlap([b], v[0], v[1]);
        if (o > 0) { outs += 1; outSecs += o; }
      });
    });
    var commit = viewStats(find("system:memory", "commit_pct"));
    var crashes = eventsOf(["crash"]).length;
    // Up to now, whichever range is shown: from the per-minute series and the events.
    var newest = doc.newest_sample || doc.now;
    var day = doc.ranges["24h"], up = day && day.series.filter(function (s) {
      return s.subject === "system:pc" && s.metric === "uptime_h";
    })[0];
    var pc = up ? uptimeNow(up.values, day.from, day.step, newest) : null;
    var bi = runningSince(doc.events, newest);
    var openNow = doc.findings.filter(function (f) {
      return f.spans.some(function (sp) { return sp[1] === null; });
    });
    var high = openNow.filter(function (f) { return f.severity === "high"; }).length;
    tiles(sec, [
      { value: fmtDuration(span), label: "Period shown", sub: fmtTime(v[0], true) + " to " + fmtTime(v[1], true) },
      { value: (recorded >= 1 ? "100" : (Math.floor(recorded * 1000) / 10).toFixed(1)) + "%",
        label: "Monitor recording", bad: recorded < 0.9,
        sub: recorded < 1 ? "grey on the charts: not recorded" : "the whole period" },
      { value: String(crashes), label: "Blue Iris crashes", bad: crashes > 0 },
      { value: String(eventsOf(["bi_started", "bi_restarted_after_crash"]).length), label: "Blue Iris starts" },
      { value: pc ? fmtDuration(pc.seconds) : "–", label: "PC uptime",
        sub: pc ? "since " + fmtTime(pc.since, true) : "no record yet" },
      { value: bi ? fmtDuration(bi.seconds) : "–", label: "Blue Iris running",
        sub: bi ? "since " + fmtTime(bi.since, true) : "no start seen in the last " + fmtDuration(newest - doc.ranges[longestRange()].from) },
      { value: String(losses.length), label: "Stream losses", bad: losses.length > 0,
        sub: worst ? "most: " + name(worst) + " (" + byCam[worst] + ")" : "" },
      { value: String(outs), label: "Camera outages", bad: outs > 0, sub: outs ? fmtDuration(outSecs) + " in total" : "" },
      { value: commit && commit.max !== null ? fmtNum(commit.max) + "%" : "–", label: "Peak committed memory",
        bad: commit && commit.max >= 90, sub: "of the commit limit" },
      { value: String(openNow.length), label: "Findings open now", bad: high > 0,
        sub: high ? high + " high" : "" },
    ]);
    gauges(sec);
    healthTiles(sec);
  }
  var HEALTH_TEXT = { normal: "Normal", warning: "Warning", critical: "Critical" };
  function healthTiles(sec) {
    var cams = cameras();
    if (!cams.length) return;
    var now = doc.newest_sample || doc.now;
    sec.appendChild(el("h3", { "class": "subhead" }, "Camera health"));
    sec.appendChild(el("p", { "class": "intro" }, "From each camera's open findings and its last 24 hours: " +
      "a high finding is critical; a medium finding or " + HEALTH_LOSSES_24H + " or more stream losses is a warning."));
    tiles(sec, cams.map(function (c) {
      var h = cameraHealth(c, doc.findings, doc.events, now);
      return { value: name(c), label: HEALTH_TEXT[h.state], sub: h.reasons.join(", "),
        bad: h.state === "critical", warn: h.state === "warning" };
    }));
  }

  // Gauge colours (not findings): amber from the first limit, red from the second.
  var LIMITS = { commit: [80, 90], ram: [85, 95], cpu: [70, 90], gpu: [85, 95] };

  /** One gauge. g: {title, value, peak, warn, bad, unit, text, sub, state, tip}. */
  function gauge(parent, g) {
    var box = el("div", { "class": "gauge " + g.state });
    var W = 190, H = 112, cx = W / 2, cy = 96, r = 74;
    var s = svg("svg", { width: W, height: H, viewBox: "0 0 " + W + " " + H, role: "img" });
    s.appendChild(svg("title", {}, g.tip));
    var color = { ok: C.green, warn: C.amber, bad: C.red, none: C.gray }[g.state];
    s.appendChild(svg("path", { d: gaugeArc(cx, cy, r, 0, 1), fill: "none", stroke: C.track,
      "stroke-width": 14, "stroke-linecap": "round" }));
    if (g.warn !== undefined) {  // where amber and red start, just outside the track
      s.appendChild(svg("path", { d: gaugeArc(cx, cy, r + 12, g.warn / 100, g.bad / 100), fill: "none",
        stroke: C.amber, "stroke-width": 3, opacity: 0.8 }));
      s.appendChild(svg("path", { d: gaugeArc(cx, cy, r + 12, g.bad / 100, 1), fill: "none",
        stroke: C.red, "stroke-width": 3, opacity: 0.8 }));
    }
    if (g.value !== null) {
      var f = Math.max(0.005, Math.min(1, g.value / 100));
      s.appendChild(svg("path", { d: gaugeArc(cx, cy, r, 0, f), fill: "none", stroke: color,
        "stroke-width": 14, "stroke-linecap": "round", "class": "garc" }));
    }
    if (g.peak !== null && g.peak !== undefined) {
      var a = gaugePoint(cx, cy, r - 11, g.peak / 100), b = gaugePoint(cx, cy, r + 11, g.peak / 100);
      s.appendChild(svg("line", { x1: a[0], y1: a[1], x2: b[0], y2: b[1], stroke: C.needle,
        "stroke-width": 2.5, "stroke-linecap": "round" }));
    }
    s.appendChild(svg("text", { x: cx, y: cy - 14, "text-anchor": "middle", "class": "gval" },
      g.value === null ? "–" : fmtNum(g.value) + "%"));
    s.appendChild(svg("text", { x: cx, y: cy + 4, "text-anchor": "middle", "class": "gtext" }, g.text));
    box.appendChild(s);
    box.appendChild(el("div", { "class": "gtitle" }, g.title));
    if (g.sub) box.appendChild(el("div", { "class": "tsub" }, g.sub));
    parent.appendChild(box);
  }

  /** Average and peak of a percentage over the view (peak from the per-step highs). */
  function pctGauge(title, s, limits, what) {
    var st = viewStats(s), hi = s && s.max ? viewStats(s, "max") : st;
    var mean = st ? st.mean : null, peak = hi ? hi.max : null;
    return { title: title, value: mean, peak: peak, warn: limits[0], bad: limits[1], text: "average",
      state: level(peak, limits[0], limits[1]),
      sub: peak !== null ? "peak " + fmtNum(peak) + "%" + (what ? " " + what : "") : "no data",
      tip: title + ": " + (mean === null ? "no data" : "average " + fmtNum(mean) + "%, peak " +
        fmtNum(peak) + "% in the period shown. The tick marks the peak.") };
  }

  function gauges(sec) {
    var m = "system:memory", p = "process:blueiris", list = [];
    if (find(m, "commit_pct")) list.push(pctGauge("Committed memory", find(m, "commit_pct"), LIMITS.commit, "of the limit"));
    if (find(m, "ram_pct")) list.push(pctGauge("RAM in use", find(m, "ram_pct"), LIMITS.ram));
    if (find(p, "cpu_pct", "perf")) list.push(pctGauge("Blue Iris CPU", find(p, "cpu_pct", "perf"), LIMITS.cpu, "of the PC"));
    var g3 = find(p, "gpu_3d_pct", "perf"), gd = find(p, "gpu_decode_pct", "perf");
    if (g3 || gd) {
      var both = [g3, gd].filter(Boolean);
      var gpu = { unit: "%", values: pointwiseMax(both.map(function (x) { return x.values; })) };
      if (both[0].max) gpu.max = pointwiseMax(both.map(function (x) { return x.max; }));
      list.push(pctGauge("Graphics processor", gpu, LIMITS.gpu, "(busiest engine)"));
    }
    var r = range(), v = view(), idx = indexRange(r, v[0], v[1]);
    subjects("drive:").forEach(function (d) {
      var total = find(d, "total_mb", "api"), free = find(d, "free_mb", "api");
      if (!total || !free) return;
      var t = lastValue(total.values, idx[0], idx[1]), f = lastValue(free.values, idx[0], idx[1]);
      if (t === null || f === null || t <= 0) return;
      var over = find(d, "over_mb", "api"), o = over ? lastValue(over.values, idx[0], idx[1]) : null;
      var used = Math.max(0, Math.min(100, 100 * (1 - f / t)));
      var state = f < Math.max(5 * 1024, t / 100) ? "bad" : o !== null && o < 0 ? "warn" : "ok";
      list.push({ title: "Drive " + name(d).toUpperCase(), value: used, peak: null, text: "full",
        state: state, sub: fmtNum(f / 1024) + " GB free of " + fmtNum(t / 1024) + " GB",
        tip: "Space used on the drive at the end of the period shown. A recording drive close to " +
          "full is normal: Blue Iris deletes the oldest recordings when a folder reaches its limit." +
          (state === "warn" ? " Blue Iris's folder limits here add up to more than the space left." : "") });
    });
    if (!list.length) return;
    var row = el("div", { "class": "gauges" });
    list.forEach(function (g) { gauge(row, g); });
    sec.appendChild(row);
    sec.appendChild(el("p", { "class": "gnote" }, "Gauges: the average over the period shown, with a tick " +
      "at the peak; drives show the space used at the end. The colour follows the peak: amber and red " +
      "start at the marks around each gauge. A recording drive close to full is normal."));
  }

  // Blue Iris database errors (DB-001), by what the log line says.
  var DB_KINDS = { add_failed: "clips not added to the database", live_sem_stuck: "database lock stuck",
    no_exclusive_access: "repair could not get exclusive access" };
  // Event kinds drawn as bursts: seconds between two events of the same burst.
  var BURSTS = { db_issue: 600 };

  function timeline() {
    var sec = section("🕒 Timeline", "What happened when: hover over a mark for details. Grey: the monitor " +
      "was not recording.");
    var v = view(), W = Math.max(480, main.clientWidth - 32), labW = 140, lane = 26;
    var LANES = lanes();
    var w = W - labW - M.r, H = LANES.length * lane + 26;
    var s = svg("svg", { width: W, height: H, viewBox: "0 0 " + W + " " + H, role: "img" });
    function x(ts) { return labW + (ts - v[0]) / (v[1] - v[0]) * w; }
    var marks = { };
    doc.events.forEach(function (e) {
      var data = e.data || {}, text = "";
      if (e.kind === "crash") text = data.signature ? data.signature : "";
      if ((e.kind === "bi_started" || e.kind === "bi_restarted_after_crash") && data.version) text = "version " + data.version;
      if (e.kind === "finding_opened" || e.kind === "finding_resolved") text = (data.rule_id || "") + " " + (e.subject || "");
      if (e.kind === "db_issue") text = DB_KINDS[data.kind] || "other";
      if (e.kind === "clock_jump") text = (data.seconds > 0 ? "forward " : "back ") + fmtDuration(Math.abs(data.seconds || 0));
      (marks[e.kind] = marks[e.kind] || []).push([e.ts, text]);
    });
    marks.settings = doc.settings_changes.map(function (c) { return [c.ts, c.paths.slice(0, 6).join(", ")]; });
    marks.note = doc.notes.map(function (n) { return [n.ts, n.text]; });
    var legend = el("div", { "class": "legend" });
    LANES.forEach(function (ln, i) {
      var y0 = i * lane + 4;
      s.appendChild(svg("rect", { x: labW, y: y0, width: w, height: lane - 6, fill: i % 2 ? C.laneA : C.laneB }));
      s.appendChild(svg("text", { x: labW - 8, y: y0 + lane / 2 + 1, "text-anchor": "end", "class": "lane" }, ln.name));
      gaps().forEach(function (g) {
        var a = Math.max(labW, x(g[0])), b = Math.min(labW + w, x(g[1]));
        if (b > a) s.appendChild(svg("rect", { x: a, y: y0, width: b - a, height: lane - 6, fill: C.gap }));
      });
      Object.keys(ln.kinds).forEach(function (kind) {
        var spec = ln.kinds[kind], shown = 0;
        if (BURSTS[kind]) {  // can come by the thousand: one mark per burst
          var inView = (marks[kind] || []).filter(function (m) { return m[0] >= v[0] && m[0] <= v[1]; });
          bursts(inView.sort(function (a, b) { return a[0] - b[0]; }), BURSTS[kind]).forEach(function (b) {
            shown += b.count;
            var x0 = x(b.from), x1 = Math.max(x(b.to), x0 + 3);
            var mk = svg("rect", { x: x0 - 1.5, y: y0 + 2, width: x1 - x0, height: lane - 10, fill: spec[0] });
            var parts = Object.keys(b.labels).sort(function (p, q) { return b.labels[q] - b.labels[p]; })
              .map(function (k) { return b.labels[k] + " " + k; });
            var when = fmtTime(b.from, true) + (b.to - b.from >= 60 ? " to " + fmtTime(b.to, false) : "");
            mk.appendChild(svg("title", {}, when + "  " + spec[1] + ": " + parts.join(", ")));
            s.appendChild(mk);
          });
        }
        (BURSTS[kind] ? [] : marks[kind] || []).forEach(function (m) {
          if (m[0] < v[0] || m[0] > v[1]) return;
          shown += 1;
          var mk = kind === "note"
            ? svg("circle", { cx: x(m[0]), cy: y0 + (lane - 6) / 2, r: 5, fill: spec[0] })
            : svg("rect", { x: x(m[0]) - 1.5, y: y0 + 2, width: 3, height: lane - 10, fill: spec[0] });
          mk.appendChild(svg("title", {}, fmtTime(m[0], true) + "  " + spec[1] + (m[1] ? ": " + m[1] : "")));
          s.appendChild(mk);
        });
        if (shown) {
          var it = el("span", { "class": "li" });
          var sw = el("span", { "class": "sw " + (kind === "note" ? "dot" : "tick") });
          sw.style.background = spec[0];
          it.appendChild(sw);
          it.appendChild(document.createTextNode(spec[1] + " (" + shown + ")"));
          legend.appendChild(it);
        }
      });
    });
    var tt = timeTicks(v[0], v[1], Math.max(2, Math.floor(w / 110)), offset);
    tt.ticks.forEach(function (ts) {
      s.appendChild(svg("text", { x: x(ts), y: H - 6, "text-anchor": "middle", "class": "tick" },
        fmtTime(ts, tt.step >= DAY || hourOf(ts) === 0)));
    });
    sec.appendChild(s);
    if (legend.childNodes.length) sec.appendChild(legend);
    else sec.appendChild(el("p", { "class": "intro" }, "Nothing happened in this period."));
    var first = doc.coverage.first_sample;
    if (first && first > v[0]) {
      sec.appendChild(el("p", { "class": "intro" }, "The monitor started recording on " + fmtTime(first, true) +
        "; the grey stretch before it has no data yet."));
    }
    var notes = doc.notes.filter(function (n) { return n.ts >= v[0] && n.ts < v[1]; });
    if (notes.length) {
      var ul = el("ul", { "class": "notes" });
      notes.forEach(function (n) { ul.appendChild(el("li", {}, fmtTime(n.ts, true) + "  " + n.text)); });
      sec.appendChild(ul);
    }
  }

  function cameraSection() {
    var cams = cameras();
    if (!cams.length) return;
    var sec = section("📷 Cameras", "One card per camera. Compare the cards: cameras that drop at the same " +
      "times usually share a cause (the Wi-Fi access point, the network), while one camera on its own " +
      "points to that camera or its link.");
    var r = range(), v = view();
    cams.forEach(function (c) {
      var conn = doc.connections[c];
      var losses = eventsOf(["stream_loss"], c).map(function (e) { return e.ts; });
      var bands = outageBands(doc.events, c, r.to);
      var down = overlap(bands, v[0], v[1]);
      var fps = viewStats(find(c, "fps")), loss = viewStats(find(c, "loss_pct", "ping"));
      var rtt = viewStats(find(c, "rtt_ms", "ping"));
      var lossS = find(c, "loss_pct", "ping");
      var wh = lossS ? worstHour(hourProfile(r, lossS.values, v[0], v[1], hourOf)) : null;
      var facts = [];
      if (fps && fps.mean !== null) facts.push([fmtNum(fps.mean) + " fps", "average frame rate"]);
      if (loss && loss.mean !== null) facts.push([fmtNum(loss.mean) + "%", "ping loss" + (wh !== null && loss.mean > 0.5 ? ", worst at " + clockText(wh, 0, state.clock) : "")]);
      if (rtt && rtt.mean !== null) facts.push([fmtNum(rtt.mean) + " ms", "average ping time"]);
      facts.push([String(losses.length), "stream losses"]);
      facts.push([down ? fmtDuration(down) : "0", "down"]);
      var g = card(sec, name(c), conn === "wifi" ? "Wi-Fi" : conn === "wired" ? "Wired" : "", facts);
      chart(g, { title: "Frame rate", desc: "Frames per second Blue Iris receives from the camera. Dips mean " +
          "the stream is struggling; a flat line at the camera's set rate is healthy.",
        lines: [{ s: find(c, "fps"), label: "average", band: true }],
        ticks: losses, tickLabel: "stream loss (Blue Iris lost the video)", bands: bands,
        bandLabel: "camera down" });
      chart(g, { title: "Bitrate", desc: "How much video the camera sends (main stream). It is usually " +
          "higher by day: colour, detail and motion take more data.",
        lines: [{ s: find(c, "bps"), label: "main stream" }] });
      chart(g, { title: "Ping loss", unit: "%", desc: "Share of pings to the camera that got no answer. " +
          "A healthy link is at 0%. Steady loss points to the network link, not to Blue Iris.",
        lines: [{ s: find(c, "loss_pct", "ping"), label: "pings lost", area: true, color: C.lossLine }],
        ticks: losses, tickLabel: "stream loss" });
      chart(g, { title: "Ping time", desc: "How long the camera takes to answer. Wired cameras answer in a " +
          "few ms; long or jumpy times on Wi-Fi point to a weak or busy link.",
        lines: [{ s: find(c, "rtt_ms", "ping"), label: "median", p95: true }] });
    });
  }

  function networkSection() {
    var devs = subjects("device:");
    if (!devs.length) return;
    var sec = section("🌐 Network", "The router and the internet, measured from this PC. If these are clean " +
      "while cameras lose pings, the problem is between the cameras and the network, not the PC or the " +
      "internet connection.");
    devs.forEach(function (d) {
      var loss = viewStats(find(d, "loss_pct")), rtt = viewStats(find(d, "rtt_ms"));
      var facts = [];
      if (loss && loss.mean !== null) facts.push([fmtNum(loss.mean) + "%", "ping loss"]);
      if (rtt && rtt.mean !== null) facts.push([fmtNum(rtt.mean) + " ms", "average ping time"]);
      var g = card(sec, name(d), "", facts);
      chart(g, { title: "Ping loss", unit: "%", height: 120,
        lines: [{ s: find(d, "loss_pct"), label: "pings lost", area: true, color: C.lossLine }] });
      chart(g, { title: "Ping time", height: 120, lines: [{ s: find(d, "rtt_ms"), label: "median", p95: true }] });
    });
  }

  function blueIrisSection() {
    var p = "process:blueiris", m = "system:memory";
    var sec = section("🖥️ Blue Iris and this PC", "Blue Iris's own use of the PC, and the PC's memory. " +
      "Committed memory is what programs have reserved, held in RAM or the page file; when it nears the " +
      "limit, Windows grows the page file or programs can fail to get memory.");
    var priv = viewStats(find(p, "private_mb", "perf")), commit = viewStats(find(m, "commit_pct"));
    var cpu = viewStats(find(p, "cpu_pct", "perf"));
    var facts = [];
    if (cpu && cpu.mean !== null) facts.push([fmtNum(cpu.mean) + "%", "average Blue Iris CPU"]);
    if (priv && priv.max !== null) facts.push([fmtNum(priv.max) + " GB", "most Blue Iris memory"]);
    if (commit && commit.max !== null) facts.push([fmtNum(commit.max) + "%", "peak committed memory"]);
    var g = card(sec, "Blue Iris", "", facts);
    chart(g, { title: "Blue Iris CPU", unit: "%", desc: "Share of the whole PC's processor time.",
      lines: [{ s: find(p, "cpu_pct", "perf"), label: "Blue Iris" }] });
    chart(g, { title: "Blue Iris memory", desc: "Memory Blue Iris holds. Steps that never come back down " +
        "suggest it keeps growing; a restart resets it.",
      lines: [{ s: find(p, "private_mb", "perf"), label: "private memory" },
        { s: find(p, "gpu_mem_mb", "perf"), label: "graphics memory", color: C.purple }] });
    chart(g, { title: "Graphics processor use", unit: "%", desc: "3D is where Blue Iris's AI runs on the " +
        "graphics processor; video decode is hardware decoding of camera streams. Zero for a long time " +
        "while AI checks continue means the AI is running on the processor instead.",
      lines: [{ s: find(p, "gpu_3d_pct", "perf"), label: "3D (AI)" },
        { s: find(p, "gpu_decode_pct", "perf"), label: "video decode", color: C.teal }] });
    chart(g, { title: "Blue Iris handles", unit: "", desc: "Open files, connections and other Windows " +
        "objects. A count that only ever rises suggests a leak.",
      lines: [{ s: find(p, "handles", "perf"), label: "handles" }] });
    var g2 = card(sec, "This PC", "", []);
    chart(g2, { title: "PC uptime", unit: "h", desc: "Hours since Windows started. A drop to zero is a " +
        "restart; \"Shut down\" and starting again does not reset it on Windows 10 and 11 (Fast Startup), " +
        "only Restart does.",
      lines: [{ s: find("system:pc", "uptime_h"), label: "uptime" }] });
    chart(g2, { title: "Committed memory", unit: "%", max: 100, ref: { value: 90, label: "90% of the limit" },
      desc: "Committed memory as a share of the commit limit (RAM plus page file).",
      lines: [{ s: find(m, "commit_pct"), label: "committed" }] });
    chart(g2, { title: "Committed memory and limit", unit: "GB", desc: "When the limit rises, Windows grew " +
        "the page file because memory ran short.",
      lines: [{ s: find(m, "commit_gb"), label: "committed" },
        { s: find(m, "commit_limit_gb"), label: "limit", color: C.amber }] });
    chart(g2, { title: "RAM in use", unit: "%", max: 100, desc: "Share of the PC's physical memory in use.",
      lines: [{ s: find(m, "ram_pct"), label: "RAM in use" }] });
  }

  function aiSection() {
    var cams = cameras().filter(function (c) { return find(c, "ai_ms", "bilog"); });
    if (!cams.length) return;
    var sec = section("🤖 AI", "Blue Iris's built-in AI, for the cameras that use it. Each alert is checked " +
      "for objects; slow checks delay alerts.");
    var errors = eventsOf(["ai_error"]).map(function (e) { return e.ts; });
    cams.forEach(function (c) {
      var t = viewStats(find(c, "ai_ms", "bilog")), n = viewStats(find(c, "ai_ms", "bilog"), "n");
      var facts = [];
      if (n && n.n) facts.push([String(Math.round(n.mean * n.n)), "AI checks"]);
      if (t && t.mean !== null) facts.push([fmtNum(t.mean / 1000) + " s", "average check time"]);
      var g = card(sec, name(c), "", facts);
      chart(g, { title: "AI check time", desc: "How long each check took, on average for each step.",
        lines: [{ s: find(c, "ai_ms", "bilog"), label: "average time" }],
        ticks: errors, tickLabel: "AI error", tickColor: C.amber });
      chart(g, { title: "AI checks", unit: "", desc: "How many checks in each step.",
        lines: [{ s: find(c, "ai_ms", "bilog"), field: "n", label: "checks", area: true, color: C.blue,
          fill: C.areaBlue }] });
    });
  }

  var MAX_TREND_ROWS = 40;
  function trendsSection() {
    if (!doc.trends) return; // a document from an older bi-doctor
    var rows = trendOrder(doc.trends);
    var sec = section("📈 Trends", "The last 7 days against the 14 before, for every series. Only what " +
      "moved is listed, and only a change that held on most of the last 7 days.");
    if (!doc.trends.length) {
      sec.appendChild(el("p", { "class": "intro" },
        "Trends appear once the monitor has 10 days of history."));
      return;
    }
    if (!rows.length) {
      sec.appendChild(el("p", { "class": "intro" }, "Nothing changed: " + doc.trends.length +
        " series are about the same as before."));
      return;
    }
    var table = el("table", { "class": "trends" });
    var head = el("tr");
    ["Where", "What", "Change", "Before", "Last 7 days"].forEach(function (h) {
      head.appendChild(el("th", {}, h));
    });
    table.appendChild(head);
    rows.slice(0, MAX_TREND_ROWS).forEach(function (r) {
      var tr = el("tr");
      var unit = r.unit ? " " + r.unit : "";
      var tone = r.verdict === "worse" ? "trw" : r.verdict === "better" ? "trb" : "";
      tr.appendChild(el("td", {}, name(r.subject)));
      tr.appendChild(el("td", {}, r.label));
      tr.appendChild(el("td", { "class": "n " + tone },
        trendChange(r) + (r.verdict === "worse" ? " worse" : r.verdict === "better" ? " better" : "")));
      tr.appendChild(el("td", { "class": "n" }, fmtNum(r.base) + unit));
      tr.appendChild(el("td", { "class": "n" }, fmtNum(r.recent) + unit));
      table.appendChild(tr);
    });
    sec.appendChild(table);
    if (rows.length > MAX_TREND_ROWS) {
      sec.appendChild(el("p", { "class": "intro" }, "and " + (rows.length - MAX_TREND_ROWS) + " more."));
    }
    sec.appendChild(el("p", { "class": "intro" }, (doc.trends.length - rows.length) +
      " other series are about the same. The Trends checks report the steady ones."));
  }
  var MAX_CHANGE_ROWS = 6;
  function changesSection() {
    if (!doc.changes || !doc.changes.length) return;
    var sec = section("🔀 What changed", "After a Blue Iris update, a changed setting or a note: the " +
      "days since against the same number of days before. Timing, not proof of cause.");
    doc.changes.forEach(function (c) {
      var box = el("div", { "class": "card" });
      var head = el("div", { "class": "cardhead" });
      head.appendChild(el("h3", {}, fmtTime(c.ts, true) + "  " + c.label));
      box.appendChild(head);
      box.appendChild(el("p", { "class": "intro" }, changeSummary(c)));
      if (c.rows.length) {
        var table = el("table", { "class": "trends" });
        c.rows.slice(0, MAX_CHANGE_ROWS).forEach(function (r) {
          var tr = el("tr");
          var unit = r.unit ? " " + r.unit : "";
          var tone = r.verdict === "worse" ? "trw" : r.verdict === "better" ? "trb" : "";
          tr.appendChild(el("td", {}, name(r.subject)));
          tr.appendChild(el("td", {}, r.label));
          tr.appendChild(el("td", { "class": "n " + tone }, trendChange(r)));
          tr.appendChild(el("td", { "class": "n" }, fmtNum(r.base) + unit + " → " + fmtNum(r.recent) + unit));
          table.appendChild(tr);
        });
        box.appendChild(table);
        if (c.rows.length > MAX_CHANGE_ROWS) {
          box.appendChild(el("p", { "class": "intro" }, "and " + (c.rows.length - MAX_CHANGE_ROWS) + " more."));
        }
      }
      sec.appendChild(box);
    });
  }
  function findingsSection() {
    var sec = section("🔎 Findings", "Problems bi-doctor's checks saw in the period you choose: still " +
      "open, or seen and since resolved (not seen for 24 hours). The checks run every 15 minutes.");
    var now = doc.newest_sample || doc.now;
    var longest = range().to - range().from;
    Object.keys(doc.ranges).forEach(function (k) {
      longest = Math.max(longest, doc.ranges[k].to - doc.ranges[k].from);
    });
    var windows = [[3600, "1 hour"], [3 * 3600, "3 hours"], [12 * 3600, "12 hours"], [DAY, "24 hours"],
      [7 * DAY, "7 days"], [30 * DAY, "30 days"]].filter(function (wn) { return wn[0] <= longest + 3600; });
    if (longest > 30 * DAY + 3600) windows.push([longest, fmtDuration(longest)]);
    var bar = el("div", { "class": "fbar" });
    bar.appendChild(el("span", { "class": "flab" }, "Seen in the last"));
    var group = el("span", { "class": "group" });
    windows.forEach(function (wn) {
      var b = el("button", { type: "button" }, wn[1]);
      if (state.findWindow === wn[0]) b.setAttribute("class", "on");
      b.addEventListener("click", function () { state.findWindow = wn[0]; render(); });
      group.appendChild(b);
    });
    bar.appendChild(group);
    sec.appendChild(bar);

    var list = findingsSeen(doc.findings, now - state.findWindow, SEV_ORDER);
    var open = list.filter(function (f) { return f.state === "open"; }).length;
    var bySev = {};
    list.forEach(function (f) { bySev[f.severity] = (bySev[f.severity] || 0) + 1; });
    var parts = ["high", "medium", "low", "info"].filter(function (s) { return bySev[s]; })
      .map(function (s) { return bySev[s] + " " + s; });
    var label = windows.filter(function (wn) { return wn[0] === state.findWindow; })[0];
    sec.appendChild(el("p", { "class": "fsum" }, list.length
      ? list.length + " finding" + (list.length === 1 ? "" : "s") + " seen in the last " +
        (label ? label[1] : fmtDuration(state.findWindow)) + ": " + parts.join(", ") + ". " +
        open + " still open."
      : "No findings seen in the last " + (label ? label[1] : fmtDuration(state.findWindow)) + "."));
    if (!list.length) return;

    var table = el("table", { "class": "flist" });
    var head = el("tr");
    ["", "Finding", "About", "Status", "Started", "Last seen", "Came back"].forEach(function (h) {
      head.appendChild(el("th", {}, h));
    });
    table.appendChild(head);
    list.forEach(function (f) {
      var tr = el("tr", { "class": f.state === "open" ? "open" : "resolved" });
      var sev = el("td");
      var badge = el("span", { "class": "sev" }, f.severity);
      badge.style.background = SEVERITY[f.severity] || C.gray;
      sev.appendChild(badge);
      tr.appendChild(sev);
      var what = el("td", { "class": "fwhat" });
      what.appendChild(el("div", { "class": "ftitle" }, f.title));
      what.appendChild(el("div", { "class": "fid" }, f.rule_id + (f.muted ? " · muted" : "")));
      tr.appendChild(what);
      tr.appendChild(el("td", {}, f.subject || "Blue Iris and this PC"));
      var status = el("td");
      if (f.state === "open") {
        status.appendChild(el("span", { "class": "dot on" }));
        status.appendChild(document.createTextNode(f.held ? " Open (not checked lately)" : " Open now"));
      } else {
        status.appendChild(el("span", { "class": "dot" }));
        status.appendChild(document.createTextNode(" Resolved" + (f.resolved_at ? " " + fmtTime(f.resolved_at, true) : "")));
      }
      tr.appendChild(status);
      tr.appendChild(el("td", { "class": "num" }, f.first_seen ? fmtTime(f.first_seen, true) : "–"));
      tr.appendChild(el("td", { "class": "num" }, f.last_seen ? fmtTime(f.last_seen, true) : "–"));
      var back = (f.times_opened || 1) - 1;
      tr.appendChild(el("td", { "class": "num" }, back ? back + (back === 1 ? " time" : " times") : "–"));
      table.appendChild(tr);
    });
    var wrap = el("div", { "class": "card flcard" });
    wrap.appendChild(table);
    sec.appendChild(wrap);
  }

  function hoursSection() {
    var cams = cameras();
    if (!cams.length) return;
    var v = view();
    var sec = section("🌗 Time of day", "For the period shown, per hour of the day: stream losses (bars) and " +
      "average ping loss (line). A block of bad hours every day, or spikes at the same hour, points to a " +
      "cause that follows the clock: daylight, something on a timer, or a scheduled job.");
    var grid = el("div", { "class": "hours" });
    cams.forEach(function (c) {
      var losses = countByHour(eventsOf(["stream_loss"], c).map(function (e) { return e.ts; }), hourOf);
      var lossS = find(c, "loss_pct", "ping");
      var prof = lossS ? hourProfile(range(), lossS.values, v[0], v[1], hourOf) : [];
      var box = el("div", { "class": "hbox" });
      box.appendChild(el("h4", {}, name(c)));
      var W = 340, H = 150, l = 34, rr = 34, t = 8, b = 22, w = W - l - rr, h = H - t - b, bw = w / 24;
      var s = svg("svg", { width: W, height: H, viewBox: "0 0 " + W + " " + H, role: "img" });
      var top = niceMax(Math.max.apply(null, losses.concat([1])));
      var ptop = niceMax(Math.max.apply(null, prof.map(function (p) { return p || 0; }).concat([0.1])));
      s.appendChild(svg("rect", { x: l, y: t, width: w, height: h, fill: C.plot, stroke: C.grid }));
      niceTicks(0, top, 2).forEach(function (tv) {
        var yy = t + h - tv / top * h;
        s.appendChild(svg("line", { x1: l, x2: l + w, y1: yy, y2: yy, stroke: C.grid }));
        s.appendChild(svg("text", { x: l - 4, y: yy + 4, "text-anchor": "end", "class": "tick" }, fmtTick(tv)));
      });
      niceTicks(0, ptop, 2).forEach(function (tv) {
        s.appendChild(svg("text", { x: l + w + 4, y: t + h - tv / ptop * h + 4, "class": "tick ptick" }, fmtTick(tv) + "%"));
      });
      losses.forEach(function (n, hr) {
        var bh = n / top * h;
        var bar = svg("rect", { x: l + hr * bw + 1, y: t + h - bh, width: bw - 2, height: bh, fill: C.lossBar });
        bar.appendChild(svg("title", {}, clockText(hr, 0, state.clock) + " to " +
          clockText((hr + 1) % 24, 0, state.clock) + ": " + n + " stream losses, " +
          "ping loss " + fmtNum(prof[hr]) + "%"));
        s.appendChild(bar);
      });
      var d = "";
      prof.forEach(function (p, hr) {
        if (p === null) return;
        d += (d ? "L" : "M") + (l + hr * bw + bw / 2).toFixed(1) + "," + (t + h - p / ptop * h).toFixed(1);
      });
      if (d) s.appendChild(svg("path", { d: d, fill: "none", stroke: C.blue, "stroke-width": 2 }));
      [0, 3, 6, 9, 12, 15, 18, 21].forEach(function (hr) {
        s.appendChild(svg("text", { x: l + hr * bw + bw / 2, y: H - 6, "text-anchor": "middle", "class": "tick" },
          hourText(hr, state.clock)));
      });
      box.appendChild(s);
      var leg = el("div", { "class": "legend" });
      [["area", C.lossBar, "stream losses (left)"], ["line", C.blue, "ping loss % (right)"]].forEach(function (x) {
        var it = el("span", { "class": "li" });
        var sw = el("span", { "class": "sw " + x[0] });
        if (x[0] === "line") sw.style.borderColor = x[1]; else sw.style.background = x[1];
        it.appendChild(sw);
        it.appendChild(document.createTextNode(x[2]));
        leg.appendChild(it);
      });
      box.appendChild(leg);
      grid.appendChild(box);
    });
    sec.appendChild(grid);
  }

  function linksSection() {
    if (!doc.links || !doc.links.length) return;
    var v = view();
    // Only relative links to report files next to this page: never a script or web URL.
    var items = doc.links.filter(function (l) { return l.ts >= v[0] && l.ts < v[1] && safeHref(l.href); });
    if (!items.length) return;
    var sec = section("📄 Reports", "Crash pages and daily reports in this period.");
    var ul = el("ul");
    items.forEach(function (l) {
      var li = el("li");
      li.appendChild(el("a", { href: l.href }, l.label));
      ul.appendChild(li);
    });
    sec.appendChild(ul);
  }

  // ---- controls and drawing ----------------------------------------------------------

  function controls() {
    document.getElementById("bd-meta").textContent = "Data from the monitor up to " +
      (doc.newest_sample ? fmtTime(doc.newest_sample, true) : "–") + ", made " +
      fmtTime(Date.parse(doc.generated_at) / 1000, true) + ". Times are the Blue Iris PC's local " +
      "time" + (TZ.name ? " (" + TZ.name + ")" : "") + ".";
    var bar = document.getElementById("bd-controls");
    bar.textContent = "";
    var group = el("span", { "class": "group" });
    Object.keys(doc.ranges).map(function (k) { return [k, doc.ranges[k].label || k]; }).forEach(function (rg) {
      var b = el("button", { type: "button" }, rg[1]);
      if (state.range === rg[0] && !state.view) b.setAttribute("class", "on");
      b.addEventListener("click", function () { state.range = rg[0]; state.view = null; render(); });
      group.appendChild(b);
    });
    bar.appendChild(group);
    if (state.view) {
      var z = el("button", { type: "button", "class": "zoom" }, "Zoom out");
      z.addEventListener("click", function () { state.view = null; render(); });
      bar.appendChild(z);
    }
    var pick = el("select", { "aria-label": "Cameras" });
    pick.appendChild(el("option", { value: "all" }, "All cameras"));
    subjects("camera:").forEach(function (c) { pick.appendChild(el("option", { value: c }, name(c))); });
    pick.value = state.camera;
    pick.addEventListener("change", function () { state.camera = pick.value; render(); });
    bar.appendChild(pick);
    var clk = el("span", { "class": "group", title: "Clock" });
    [["24h", "24 h"], ["12h", "12 h"]].forEach(function (c) {
      var b = el("button", { type: "button" }, c[1]);
      if (state.clock === c[0]) b.setAttribute("class", "on");
      b.addEventListener("click", function () { state.clock = c[0]; render(); });
      clk.appendChild(b);
    });
    bar.appendChild(clk);
    var th = el("span", { "class": "group", title: "Light or dark" });
    [["auto", "Auto", "Follow Windows"], ["light", "☀️", "Light"], ["dark", "🌙", "Dark"]].forEach(function (c) {
      var b = el("button", { type: "button", title: c[2], "aria-label": c[2] }, c[1]);
      if (state.theme === c[0]) b.setAttribute("class", "on");
      b.addEventListener("click", function () {
        state.theme = c[0];
        try { window.localStorage.setItem("bi-doctor-theme", c[0]); } catch (e) { /* not kept */ }
        render();
      });
      th.appendChild(b);
    });
    bar.appendChild(th);
    bar.appendChild(el("span", { "class": "hint" }, "Drag across a chart to zoom in."));
    var save = el("button", { type: "button", "class": "save" }, "Save data (JSON)");
    save.addEventListener("click", function () {
      var blob = new Blob([JSON.stringify(doc)], { type: "application/json" });
      var a = el("a", { href: URL.createObjectURL(blob), download: "dashboard.json" });
      document.body.appendChild(a); a.click(); a.remove();
    });
    bar.appendChild(save);
  }

  function render() {
    if (!doc) return;
    closeLarge(true);
    applyTheme();
    hooks = [];
    specs = {};
    hideTip();
    main.textContent = "";
    controls();
    overview();
    timeline();
    cameraSection();
    networkSection();
    blueIrisSection();
    aiSection();
    trendsSection();
    changesSection();
    findingsSection();
    hoursSection();
    linksSection();
    if (state.expanded) openLarge();
  }

  // "dashboard.html#7d" opens on that range, and "#7d&expand=<chart>" with one chart large
  // (links from the daily report can use this).
  (location.hash || "").replace("#", "").split("&").forEach(function (part) {
    if (doc && doc.ranges[part]) state.range = part;
    if (part.indexOf("expand=") === 0) {
      try { state.expanded = decodeURIComponent(part.slice(7)); } catch (e) { state.expanded = null; }
    }
  });

  var resizeTimer = null, lastWidth = main.clientWidth;
  window.addEventListener("resize", function () {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(function () {
      if (Math.abs(main.clientWidth - lastWidth) > 20) { lastWidth = main.clientWidth; render(); }
    }, 200);
  });
  if (darkQuery) {
    var redraw = function () { if (state.theme === "auto") render(); };
    if (darkQuery.addEventListener) darkQuery.addEventListener("change", redraw);
    else if (darkQuery.addListener) darkQuery.addListener(redraw);
  }
  var shown = false;
  root.BiDoctorDashboard = {
    /** Show (or update) the dashboard with a document; zoom, range, camera, clock and
     * theme choices are kept across updates. */
    show: function (d) {
      doc = d;
      TZ = doc.timezone || {};
      if (!shown) state.clock = doc.clock === "12h" ? "12h" : "24h";
      shown = true;
      if (!doc.ranges[state.range]) { state.range = Object.keys(doc.ranges)[0]; state.view = null; }
      render();
    },
  };
  if (doc) render();
})(this);
