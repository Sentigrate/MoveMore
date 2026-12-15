import { view, state, h, api, fmt, monday, card, eyebrow } from "./core.js";
import { GOAL_META } from "./goals.js";
import { todayIso, defaultDay } from "./navigation.js";
import { boot, routeSeq, route } from "./router.js";

// --- Settings -----------------------------------------------------------------------------
async function viewSettings(section) {
  const my = routeSeq;
  const [recs, goals, coach] = await Promise.all([api("/api/me/recordings"), api("/api/me/goals"), api("/api/me/coach")]);
  const me = state.me;
  const draft = { ...goals.goals };
  const out = [h("div", { class: "datenav" }, h("h1", { style: "text-align:left" }, "Settings"))];
  const setMode = async (mode) => { await api("/api/me/mode", { method: "POST", body: JSON.stringify({ mode }) }); await boot(); location.hash = mode === "care" ? "#/care" : "#/day"; };
  out.push(card(eyebrow("How do you use MoveMore?"),
    h("div", { class: "seg", style: "margin:6px 0 8px" },
      h("button", { class: me.mode !== "care" ? "on" : "", onclick: () => setMode("personal") }, "For myself"),
      h("button", { class: me.mode === "care" ? "on" : "", onclick: () => setMode("care") }, "Care team")),
    h("p", { class: "sub", style: "margin:0" }, me.mode === "care" ? "Care team: start from an overview of all residents, sorted by who needs attention." : "For myself: your own day, week and month, with personal goals.")));

  const goalsCard = card(eyebrow("Your goals"), h("p", { class: "sub" }, "Start from the evidence-based defaults and adjust them to what is realistic for you."));
  goalsCard.id = "goals";
  Object.entries(GOAL_META).forEach(([k, meta]) => {
    const lim = goals.limits[k];
    const outEl = h("output", {}, fmt(draft[k]));
    const set = (v) => { draft[k] = Math.max(lim.min, Math.min(lim.max, v)); outEl.textContent = fmt(draft[k]); save.disabled = false; };
    goalsCard.append(h("div", { class: "field" },
      h("label", {}, meta.title, h("small", {}, `${meta.unit} · default ${fmt(lim.default)}`)),
      h("div", { class: "stepper" },
        h("button", { "aria-label": "Lower", onclick: () => set(draft[k] - meta.step) }, "−"), outEl,
        h("button", { "aria-label": "Higher", onclick: () => set(draft[k] + meta.step) }, "+"))));
  });
  const save = h("button", { class: "btn primary", disabled: true, onclick: async () => {
    const r = await api("/api/me/goals", { method: "PUT", body: JSON.stringify({ goals: draft }) });
    state.goals = r.goals; save.disabled = true; save.textContent = "Saved";
  } }, "Save goals");
  goalsCard.append(h("div", { style: "display:flex;justify-content:flex-end;margin-top:10px" }, save));
  out.push(goalsCard);

  const setCoach = async (enabled) => { await api("/api/me/coach", { method: "PUT", body: JSON.stringify({ enabled }) }); route(); };
  const coachCard = card(eyebrow("Coach"),
    h("div", { class: "seg", style: "margin:6px 0 8px" },
      h("button", { class: coach.enabled ? "" : "on", onclick: () => setCoach(false) }, "Off"),
      h("button", { class: coach.enabled ? "on" : "", onclick: () => setCoach(true) }, "On")),
    h("p", { class: "sub" }, "With the coach on, it writes your weekly review and suggests tags for your diary notes. It explains patterns; it is not medical advice."),
    h("div", { class: "small", html: `
      <p><b>What is sent to Anthropic (Claude API):</b> for the review, a summary of the week (daily steps, brisk minutes, sleep times, goals met, your logged activities, your diary and weekly notes); for tags, the text of a note when you save it. The raw sensor data never leaves your computer.</p>
      <p>Review: <code>${coach.models.review}</code> · tags: <code>${coach.models.tags}</code>. About 4 cents per review.</p>` }),
    h("a", { class: "btn", href: `/api/me/coach/facts?week=${monday(state.me.person ? defaultDay() : todayIso())}`, target: "_blank", rel: "noopener" }, "See this week's summary"),
    coach.enabled && !coach.credentials ? h("p", { class: "small", style: "color:#c0392b" }, "No Claude API key found: set ANTHROPIC_API_KEY for the MoveMore server, then restart it.") : null);
  const setCare = async (careOn) => { await api("/api/me/coach", { method: "PUT", body: JSON.stringify({ care_enabled: careOn }) }); route(); };
  coachCard.append(h("div", { style: "border-top:1px solid var(--line);margin-top:14px;padding-top:12px" },
    h("b", {}, "AI for the care team"),
    h("div", { class: "seg", style: "margin:6px 0 8px" },
      h("button", { class: coach.care_enabled ? "" : "on", onclick: () => setCare(false) }, "Off"),
      h("button", { class: coach.care_enabled ? "on" : "", onclick: () => setCare(true) }, "On")),
    h("p", { class: "small" }, "Writes the shift handover and suggests tags for staff notes. Residents are sent as R01, R02 … with their week's numbers, triage reasons and the text of recent staff notes: never names, and never the raw sensor data. Who is listed and how urgent stays with the fixed triage rules. Agree this with the care home's data protection officer before using it with real residents.")));
  coachCard.id = "coach";
  out.push(coachCard);

  out.push(card(eyebrow("Person"), h("div", { class: "field" },
    h("label", {}, "Showing data for", h("small", {}, me.person ? `${me.person.first_day} to ${me.person.last_day}` : "")),
    h("select", { onchange: async (e) => { await api("/api/me/select", { method: "POST", body: JSON.stringify({ rid: e.target.value }) }); await boot(); location.hash = "#/day"; } },
      me.people.map((p) => h("option", { value: p.id, selected: me.person && p.id === me.person.id }, p.name))))));

  const recCard = card(eyebrow("Add a recording"), h("p", { class: "sub", html: `Sync the sensor on your computer with <code>imm-logger sync</code>; new folders in <code>recordings/</code> show up here.` }));
  if (!recs.recordings.length) recCard.append(h("p", { class: "muted small" }, "No recordings found."));
  recs.recordings.forEach((r) => {
    const upTo = r.until ? new Date(Date.parse(r.until.slice(0, 16) + ":00Z")).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "UTC" }) : null;
    const status = h("div", { class: "small muted" }, r.update ? `new data since your last import (until ${upTo})` : r.imported ? `imported${upTo ? `, data until ${upTo}` : ""}` : r.hours ? `${r.hours} h` : "");
    const bar = h("div", { class: "progress", style: "display:none" }, h("span", { style: "width:0" }));
    const btn = h("button", { class: `btn${r.update ? " primary" : ""}`, disabled: r.imported && !r.update, onclick: async () => {
      btn.disabled = true; bar.style.display = "block";
      let job = await api("/api/me/import", { method: "POST", body: JSON.stringify({ name: r.name }) });
      while (job.state === "running") {
        await new Promise((res) => setTimeout(res, 1000));
        job = await api(`/api/me/jobs/${job.id}`);
        bar.firstChild.style.width = `${Math.round(job.progress * 100)}%`;
        status.textContent = job.message;
      }
      status.textContent = job.state === "done" ? "imported, up to date" : `failed: ${job.message}`;
      if (job.state === "done") await boot();
    } }, r.update ? "Import new data" : r.imported ? "Done" : "Import");
    recCard.append(h("div", { class: "rec" }, h("div", { style: "flex:1" }, h("b", {}, r.name), status, bar), btn));
  });
  out.push(recCard);

  if (me.measurement) out.push(card(eyebrow("Step counting"),
    h("p", {}, "New recordings use our three-class research model. Earlier recordings keep their original counts."),
    h("p", { class: "muted small" }, "Your index baseline is kept separate when the counting method changes. Measurement version " + me.measurement.config_version + ".")));
  out.push(card(eyebrow("On your phone"), h("div", { class: "small", html: `
    <p>Start MoveMore on your computer with <code>uv run imm-movemore --host 0.0.0.0</code> and scan the QR code it prints,
    while your phone is on the same Wi-Fi. Then choose <b>Share → Add to Home Screen</b> (iPhone) or
    <b>Install app</b> (Android).</p>
    <p class="muted">Your data stays on your computer (${me.workspace}). MoveMore ${me.version}.</p>` })));
  if (my === routeSeq) view.replaceChildren(...out);
  view.ontouchstart = view.ontouchend = null;
  if (section === "goals") goalsCard.scrollIntoView({ block: "start" });
  if (section === "coach") coachCard.scrollIntoView({ block: "start" });
}


export { viewSettings };
