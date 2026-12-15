/* Mobility Index dashboard — plain JS + uPlot, no build step.
 *
 * Times from the API are local wall-clock milliseconds encoded as if UTC; every chart and label
 * therefore formats them in UTC, which displays the resident's own clock time.
 */
"use strict";

// ---------------------------------------------------------------------------------------------
// helpers

const $ = (sel, root = document) => root.querySelector(sel);
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const view = () => $("#view");

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k === "style" && typeof v === "object") Object.assign(node.style, v);
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== null && v !== false) node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

async function api(path, opts = {}) {
  const res = await fetch(path, opts);
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail || detail; } catch (_) { /* not json */ }
    throw new Error(detail);
  }
  return res.json();
}

const pad = (n) => String(n).padStart(2, "0");
const fmtClock = (ms, sec = true) => {
  const d = new Date(ms);
  return `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}` + (sec ? `:${pad(d.getUTCSeconds())}` : "");
};
const fmtDate = (ms) => new Date(ms).toISOString().slice(0, 10);
const fmtNum = (v, digits = 0) => (v === null || v === undefined || Number.isNaN(v) ? "–" : Number(v).toFixed(digits));
const fmtDur = (s) => {
  if (s === null || s === undefined) return "–";
  if (s < 90) return `${Math.round(s)} s`;
  if (s < 5400) return `${Math.round(s / 60)} min`;
  return `${(s / 3600).toFixed(1)} h`;
};
const utcTz = (ts) => uPlot.tzDate(new Date(ts * 1e3), "Etc/UTC");

function tile(label, value, unit = "", sub = "", domain = undefined) {
  // domain: an index domain key, null for "not in the index", undefined for no label
  const coloured = domain !== undefined && domain !== null;
  return el("div", { class: `card tile${coloured ? " dom" : ""}`, style: coloured ? `--c: var(${domainVar(domain)})` : "" },
    el("div", { class: "label" }, label, domain !== undefined ? domainChip(domain) : null),
    el("div", { class: "value" }, value, unit ? el("span", { class: "unit" }, unit) : null),
    sub ? el("div", { class: "sub" }, sub) : null);
}

function chartCard(title, opts = {}) {
  const body = el("div", { class: "chart-body" });
  const tableWrap = el("div", { class: "table-wrap", style: { display: "none" } });
  const explainWrap = el("div", { class: "explain", style: { display: "none" } }, opts.explain || null);
  const explainToggle = el("button", {
    "aria-expanded": "false",
    onclick: () => {
      const show = explainWrap.style.display === "none";
      explainWrap.style.display = show ? "block" : "none";
      explainToggle.setAttribute("aria-expanded", String(show));
      explainToggle.textContent = show ? "Hide calculation" : "How it's calculated";
    },
  }, "How it's calculated");
  const toggle = el("button", {
    onclick: () => {
      const show = tableWrap.style.display === "none";
      tableWrap.style.display = show ? "block" : "none";
      toggle.textContent = show ? "Hide table" : "Show table";
      if (show && opts.table) { tableWrap.replaceChildren(opts.table()); }
    },
  }, "Show table");
  const card = el("div", { class: "card chart-card" },
    el("div", { class: "chart-head" }, el("h2", {}, title, opts.badge || null),
      opts.table || opts.explain ? el("div", { class: "actions" }, opts.explain ? explainToggle : null, opts.table ? toggle : null) : null),
    explainWrap, opts.legend || null, body,
    opts.caption ? el("div", { class: "caption" }, opts.caption) : null, tableWrap);
  return { card, body };
}

function dataTable(headers, rows) {
  return el("table", { class: "data" },
    el("thead", {}, el("tr", {}, headers.map((h) => el("th", {}, h)))),
    el("tbody", {}, rows.map((r) => el("tr", {}, r.map((c) => el("td", {}, c))))));
}

function legendInline(items) {
  return el("div", { class: "legend-inline" },
    items.map(([label, color, line]) => el("span", { class: line ? "line" : "", style: `--c:${color}` }, label)));
}

function baseAxes(yLabel) {
  const ink = css("--ink-2"), grid = css("--grid"), axis = css("--axis");
  return [
    { stroke: ink, grid: { stroke: grid, width: 1 }, ticks: { stroke: axis, width: 1 } },
    { stroke: ink, grid: { stroke: grid, width: 1 }, ticks: { stroke: axis, width: 1 }, label: yLabel, size: 52 },
  ];
}

// x-axis tick labels in 24 h clock time (or dates for multi-day spans)
const clockAxis = (sec) => ({ values: (u, splits) => splits.map((v) => fmtClock(v * 1000, sec)) });
// Multi-day charts: one tick per day (or every 2nd/7th/14th day when crowded), labelled with the
// weekday for short spans so a person can find "last Tuesday".
const WEEKDAY = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTH = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const fmtDay = (sec, weekday = true) => {
  const d = new Date(sec * 1000);
  return `${weekday ? `${WEEKDAY[d.getUTCDay()]} ` : ""}${d.getUTCDate()} ${MONTH[d.getUTCMonth()]}`;
};
const dateAxis = () => ({
  size: 46,
  splits: (u, axisIdx, min, max) => {
    const days = Math.max(1, (max - min) / 86400);
    const perDay = u.bbox.width / devicePixelRatio / days;
    const step = [1, 2, 7, 14, 28].find((n) => n * perDay >= 58) || 56;
    const out = [];
    // weekly steps start on a Monday so ticks fall on the same weekday
    let t = Math.ceil(min / 86400) * 86400;
    if (step >= 7) while (new Date(t * 1000).getUTCDay() !== 1) t += 86400;
    for (; t <= max; t += step * 86400) out.push(t);
    return out;
  },
  values: (u, splits) => {
    const span = (u.scales.x.max - u.scales.x.min) / 86400;
    return splits.map((v) => (span <= 31 ? fmtDay(v).replace(" ", "\n") : fmtDay(v, false)));
  },
});

// Hover readout for a multi-day chart: `text(k)` returns the html for data index k.
function dayTooltip(T, text) {
  let tip = null;
  return {
    hooks: {
      init: [(u) => {
        tip = el("div", { class: "chart-tip", style: { display: "none" } });
        u.over.append(tip);
      }],
      setCursor: [(u) => {
        const k = u.cursor.idx;
        if (k === null || k === undefined || u.cursor.left < 0) { tip.style.display = "none"; return; }
        const body = text(k);
        if (!body) { tip.style.display = "none"; return; }
        tip.innerHTML = `<b>${fmtDay(T[k])}</b><br>${body}`;
        tip.style.display = "block";
        const x = u.valToPos(T[k], "x");
        tip.style.left = `${Math.min(Math.max(x + 10, 0), u.over.clientWidth - tip.offsetWidth)}px`;
        tip.style.top = "6px";
      }],
    },
  };
}

function widthOf(node) { return Math.max(320, node.clientWidth || node.parentElement.clientWidth || 800); }

const charts = new Set();
function track(u) { charts.add(u); return u; }
function destroyCharts() { for (const u of charts) u.destroy(); charts.clear(); }
window.addEventListener("resize", () => {
  for (const u of charts) u.setSize({ width: widthOf(u.root.parentElement), height: u.height });
});

// shade [from, to] intervals (seconds) on a chart; `getBands()` returns [{from, to, color}]
function bandsPlugin(getBands) {
  return {
    hooks: {
      drawClear: [(u) => {
        const { ctx } = u;
        const top = u.bbox.top, h = u.bbox.height;
        ctx.save();
        for (const b of getBands()) {
          const x0 = u.valToPos(b.from, "x", true), x1 = u.valToPos(b.to, "x", true);
          if (x1 < u.bbox.left || x0 > u.bbox.left + u.bbox.width) continue;
          ctx.fillStyle = b.color;
          ctx.fillRect(Math.max(x0, u.bbox.left), top, Math.min(x1, u.bbox.left + u.bbox.width) - Math.max(x0, u.bbox.left), h);
        }
        ctx.restore();
      }],
    },
  };
}

// tick markers (e.g. steps) along the top of the plot; `getTicks()` returns seconds
function ticksPlugin(getTicks, color) {
  return {
    hooks: {
      draw: [(u) => {
        const { ctx } = u;
        ctx.save();
        ctx.fillStyle = color();
        const y = u.bbox.top + 2 * devicePixelRatio;
        for (const t of getTicks()) {
          const x = u.valToPos(t, "x", true);
          if (x < u.bbox.left || x > u.bbox.left + u.bbox.width) continue;
          ctx.beginPath();
          ctx.moveTo(x - 4 * devicePixelRatio, y);
          ctx.lineTo(x + 4 * devicePixelRatio, y);
          ctx.lineTo(x, y + 7 * devicePixelRatio);
          ctx.closePath();
          ctx.fill();
        }
        ctx.restore();
      }],
    },
  };
}

// horizontal reference lines (y values)
function hlinesPlugin(lines) {
  return {
    hooks: {
      draw: [(u) => {
        const { ctx } = u;
        ctx.save();
        ctx.setLineDash([4 * devicePixelRatio, 4 * devicePixelRatio]);
        ctx.lineWidth = devicePixelRatio;
        ctx.font = `${11 * devicePixelRatio}px ${css("--font")}`;
        for (const l of lines) {
          const y = u.valToPos(l.y, "y", true);
          if (y < u.bbox.top || y > u.bbox.top + u.bbox.height) continue;
          ctx.strokeStyle = l.color;
          ctx.beginPath(); ctx.moveTo(u.bbox.left, y); ctx.lineTo(u.bbox.left + u.bbox.width, y); ctx.stroke();
          if (l.label) {
            ctx.fillStyle = css("--ink-2");
            ctx.fillText(l.label, u.bbox.left + u.bbox.width - ctx.measureText(l.label).width - 4, y - 4);
          }
        }
        ctx.restore();
      }],
    },
  };
}

// ---------------------------------------------------------------------------------------------
// router

const routes = [
  [/^#\/live$/, viewLive],
  [/^#\/people$/, viewPeople],
  [/^#\/ward(?:\/([^/]+))?$/, viewWard],
  [/^#\/nhanes$/, viewNhanes],
  [/^#\/upload$/, viewUpload],
  [/^#\/p\/([^/]+)\/day(?:\/([\d-]+))?$/, viewDay],
  [/^#\/p\/([^/]+)\/trends$/, viewTrends],
  [/^#\/p\/([^/]+)\/nhanes$/, viewNhanesProfile],
];
let teardown = null;

async function route() {
  const hash = location.hash || "#/live";
  if (teardown) { teardown(); teardown = null; }
  destroyCharts();
  document.querySelectorAll("header nav a").forEach((a) =>
    a.classList.toggle("active", hash.startsWith(`#/${a.dataset.nav}`) || (a.dataset.nav === "people" && hash.startsWith("#/p/"))));
  for (const [re, fn] of routes) {
    const m = hash.match(re);
    if (m) {
      view().replaceChildren(el("p", { class: "muted" }, "Loading…"));
      try { teardown = (await fn(...m.slice(1))) || null; } catch (err) {
        view().replaceChildren(el("div", { class: "note" }, `Could not load this page: ${err.message}`));
      }
      return;
    }
  }
  location.hash = "#/live";
}
window.addEventListener("hashchange", route);

$("#theme-toggle").addEventListener("click", () => {
  const root = document.documentElement;
  const dark = root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  root.dataset.theme = dark ? "light" : "dark";
  try { localStorage.setItem("imm-theme", root.dataset.theme); } catch (_) { /* storage blocked */ }
  route();
});
try { const t = localStorage.getItem("imm-theme"); if (t) document.documentElement.dataset.theme = t; } catch (_) { /* ignore */ }

// ---------------------------------------------------------------------------------------------
// LIVE

const EVENT_STYLE = {
  step: ["Step", "--s2"], bout_start: ["Walk started", "--s3"], bout_end: ["Walk ended", "--s3"],
  posture: ["Posture change", "--s4"], restless: ["Restless", "--s5"], status: ["Status", "--muted"],
};

async function viewLive() {
  const WINDOW_S = 30;
  const buf = { t: [], mag: [], x: [], y: [], z: [] };
  let steps = [], bouts = [], openBout = null, restless = [], state = null, status = { state: "idle", info: {} };
  let es = null, dirty = true, raf = 0;

  // --- controls
  const source = el("select", {},
    el("option", { value: "sim" }, "Simulator (no device)"),
    el("option", { value: "ble" }, "Movesense (Bluetooth)"),
    el("option", { value: "replay" }, "Replay a recording / file"));
  const serial = el("input", { placeholder: "serial (optional)", size: 10 });
  const pathInput = el("input", { placeholder: "path to recording folder or CSV", size: 38, list: "rec-list" });
  const recList = el("datalist", { id: "rec-list" });
  const speed = el("select", {}, ["1", "5", "20"].map((s) => el("option", { value: s }, `${s}×`)));
  const record = el("input", { type: "checkbox" });
  const recName = el("input", { placeholder: "recording name", size: 16 });
  const startBtn = el("button", { class: "btn primary" }, "Start");
  const stopBtn = el("button", { class: "btn", disabled: true }, "Stop");
  const pill = el("span", { class: "pill" }, el("span", { class: "dot" }), el("span", {}, "idle"));
  const rate = el("span", { class: "muted small" });

  const fSerial = el("label", {}, "Device serial (optional)", serial);
  const fPath = el("label", {}, "Recording / file", pathInput, recList);
  const fSpeed = el("label", {}, "Speed", speed);
  const syncFields = () => {
    const s = source.value;
    fSerial.style.display = s === "ble" ? "" : "none";
    fPath.style.display = s === "replay" ? "" : "none";
    fSpeed.style.display = s === "ble" ? "none" : "";
  };
  source.addEventListener("change", syncFields);
  syncFields();
  api("/api/recordings").then((r) => {
    recList.replaceChildren(...r.recordings.map((x) => el("option", { value: x.path }, `${x.name} (${x.hours} h)`)));
  }).catch(() => {});

  // --- tiles
  const tiles = el("div", { class: "grid tiles" });
  const renderTiles = () => {
    const live = state?.live || {};
    const stateLabel = { walking: "Walking", active: "Active", vigorous: "Vigorous", still: "Still", unknown: "–" }[live.state || "unknown"];
    tiles.replaceChildren(
      tile("Steps this session", fmtNum(state?.steps ?? 0), "", "≈3 s detection delay"),
      tile("Cadence", fmtNum(live.cadence_spm), "steps/min", "last 60 s"),
      tile("Now", stateLabel, "", live.state === "still" && live.still_min >= 1 ? `still for ${fmtNum(live.still_min, 0)} min` : `z-angle ${fmtNum(live.anglez_deg)}°`),
      tile("Intensity", fmtNum(live.enmo_60s_mg), "mg", `${live.band || "–"} (60 s ENMO)`),
      tile("Walking bout", live.bout_s ? fmtDur(live.bout_s) : "–", "", `${live.bouts ?? 0} bouts completed`),
    );
  };

  // --- charts
  const chartMag = chartCard("Acceleration magnitude", {
    legend: legendInline([["‖a‖ (g)", css("--s1"), true], ["step", css("--s2")], ["walking bout", "var(--shade-bout)"], ["restless", "var(--shade-restless)"]]),
    caption: "Rolling 30 s. Orange triangles mark each detected step; shading marks walking bouts and restless episodes.",
  });
  const chartXYZ = chartCard("Wrist acceleration per axis", {
    legend: legendInline([["x", css("--s1"), true], ["y", css("--s2"), true], ["z", css("--s3"), true]]),
  });
  const logBox = el("div", { class: "log" });
  const logCard = el("div", { class: "card" }, el("h2", {}, "Event log"),
    el("div", { class: "muted small" }, "Newest first: every detected step, walking bout and posture change."), logBox);

  view().replaceChildren(
    el("div", { class: "page-head" }, el("h1", {}, "Live"), pill, rate),
    el("div", { class: "card section" },
      el("div", { class: "controls" },
        el("label", {}, "Source", source), fSerial, fPath, fSpeed,
        el("label", {}, "Record to disk", el("span", {}, record, " ", recName)),
        startBtn, stopBtn)),
    el("div", { class: "section" }, tiles),
    el("div", { class: "grid two-col section" },
      el("div", { class: "grid" }, chartMag.card, chartXYZ.card), logCard));
  renderTiles();

  const tNow = () => (buf.t.length ? buf.t[buf.t.length - 1] : 0);
  const sec = (arr) => arr.map((v) => v / 1000);
  const mkOpts = (series, yLabel, plugins, height) => ({
    width: widthOf(chartMag.body), height, tzDate: utcTz, legend: { show: false },
    cursor: { drag: { x: false, y: false } },
    scales: { x: { time: true } },
    axes: [{ ...baseAxes(yLabel)[0], ...clockAxis(true) }, baseAxes(yLabel)[1]],
    series: [{}, ...series], plugins,
  });
  const uMag = track(new uPlot(mkOpts([{ label: "‖a‖", stroke: css("--s1"), width: 1.5, points: { show: false } }], "g",
    [bandsPlugin(() => {
      const out = bouts.map((b) => ({ from: b.start / 1000, to: b.end / 1000, color: css("--shade-bout") }));
      if (openBout) out.push({ from: openBout / 1000, to: tNow() / 1000, color: css("--shade-bout") });
      for (const r of restless) out.push({ from: r / 1000 - 60, to: r / 1000, color: css("--shade-restless") });
      return out;
    }), ticksPlugin(() => steps.map((s) => s / 1000), () => css("--s2"))], 220), [[], []], chartMag.body));
  const uXYZ = track(new uPlot(mkOpts(["x", "y", "z"].map((k, i) => ({ label: k, stroke: css(`--s${i + 1}`), width: 1.2, points: { show: false } })), "g", [], 180),
    [[], [], [], []], chartXYZ.body));

  const draw = () => {
    raf = 0;
    if (!dirty) return;
    dirty = false;
    const t = sec(buf.t);
    const xmax = t.length ? t[t.length - 1] : 0, xmin = xmax - WINDOW_S;
    uMag.setData([t, buf.mag], false);
    uMag.setScale("x", { min: xmin, max: xmax });
    uXYZ.setData([t, buf.x, buf.y, buf.z], false);
    uXYZ.setScale("x", { min: xmin, max: xmax });
  };
  const schedule = () => { dirty = true; if (!raf) raf = requestAnimationFrame(draw); };

  const logEvent = (ev, fresh = true) => {
    const [label, colorVar] = EVENT_STYLE[ev.type] || [ev.type, "--muted"];
    let detail = "";
    if (ev.type === "step") detail = `#${ev.n}`;
    else if (ev.type === "bout_end") detail = `${fmtDur(ev.duration_s)}, ${ev.steps} steps, ${fmtNum(ev.cadence_spm)} steps/min`;
    else if (ev.type === "bout_start") detail = "walking for 10 s or more";
    else if (ev.type === "posture") detail = `wrist angle ${ev.delta_deg > 0 ? "+" : ""}${ev.delta_deg}°`;
    else if (ev.type === "restless") detail = `${ev.count} posture changes within 60 s`;
    else if (ev.type === "status") detail = `${ev.state}${ev.info?.error ? ` — ${ev.info.error}` : ""}`;
    const row = el("div", { class: `row${fresh ? " fresh" : ""}`, "data-t": ev.t || Infinity },
      el("span", { class: "t" }, ev.t ? fmtClock(ev.t) : fmtClock(Date.now() - new Date().getTimezoneOffset() * 6e4)),
      el("span", { class: "k", style: `--c:var(${colorVar})` }, label), el("span", {}, detail));
    // Keep newest-first by event time: a bout end is only confirmed ~10 s after its last step.
    const t = ev.t || Infinity;
    let before = logBox.firstChild;
    while (before && Number(before.dataset.t) > t) before = before.nextSibling;
    logBox.insertBefore(row, before);
    while (logBox.childElementCount > 250) logBox.lastChild.remove();
  };

  const setStatus = (s) => {
    status = s;
    const ok = s.state === "streaming", err = ["error", "reconnecting"].includes(s.state);
    pill.className = `pill ${ok ? "ok" : err ? "err" : s.state === "idle" || s.state === "stopped" ? "" : "warn"}`;
    pill.lastChild.textContent = s.state + (s.info?.source ? ` · ${s.info.source}` : s.info?.name ? ` · ${s.info.name}` : "");
    const running = !["idle", "stopped", "finished", "error"].includes(s.state);
    startBtn.disabled = running; stopBtn.disabled = !running;
  };

  const trim = () => {
    const cutoff = tNow() - (WINDOW_S + 2) * 1000;
    let i = 0;
    while (i < buf.t.length && buf.t[i] < cutoff) i++;
    if (i) for (const k of Object.keys(buf)) buf[k].splice(0, i);
    steps = steps.filter((s) => s >= cutoff);
    bouts = bouts.filter((b) => b.end >= cutoff);
    restless = restless.filter((r) => r >= cutoff);
  };

  const onEvent = (ev) => {
    switch (ev.type) {
      case "snapshot":
        for (const k of Object.keys(buf)) buf[k] = ev.samples[k] || [];
        steps = []; bouts = []; restless = []; openBout = null;
        for (const e of ev.events || []) {
          if (e.type === "step") steps.push(e.t);
          if (e.type === "bout_end") bouts.push({ start: e.start, end: e.t });
          if (e.type === "restless") restless.push(e.t);
          if (e.type !== "step" && e.type !== "status") logEvent(e, false);
        }
        state = ev.state; setStatus(ev.status); renderTiles(); schedule();
        break;
      case "samples":
        for (const k of Object.keys(buf)) buf[k].push(...ev[k]);
        trim(); schedule();
        break;
      case "step": steps.push(ev.t); logEvent(ev); break;
      case "bout_start": openBout = ev.t; logEvent(ev); break;
      case "bout_end": bouts.push({ start: ev.start, end: ev.t }); openBout = null; logEvent(ev); break;
      case "restless": restless.push(ev.t); logEvent(ev); break;
      case "posture": logEvent(ev); break;
      case "state":
        state = ev; renderTiles();
        rate.textContent = ev.rate_hz ? `${ev.rate_hz} Hz${ev.recording ? ` · recording to ${ev.recording}` : ""}` : "";
        break;
      case "status": setStatus(ev); logEvent(ev); break;
      default: break;
    }
  };

  const connect = () => {
    es = new EventSource("/api/stream/events");
    es.onmessage = (m) => onEvent(JSON.parse(m.data));
    es.onerror = () => { pill.className = "pill warn"; pill.lastChild.textContent = "reconnecting to server…"; };
  };
  connect();

  startBtn.addEventListener("click", async () => {
    const body = { source: source.value, speed: Number(speed.value), record: record.checked, record_name: recName.value || null };
    if (source.value === "ble") body.serial = serial.value || null;
    if (source.value === "replay") body.path = pathInput.value;
    startBtn.disabled = true;
    try {
      await api("/api/stream/start", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      logBox.replaceChildren();
    } catch (err) {
      startBtn.disabled = false;
      logEvent({ type: "status", state: "error", info: { error: err.message } });
    }
  });
  stopBtn.addEventListener("click", () => api("/api/stream/stop", { method: "POST" }).catch(() => {}));

  return () => { if (es) es.close(); if (raf) cancelAnimationFrame(raf); };
}

// ---------------------------------------------------------------------------------------------
// PEOPLE

async function viewPeople() {
  const { residents } = await api("/api/residents");
  const cards = residents.map((r) => {
    const idx = r.last_index === null ? "not scored yet" : `latest index ${fmtNum(r.last_index)}`;
    return el("div", { class: "card person" },
      el("div", { class: "name" }, r.name),
      el("div", { class: "meta" },
        r.first_day ? `${r.first_day} → ${r.last_day}` : "no data", el("br"),
        `${r.days} days · ${r.valid_days} valid · ${idx}`,
        r.note ? el("div", { class: "small" }, r.note) : null),
      el("div", { class: "links" },
        r.days ? el("a", { href: `#/p/${r.id}/day` }, "Day view") : null,
        el("a", { href: `#/p/${r.id}/trends` }, "Trends"),
        el("button", {
          class: "btn danger", style: { marginLeft: "auto", padding: "2px 10px" },
          onclick: async () => { if (confirm(`Delete ${r.name} and all their data?`)) { await api(`/api/residents/${r.id}`, { method: "DELETE" }); route(); } },
        }, "Delete")));
  });
  view().replaceChildren(
    el("div", { class: "page-head" }, el("h1", {}, "People"), el("a", { href: "#/nhanes" }, "Browse NHANES"), el("a", { href: "#/upload" }, "+ Upload a recording")),
    residents.length ? el("div", { class: "grid people" }, cards)
      : el("div", { class: "note" }, "No people yet. Upload a recording, or start the server with ", el("span", { class: "mono" }, "imm-dashboard --seed-demo"), "."));
}

// ---------------------------------------------------------------------------------------------
// WARD: everyone at a glance, with MoveMore's triage rules

const LEVEL = {
  attention: { label: "Needs attention", cls: "lv-attention" },
  watch: { label: "Keep an eye on", cls: "lv-watch" },
  ok: { label: "As usual", cls: "lv-ok" },
};

// index colour: purple below the person's usual (50), aqua above, grey around it
function indexColor(v) {
  if (v === null || v === undefined) return null;
  const d = Math.max(-1, Math.min(1, (v - 50) / 25));
  if (Math.abs(d) < 0.12) return "var(--usual)";
  return `color-mix(in srgb, ${d < 0 ? "var(--below)" : "var(--above)"} ${Math.round(25 + 75 * Math.abs(d))}%, var(--surface))`;
}

function wardGrid(rows) {
  const dates = rows[0].series.dates;
  const head = el("tr", {}, el("th", { scope: "col" }, ""), dates.map((d, i) => {
    const t = Date.parse(`${d}T00:00:00Z`) / 1000;
    const wd = WEEKDAY[new Date(t * 1000).getUTCDay()];
    return el("th", { scope: "col", class: `wg-day${wd === "Mon" ? " mon" : ""}`, title: fmtDay(t) }, i === dates.length - 1 ? "last" : wd[0]);
  }));
  const body = rows.map((r) => el("tr", {},
    el("th", { scope: "row" }, el("a", { href: `#/p/${r.id}/trends` }, r.name),
      el("span", { class: `lv-dot ${LEVEL[r.level].cls}`, title: LEVEL[r.level].label })),
    r.series.dates.map((d, k) => {
      const real = r.series.index[k], est = r.series.estimate[k];
      const v = real ?? est;
      const t = Date.parse(`${d}T00:00:00Z`) / 1000;
      const tip = `${fmtDay(t)} (${r.series.dates.length - 1 - k === 0 ? "their last day" : `${r.series.dates.length - 1 - k} days before`}): ${v === null || v === undefined ? "no index" : `index ${fmtNum(v)}${real === null || real === undefined ? " (provisional)" : ""}`}${r.series.alert[k] ? " · alert" : ""}`;
      const color = indexColor(v);
      return el("td", { class: `wg-cell${r.series.alert[k] ? " alert" : ""}${color ? "" : " empty"}${real === null && est !== null && est !== undefined ? " est" : ""}`, title: tip,
        style: color ? `background:${color}` : "" });
    })));
  return el("div", { class: "table-wrap" }, el("table", { class: "ward-grid", "aria-label": "Mobility index per person per day, last 28 days" },
    el("thead", {}, head), el("tbody", {}, body)));
}

function spark(series) {
  const v = series.index.map((x, k) => x ?? series.estimate[k]);
  const W = 180, H = 44, pts = v.map((x, k) => (x === null || x === undefined ? null : [k / (v.length - 1) * W, H - 4 - (Math.max(0, Math.min(100, x)) / 100) * (H - 8)]));
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.setAttribute("class", "spark"); svg.setAttribute("aria-hidden", "true");
  const line = (y, cls) => { const l = document.createElementNS(ns, "line"); Object.entries({ x1: 0, x2: W, y1: y, y2: y, class: cls }).forEach(([a, b]) => l.setAttribute(a, b)); svg.append(l); };
  line(H - 4 - 0.5 * (H - 8), "usual");
  let d = "";
  pts.forEach((p, k) => { if (!p) return; d += `${k && pts[k - 1] ? "L" : "M"}${p[0].toFixed(1)},${p[1].toFixed(1)}`; });
  const path = document.createElementNS(ns, "path"); path.setAttribute("d", d); path.setAttribute("class", "line"); svg.append(path);
  pts.forEach((p, k) => { if (p && series.alert[k]) { const c = document.createElementNS(ns, "circle"); c.setAttribute("cx", p[0]); c.setAttribute("cy", p[1]); c.setAttribute("r", 2.6); c.setAttribute("class", "alert"); svg.append(c); } });
  return svg;
}

async function viewWard(group) {
  const data = await api(`/api/ward${group ? `?group=${encodeURIComponent(decodeURIComponent(group))}` : ""}`);
  const rows = data.residents;
  const n = (lv) => rows.filter((r) => r.level === lv).length;
  const chips = el("div", { class: "tabs" }, data.groups.map((g) =>
    el("a", { href: `#/ward/${encodeURIComponent(g)}`, class: g === data.group ? "active" : "" }, g)));
  const parts = [el("div", { class: "page-head" }, el("h1", {}, "Ward overview"), chips)];
  if (!rows.length) {
    view().replaceChildren(...parts, el("div", { class: "note" }, "Nobody with data in this group yet."));
    return;
  }
  parts.push(el("div", { class: "grid tiles four section" },
    el("div", { class: "card tile tri lv-attention" }, el("div", { class: "value" }, String(n("attention"))), el("div", { class: "label" }, "need attention")),
    el("div", { class: "card tile tri lv-watch" }, el("div", { class: "value" }, String(n("watch"))), el("div", { class: "label" }, "to keep an eye on")),
    el("div", { class: "card tile tri lv-ok" }, el("div", { class: "value" }, String(n("ok"))), el("div", { class: "label" }, "as usual")),
    el("div", { class: "card tile" }, el("div", { class: "value" }, String(rows.length)), el("div", { class: "label" }, "people"))));
  const grid = chartCard("Mobility index, last 4 weeks", {
    explain: [el("p", {}, "One row per person, one square per day, ending on each person's last recorded day (so recordings from different periods line up). The colour is that day's index against the person's own usual: purple below 50, aqua above, grey around it. A red outline marks a day the index raised an alert; hatched squares are provisional, empty squares have no index.")],
    caption: "Hover a square for its date and value; click a name to open that person's trends.",
  });
  grid.body.append(wardGrid(rows),
    el("div", { class: "legend-inline ward-legend" },
      el("span", {}, el("i", { style: "background:color-mix(in srgb, var(--below) 90%, var(--surface))" }), "below usual"),
      el("span", {}, el("i", { style: "background:var(--usual)" }), "as usual"),
      el("span", {}, el("i", { style: "background:color-mix(in srgb, var(--above) 90%, var(--surface))" }), "above usual"),
      el("span", {}, el("i", { class: "alert" }), "alert day"),
      el("span", {}, el("i", { class: "empty" }), "no index")));
  parts.push(el("div", { class: "section" }, grid.card));
  const why = el("details", { class: "note section" }, el("summary", {}, "How people are flagged"),
    el("p", {}, "The same fixed rules as MoveMore's care view, applied to each person's latest week:"),
    el("ul", {},
      el("li", {}, el("b", {}, "Needs attention: "), "no data for 2 days or more; the index well below their usual for several days (the index alert); steps more than 40% below their usual; or a fall noted by staff."),
      el("li", {}, el("b", {}, "Keep an eye on: "), "steps 20–40% below their usual; a slow decline over the past month (the trend flag); the sensor worn fully on 3 of 7 days or fewer; bedtime irregular on more than half the nights; or a hospital stay noted by staff.")),
    el("p", {}, "These are engineering settings for a pilot, not clinical thresholds."));
  parts.push(why);
  const cards = el("div", { class: "grid ward-cards section" }, rows.map((r) => {
    const lv = LEVEL[r.level];
    const stepsPct = r.steps_7d !== null && r.usual_steps ? Math.round(100 * (r.steps_7d / r.usual_steps - 1)) : null;
    const change = r.index_change;
    return el("a", { class: `card resident ${lv.cls}`, href: `#/p/${r.id}/trends` },
      el("div", { class: "r-head" },
        el("div", {}, el("b", {}, r.name), el("span", { class: "pill" }, lv.label)),
        el("div", { class: "r-index" },
          el("span", { class: "r-num" }, r.index_now === null ? "–" : String(Math.round(r.index_now))),
          el("span", { class: "small muted" }, r.index_is_estimate ? "provisional" : change === null ? "index" : `${change >= 0 ? "▲" : "▼"} ${Math.abs(Math.round(change))} this week`))),
      el("div", { class: "r-body" }, spark(r.series),
        el("ul", { class: "r-reasons" }, r.reasons.length ? r.reasons.map((t) => el("li", {}, t)) : [el("li", { class: "muted" }, "nothing unusual this week")])),
      el("div", { class: "r-stats" },
        el("span", {}, `${fmtNum(r.steps_7d)} steps/day${stepsPct === null ? "" : ` (${stepsPct >= 0 ? "+" : ""}${stepsPct}%)`}`),
        el("span", {}, `worn ${r.wear_days_7d}/7 days`),
        el("span", {}, r.regular_nights[1] ? `regular bedtime ${r.regular_nights[0]}/${r.regular_nights[1]}` : "no nights"),
        el("span", { class: "muted" }, `last day ${fmtDay(Date.parse(`${r.last_day}T00:00:00Z`) / 1000)}`)));
  }));
  parts.push(cards);
  view().replaceChildren(...parts);
}

// ---------------------------------------------------------------------------------------------
// NHANES

async function viewNhanes() {
  const catalog = await api("/api/nhanes");
  if (location.hash !== "#/nhanes") return;

  const pageSize = 10;
  let source = catalog.raw.length || !catalog.study.length ? "raw" : "study";
  let page = 0;
  const sourcePicker = el("select", {},
    el("option", { value: "raw" }, `Full recordings (${catalog.raw.length.toLocaleString()})`),
    el("option", { value: "study" }, `Study daily summaries (${catalog.study.length.toLocaleString()})`));
  sourcePicker.value = source;
  const search = el("input", { type: "search", inputmode: "numeric", placeholder: "e.g. 63336" });
  const description = el("p", { class: "muted nhanes-description" });
  const results = el("div", { class: "nhanes-results" });
  const pageStatus = el("span", { class: "muted small", role: "status" });
  const previous = el("button", { class: "btn", onclick: () => { page--; render(); } }, "Previous");
  const next = el("button", { class: "btn", onclick: () => { page++; render(); } }, "Next");
  const status = el("div", { role: "status", class: "nhanes-status muted" });
  let importing = null;
  // study source: filters on the population profile and sortable columns
  let sortKey = "seqn", sortDir = 1;
  const pick = (label, options) => {
    const select = el("select", {}, options.map(([value, text]) => el("option", { value }, text)));
    select.addEventListener("change", () => { page = 0; render(); });
    return { select, label: el("label", {}, label, select) };
  };
  const bandFilter = pick("Age", [["", "All ages"], ["60", "60–69"], ["70", "70–79"], ["80", "80+"]]);
  const sexFilter = pick("Sex", [["", "Everyone"], ["f", "Women"], ["m", "Men"]]);
  const walkFilter = pick("Walking a quarter mile", [["", "Any answer"], ["yes", "Difficult"], ["no", "No difficulty"]]);
  const frailFilter = pick("Frailty index", [["", "Any"], ["yes", "Frail (0.25 or more)"], ["no", "Not frail"]]);
  const filters = el("div", { class: "nhanes-filters" }, bandFilter.label, sexFilter.label, walkFilter.label, frailFilter.label);
  const hasProfiles = catalog.study.some((p) => p.mi_pop !== undefined);
  const yesNo = (v, yes, no) => (v === null || v === undefined ? "–" : v ? yes : no);
  const keep = (p) => {
    const b = bandFilter.select.value, x = sexFilter.select.value, w = walkFilter.select.value, f = frailFilter.select.value;
    if (b && !(p.age >= +b && (b === "80" || p.age < +b + 10))) return false;
    if (x && (p.female === undefined || p.female !== (x === "f"))) return false;
    if (w && p.walking_difficulty !== (w === "yes")) return false;
    if (f && (p.frailty_index === null || p.frailty_index === undefined || (p.frailty_index >= 0.25) !== (f === "yes"))) return false;
    return true;
  };
  const sortHead = (key, label, cls = "") => {
    const arrow = sortKey === key ? (sortDir > 0 ? " ▲" : " ▼") : "";
    return el("th", { scope: "col", class: `sortable ${cls}`, "aria-sort": sortKey === key ? (sortDir > 0 ? "ascending" : "descending") : "none" },
      el("button", { onclick: () => { sortDir = sortKey === key ? -sortDir : 1; sortKey = key; render(); } }, label + arrow));
  };

  function row(participant) {
    const { seqn, cycle, valid_days, resident } = participant;
    const detail = cycle ? (cycle === "G" ? "2011–12" : "2013–14") : `${valid_days} valid wear days`;
    const button = el("button", {
      class: "btn",
      disabled: importing !== null,
      onclick: () => open(participant),
      "aria-label": `Analyse NHANES ${seqn}`,
    }, importing === participant ? "Analysing…" : "Analyse");
    const action = resident ? el("a", { href: `#/p/${resident}/${source === "study" && participant.mi_pop !== undefined ? "nhanes" : "day"}`, "aria-label": `Open NHANES ${seqn}` }, "Open") : button;
    if (source === "study" && hasProfiles) {
      const { age, female, mi_pop, walking_difficulty, frailty_index } = participant;
      return el("tr", {},
        el("th", { scope: "row" }, seqn),
        el("td", { class: "num" }, age === undefined ? "–" : age >= 80 ? "80+" : age),
        el("td", {}, female === undefined ? "–" : female ? "F" : "M"),
        el("td", { class: "num" }, fmtNum(mi_pop, 0)),
        el("td", { class: walking_difficulty === null || walking_difficulty === undefined ? "muted" : "" }, walking_difficulty === null || walking_difficulty === undefined ? "no answer" : walking_difficulty ? "difficult" : "no"),
        el("td", { class: "num" }, fmtNum(frailty_index, 2)),
        el("td", {}, action));
    }
    return el("tr", {},
      el("th", { scope: "row" }, seqn),
      el("td", {}, detail),
      el("td", {}, action));
  }

  function render() {
    const query = search.value.trim();
    const profiled = source === "study" && hasProfiles;
    filters.style.display = profiled ? "" : "none";
    let entries = catalog[source].filter(({ seqn }) => String(seqn).includes(query));
    if (profiled) {
      entries = entries.filter(keep);
      const val = (p) => (sortKey === "walking_difficulty" ? (p.walking_difficulty === undefined || p.walking_difficulty === null ? null : +p.walking_difficulty) : p[sortKey]);
      entries = [...entries].sort((a, b) => {
        const va = val(a), vb = val(b);
        if (va === vb) return a.seqn - b.seqn;
        if (va === null || va === undefined) return 1;  // missing values last either way
        if (vb === null || vb === undefined) return -1;
        return (va < vb ? -1 : 1) * sortDir;
      });
    }
    const start = page * pageSize;
    description.textContent = source === "raw"
      ? "Full 80 Hz wrist recordings. Analysis uses the dashboard’s native step counter and includes minute-by-minute activity."
      : `Everyone aged 60 or over in the NHANES study, with steps from the 8-bit Sentimo edge model: daily cards, trends${hasProfiles ? " and a population profile with the survey's health measures" : ""}. Click a column to sort.`;
    const visible = entries.slice(start, start + pageSize);
    results.replaceChildren(visible.length ? el("table", { class: "data nhanes-table", "aria-label": "NHANES participants" },
      el("thead", {}, profiled
        ? el("tr", {}, sortHead("seqn", "Participant ID"), sortHead("age", "Age", "num"), sortHead("female", "Sex"),
          sortHead("mi_pop", "Index", "num"), sortHead("walking_difficulty", "Walking ¼ mile"), sortHead("frailty_index", "Frailty", "num"),
          el("th", { scope: "col" }, "Profile"))
        : el("tr", {},
          el("th", { scope: "col" }, "Participant ID"),
          el("th", { scope: "col" }, source === "raw" ? "Survey cycle" : "Wear coverage"),
          el("th", { scope: "col" }, "Day view"))),
      el("tbody", {}, visible.map(row))) : el("div", { class: "note" },
      query ? "No participant IDs match your search." : profiled ? "No participants match these filters." : "No participants are available in this source."));
    pageStatus.textContent = entries.length
      ? `${start + 1}–${Math.min(start + pageSize, entries.length)} of ${entries.length.toLocaleString()}`
      : "0 participants";
    previous.disabled = page === 0;
    next.disabled = start + pageSize >= entries.length;
  }

  async function open(participant) {
    importing = participant;
    render();
    status.textContent = `Preparing NHANES ${participant.seqn}…`;
    try {
      let job = await api(`/api/nhanes/${participant.source}/${participant.seqn}`, { method: "POST" });
      while (job.state === "running" && status.isConnected) {
        status.textContent = `NHANES ${participant.seqn} · ${job.message} · ${Math.round(job.progress * 100)}%`;
        await new Promise((resolve) => setTimeout(resolve, 1000));
        if (status.isConnected) job = await api(`/api/jobs/${job.id}`);
      }
      if (!status.isConnected) return;
      if (job.state !== "done") throw new Error(job.message);
      location.hash = `#/p/${job.resident}/${participant.source === "study" && participant.mi_pop !== undefined ? "nhanes" : "day"}`;
    } catch (error) {
      status.textContent = `Could not analyse NHANES ${participant.seqn}. ${error.message}`;
      importing = null;
      render();
    }
  }

  search.addEventListener("input", () => { page = 0; render(); });
  sourcePicker.addEventListener("change", () => { source = sourcePicker.value; page = 0; render(); });
  view().replaceChildren(
    el("div", { class: "page-head" }, el("h1", {}, "NHANES participants"), el("a", { href: "#/people" }, "View analysed people")),
    el("section", { class: "card nhanes-library", "aria-label": "Local NHANES library" },
      el("div", { class: "controls" },
        el("label", {}, "Data source", sourcePicker),
        el("label", {}, "Find participant ID", search)),
      description, filters, status, results,
      el("div", { class: "nhanes-pagination" }, previous, pageStatus, next)));
  render();
}

// ---------------------------------------------------------------------------------------------
// UPLOAD

async function viewUpload() {
  const name = el("input", { placeholder: "Name (the same name merges recordings)", size: 40 });
  const file = el("input", { type: "file", accept: ".csv,.gz,.zip,.parquet,.jsonl", style: { display: "none" } });
  const drop = el("div", { class: "dropzone" }, "Drop a recording here, or click to choose a file",
    el("div", { class: "small" }, "A zipped imm-record folder, a Movesense collection CSV, an imu-samples JSONL, or time,x,y,z CSV"));
  const chosen = el("div", { class: "small muted" });
  const go = el("button", { class: "btn primary" }, "Upload and analyse");
  const bar = el("div", {}); const msg = el("div", { class: "small muted" });
  const progress = el("div", { class: "progress", style: { display: "none" } }, bar);
  let picked = null;
  const pick = (f) => { picked = f; chosen.textContent = f ? `${f.name} (${(f.size / 1e6).toFixed(1)} MB)` : ""; };
  drop.addEventListener("click", () => file.click());
  file.addEventListener("change", () => pick(file.files[0]));
  drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", (e) => { e.preventDefault(); drop.classList.remove("over"); pick(e.dataTransfer.files[0]); });

  const localPath = el("input", { placeholder: "/path/to/recordings/my-week", size: 44, list: "rec-list-2" });
  const recList = el("datalist", { id: "rec-list-2" });
  const goLocal = el("button", { class: "btn" }, "Import from this computer");
  api("/api/recordings").then((r) => recList.replaceChildren(...r.recordings.map((x) => el("option", { value: x.path }, x.name)))).catch(() => {});

  const poll = async (job) => {
    progress.style.display = "block";
    while (job.state === "running") {
      bar.style.width = `${Math.round(job.progress * 100)}%`;
      msg.textContent = job.message;
      await new Promise((r) => setTimeout(r, 1000));
      job = await api(`/api/jobs/${job.id}`);
    }
    bar.style.width = "100%";
    if (job.state === "done") {
      msg.replaceChildren("Done. ", el("a", { href: `#/p/${job.resident}/trends` }, "Open trends"), " · ", el("a", { href: "#/people" }, "all people"));
    } else msg.textContent = `Failed: ${job.message}`;
  };
  go.addEventListener("click", async () => {
    if (!picked || !name.value) { msg.textContent = "Choose a file and enter a name."; return; }
    const fd = new FormData(); fd.append("name", name.value); fd.append("file", picked);
    msg.textContent = "uploading…";
    try { await poll(await api("/api/uploads", { method: "POST", body: fd })); } catch (err) { msg.textContent = err.message; }
  });
  goLocal.addEventListener("click", async () => {
    if (!localPath.value || !name.value) { msg.textContent = "Enter a name and a path."; return; }
    const fd = new FormData(); fd.append("name", name.value); fd.append("path", localPath.value);
    try { await poll(await api("/api/import-recording", { method: "POST", body: fd })); } catch (err) { msg.textContent = err.message; }
  });

  view().replaceChildren(
    el("div", { class: "page-head" }, el("h1", {}, "Upload a recording")),
    el("div", { class: "card grid", style: { maxWidth: "760px", gap: "14px" } },
      el("label", { class: "controls" }, el("span", {}, "Person"), name),
      drop, file, chosen, go,
      el("div", { class: "muted small" }, "— or import a recording folder already on this machine (e.g. from imm-record) —"),
      el("div", { class: "controls" }, localPath, recList, goLocal),
      progress, msg,
      el("div", { class: "note" }, "Analysis computes every metric (wear, steps, bouts, fragmentation, rhythm, sleep, restlessness) and the personal-baseline index. A week of 104 Hz data takes a few minutes. Uploading more data under the same name extends that person's history.")));
}

// ---------------------------------------------------------------------------------------------
// RESIDENT: DAY

const DOMAIN_LABEL = { volume: "Volume", capacity: "Capacity", continuity: "Continuity", rhythm: "Rhythm", sleep: "Sleep" };

function residentHead(rid, active, extra = []) {
  return el("div", { class: "page-head" },
    el("h1", { id: "rname" }, rid),
    el("div", { class: "tabs" },
      el("a", { href: `#/p/${rid}/day`, class: active === "day" ? "active" : "" }, "Day"),
      el("a", { href: `#/p/${rid}/trends`, class: active === "trends" ? "active" : "" }, "Trends"),
      nhanesSeqn(rid) ? el("a", { href: `#/p/${rid}/nhanes`, class: active === "nhanes" ? "active" : "" }, "NHANES profile") : null),
    ...extra);
}

async function setResidentName(rid) {
  try {
    const { residents } = await api("/api/residents");
    const r = residents.find((x) => x.id === rid);
    if (r && $("#rname")) $("#rname").textContent = r.name;
  } catch (_) { /* keep id */ }
}

function indexHeadline(index) {
  if (!index) return el("div", { class: "note" }, "No index for this day.");
  const status = index.status;
  const real = status === "scored" && index.mobility_index !== null;
  const provisional = !real && index.prov_mobility_index !== null && index.prov_mobility_index !== undefined;
  const scored = real || provisional;
  const pre = real ? "" : "prov_";
  const statusText = { invalid_wear: "Not enough wear time this day (needs 16 h) — not scored.", baseline_building: "Building the personal baseline — needs 7 valid days before scoring.", too_few_valid_days: "Fewer than 3 valid days in total — no index yet." }[status];
  const score = scored ? Math.round(index[`${pre}mobility_index`]) : null;
  const verdict = !scored ? "" : score >= 60 ? "better than usual" : score <= 40 ? "lower than usual" : "a typical day";
  const domains = Object.keys(DOMAIN_LABEL);
  const contrib = el("div", { class: "contrib" }, domains.map((d) => {
    const v = index[`${pre}contrib_${d}`];
    const w = Math.min(Math.abs(v || 0) / 50, 0.5) * 100;
    const color = `var(${domainVar(d)})`;
    const neg = (v || 0) < 0;
    return [el("span", { style: { color, fontWeight: 600 } }, DOMAIN_LABEL[d]),
      el("div", { class: "bar" }, el("div", { class: "mid" }),
        el("div", { class: `fill${neg ? " neg" : ""}`, style: `--c: ${color}; width: ${w}%; left: ${neg ? `${50 - w}%` : "50%"}` })),
      el("span", { class: "val" }, v === null || v === undefined ? "–" : `${v > 0 ? "+" : ""}${v.toFixed(1)}`)];
  }));
  return el("div", { class: "card" },
    el("div", { class: "headline" },
      el("div", { class: "score" }, scored ? score : "–", el("span", { class: "of" }, "/ 100")),
      el("div", {},
        el("div", { style: { fontWeight: 600 } }, scored ? `Mobility index: ${verdict}` : "Mobility index",
          provisional ? el("span", { class: "badge warn", style: { marginLeft: "8px" } }, "provisional") : null),
        el("div", { class: "explain muted" }, real ? index.explanation : provisional ? index.prov_explanation : statusText),
        provisional ? el("div", { class: "small muted" }, "Not enough history for the usual 28-day baseline yet, so this day is compared with this person's other valid days in the recording. Treat it as indicative; it does not trigger alerts.") : null,
        index.alert ? el("span", { class: "badge crit" }, "Low for 3+ days") : null,
        index.trend_flag === -1 ? el("span", { class: "badge crit" }, "Downward 30-day trend") : null,
        index.trend_flag === 1 ? el("span", { class: "badge good" }, "Upward 30-day trend") : null)),
    scored ? el("div", { class: "small muted", style: { marginTop: "10px" } }, "Points each domain adds (bar to the right) or removes (striped bar to the left) relative to this person's usual (50); colours match the domains in Trends:") : null,
    scored ? contrib : null);
}

async function viewDay(rid, date) {
  let d = await api(`/api/residents/${rid}/day/${date || "1900-01-01"}`);
  if (!date || !d.available_dates.includes(date)) {
    const pool = d.valid_dates?.length ? d.valid_dates : d.available_dates;
    const last = pool[pool.length - 1];
    if (!last) { view().replaceChildren(residentHead(rid, "day"), el("div", { class: "note" }, "No days yet.")); return; }
    location.replace(`#/p/${rid}/day/${last}`); return;
  }
  const i = d.available_dates.indexOf(date);
  const nav = el("span", { class: "controls" },
    el("button", { class: "btn", disabled: i <= 0, onclick: () => { location.hash = `#/p/${rid}/day/${d.available_dates[i - 1]}`; } }, "◀"),
    el("select", { onchange: (e) => { location.hash = `#/p/${rid}/day/${e.target.value}`; } },
      d.available_dates.map((x) => el("option", { value: x, selected: x === date }, new Date(`${x}T00:00:00Z`).toUTCString().slice(0, 16)))),
    el("button", { class: "btn", disabled: i >= d.available_dates.length - 1, onclick: () => { location.hash = `#/p/${rid}/day/${d.available_dates[i + 1]}`; } }, "▶"));

  const m = d.metrics || {};
  const sleep = (d.sleep_windows || []).find((s) => s.wake > Date.parse(`${date}T00:00:00Z`) && s.wake <= Date.parse(`${date}T23:59:59Z`));
  const sleepTime = sleep ? `${fmtClock(sleep.onset, false)} → ${fmtClock(sleep.wake, false)}`
    : m.sleep_onset && m.wake_time ? `${m.sleep_onset.slice(11, 16)} → ${m.wake_time.slice(11, 16)}` : "";
  const sleepDetails = [sleepTime, m.sleep_efficiency == null ? "" : `efficiency ${fmtNum(m.sleep_efficiency * 100)}%`]
    .filter(Boolean).join(" · ");
  const tiles = el("div", { class: "grid tiles four" },
    tile("Steps", fmtNum(m.steps), "", `peak minute ${fmtNum(m.peak1_cadence)} steps/min`, "volume"),
    tile("Walking capacity", fmtNum(m.peak30_cadence), "steps/min", "best 30 minutes (peak-30 cadence)", "capacity"),
    tile("Active time", fmtNum((m.light_min || 0) + (m.mvpa_min || 0)), "min", `${fmtNum(m.mvpa_min)} min moderate–vigorous · average ${fmtNum(m.mean_enmo_mg, 1)} mg`, "volume"),
    tile("Longest walk", fmtDur(m.longest_bout_s), "", `${fmtNum(m.n_bouts)} walks · ${fmtNum((m.long_bout_share_60s || 0) * 100)}% of steps in walks ≥1 min`, "continuity"),
    tile("Last night's sleep", m.tst_h ? `${fmtNum(m.tst_h, 1)}` : "–", m.tst_h ? "h" : "", sleepDetails || "No sleep timing available", "sleep"),
    tile("Night-time unrest", fmtNum(m.restless_min, 0), "min", `${fmtNum(m.n_awakenings)} awakenings · ${fmtNum(m.bed_exits)} bed exits`, null),
    tile("Fragmentation", fmtNum(m.astp, 2), "", "active→sedentary transition rate (lower is better)", "continuity"),
    tile("Wear time", fmtNum(m.wear_h, 1), "h", m.valid_day ? "valid day (≥16 h)" : "not a valid day (<16 h)", null),
  );

  const parts = [residentHead(rid, "day", [nav]), indexHeadline(d.index), el("div", { class: "section" }, tiles)];
  if (d.minutes) {
    const T = d.minutes.t.map((x) => x / 1000);
    const enmo = d.minutes.enmo.map((v, k) => (d.minutes.wear[k] ? v : null));
    const offBands = [];
    let start = null;
    d.minutes.wear.forEach((w, k) => {
      if (!w && start === null) start = T[k];
      if ((w || k === T.length - 1) && start !== null) { offBands.push({ from: start, to: T[k], color: css("--shade-off") }); start = null; }
    });
    const dayEnd = Date.parse(`${date}T00:00:00Z`) / 1000 + 86400;
    if (T.length && T[T.length - 1] < dayEnd - 60) offBands.push({ from: T[T.length - 1], to: dayEnd, color: css("--shade-off") });
    if (T.length && T[0] > dayEnd - 86400 + 60) offBands.push({ from: dayEnd - 86400, to: T[0], color: css("--shade-off") });
    const sleepBands = (d.sleep_windows || []).map((s) => ({ from: s.onset / 1000, to: s.wake / 1000, color: css("--shade-sleep") }));
    const boutTicks = (d.bouts || []).map((b) => b.start / 1000);
    const tl = chartCard("The day minute by minute", {
      legend: legendInline([["activity (ENMO, mg)", css("--s1"), true], ["sleep window", "var(--shade-sleep)"], ["not worn / no data", "var(--shade-off)"], ["walk ≥10 s", css("--s2")]]),
      caption: "Dashed lines: light (45 mg) and moderate–vigorous (100 mg) intensity thresholds.",
      table: () => dataTable(["Walk start", "Duration", "Steps", "Cadence"], (d.bouts || []).map((b) => [fmtClock(b.start), fmtDur(b.duration_s), fmtNum(b.steps), `${fmtNum(b.cadence_spm)} /min`])),
    });
    const hs = chartCard("Steps per hour", {
      table: () => dataTable(["Hour", "Steps"], d.hourly_steps.t.map((t, k) => [fmtClock(t, false), d.hourly_steps.steps[k]])),
    });
    parts.push(el("div", { class: "grid section" }, tl.card, hs.card));
    view().replaceChildren(...parts);
    const dayStart = Date.parse(`${date}T00:00:00Z`) / 1000;
    track(new uPlot({
      width: widthOf(tl.body), height: 240, tzDate: utcTz, legend: { show: false },
      scales: { x: { time: true, min: dayStart, max: dayStart + 86400 }, y: { range: (u, mn, mx) => [0, Math.max(120, mx * 1.05)] } },
      axes: [{ ...baseAxes("mg")[0], ...clockAxis(false) }, baseAxes("mg")[1]],
      series: [{}, { label: "ENMO", stroke: css("--s1"), fill: `${css("--s1")}33`, width: 1, points: { show: false } }],
      plugins: [bandsPlugin(() => [...sleepBands, ...offBands]), ticksPlugin(() => boutTicks, () => css("--s2")),
        hlinesPlugin([{ y: 45, color: css("--axis"), label: "45 mg" }, { y: 100, color: css("--axis"), label: "100 mg" }])],
    }, [T, enmo], tl.body));
    const H = d.hourly_steps.t.map((x) => x / 1000 + 1800);
    track(new uPlot({
      width: widthOf(hs.body), height: 170, tzDate: utcTz, legend: { show: false },
      scales: { x: { time: true, min: dayStart, max: dayStart + 86400 }, y: { range: (u, mn, mx) => [0, Math.max(50, mx * 1.1)] } },
      axes: [{ ...baseAxes("steps")[0], ...clockAxis(false) }, baseAxes("steps")[1]],
      series: [{}, { label: "steps", fill: css("--s1"), stroke: css("--s1"), paths: uPlot.paths.bars({ size: [0.7, 40], radius: 0.15 }), points: { show: false } }],
    }, [H, d.hourly_steps.steps], hs.body));
  } else {
    parts.push(el("div", { class: "note section" },
      m.steps_backend === "learned:sentimo_edge_s_int8"
        ? "Saved NHANES study metrics with Sentimo edge step estimates. Minute-level data is unavailable."
        : "Only daily metrics are available for this person (no minute-level data)."));
    view().replaceChildren(...parts);
  }
  setResidentName(rid);
}

// ---------------------------------------------------------------------------------------------
// RESIDENT: NHANES POPULATION PROFILE

const fmtShare = (v) => (v === null || v === undefined ? "–" : v < 1 ? "below 1" : v > 99 ? "above 99" : Math.round(v));
const betterText = (v, group) => (v === null || v === undefined ? "" : v < 1 ? `in the lowest 1% of ${group}` : v > 99 ? `in the top 1% of ${group}` : `better than ${Math.round(v)}% of ${group}`);
const nhanesSeqn = (rid) => (rid.match(/(?:^|-)nhanes-(\d+)(?:-|$)/) || [])[1] || null;
const DOMAIN_OF = { volume: "Volume", capacity: "Capacity", continuity: "Continuity", rhythm: "Rhythm", sleep: "Sleep" };

function rankBar(share) {
  if (share === null || share === undefined) return el("span", { class: "muted small" }, "–");
  return el("div", { class: "rank", role: "img", "aria-label": `better than ${Math.round(share)}% of the group` },
    el("div", { class: "rank-track" }, el("div", { class: "rank-mid" }), el("div", { class: "rank-dot", style: { left: `${share}%` } })),
    el("span", { class: "rank-text" }, `${fmtShare(share).toString().replace("below ", "<").replace("above ", ">")}%`));
}

function histogramSvg(h, value, median) {
  const W = 640, H = 150, L = 34, R = 10, T = 12, B = 30;
  const max = Math.max(...h.counts, 1);
  const lo = 15, hi = 85;
  const x = (v) => L + ((Math.min(Math.max(v, lo), hi) - lo) / (hi - lo)) * (W - L - R);
  const y = (c) => T + (1 - c / max) * (H - T - B);
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.setAttribute("class", "hist");
  svg.setAttribute("role", "img"); svg.setAttribute("aria-label", `Index distribution in the group, this person at ${fmtNum(value, 0)}`);
  const add = (tag, attrs, text) => { const n = document.createElementNS(ns, tag); for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v); if (text !== undefined) n.textContent = text; svg.append(n); return n; };
  h.counts.forEach((c, i) => {
    const a = h.edges[i], b = h.edges[i + 1];
    if (b <= lo || a >= hi || !c) return;
    add("rect", { x: x(a) + 0.5, y: y(c), width: Math.max(x(b) - x(a) - 1, 1), height: y(0) - y(c), fill: "var(--s1)", opacity: 0.35 });
  });
  add("line", { x1: L, x2: W - R, y1: y(0), y2: y(0), stroke: "var(--axis)" });
  for (const t of [20, 30, 40, 50, 60, 70, 80]) add("text", { x: x(t), y: H - 10, "text-anchor": "middle", class: "tick" }, t);
  if (median !== null) add("line", { x1: x(median), x2: x(median), y1: T, y2: y(0), stroke: "var(--ink-2)", "stroke-dasharray": "3 3" });
  if (value !== null) {
    add("line", { x1: x(value), x2: x(value), y1: T - 4, y2: y(0), stroke: "var(--s2)", "stroke-width": 3 });
    add("text", { x: x(value) + 6, y: T + 8, class: "hist-label" }, `this person ${fmtNum(value, 0)}`);
  }
  return svg;
}

function measureRows(items, withDomain) {
  return el("table", { class: "data profile-table" },
    el("thead", {}, el("tr", {},
      withDomain ? el("th", { scope: "col" }, "Domain") : null,
      el("th", { scope: "col" }, "Measure"), el("th", { scope: "col", class: "num" }, "This person"),
      el("th", { scope: "col", class: "num" }, "Group median"), el("th", { scope: "col" }, "Better than"))),
    el("tbody", {}, items.map((m) => el("tr", {},
      withDomain ? el("td", {}, el("b", { style: { color: `var(${domainVar(m.domain)})` } }, DOMAIN_OF[m.domain] || m.domain)) : null,
      el("th", { scope: "row" }, m.label),
      el("td", { class: "num" }, m.value === null ? "–" : `${m.value.toLocaleString("en")}${m.unit ? ` ${m.unit}` : ""}`),
      el("td", { class: "num muted" }, m.band_median === null ? "–" : m.band_median.toLocaleString("en")),
      el("td", {}, rankBar(m.better_than_band))))));
}

async function viewNhanesProfile(rid) {
  const seqn = nhanesSeqn(rid);
  let p;
  try { p = await api(`/api/nhanes/profile/${seqn}`); } catch (error) {
    view().replaceChildren(residentHead(rid, "nhanes"),
      el("div", { class: "note section" }, `No NHANES study profile for this person. ${error.message}. The profile needs the person-level table of the NHANES extension run (imm-dashboard --nhanes-study).`));
    setResidentName(rid);
    return;
  }
  const sex = p.female ? "women" : "men";
  const group = `${sex} aged ${p.band}`;
  const yesNo = (v, yes, no) => (v === null ? "no answer" : v ? yes : no);
  const tiles = el("div", { class: "grid tiles" },
    tile("Population index", fmtNum(p.mi_pop, 0), "", `${betterText(p.mi_pop_better_than_band, group)} · group median ${fmtNum(p.mi_pop_band_median, 0)}`),
    tile("Walking a quarter mile", yesNo(p.walking_difficulty, "difficult", "no difficulty"), "", "self-reported"),
    tile("Frailty index", fmtNum(p.health.find((h) => h.id === "frailty_index")?.value, 2), "", p.frail === null ? "too many answers missing" : p.frail ? "frail (0.25 or more)" : "not frail (below 0.25)"),
    tile("Hospital stay", yesNo(p.hospital_stay, "yes", "no"), "", "overnight, in the past year"),
    tile("Person", `${p.age_top_coded ? "80+" : p.age}`, "years", `${p.female ? "woman" : "man"} · BMI ${fmtNum(p.bmi, 1)} · ${p.valid_days} valid days`));
  const dist = chartCard(`Where the index sits among ${group}`, {
    caption: `The population index compares a week with NHANES adults aged 60 or over (50 = their average); it is not the personal index of the Day and Trends tabs. Bars: ${p.n_band.toLocaleString("en")} ${group}; dashed line: their median. Among all ${p.n_all.toLocaleString("en")} participants aged 60+: ${betterText(p.mi_pop_better_than_all, "them")}.`,
  });
  dist.body.append(histogramSvg(p.mi_pop_histogram, p.mi_pop, p.mi_pop_band_median));
  const comps = el("section", { class: "card section" },
    el("h2", {}, "The eight index measures"),
    el("p", { class: "muted small" }, `Weekly values against ${group}. "Better than" is the share of the group with a worse value, so 50% is typical; for fragmentation lower is better.`),
    measureRows(p.components, true));
  const health = el("section", { class: "card section" },
    el("h2", {}, "Health from the survey"),
    el("p", { class: "muted small" }, `Measured at the NHANES examination or answered in its interviews, against ${group}. Lower PHQ-9, health score, counts and frailty index are better.`),
    measureRows(p.health, false));
  view().replaceChildren(
    residentHead(rid, "nhanes", [el("span", { class: "muted" }, `NHANES ${p.seqn}`)]),
    el("div", { class: "section" }, tiles),
    el("div", { class: "section" }, dist.card),
    el("div", { class: "grid section profile-grid" }, comps, health),
    el("p", { class: "note section" }, "NHANES 2011–2014, everyone aged 60 or over with a usable week of wrist data; steps from the 8-bit Sentimo edge model. Population profile for research; not a clinical assessment."));
  setResidentName(rid);
}

// ---------------------------------------------------------------------------------------------
// RESIDENT: TRENDS

const TREND_SERIES = [
  ["steps", "Steps per day", "", 0], ["peak30_cadence", "Walking capacity (peak-30 cadence)", "steps/min", 0],
  ["mean_enmo_mg", "Average activity (ENMO)", "mg", 1], ["mvpa_min", "Moderate–vigorous minutes", "min", 0],
  ["long_bout_share_60s", "Share of steps in walks ≥1 min", "", 2], ["astp", "Fragmentation (ASTP, lower is better)", "", 2],
  ["sleep_efficiency", "Sleep efficiency", "", 2], ["tst_h", "Total sleep time", "h", 1],
  ["interdaily_stability", "Day-to-day regularity (IS)", "", 2], ["relative_amplitude", "Day/night contrast (RA)", "", 2],
  ["restless_min", "Night-time unrest", "min", 0], ["wear_h", "Wear time", "h", 1],
];

// Index domain of each trend series; the colours match "What moved the index".
const METRIC_DOMAIN = {
  steps: "volume", mean_enmo_mg: "volume", peak30_cadence: "capacity", long_bout_share_60s: "continuity",
  astp: "continuity", relative_amplitude: "rhythm", interdaily_stability: "rhythm", sleep_efficiency: "sleep",
};
const domainVar = (dn) => `--s${Object.keys(DOMAIN_LABEL).indexOf(dn) + 1}`;
const domainChip = (dn) => (dn
  ? el("span", { class: "domain-chip", style: `--c: var(${domainVar(dn)})` }, DOMAIN_LABEL[dn])
  : el("span", { class: "domain-chip none" }, "not in the index"));

// How each trend series is computed (docs/metrics.md, in plain words).
const HOW = {
  index: [
    "Each of the eight measures is compared with this person's own valid days in the 28 days before: how many standard deviations above or below their usual value (a z-score), turned so that higher is always better and capped at ±3.",
    "Measures are averaged within their domain (volume, capacity, continuity, rhythm, sleep), the five domains are averaged with equal weight, and the result is mapped to 0–100: index = 50 + 50/3 × average z. 50 is a usual day; 33 or 67 is one standard deviation worse or better.",
    "Scoring starts once at least 7 valid days are in the baseline. The second line uses the first 28 days of monitoring as the fixed baseline, so a slow decline is not absorbed. A downward trend is flagged when that line falls by at least 5% over 30 days (Theil–Sen slope, Kendall p ≤ 0.05) for 14 days in a row. Provisional days, before a baseline exists, compare the day with this person's other valid days within 28 days.",
  ],
  contributions: [
    "What each domain contains (each measure is compared with this person's usual value as a z-score, higher always better):",
    ["Volume: steps per day and average activity (mean ENMO).",
      "Capacity: walking pace, the mean of the 30 busiest stepping minutes (peak-30 cadence).",
      "Continuity: share of steps in walks of a minute or longer, and fragmentation (ASTP, counted the other way round: fewer breaks is better).",
      "Rhythm: day/night contrast (relative amplitude) and day-to-day regularity (interdaily stability), both over the last 7 days.",
      "Sleep: sleep efficiency, the share of the sleep window spent asleep."],
    "Within a domain the z-scores are averaged. Each domain then adds or removes 50/3 × its weight × that average; with five equal weights that is at most 10 points either way. The five bars of a day add up to the index minus 50, so the tallest bar shows which domain moved the score most.",
  ],
  steps: ["Steps counted in 10-second windows over the worn part of the day (the learned Sentimo model for study and MoveMore data, a rule-based counter for raw uploads), summed per calendar day. Only valid days (16 h or more of wear) are shown."],
  peak30_cadence: ["The mean of the 30 minutes with the most steps that day, not necessarily consecutive: a measure of how briskly someone walks at their best. Days with fewer than 30 stepping minutes are padded with zeros, so a very inactive day also scores low."],
  mean_enmo_mg: ["For every sample, how far the acceleration exceeds gravity: ENMO = max(‖a‖ − 1 g, 0). It is averaged per minute and then over all worn minutes of the day, in milli-g. Higher means more and harder movement overall."],
  mvpa_min: ["Worn minutes with an average ENMO of 100 mg or more, roughly brisk walking or harder. Light activity is 45–100 mg, sedentary below 45 mg."],
  long_bout_share_60s: ["Walking windows less than 10 s apart are joined into walks, and walks shorter than 10 s are dropped. This is the share of the day's walking steps taken in walks that last one minute or longer: closer to 1 means walking in longer, continuous stretches."],
  astp: ["Each worn minute is active (ENMO 45 mg or more) or sedentary. Consecutive active minutes form an active bout, cut at non-wear and at midnight. ASTP = 1 / average active-bout length in minutes, the chance per minute that activity stops. Many short bursts give a high value, sustained activity a low one, so lower is better."],
  sleep_efficiency: ["The sleep window is found from wrist angle: the longest stretch of the night with little change in angle (HDCZA method, noon to noon, at least 30 minutes). Inside it, sleep is every run of 5 minutes or more without a 5° change. Sleep efficiency = sleep time / sleep window. Each value belongs to the morning the night ends."],
  tst_h: ["Total time asleep inside the sleep window: the runs of 5 minutes or more without a wrist-angle change above 5°, summed. The sleep window itself (from the wrist angle, see sleep efficiency) is not time in bed."],
  interdaily_stability: ["How alike the days are. Hourly activity (mean ENMO per hour) is compared with the average 24-hour profile of the same 7 days: IS = variance of the average profile / total hourly variance (Van Someren). 1 means every day follows the same pattern, 0 means no daily pattern. Needs 7 valid days in a row, so it starts on day 7."],
  relative_amplitude: ["Contrast between day and night: M10 is the most active 10 hours and L5 the least active 5 hours of the average 24-hour profile over the last 7 days. RA = (M10 − L5) / (M10 + L5). Close to 1 means active days and quiet nights; lower values mean restless nights or inactive days. Needs 7 valid days in a row."],
  restless_min: ["Inside the sleep window, a turn is a second in which the wrist angle changes more than 15° or ENMO exceeds 100 mg; turns within 3 s merge. A restless episode is 5 or more turns within 60 s. This is the total minutes in restless episodes. It also counts arm movements, so read it as movement in bed."],
  wear_h: ["Hours the sensor was worn. Each 15-minute block is judged on the hour around it: it counts as not worn when on at least two axes the movement is almost flat (SD below 13 mg or range below 50 mg), or when data is missing. A day is valid with 16 hours or more; shorter days are left out of the other charts and of the index."],
};

function howText(key) {
  const parts = HOW[key];
  const item = (li) => {
    const m = li.match(/^(Volume|Capacity|Continuity|Rhythm|Sleep): (.*)$/);
    if (!m) return el("li", {}, li);
    const dn = Object.keys(DOMAIN_LABEL).find((k) => DOMAIN_LABEL[k] === m[1]);
    return el("li", {}, el("b", { style: { color: `var(${domainVar(dn)})` } }, m[1]), `: ${m[2]}`);
  };
  return parts ? parts.map((t) => (Array.isArray(t) ? el("ul", {}, t.map(item)) : el("p", {}, t))) : null;
}

async function viewTrends(rid) {
  const d = await api(`/api/residents/${rid}/trends`);
  const T = d.t.map((x) => x / 1000);
  const S = d.series;
  const invalid = [];
  S.valid_day.forEach((v, k) => { if (!v) invalid.push({ from: T[k] - 43200, to: T[k] + 43200, color: css("--shade-off") }); });
  const parts = [residentHead(rid, "trends", [el("span", { class: "muted" }, `${T.length} days · ${d.valid_days} valid`)])];
  if (d.message) parts.push(el("div", { class: "note" }, d.message));

  const idx = chartCard("Mobility index over time", {
    explain: howText("index"),
    legend: legendInline([["daily index (vs last 28 days)", css("--s1"), true], ["index vs first 28 days", css("--s2"), true], ["provisional (vs other days)", css("--s3"), true], ["downward trend flagged", css("--critical")], ["day not valid", "var(--shade-off)"]]),
    caption: "50 = a typical day for this person. The daily index compares each day with the 28 days before it; the second line compares with the start of monitoring, which is what slow declines show up in.",
    table: () => dataTable(["Date", "Index", "vs start", "Status", "Trend"], T.map((t, k) => [fmtDate(t * 1000), fmtNum(S.mobility_index?.[k]), fmtNum(S.anchored_index?.[k]), S.status?.[k] || "", S.trend_flag?.[k] === -1 ? "down" : S.trend_flag?.[k] === 1 ? "up" : ""])),
  });
  // Per day: the 28-day contributions when the day is scored, else the provisional ones.
  const domains = Object.keys(DOMAIN_LABEL);
  const scoredDay = T.map((_, k) => S.mobility_index?.[k] !== null && S.mobility_index?.[k] !== undefined);
  const contribAt = (dn, k) => (scoredDay[k] ? S[`contrib_${dn}`]?.[k] : S[`prov_contrib_${dn}`]?.[k]);
  const anyProvisional = T.some((_, k) => !scoredDay[k] && domains.some((dn) => contribAt(dn, k)));
  const contrib = chartCard("What moved the index", {
    explain: howText("contributions"),
    legend: legendInline(domains.map((dname, i) => [DOMAIN_LABEL[dname], css(`--s${i + 1}`)])),
    caption: `Points each domain added or removed per day (they sum to index − 50).${anyProvisional ? " Lighter bars are provisional days, compared with this person's other days." : ""}`,
    table: () => dataTable(["Date", "Index", ...domains.map((dn) => DOMAIN_LABEL[dn]), "Basis"], T.map((t, k) => [
      fmtDate(t * 1000), fmtNum(scoredDay[k] ? S.mobility_index[k] : S.prov_mobility_index?.[k]),
      ...domains.map((dn) => fmtNum(contribAt(dn, k), 1)),
      scoredDay[k] ? "last 28 days" : S.prov_mobility_index?.[k] != null ? "provisional" : ""])),
  });
  const multiples = el("div", { class: "grid small-multiples section" });
  parts.push(el("div", { class: "grid section" }, idx.card, contrib.card), multiples);
  view().replaceChildren(...parts);
  setResidentName(rid);

  const flagged = T.map((t, k) => (S.trend_flag?.[k] === -1 ? (S.anchored_index?.[k] ?? null) : null));
  track(new uPlot({
    width: widthOf(idx.body), height: 260, tzDate: utcTz, legend: { show: false },
    scales: { x: { time: true }, y: { range: [0, 100] } }, axes: [{ ...baseAxes("index")[0], ...dateAxis() }, baseAxes("index")[1]],
    series: [{}, { label: "index", stroke: css("--s1"), width: 2, spanGaps: false, points: { size: 5 } },
      { label: "vs start", stroke: css("--s2"), width: 1.5, points: { show: false } },
      { label: "trend", stroke: "transparent", points: { show: true, size: 8, fill: css("--critical"), stroke: css("--critical") } },
      { label: "provisional", stroke: css("--s3"), width: 1.5, dash: [5, 4], points: { size: 4 } }],
    plugins: [bandsPlugin(() => invalid), hlinesPlugin([{ y: 50, color: css("--axis"), label: "usual" }]),
      dayTooltip(T, (k) => {
        if (!S.valid_day[k]) return "not a valid day (under 16 h worn)";
        const real = S.mobility_index?.[k], prov = S.prov_mobility_index?.[k];
        if (real !== null && real !== undefined) return `index <b>${fmtNum(real)}</b> vs last 28 days` + (S.anchored_index?.[k] != null ? `<br>${fmtNum(S.anchored_index[k])} vs first 28 days` : "");
        return prov !== null && prov !== undefined ? `index <b>${fmtNum(prov)}</b> (provisional)` : "not scored yet";
      })],
  }, [T, S.mobility_index || T.map(() => null), S.anchored_index || T.map(() => null), flagged,
    (S.prov_mobility_index || T.map(() => null)).map((v, k) => (S.mobility_index?.[k] !== null && S.mobility_index?.[k] !== undefined ? null : v))], idx.body));

  // stacked diverging contribution bars
  const stackPlugin = {
    hooks: {
      draw: [(u) => {
        const { ctx } = u;
        const bw = Math.max(1, (u.bbox.width / Math.max(T.length, 1)) * 0.7);
        ctx.save();
        T.forEach((t, k) => {
          let pos = 0, neg = 0;
          const x = u.valToPos(t, "x", true) - bw / 2;
          ctx.globalAlpha = scoredDay[k] ? 1 : 0.45;
          domains.forEach((dn, i) => {
            const v = contribAt(dn, k);
            if (v === null || v === undefined || v === 0) return;
            const base = v > 0 ? pos : neg;
            const y0 = u.valToPos(base, "y", true), y1 = u.valToPos(base + v, "y", true);
            ctx.fillStyle = css(`--s${i + 1}`);
            ctx.fillRect(x, Math.min(y0, y1), bw, Math.abs(y1 - y0));
            if (v > 0) pos += v; else neg += v;
          });
        });
        ctx.restore();
      }],
    },
  };
  const ext = T.reduce((acc, _, k) => {
    let p = 0, n = 0;
    domains.forEach((dn) => { const v = contribAt(dn, k) || 0; if (v > 0) p += v; else n += v; });
    return [Math.min(acc[0], n), Math.max(acc[1], p)];
  }, [-5, 5]);
  track(new uPlot({
    width: widthOf(contrib.body), height: 200, tzDate: utcTz, legend: { show: false },
    scales: { x: { time: true }, y: { range: [ext[0] * 1.1, ext[1] * 1.1] } }, axes: [{ ...baseAxes("points")[0], ...dateAxis() }, baseAxes("points")[1]],
    series: [{}, { label: "", stroke: "transparent", points: { show: false } }],
    plugins: [stackPlugin, hlinesPlugin([{ y: 0, color: css("--axis") }]),
      dayTooltip(T, (k) => {
        const rows = domains.map((dn, i) => [dn, i, contribAt(dn, k)]).filter(([, , v]) => v !== null && v !== undefined);
        if (!rows.length) return "";
        return rows.map(([dn, i, v]) => `<span style="color:var(--s${i + 1})">■</span> ${DOMAIN_LABEL[dn]} ${v > 0 ? "+" : ""}${fmtNum(v, 1)}`).join("<br>");
      })],
  }, [T, T.map(() => 0)], contrib.body));

  for (const [key, title, unit, digits] of TREND_SERIES) {
    if (!S[key] || S[key].every((v) => v === null)) continue;
    const vals = S[key].map((v, k) => (S.valid_day[k] || key === "wear_h" ? v : null));
    const dn = METRIC_DOMAIN[key];
    const color = dn ? css(domainVar(dn)) : css("--muted");
    const c = chartCard(title, {
      badge: domainChip(dn),
      explain: howText(key),
      table: () => dataTable(["Date", title], T.map((t, k) => [fmtDate(t * 1000), fmtNum(vals[k], digits)])),
    });
    multiples.append(c.card);
    track(new uPlot({
      width: widthOf(c.body), height: 150, tzDate: utcTz,
      legend: { show: true, live: true },
      scales: { x: { time: true } }, axes: [{ ...baseAxes(unit)[0], ...dateAxis() }, baseAxes(unit)[1]],
      series: [{ label: "Day", value: (u, v) => (v === null ? "–" : fmtDay(v)) },
        { label: title, stroke: color, width: 1.5, points: { size: 4, fill: color }, value: (u, v) => fmtNum(v, digits) }],
      plugins: [bandsPlugin(() => invalid)],
    }, [T, vals], c.body));
  }
}

route();
