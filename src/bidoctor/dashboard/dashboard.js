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
    return v.toPrecision(2);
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

  /** A link target the page may use: a relative path, no scheme, no leading slash. */
  function safeHref(href) {
    return typeof href === "string" && href.length > 0 && !/^[a-z][a-z0-9+.-]*:/i.test(href) &&
      href.charAt(0) !== "/" && href.charAt(0) !== "\\";
  }

  var helpers = {
    extent: extent, segments: segments, niceTicks: niceTicks, niceMax: niceMax,
    timeTicks: timeTicks, fmtNum: fmtNum, display: display, scaled: scaled,
    indexRange: indexRange, clampView: clampView, outageBands: outageBands,
    hourProfile: hourProfile, countByHour: countByHour, valueAt: valueAt, safeHref: safeHref,
  };

  if (typeof module !== "undefined" && module.exports) {
    module.exports = helpers; // Node.js tests: no page
    return;
  }

  // ---------------------------------------------------------------- the page

  var doc = JSON.parse(document.getElementById("bd-data").textContent);
  var SVGNS = "http://www.w3.org/2000/svg";
  var COLORS = {
    line: "#1f6fb2", line2: "#9a4fc4", band: "rgba(31,111,178,0.15)", p95: "#8fb8db",
    loss: "#d0453a", outage: "rgba(208,69,58,0.18)", gap: "rgba(120,120,120,0.16)",
    ref: "#d08a00", grid: "#eee", axis: "#888", cursor: "#444",
  };
  var SEVERITY = { high: "#c0392b", medium: "#d68910", low: "#2e86c1", info: "#7f8c8d" };
  var MARKS = {
    crash: ["#c0392b", "Blue Iris crashed"],
    bi_started: ["#1f6fb2", "Blue Iris started"],
    bi_stopped: ["#7f8c8d", "Blue Iris stopped"],
    boot: ["#7f8c8d", "Windows started"],
    unexpected_shutdown: ["#c0392b", "Windows shut down unexpectedly"],
    hardware_error: ["#c0392b", "Hardware error"],
    display_reset: ["#d68910", "Graphics driver reset"],
    log_gap: ["#7f8c8d", "Possible gap in the Blue Iris log"],
    finding_opened: ["#d68910", "Finding opened"],
  };

  var state = { range: "24h", view: null, cursor: null, sel: null };
  var cursorHooks = [];
  var main = document.getElementById("bd-main");

  function el(tag, attrs, text) {
    var e = document.createElement(tag);
    for (var k in attrs || {}) e.setAttribute(k, attrs[k]);
    if (text !== undefined) e.textContent = text;
    return e;
  }

  function svg(tag, attrs) {
    var e = document.createElementNS(SVGNS, tag);
    for (var k in attrs || {}) e.setAttribute(k, attrs[k]);
    return e;
  }

  function name(subject) {
    return doc.names[subject] || subject.split(":").slice(1).join(":") || subject;
  }

  function hourOf(ts) { return new Date(ts * 1000).getHours(); }

  function offset(ts) { return -new Date(ts * 1000).getTimezoneOffset() * 60; }

  function fmtTime(ts, withDate) {
    var d = new Date(ts * 1000);
    var hm = ("0" + d.getHours()).slice(-2) + ":" + ("0" + d.getMinutes()).slice(-2);
    if (!withDate) return hm;
    return d.toLocaleDateString(undefined, { day: "numeric", month: "short" }) + " " + hm;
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

  function eventsOf(kinds, subject) {
    var v = view();
    return doc.events.filter(function (e) {
      return kinds.indexOf(e.kind) >= 0 && (!subject || e.subject === subject) &&
        e.ts >= v[0] && e.ts < v[1];
    });
  }

  function gapBands() {
    var c = doc.coverage, out = [];
    (c.monitor_gaps || []).forEach(function (g) { out.push(g); });
    return out;
  }

  // ---- one chart ------------------------------------------------------------

  var W = 0, M = { l: 48, r: 10, t: 16, b: 16 }, H = 74, H_BARE = 60;

  /** spec: {title, unit, lines: [{s: series, field, color, label, k}], max, ref,
   *  bands: [[from, to]], bandColor, ticks: [ts], tickColor} */
  function chart(parent, spec) {
    var r = range(), v = view();
    var labels = spec.xlabels !== false;
    var CH = labels ? H : H_BARE, mb = labels ? M.b : 2;
    var w = W - M.l - M.r, h = CH - M.t - mb;
    var idx = indexRange(r, v[0], v[1]);
    var lines = spec.lines.filter(function (l) { return l.s; });
    var arrays = [];
    lines.forEach(function (l) {
      var k = display(l.s.unit).k * (l.k || 1);
      l.vals = scaled(l.s[l.field || "values"], k);
      l.lo = l.s.min && l.field === undefined ? scaled(l.s.min, k) : null;
      l.hi = l.s.max && l.field === undefined ? scaled(l.s.max, k) : null;
      arrays.push(l.vals.slice(idx[0], idx[1]));
      if (l.p95 && l.s.p95) arrays.push(scaled(l.s.p95, k).slice(idx[0], idx[1]));
    });
    var ex = extent(arrays);
    var top = spec.max !== undefined ? spec.max : niceMax(ex ? Math.max(ex[1], spec.ref || 0) : 1);
    var box = el("div", { "class": "chart" });
    var head = el("div", { "class": "chead" });
    head.appendChild(el("span", { "class": "ctitle" }, spec.title));
    var unit = spec.unit !== undefined ? spec.unit : (lines[0] ? display(lines[0].s.unit).unit : "");
    var readout = el("span", { "class": "cval" }, "");
    head.appendChild(readout);
    box.appendChild(head);
    var s = svg("svg", { width: W, height: CH, viewBox: "0 0 " + W + " " + CH, role: "img" });
    var t = svg("title"); t.textContent = spec.title; s.appendChild(t);
    function x(ts) { return M.l + (ts - v[0]) / (v[1] - v[0]) * w; }
    function y(val) { return M.t + h - Math.min(val, top) / top * h; }
    function band(a, b, color) {
      var x0 = Math.max(M.l, x(a)), x1 = Math.min(M.l + w, x(b));
      if (x1 > x0) s.appendChild(svg("rect", { x: x0, y: M.t, width: Math.max(x1 - x0, 1), height: h, fill: color }));
    }
    gapBands().forEach(function (g) { band(g[0], g[1], COLORS.gap); });
    (spec.bands || []).forEach(function (b) { band(b[0], b[1], spec.bandColor || COLORS.outage); });
    niceTicks(0, top, 2).forEach(function (tv) {
      s.appendChild(svg("line", { x1: M.l, x2: M.l + w, y1: y(tv), y2: y(tv), stroke: COLORS.grid }));
      var lab = svg("text", { x: M.l - 4, y: y(tv) + 3, "text-anchor": "end", "class": "tick" });
      lab.textContent = fmtNum(tv);
      s.appendChild(lab);
    });
    var tt = timeTicks(v[0], v[1], Math.max(2, Math.floor(w / 90)), offset);
    tt.ticks.forEach(function (ts) {
      s.appendChild(svg("line", { x1: x(ts), x2: x(ts), y1: M.t, y2: M.t + h, stroke: COLORS.grid }));
      if (!labels) return;
      var lab = svg("text", { x: x(ts), y: CH - 3, "text-anchor": "middle", "class": "tick" });
      lab.textContent = fmtTime(ts, tt.step >= DAY || hourOf(ts) === 0);
      s.appendChild(lab);
    });
    if (spec.ref !== undefined && spec.ref < top) {
      s.appendChild(svg("line", { x1: M.l, x2: M.l + w, y1: y(spec.ref), y2: y(spec.ref),
        stroke: COLORS.ref, "stroke-dasharray": "4 3" }));
    }
    function path(vals, color, width, fillTo) {
      segments(vals, idx[0], idx[1]).forEach(function (seg) {
        var d = "";
        for (var i = seg[0]; i < seg[1]; i++) {
          var px = x(r.from + (i + 0.5) * r.step), py = y(vals[i]);
          d += (i === seg[0] ? "M" : "L") + px.toFixed(1) + "," + py.toFixed(1);
        }
        if (seg[1] - seg[0] === 1) {
          s.appendChild(svg("circle", { cx: x(r.from + (seg[0] + 0.5) * r.step), cy: y(vals[seg[0]]), r: 1.5, fill: color }));
          return;
        }
        if (fillTo) {
          d += "L" + x(r.from + (seg[1] - 0.5) * r.step).toFixed(1) + "," + y(0).toFixed(1) +
            "L" + x(r.from + (seg[0] + 0.5) * r.step).toFixed(1) + "," + y(0).toFixed(1) + "Z";
          s.appendChild(svg("path", { d: d, fill: fillTo, stroke: "none" }));
        } else {
          s.appendChild(svg("path", { d: d, fill: "none", stroke: color, "stroke-width": width }));
        }
      });
    }
    lines.forEach(function (l) {
      if (l.lo && l.hi && spec.minmax) {
        // min-max band: a closed shape per segment
        segments(l.vals, idx[0], idx[1]).forEach(function (seg) {
          var up = "", dn = "";
          for (var i = seg[0]; i < seg[1]; i++) {
            var px = x(r.from + (i + 0.5) * r.step).toFixed(1);
            up += (i === seg[0] ? "M" : "L") + px + "," + y(l.hi[i] === null ? l.vals[i] : l.hi[i]).toFixed(1);
            dn = "L" + px + "," + y(l.lo[i] === null ? l.vals[i] : l.lo[i]).toFixed(1) + dn;
          }
          s.appendChild(svg("path", { d: up + dn + "Z", fill: COLORS.band, stroke: "none" }));
        });
      }
      if (l.p95 && l.s.p95) path(scaled(l.s.p95, display(l.s.unit).k), COLORS.p95, 1);
      if (l.area) path(l.vals, l.color, 1, l.color);
      else path(l.vals, l.color || COLORS.line, 1.4);
    });
    (spec.ticks || []).forEach(function (ts) {
      s.appendChild(svg("line", { x1: x(ts), x2: x(ts), y1: M.t + h - 6, y2: M.t + h,
        stroke: spec.tickColor || COLORS.loss }));
    });
    var cur = svg("line", { y1: M.t, y2: M.t + h, stroke: COLORS.cursor, visibility: "hidden" });
    s.appendChild(cur);
    var sel = svg("rect", { y: M.t, height: h, fill: "rgba(31,111,178,0.2)", visibility: "hidden" });
    s.appendChild(sel);
    var hit = svg("rect", { x: M.l, y: 0, width: w, height: CH, fill: "transparent", "class": "hit" });
    s.appendChild(hit);
    box.appendChild(s);
    parent.appendChild(box);

    function tAt(evt) {
      var rect = s.getBoundingClientRect();
      var px = Math.max(0, Math.min(w, evt.clientX - rect.left - M.l));
      return v[0] + px / w * (v[1] - v[0]);
    }
    hit.addEventListener("mousemove", function (evt) {
      setCursor(tAt(evt));
      if (state.sel) { state.sel.t1 = tAt(evt); drawSel(); }
    });
    hit.addEventListener("mouseleave", function () { setCursor(null); });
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
    cursorHooks.push(function (tc) {
      if (tc === null || tc < v[0] || tc > v[1]) {
        cur.setAttribute("visibility", "hidden");
        readout.textContent = "";
        return;
      }
      cur.setAttribute("x1", x(tc)); cur.setAttribute("x2", x(tc));
      cur.setAttribute("visibility", "visible");
      var parts = lines.map(function (l) {
        var val = valueAt(r, l.vals, tc);
        return (l.label ? l.label + " " : "") + fmtNum(val);
      });
      readout.textContent = fmtTime(tc, true) + "  " + parts.join(" · ") + " " + unit;
    });
  }

  function setCursor(t) {
    state.cursor = t;
    cursorHooks.forEach(function (f) { f(t); });
  }

  document.addEventListener("mouseup", function () {
    if (!state.sel) return;
    var a = Math.min(state.sel.t0, state.sel.t1), b = Math.max(state.sel.t0, state.sel.t1);
    state.sel.rect.setAttribute("visibility", "hidden");
    state.sel = null;
    var r = range();
    if ((b - a) > 4 * r.step) { state.view = clampView(a, b, r, 4 * r.step); render(); }
  });

  // ---- sections ---------------------------------------------------------------

  function section(title, note) {
    var sec = el("section");
    sec.appendChild(el("h2", {}, title));
    if (note) sec.appendChild(el("p", { "class": "note" }, note));
    main.appendChild(sec);
    return sec;
  }

  function timeline() {
    var sec = section("Timeline", "Crashes, Blue Iris starts, notes, settings changes and findings opened. " +
      "Grey stretches: the monitor was not recording.");
    var v = view(), w = W - M.l - M.r, h = 26;
    var s = svg("svg", { width: W, height: h + 18, viewBox: "0 0 " + W + " " + (h + 18), role: "img" });
    function x(ts) { return M.l + (ts - v[0]) / (v[1] - v[0]) * w; }
    s.appendChild(svg("rect", { x: M.l, y: 4, width: w, height: h, fill: "#fafafa", stroke: "#eee" }));
    gapBands().forEach(function (g) {
      var x0 = Math.max(M.l, x(g[0])), x1 = Math.min(M.l + w, x(g[1]));
      if (x1 > x0) s.appendChild(svg("rect", { x: x0, y: 4, width: x1 - x0, height: h, fill: COLORS.gap }));
    });
    function mark(ts, color, label, shape) {
      if (ts < v[0] || ts > v[1]) return;
      var m = shape === "note"
        ? svg("rect", { x: x(ts) - 3, y: 8, width: 6, height: 6, fill: "#7d3c98" })
        : svg("line", { x1: x(ts), x2: x(ts), y1: 4, y2: 4 + h, stroke: color, "stroke-width": 2 });
      var t = svg("title"); t.textContent = fmtTime(ts, true) + "  " + label; m.appendChild(t);
      s.appendChild(m);
    }
    doc.events.forEach(function (e) {
      var mk = MARKS[e.kind];
      if (!mk) return;
      var extra = e.data && e.data.version ? " (" + e.data.version + ")" : "";
      if (e.kind === "finding_opened") extra = ": " + (e.data && e.data.rule_id || "") + " " + (e.subject || "");
      if (e.kind === "crash" && e.data && e.data.signature) extra = ": " + e.data.signature;
      mark(e.ts, mk[0], mk[1] + extra);
    });
    doc.settings_changes.forEach(function (c) {
      mark(c.ts, "#95a5a6", "Settings changed: " + c.paths.slice(0, 5).join(", "));
    });
    doc.notes.forEach(function (n) { mark(n.ts, "#7d3c98", "Note: " + n.text, "note"); });
    var tt = timeTicks(v[0], v[1], Math.max(2, Math.floor(w / 90)), offset);
    tt.ticks.forEach(function (ts) {
      var lab = svg("text", { x: x(ts), y: h + 16, "text-anchor": "middle", "class": "tick" });
      lab.textContent = fmtTime(ts, tt.step >= DAY || hourOf(ts) === 0);
      s.appendChild(lab);
    });
    sec.appendChild(s);
    var first = doc.coverage.first_sample;
    if (first && first > v[0]) {
      sec.appendChild(el("p", { "class": "note" }, "The monitor started recording on " +
        fmtTime(first, true) + "; the grey stretch before it has no data yet."));
    }
    var list = el("ul", { "class": "notes" });
    doc.notes.filter(function (n) { return n.ts >= v[0] && n.ts < v[1]; }).forEach(function (n) {
      list.appendChild(el("li", {}, fmtTime(n.ts, true) + "  " + n.text));
    });
    if (list.childNodes.length) sec.appendChild(list);
  }

  function cameras() {
    var cams = subjects("camera:");
    if (!cams.length) return;
    var sec = section("Cameras", "Per camera: frame rate, main-stream bitrate, ping loss, and latency " +
      "(median; light line: 95th percentile). Red ticks: stream losses; red bands: outages.");
    var r = range();
    cams.forEach(function (c) {
      var card = el("div", { "class": "card" });
      var conn = doc.connections[c];
      card.appendChild(el("h3", {}, name(c) + (conn ? "  (" + (conn === "wifi" ? "Wi-Fi" : "wired") + ")" : "")));
      var losses = eventsOf(["stream_loss"], c).map(function (e) { return e.ts; });
      var bands = outageBands(doc.events, c, r.to);
      chart(card, { title: "Frame rate", minmax: true, bands: bands, ticks: losses, xlabels: false,
        lines: [{ s: find(c, "fps") }] });
      chart(card, { title: "Bitrate", xlabels: false, lines: [{ s: find(c, "bps") }] });
      chart(card, { title: "Ping loss", unit: "%", ticks: losses, xlabels: false,
        lines: [{ s: find(c, "loss_pct", "ping"), area: true, color: "rgba(208,69,58,0.55)" }] });
      chart(card, { title: "Latency", lines: [{ s: find(c, "rtt_ms", "ping"), p95: true }] });
      sec.appendChild(card);
    });
  }

  function network() {
    var devs = subjects("device:");
    if (!devs.length) return;
    var sec = section("Network", "The router and the internet, from this PC.");
    devs.forEach(function (d) {
      var card = el("div", { "class": "card" });
      card.appendChild(el("h3", {}, name(d)));
      chart(card, { title: "Ping loss", unit: "%", xlabels: false,
        lines: [{ s: find(d, "loss_pct"), area: true, color: "rgba(208,69,58,0.55)" }] });
      chart(card, { title: "Latency", lines: [{ s: find(d, "rtt_ms"), p95: true }] });
      sec.appendChild(card);
    });
  }

  function blueIris() {
    var sec = section("Blue Iris and this PC", "Committed memory is RAM plus the page file in use; " +
      "the dashed line is 90% of the limit.");
    var card = el("div", { "class": "card" });
    var p = "process:blueiris", m = "system:memory";
    chart(card, { xlabels: false, title: "Blue Iris CPU", unit: "%", lines: [{ s: find(p, "cpu_pct", "perf") }] });
    chart(card, { xlabels: false, title: "Blue Iris memory", lines: [{ s: find(p, "private_mb", "perf"), label: "private" }] });
    chart(card, { xlabels: false, title: "Blue Iris handles", unit: "", lines: [{ s: find(p, "handles", "perf") }] });
    chart(card, { xlabels: false, title: "GPU use", unit: "%", lines: [
      { s: find(p, "gpu_3d_pct", "perf"), label: "3D/AI" },
      { s: find(p, "gpu_decode_pct", "perf"), label: "decode", color: COLORS.line2 }] });
    chart(card, { xlabels: false, title: "Blue Iris GPU memory", lines: [{ s: find(p, "gpu_mem_mb", "perf") }] });
    chart(card, { xlabels: false, title: "Committed memory", unit: "%", max: 100, ref: 90, lines: [{ s: find(m, "commit_pct") }] });
    chart(card, { xlabels: false, title: "Committed and limit", unit: "GB", lines: [
      { s: find(m, "commit_gb"), label: "used" },
      { s: find(m, "commit_limit_gb"), label: "limit", color: COLORS.ref }] });
    chart(card, { title: "RAM in use", unit: "%", max: 100, lines: [{ s: find(m, "ram_pct") }] });
    sec.appendChild(card);
  }

  function ai() {
    var cams = subjects("camera:").filter(function (c) { return find(c, "ai_ms", "bilog"); });
    if (!cams.length) return;
    var sec = section("AI", "Time per AI check (mean per step) and how many checks; ticks: AI errors.");
    var errors = eventsOf(["ai_error"]).map(function (e) { return e.ts; });
    cams.forEach(function (c) {
      var card = el("div", { "class": "card" });
      card.appendChild(el("h3", {}, name(c)));
      chart(card, { title: "AI check time", ticks: errors, xlabels: false,
        lines: [{ s: find(c, "ai_ms", "bilog") }] });
      chart(card, { title: "AI checks", unit: "", lines: [{ s: find(c, "ai_ms", "bilog"), field: "n", area: true, color: "rgba(31,111,178,0.5)" }] });
      sec.appendChild(card);
    });
  }

  function findings() {
    var v = view();
    var rows = doc.findings.filter(function (f) {
      return f.spans.some(function (sp) { return (sp[1] === null || sp[1] > v[0]) && sp[0] < v[1]; });
    });
    if (!rows.length) return;
    var sec = section("Findings over time", "Each bar runs from when a finding was opened to when it " +
      "was resolved; an open finding runs to the end.");
    var w = W - M.l - M.r, rowH = 16;
    var labW = Math.min(260, Math.floor(W * 0.3));
    var s = svg("svg", { width: W, height: rows.length * rowH + 4, role: "img" });
    function x(ts) { return labW + (Math.max(v[0], Math.min(v[1], ts)) - v[0]) / (v[1] - v[0]) * (W - labW - M.r); }
    rows.forEach(function (f, i) {
      var yy = i * rowH + 2;
      var lab = svg("text", { x: 0, y: yy + 11, "class": "flabel" });
      lab.textContent = f.rule_id + "  " + (f.subject || "") + (f.held ? "  (not checked)" : "");
      s.appendChild(lab);
      f.spans.forEach(function (sp) {
        var a = x(sp[0]), b = x(sp[1] === null ? v[1] : sp[1]);
        if (b <= a) return;
        var bar = svg("rect", { x: a, y: yy + 2, width: Math.max(2, b - a), height: rowH - 5,
          fill: SEVERITY[f.severity] || "#888", opacity: f.muted ? 0.35 : 0.85 });
        var t = svg("title");
        t.textContent = f.title + " (" + f.severity + "): " + fmtTime(sp[0], true) + " to " +
          (sp[1] === null ? "now" : fmtTime(sp[1], true));
        bar.appendChild(t);
        s.appendChild(bar);
      });
    });
    sec.appendChild(s);
  }

  function hours() {
    var cams = subjects("camera:");
    if (!cams.length) return;
    var v = view();
    var sec = section("Time of day", "Stream losses per hour of the day (bars) and average ping loss " +
      "(line), over the period shown.");
    var grid = el("div", { "class": "hours" });
    cams.forEach(function (c) {
      var losses = countByHour(eventsOf(["stream_loss"], c).map(function (e) { return e.ts; }), hourOf);
      var loss = find(c, "loss_pct", "ping");
      var prof = loss ? hourProfile(range(), loss.values, v[0], v[1], hourOf) : [];
      var cw = 220, ch = 70, bw = (cw - 20) / 24;
      var box = el("div", { "class": "hbox" });
      box.appendChild(el("div", { "class": "ctitle" }, name(c)));
      var s = svg("svg", { width: cw, height: ch, role: "img" });
      var top = Math.max(1, Math.max.apply(null, losses));
      var ptop = niceMax(Math.max.apply(null, prof.map(function (p) { return p || 0; })));
      losses.forEach(function (n, hr) {
        var bh = n / top * (ch - 16);
        var b = svg("rect", { x: 10 + hr * bw, y: ch - 12 - bh, width: bw - 1, height: bh, fill: "rgba(208,69,58,0.6)" });
        var t = svg("title"); t.textContent = ("0" + hr).slice(-2) + ":00  " + n + " losses, ping loss " + fmtNum(prof[hr]) + "%";
        b.appendChild(t);
        s.appendChild(b);
      });
      var d = "";
      prof.forEach(function (p, hr) {
        if (p === null) return;
        d += (d ? "L" : "M") + (10 + hr * bw + bw / 2).toFixed(1) + "," + (ch - 12 - p / ptop * (ch - 16)).toFixed(1);
      });
      if (d) s.appendChild(svg("path", { d: d, fill: "none", stroke: COLORS.line, "stroke-width": 1.4 }));
      [0, 6, 12, 18].forEach(function (hr) {
        var lab = svg("text", { x: 10 + hr * bw, y: ch - 1, "class": "tick" });
        lab.textContent = ("0" + hr).slice(-2);
        s.appendChild(lab);
      });
      box.appendChild(s);
      grid.appendChild(box);
    });
    sec.appendChild(grid);
  }

  function links() {
    if (!doc.links || !doc.links.length) return;
    var v = view();
    // Only relative links to report files next to this page: never a script or web URL.
    var items = doc.links.filter(function (l) {
      return l.ts >= v[0] && l.ts < v[1] && safeHref(l.href);
    });
    if (!items.length) return;
    var sec = section("Reports");
    var ul = el("ul");
    items.forEach(function (l) {
      var li = el("li");
      var a = el("a", { href: l.href }, l.label);
      li.appendChild(a);
      ul.appendChild(li);
    });
    sec.appendChild(ul);
  }

  // ---- controls and drawing -------------------------------------------------------

  function controls() {
    var meta = document.getElementById("bd-meta");
    meta.textContent = "Data from the monitor up to " +
      (doc.newest_sample ? fmtTime(doc.newest_sample, true) : "–") + ", made " +
      fmtTime(Date.parse(doc.generated_at) / 1000, true) + ". Times are this PC's local time.";
    var bar = document.getElementById("bd-controls");
    bar.textContent = "";
    [["24h", "24 hours"], ["7d", "7 days"], ["30d", "30 days"]].forEach(function (rg) {
      var b = el("button", { type: "button" }, rg[1]);
      if (state.range === rg[0] && !state.view) b.setAttribute("class", "on");
      b.addEventListener("click", function () { state.range = rg[0]; state.view = null; render(); });
      bar.appendChild(b);
    });
    if (state.view) {
      var z = el("button", { type: "button", "class": "on" }, "Zoom out");
      z.addEventListener("click", function () { state.view = null; render(); });
      bar.appendChild(z);
    }
    var v = view();
    bar.appendChild(el("span", { "class": "shown" }, fmtTime(v[0], true) + " to " + fmtTime(v[1], true) +
      "  ·  drag across a chart to zoom"));
    var save = el("button", { type: "button" }, "Save data (JSON)");
    save.addEventListener("click", function () {
      var blob = new Blob([JSON.stringify(doc)], { type: "application/json" });
      var a = el("a", { href: URL.createObjectURL(blob), download: "dashboard.json" });
      document.body.appendChild(a); a.click(); a.remove();
    });
    bar.appendChild(save);
  }

  function render() {
    W = Math.max(480, Math.min(1400, main.clientWidth - 24));
    cursorHooks = [];
    main.textContent = "";
    controls();
    timeline();
    cameras();
    network();
    blueIris();
    ai();
    findings();
    hours();
    links();
  }

  // "dashboard.html#7d" opens on that range (links from the daily report can use this).
  var wanted = (location.hash || "").replace("#", "");
  if (doc.ranges[wanted]) state.range = wanted;

  var resizeTimer = null;
  window.addEventListener("resize", function () {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(render, 200);
  });
  render();
})(this);
