import { view, state, h, api, iso, clock, card, eyebrow } from "./core.js";
import { routeSeq } from "./router.js";

// --- Sensor: check, sync and restart the Movesense ----------------------------------------
const MEMORY_KB = 131072; // the Flash's 128 MB
const KB_PER_HOUR = 1420; // measured at 26 Hz: 89 MB in 62.8 h
const dur = (sec) => (sec >= 3600 ? `${Math.floor(sec / 3600)} h ${Math.round((sec % 3600) / 60)} min` : `${Math.max(1, Math.round(sec / 60))} min`);
const stamp = (epochSec) => new Date(epochSec * 1000).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
// times from recordings are local wall clock without a zone: format them as written (UTC trick)
const stampNaive = (iso) => new Date(Date.parse(iso.slice(0, 16) + ":00Z")).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "UTC" });
const STEP_ICON = { pending: "○", running: "◐", done: "✓", error: "✕", skipped: "–" };

function jobCard(job, onCancel) {
  const titles = { sync: "Sync", status: "Checking the sensor", start: "Starting the log" };
  const running = job.state === "running";
  const c = card(h("div", { style: "display:flex;justify-content:space-between;align-items:center;gap:10px" },
    h("h2", {}, titles[job.action] || "Sensor"),
    running ? h("button", { class: "btn", onclick: onCancel }, "Cancel") : null));
  c.append(h("ol", { class: "steps" }, job.steps.map((st) => h("li", { class: st.state },
    h("span", { class: `dot ${st.state}` }, STEP_ICON[st.state] || "○"), st.label))));
  if (job.action === "sync" && (running || job.state === "done")) {
    c.append(h("div", { class: "progress", style: "display:block;margin:8px 0" }, h("span", { style: `width:${Math.round(job.progress * 100)}%` })));
  }
  const d = job.download;
  const tone = job.state === "error" ? "bad" : job.state === "done" ? "good" : "";
  c.append(h("p", { class: `job-msg ${tone}` }, job.message));
  if (running && d) {
    c.append(h("p", { class: "small muted" }, `${d.mb.toFixed(1)} of ${d.total_mb ? d.total_mb.toFixed(1) : "?"} MB · ${d.kb_s} kB/s${d.eta_s ? ` · about ${dur(d.eta_s)} left` : ""}`));
  }
  if (job.hint) c.append(h("p", { class: "hint" }, job.hint));
  if (job.state === "done" && job.action === "sync" && job.result) {
    const r = job.result, log = (r.logs || [])[0];
    const hours = log ? (log.samples / log.rate_hz / 3600).toFixed(1) : null;
    const lines = [];
    if (log) lines.push(`Saved ${hours} h of movement (${log.span}).`);
    else lines.push("The sensor had nothing new.");
    if (r.erased === true) lines.push("The sensor's memory was erased after the recording was checked.");
    if (r.restarted === true) lines.push("Logging has restarted: wear the sensor again.");
    c.append(h("ul", { class: "small" }, lines.map((t) => h("li", {}, t))));
    c.append(h("a", { class: "btn primary", href: "#/day", style: "display:inline-block;text-decoration:none;margin-top:6px" }, "See your days"));
  }
  if (job.state === "error" || job.state === "cancelled") {
    const tail = job.log.slice(-6);
    if (tail.length) c.append(h("details", { class: "small" }, h("summary", {}, "What the sensor said"), h("pre", { class: "logtail" }, tail.join("\n"))));
  }
  return c;
}

async function viewSensor() {
  const my = routeSeq;
  const opts = { restart: true, erase: false };
  let info = await api("/api/me/sensor");
  let timer = null;
  const holder = h("div");

  const refresh = async () => {
    if (my !== routeSeq) return; // left this page
    try { info = await api("/api/me/sensor"); } catch (e) { /* keep showing what we had */ }
    draw();
  };
  const begin = async (action) => {
    if (action === "sync" && opts.erase && !confirm("Erase the sensor's memory after the download? This cannot be undone. The recording is checked and saved on this computer first.")) return;
    try {
      await api("/api/me/sensor/jobs", { method: "POST", body: JSON.stringify({ action, restart: opts.restart, erase: action === "sync" && opts.erase }) });
    } catch (e) { alert(e.message); }
    await refresh();
  };
  const cancel = async () => {
    try { await api(`/api/me/sensor/jobs/${info.job.id}/cancel`, { method: "POST" }); } catch (e) { /* already finished */ }
    await refresh();
  };

  function build() {
    const busy = info.job && info.job.state === "running";
    const st = info.status;
    const out = [];
    if (info.job) out.push(jobCard(info.job, cancel));

    // the sensor
    const used = st ? st.logs.reduce((a, l) => a + l.size_kb, 0) : null;
    const sensorCard = card(eyebrow("Your Movesense"),
      h("div", { class: "small muted", style: "margin:-2px 0 8px" }, `serial ${info.serial}`));
    if (!st) {
      sensorCard.append(h("p", { class: "sub" }, "Not checked yet. Press Check sensor; if nothing happens for a few seconds, tap the sensor to wake it."));
    } else {
      const logging = st.state === "logging";
      sensorCard.append(h("div", { class: "chips", style: "margin-bottom:8px" },
        h("span", { class: `pill-state ${logging ? "on" : ""}` }, logging ? "● Logging" : "■ Not logging"),
        st.battery_pct != null ? h("span", { class: "pill-state" }, `🔋 ${st.battery_pct}%`) : null));
      const pct = Math.min(100, (used / MEMORY_KB) * 100);
      sensorCard.append(h("div", { class: "bar", style: "margin:6px 0" }, h("span", { style: `width:${pct.toFixed(0)}%` })),
        h("div", { class: "small muted" }, `${(used / 1024).toFixed(0)} of 128 MB used${logging ? `, room for about ${dur(Math.max(0, MEMORY_KB - used) / KB_PER_HOUR * 3600)} more` : ""}`));
      if (logging && pct >= 80) sensorCard.append(h("p", { class: "hint" }, "Almost full: sync soon, or the recording will stop."));
      sensorCard.append(h("p", { class: "small muted", style: "margin:6px 0 0" }, `Checked ${stamp(st.checked)}`));
    }
    sensorCard.append(h("div", { style: "display:flex;gap:8px;flex-wrap:wrap;margin-top:10px" },
      h("button", { class: "btn", disabled: busy, onclick: () => begin("status") }, "Check sensor"),
      st && st.state !== "logging" ? h("button", { class: "btn", disabled: busy, onclick: () => begin("start") }, "Start logging") : null));
    out.push(sensorCard);

    // the sync
    const last = info.last_sync;
    const syncCard = card(eyebrow("Sync"),
      h("p", { class: "sub", html: "Take the sensor off and put it <b>right next to this computer</b>, the one running MoveMore. The download takes about <b>30 minutes for 3 days</b>. MoveMore stops the log, downloads and saves it, and imports it." }));
    syncCard.append(
      h("label", { class: "check-row" }, h("input", { type: "checkbox", checked: opts.restart, onchange: (e) => { opts.restart = e.target.checked; draw(); } }),
        h("span", {}, "Start logging again afterwards")),
      h("label", { class: "check-row" }, h("input", { type: "checkbox", checked: opts.erase, onchange: (e) => { opts.erase = e.target.checked; draw(); } }),
        h("span", {}, "Erase the sensor's memory afterwards", h("small", {}, "Only after the recording is saved and checked. It cannot be undone."))));
    if (opts.restart && !opts.erase) {
      syncCard.append(h("p", { class: "small muted", style: "margin:2px 0 6px" }, "Without erasing, the next sync downloads everything again, which takes longer."));
    }
    syncCard.append(h("button", { class: "btn primary", disabled: busy, style: "width:100%;margin-top:6px", onclick: () => begin("sync") }, busy ? "Working…" : "Sync now"));
    syncCard.append(h("p", { class: "small muted", style: "margin:8px 0 0" },
      last && last.until ? `Last data in ${info.folder}: until ${stampNaive(last.until)}${last.hours ? `, ${last.hours} h` : ""}.` : `Syncs go into the folder ${info.folder}.`));
    out.push(syncCard);
    out.push(h("p", { class: "disclaimer" }, "Bluetooth works only when MoveMore was started from the Terminal (uv run imm-movemore) on the computer next to the sensor."));
    return out;
  }

  const draw = () => {
    holder.replaceChildren(...build());
    clearTimeout(timer);
    if (info.job && info.job.state === "running") timer = setTimeout(refresh, 1500);
  };
  if (my !== routeSeq) return;
  view.replaceChildren(h("div", { class: "datenav" }, h("h1", { style: "text-align:left" }, "Sensor")), holder);
  view.ontouchstart = view.ontouchend = null;
  draw();
}


export { MEMORY_KB, KB_PER_HOUR, dur, stamp, stampNaive, STEP_ICON, jobCard, viewSensor };
