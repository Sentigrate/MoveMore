/* Small SVG chart helpers for MoveMore (no libraries). Times are local wall-clock ms encoded as
 * UTC, so all formatting uses UTC getters. */
(function () {
  const NS = "http://www.w3.org/2000/svg";
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

  function el(tag, attrs = {}, parent) {
    const node = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) if (v !== undefined && v !== null) node.setAttribute(k, v);
    if (parent) parent.appendChild(node);
    return node;
  }
  function text(parent, x, y, str, attrs = {}) {
    const t = el("text", { x, y, ...attrs }, parent);
    t.textContent = str;
    return t;
  }
  function svg(w, h, label) {
    return el("svg", { viewBox: `0 0 ${w} ${h}`, class: "chart", role: "img", "aria-label": label || "" });
  }
  const lin = (d0, d1, r0, r1) => (v) => r0 + ((v - d0) / (d1 - d0 || 1)) * (r1 - r0);
  function gradient(root, id, a, b, vertical = false) {
    const defs = root.querySelector("defs") || el("defs", {}, root);
    const g = el("linearGradient", { id, x1: 0, y1: vertical ? 1 : 0, x2: vertical ? 0 : 1, y2: 0 }, defs);
    el("stop", { offset: "0%", "stop-color": a }, g);
    el("stop", { offset: "100%", "stop-color": b }, g);
    return `url(#${id})`;
  }
  const hhmm = (ms) => {
    const d = new Date(ms);
    return `${String(d.getUTCHours()).padStart(2, "0")}:${String(d.getUTCMinutes()).padStart(2, "0")}`;
  };

  /** Mobility-index ring: 0–100 with 50 marked as "your usual". */
  function ring(value, opts = {}) {
    const s = svg(120, 120, "Mobility index");
    s.classList.add("ring");
    const r = 48, c = 2 * Math.PI * r;
    const stroke = gradient(s, "ringgrad" + Math.random().toString(36).slice(2, 7), css("--grad-a"), css("--grad-b"));
    el("circle", { cx: 60, cy: 60, r, fill: "none", stroke: css("--track"), "stroke-width": 11 }, s);
    if (value !== null && value !== undefined) {
      const frac = Math.max(0, Math.min(1, value / 100));
      el("circle", {
        cx: 60, cy: 60, r, fill: "none", stroke: opts.provisional ? css("--muted") : stroke,
        "stroke-width": 11, "stroke-linecap": "round",
        "stroke-dasharray": `${c * frac} ${c}`, transform: "rotate(-90 60 60)",
      }, s);
    }
    // tick at 50 = your usual (bottom of the ring)
    el("line", { x1: 60, y1: 103, x2: 60, y2: 115, stroke: css("--ink"), "stroke-width": 2 }, s);
    text(s, 60, 66, value === null || value === undefined ? "–" : Math.round(value), {
      "text-anchor": "middle", "font-size": 32, "font-weight": 700, fill: css("--ink"),
    });
    text(s, 60, 84, opts.label || "index", { "text-anchor": "middle", "font-size": 11, fill: css("--muted") });
    return s;
  }

  /** 24 h activity: ENMO per minute as an area, sleep bands, walks, non-wear. */
  function dayActivity(day) {
    const W = 360, H = 170, L = 30, R = 8, T = 10, B = 22;
    const s = svg(W, H, "Activity over the day");
    const t0 = Date.parse(day.date + "T00:00:00Z"), t1 = t0 + 86400000;
    const x = lin(t0, t1, L, W - R);
    const m = day.minutes;
    const vals = m.enmo.filter((v) => v !== null);
    const cap = Math.max(150, Math.min(400, Math.ceil((Math.max(...vals, 0) * 1.05) / 50) * 50));
    const y = lin(0, cap, H - B, T);
    // non-wear hatch
    const defs = el("defs", {}, s);
    const pat = el("pattern", { id: "hatch", width: 6, height: 6, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" }, defs);
    el("line", { x1: 0, y1: 0, x2: 0, y2: 6, stroke: css("--line"), "stroke-width": 3 }, pat);
    let start = null;
    m.wear.forEach((w, i) => {
      if (!w && start === null) start = m.t[i];
      if ((w || i === m.wear.length - 1) && start !== null) {
        const end = w ? m.t[i] : m.t[i] + 60000;
        el("rect", { x: x(start), y: T, width: Math.max(1, x(end) - x(start)), height: H - B - T, fill: "url(#hatch)" }, s);
        start = null;
      }
    });
    (day.workouts || []).forEach((w) => {
      const ws = Date.parse(`${w.date}T${w.start}:00Z`), we = ws + w.duration_min * 60000;
      const a = Math.max(ws, t0), b = Math.min(we, t1);
      if (b <= a) return;
      if (w.type === "drinks" || w.type === "commute") { // context, not exercise: dashed outline
        el("rect", { x: x(a), y: T, width: x(b) - x(a), height: H - B - T, fill: "none", stroke: css("--amber"), "stroke-width": 1.5, "stroke-dasharray": "4 3", rx: 4 }, s);
        if (x(b) - x(a) > 40) text(s, x(a) + 3, T + 12, `${w.type === "drinks" ? "🍻" : "🚆"} ${w.type}`, { "font-size": 10, "font-weight": 700, fill: css("--ink-2") });
        return;
      }
      el("rect", { x: x(a), y: T, width: x(b) - x(a), height: H - B - T, fill: css("--amber"), opacity: 0.22, rx: 4 }, s);
      if (x(b) - x(a) > 48) text(s, x(a) + 3, T + 12, w.label || w.type, { "font-size": 10, "font-weight": 700, fill: css("--ink-2") });
    });
        (day.sleep_windows || []).forEach((sw) => {
      const a = Math.max(sw.onset, t0), b = Math.min(sw.wake, t1);
      if (b > a) el("rect", { x: x(a), y: T, width: x(b) - x(a), height: H - B - T, fill: css("--purple"), opacity: 0.13, rx: 4 }, s);
    });
    [50, 100, 200, 300].filter((v) => v < cap).forEach((v) => {
      el("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), class: "grid" }, s);
      text(s, L - 4, y(v) + 3, v, { "text-anchor": "end" });
    });
    // area
    const fill = gradient(s, "enmograd", css("--grad-a"), css("--grad-b"), true);
    let d = "", open = false;
    m.t.forEach((t, i) => {
      const v = m.enmo[i];
      if (v === null || !m.wear[i]) {
        if (open) { d += `L${x(m.t[i - 1]).toFixed(1)},${y(0)}Z`; open = false; }
        return;
      }
      const px = x(t).toFixed(1), py = y(Math.min(v, cap)).toFixed(1);
      d += open ? `L${px},${py}` : `M${px},${y(0)}L${px},${py}`;
      open = true;
    });
    if (open) d += `L${x(m.t[m.t.length - 1]).toFixed(1)},${y(0)}Z`;
    el("path", { d, fill, opacity: 0.9 }, s);
    // walks along the top
    (day.bouts || []).forEach((b) => {
      el("rect", { x: x(b.start), y: T - 6, width: Math.max(2, x(b.end) - x(b.start)), height: 4, rx: 2, fill: css("--aqua-dark") }, s);
    });
    el("line", { x1: L, x2: W - R, y1: H - B, y2: H - B, class: "axis" }, s);
    for (let h = 0; h <= 24; h += 6) text(s, x(t0 + h * 3600000), H - 6, `${String(h).padStart(2, "0")}:00`, { "text-anchor": "middle" });
    text(s, 2, T + 2, "mg", { "font-size": 10 });
    return s;
  }

  /** Hourly step bars. */
  function hourlySteps(hs) {
    const W = 360, H = 120, L = 30, R = 8, T = 8, B = 22;
    const s = svg(W, H, "Steps per hour");
    const max = Math.max(500, ...hs.steps);
    const top = Math.ceil(max / 500) * 500;
    const y = lin(0, top, H - B, T);
    const bw = (W - L - R) / 24;
    const fill = gradient(s, "stepgrad", css("--grad-a"), css("--grad-b"), true);
    [top / 2, top].forEach((v) => {
      el("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), class: "grid" }, s);
      text(s, L - 4, y(v) + 3, v >= 1000 ? `${v / 1000}k` : v, { "text-anchor": "end" });
    });
    hs.steps.forEach((v, i) => {
      if (!v) return;
      el("rect", { x: L + i * bw + 1.5, y: y(v), width: bw - 3, height: y(0) - y(v), rx: 3, fill }, s);
    });
    el("line", { x1: L, x2: W - R, y1: H - B, y2: H - B, class: "axis" }, s);
    for (let h = 0; h <= 24; h += 6) text(s, L + h * bw, H - 6, `${String(h).padStart(2, "0")}:00`, { "text-anchor": "middle" });
    return s;
  }

  /** Bars per day with a dashed goal line; bars that meet the goal use the brand gradient. */
  function goalBars(labels, values, goal, opts = {}) {
    const W = 360, H = opts.height || 170, L = 34, R = 8, T = 18, B = 24;
    const s = svg(W, H, opts.label || "");
    const max = Math.max(goal * 1.25, ...values.map((v) => v || 0));
    const step = max > 12000 ? 5000 : max > 4000 ? 2000 : max > 1000 ? 500 : max > 200 ? 100 : 30;
    const top = Math.ceil(max / step) * step;
    const y = lin(0, top, H - B, T);
    const bw = (W - L - R) / labels.length;
    const good = gradient(s, "goodgrad" + (opts.id || ""), css("--grad-a"), css("--grad-b"), true);
    for (let v = step; v <= top; v += step) {
      el("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), class: "grid" }, s);
      text(s, L - 4, y(v) + 3, v >= 1000 ? `${v / 1000}k` : v, { "text-anchor": "end" });
    }
    values.forEach((v, i) => {
      const cx = L + i * bw + bw / 2;
      if (v === null || v === undefined) {
        text(s, cx, H - B - 6, "–", { "text-anchor": "middle" });
      } else {
        const met = opts.lowerIsBetter ? v <= goal : v >= goal;
        el("rect", {
          x: cx - Math.min(bw * 0.32, 18), y: y(v), width: Math.min(bw * 0.64, 36), height: Math.max(1, y(0) - y(v)),
          rx: 6, fill: met ? good : css("--track"), stroke: met ? "none" : css("--line"),
        }, s);
        if (opts.showValues) text(s, cx, y(v) - 4, opts.fmt ? opts.fmt(v) : Math.round(v), { "text-anchor": "middle", "font-size": 10, fill: css("--ink-2") });
      }
      text(s, cx, H - 7, labels[i], { "text-anchor": "middle", "font-weight": 600 });
    });
    el("line", { x1: L, x2: W - R, y1: y(goal), y2: y(goal), stroke: css("--ink"), "stroke-width": 1.5, "stroke-dasharray": "5 4" }, s);
    text(s, W - R, y(goal) - 5, opts.goalLabel || `goal ${goal}`, { "text-anchor": "end", "font-size": 10, "font-weight": 700, fill: css("--ink") });
    el("line", { x1: L, x2: W - R, y1: H - B, y2: H - B, class: "axis" }, s);
    return s;
  }

  /** Sleep per night on an 18:00 → 12:00 axis (one row per day; the night ending that morning). */
  function sleepRows(labels, nights) {
    const rowH = 22, W = 360, L = 52, R = 8, T = 6, B = 22;
    const H = T + rowH * labels.length + B;
    const s = svg(W, H, "Sleep per night");
    const x = lin(-6, 12, L, W - R); // hours relative to midnight
    [-6, -3, 0, 3, 6, 9, 12].forEach((h) => {
      el("line", { x1: x(h), x2: x(h), y1: T, y2: H - B, class: "grid" }, s);
      text(s, x(h), H - 6, `${String((h + 24) % 24).padStart(2, "0")}:00`, { "text-anchor": "middle" });
    });
    const hrs = (iso, ref) => (Date.parse(iso + "Z") - ref) / 3600000;
    nights.forEach((n, i) => {
      const yy = T + i * rowH;
      text(s, L - 6, yy + rowH / 2 + 4, labels[i], { "text-anchor": "end", "font-weight": 600 });
      if (!n || !n.sleep_onset || !n.wake_time) return;
      const ref = Date.parse(n.date + "T00:00:00Z");
      const a = Math.max(-6, hrs(n.sleep_onset, ref)), b = Math.min(12, hrs(n.wake_time, ref));
      if (b <= a) return;
      el("rect", { x: x(a), y: yy + 4, width: x(b) - x(a), height: rowH - 8, rx: 7, fill: css("--purple"), opacity: n.met === false ? 0.45 : 0.9 }, s);
      if (n.tst_h) text(s, x(b) + 4, yy + rowH / 2 + 4, `${n.tst_h.toFixed(1)} h`, { "font-size": 10 });
    });
    return s;
  }

  /** Hour-by-day heat strip of mean ENMO (when you move). */
  function heat(labels, matrix) {
    const W = 360, L = 34, R = 8, T = 4, B = 20, cellH = 16;
    const H = T + cellH * labels.length + B;
    const s = svg(W, H, "Activity by hour");
    const cw = (W - L - R) / 24;
    const a = css("--grad-a"), b = css("--grad-b");
    matrix.forEach((row, i) => {
      text(s, L - 6, T + i * cellH + cellH / 2 + 4, labels[i], { "text-anchor": "end", "font-weight": 600 });
      (row || []).forEach((v, h) => {
        const op = v === null ? 0 : Math.min(1, Math.log1p(v) / Math.log1p(120));
        el("rect", {
          x: L + h * cw + 0.5, y: T + i * cellH + 0.5, width: cw - 1, height: cellH - 1, rx: 3,
          fill: v === null ? css("--bg") : b, "fill-opacity": v === null ? 1 : Math.max(0.06, op),
        }, s);
      });
    });
    for (let h = 0; h <= 24; h += 6) text(s, L + h * cw, H - 5, `${String(h).padStart(2, "0")}`, { "text-anchor": "middle" });
    return s;
  }

  /** Index line with the "your usual" band. */
  function indexLine(dates, values, provisional) {
    const W = 360, H = 150, L = 30, R = 8, T = 10, B = 22;
    const s = svg(W, H, "Mobility index over time");
    const x = lin(0, Math.max(1, dates.length - 1), L, W - R);
    const y = lin(0, 100, H - B, T);
    el("rect", { x: L, y: y(67), width: W - L - R, height: y(33) - y(67), fill: css("--you"), opacity: 0.08 }, s);
    el("line", { x1: L, x2: W - R, y1: y(50), y2: y(50), stroke: css("--you"), "stroke-dasharray": "4 4", opacity: 0.7 }, s);
    [0, 50, 100].forEach((v) => text(s, L - 4, y(v) + 3, v, { "text-anchor": "end" }));
    text(s, W - R, y(67) - 3, "your usual range", { "text-anchor": "end", "font-size": 10 });
    const draw = (vals, color, dash) => {
      let d = "";
      vals.forEach((v, i) => {
        if (v === null || v === undefined) return;
        d += `${d && vals[i - 1] !== null && vals[i - 1] !== undefined ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
      });
      if (d) el("path", { d, fill: "none", stroke: color, "stroke-width": 2.5, "stroke-dasharray": dash || null, "stroke-linejoin": "round" }, s);
      vals.forEach((v, i) => { if (v !== null && v !== undefined) el("circle", { cx: x(i), cy: y(v), r: 2.6, fill: color }, s); });
    };
    if (provisional) draw(provisional, css("--muted"), "3 3");
    draw(values, css("--aqua-dark"));
    const every = dates.length > 10 ? 7 : 1;
    dates.forEach((d, i) => {
      if (i % every) return;
      text(s, x(i), H - 6, d, { "text-anchor": "middle" });
    });
    el("line", { x1: L, x2: W - R, y1: H - B, y2: H - B, class: "axis" }, s);
    return s;
  }

  /** Colour for an index value: purple below usual, teal above, neutral around 50. */
  function indexColor(v) {
    if (v === null || v === undefined) return null;
    const t = Math.max(-1, Math.min(1, (v - 50) / 30));
    if (Math.abs(t) < 0.17) return { fill: css("--track"), op: 1 };
    return t < 0 ? { fill: css("--purple"), op: 0.25 + 0.75 * -t } : { fill: css("--you"), op: 0.25 + 0.75 * t };
  }

  /** 28-day index sparkline with the "usual" band; estimates dashed, alert days marked. */
  function spark(series) {
    const W = 150, H = 44, P = 3;
    const s = svg(W, H, "Index, last 4 weeks");
    const n = series.dates.length;
    const x = lin(0, n - 1, P, W - P), y = lin(0, 100, H - P, P);
    el("rect", { x: P, y: y(67), width: W - 2 * P, height: y(33) - y(67), fill: css("--you"), opacity: 0.1, rx: 3 }, s);
    el("line", { x1: P, x2: W - P, y1: y(50), y2: y(50), stroke: css("--you"), "stroke-dasharray": "3 3", opacity: 0.6 }, s);
    const line = (vals, color, dash) => {
      let d = "";
      vals.forEach((v, i) => {
        if (v === null) return;
        d += `${d && vals[i - 1] !== null ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
      });
      if (d) el("path", { d, fill: "none", stroke: color, "stroke-width": 2, "stroke-dasharray": dash || null, "stroke-linejoin": "round", "stroke-linecap": "round" }, s);
    };
    line(series.estimate, css("--muted"), "2 3");
    line(series.index, css("--ink"));
    series.alert.forEach((a, i) => { if (a) el("circle", { cx: x(i), cy: y(series.index[i] ?? 20), r: 2.6, fill: css("--purple") }, s); });
    return s;
  }

  /** Ward grid: one row per resident, one cell per day, coloured by the index. */
  function wardGrid(rows, onPick) {
    const n = rows[0].series.dates.length;
    const L = 78, R = 4, T = 16, rowH = 22, B = 18, W = 360;
    const H = T + rows.length * rowH + B;
    const s = svg(W, H, "Mobility index per resident, last 4 weeks");
    const cw = (W - L - R) / n;
    rows.forEach((r, ri) => {
      const yy = T + ri * rowH;
      const g = el("g", { style: "cursor:pointer" }, s);
      g.addEventListener("click", () => onPick(r));
      el("rect", { x: 0, y: yy, width: W, height: rowH, fill: "transparent" }, g);
      const dot = { attention: css("--purple"), watch: css("--amber"), ok: css("--you") }[r.level];
      el("circle", { cx: 6, cy: yy + rowH / 2, r: 4, fill: dot }, g);
      text(g, 14, yy + rowH / 2 + 4, r.name, { "font-size": 11, "font-weight": 600, fill: css("--ink") });
      r.series.dates.forEach((d, i) => {
        const v = r.series.index[i] ?? r.series.estimate[i];
        const c = indexColor(v);
        const cx = L + i * cw;
        if (!c) {
          el("rect", { x: cx + 0.75, y: yy + 3, width: cw - 1.5, height: rowH - 6, rx: 2, fill: "none", stroke: css("--line"), "stroke-dasharray": "2 2" }, g);
          return;
        }
        el("rect", { x: cx + 0.75, y: yy + 3, width: cw - 1.5, height: rowH - 6, rx: 2, fill: c.fill, "fill-opacity": r.series.index[i] === null ? c.op * 0.5 : c.op }, g);
        if (r.series.alert[i]) el("rect", { x: cx + 0.75, y: yy + 3, width: cw - 1.5, height: rowH - 6, rx: 2, fill: "none", stroke: css("--ink"), "stroke-width": 1.2 }, g);
      });
    });
    const dates = rows[0].series.dates;
    [0, 7, 14, 21, n - 1].forEach((i) => {
      const d = new Date(dates[i] + "T00:00:00Z");
      text(s, L + i * cw + cw / 2, H - 4, `${d.getUTCDate()}/${d.getUTCMonth() + 1}`, { "text-anchor": "middle", "font-size": 9.5 });
    });
    text(s, L, 10, "4 weeks ago", { "font-size": 9.5 });
    text(s, W - R, 10, "latest", { "font-size": 9.5, "text-anchor": "end" });
    return s;
  }

  window.MMCharts = { spark, wardGrid, indexColor, el, text, svg, ring, dayActivity, hourlySteps, goalBars, sleepRows, heat, indexLine, hhmm, css };
})();
