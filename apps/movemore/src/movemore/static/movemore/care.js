import { C, view, state, h, api, fmt, DOW, MONTHS, toDate, dow, longDate, card, eyebrow } from "./core.js";
import { todayIso } from "./navigation.js";
import { tagLabel } from "./coach.js";
import { empty, boot, routeSeq, route } from "./router.js";

// --- Care team: ward overview --------------------------------------------------------------
const LEVEL = {
  attention: { label: "Needs attention", cls: "lv-attention" },
  watch: { label: "Keep an eye on", cls: "lv-watch" },
  ok: { label: "As usual", cls: "lv-ok" },
};
// shift handover: who and in which order comes from the triage rules; the AI only words it
function handoverCard(group) {
  const slot = h("div");
  const my = routeSeq;
  const q = group ? `?group=${encodeURIComponent(decodeURIComponent(group))}` : "";
  const render = (ho, updating) => {
    const text = [ho.headline, ...ho.residents.map((r) => `${r.name} (${LEVEL[r.level].label}): ${r.summary}${r.checks.length ? ` Check: ${r.checks.map((c) => c.text).join(" ")}` : ""}`), ho.data_issues || ""].filter(Boolean).join("\n");
    const copy = h("button", { class: "btn", onclick: async () => {
      try { await navigator.clipboard.writeText(text); copy.textContent = "Copied"; } catch { copy.textContent = "Copy failed"; }
    } }, "Copy");
    slot.replaceChildren(card(eyebrow("SHIFT HANDOVER"),
      h("h2", {}, ho.headline),
      updating ? h("p", { class: "muted small" }, "Updating with the latest data and notes…") : null,
      ...ho.residents.map((r) => h("div", { class: `ho-row ${LEVEL[r.level].cls}` },
        h("div", { class: "ho-head" }, h("a", { href: "#", onclick: (e) => { e.preventDefault(); openResident(r.id); } }, r.name), h("span", { class: "pill" }, LEVEL[r.level].label)),
        h("p", {}, r.summary),
        r.checks.length ? h("ul", { class: "ho-checks" }, r.checks.map((c) => h("li", {}, c.text))) : null)),
      ho.data_issues ? h("p", { class: "small", style: "margin:10px 0 0" }, ho.data_issues) : null,
      h("div", { class: "ho-foot" },
        h("p", { class: "coach-foot", style: "margin:0;flex:1" }, `${ho.residents_as_usual} as usual. Who is listed, and in which order, comes from the triage rules; the wording is by AI from the numbers and staff notes. Check before acting.`),
        copy)));
  };
  (async () => {
    const got = await api(`/api/care/handover${q}`).catch(() => null);
    if (!got || !got.enabled || my !== routeSeq) return;
    if (got.handover) render(got.handover, !got.fresh);
    else slot.replaceChildren(card(eyebrow("SHIFT HANDOVER"), h("p", { class: "sub" }, "Writing the handover…")));
    if (got.handover && got.fresh) return;
    try {
      const made = await api(`/api/care/handover${q}`, { method: "POST" });
      if (my === routeSeq) render(made.handover, false);
    } catch (err) {
      if (my !== routeSeq) return;
      const note = h("p", { class: "muted small" }, `The handover couldn't be written (${err.message}).`);
      slot.replaceChildren(card(eyebrow("SHIFT HANDOVER"), note));
    }
  })();
  return slot;
}

// staff notes on a resident: short form, recent notes with tags (suggested by AI, or set by staff)
async function careNotesCard(rid) {
  const [{ notes, tags }, coach] = await Promise.all([api(`/api/care/residents/${rid}/notes`), api("/api/me/coach").catch(() => ({ care_enabled: false }))]);
  const list = h("div", { class: "care-notes" });
  let items = notes;
  const noteRow = (n) => {
    let editing = false;
    const chips = h("div", { class: "chips" });
    const paintChips = () => {
      const shown = editing ? Object.keys(tags) : n.tags;
      chips.replaceChildren(...shown.map((t) => h("button", {
        class: `chip small${n.tags.includes(t) ? " on" : ""}`, title: tags[t], disabled: !editing,
        onclick: async () => {
          const next = n.tags.includes(t) ? n.tags.filter((x) => x !== t) : [...n.tags, t];
          Object.assign(n, await api(`/api/care/residents/${rid}/notes/${n.id}/tags`, { method: "PUT", body: JSON.stringify({ tags: next }) }));
          paintChips();
        },
      }, tagLabel(t))),
      h("button", { class: "chip small edit", onclick: () => { editing = !editing; paintChips(); } }, editing ? "done" : n.tags.length ? "✎ tags" : "+ tags"));
    };
    paintChips();
    const d = toDate(n.date);
    return h("div", { class: "care-note" },
      h("div", { class: "cn-head" },
        h("b", {}, `${DOW[dow(n.date)]} ${d.getUTCDate()} ${MONTHS[d.getUTCMonth()].slice(0, 3)}${n.time ? ` · ${n.time}` : ""}`),
        h("span", { class: "muted small" }, [n.author, n.tag_source === "ai" ? "tags by AI" : n.tag_source === "you" ? "tags by staff" : ""].filter(Boolean).join(" · ")),
        h("button", { class: "w-del", "aria-label": "Delete note", onclick: async () => {
          if (!confirm("Delete this note?")) return;
          await api(`/api/care/residents/${rid}/notes/${n.id}`, { method: "DELETE" });
          items = items.filter((x) => x.id !== n.id); paint();
        } }, "✕")),
      h("p", {}, n.text), chips);
  };
  const paint = () => list.replaceChildren(...(items.length ? items.slice(0, 8).map(noteRow) : [h("p", { class: "muted small", style: "margin:4px 0 0" }, "No notes yet.")]));
  paint();
  const now = new Date();
  const f = { date: todayIso(), time: `${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}`, text: "", author: "" };
  const err = h("div", { class: "small", style: "color:var(--purple)" });
  const form = h("div", { class: "wform", style: "display:none" },
    h("textarea", { class: "diary-input", rows: "3", style: "min-height:80px", maxlength: "1000", placeholder: "What did you notice? e.g. ate little at lunch, unsteady on the stairs", oninput: (e) => (f.text = e.target.value) }),
    h("div", { class: "wrow" },
      h("label", {}, "Date", h("input", { type: "date", value: f.date, max: todayIso(), oninput: (e) => (f.date = e.target.value) })),
      h("label", {}, "Time", h("input", { type: "time", value: f.time, oninput: (e) => (f.time = e.target.value) })),
      h("label", {}, "Initials", h("input", { type: "text", maxlength: 40, style: "width:70px", oninput: (e) => (f.author = e.target.value) }))),
    err,
    h("div", { style: "display:flex;gap:8px;justify-content:flex-end" },
      h("button", { class: "btn", onclick: () => { form.style.display = "none"; } }, "Cancel"),
      h("button", { class: "btn primary", onclick: async (e) => {
        if (!f.text.trim()) { err.textContent = "Write a short note first."; return; }
        e.target.disabled = true; e.target.textContent = coach.care_enabled ? "Saving and tagging…" : "Saving…";
        try { await api(`/api/care/residents/${rid}/notes`, { method: "POST", body: JSON.stringify(f) }); route(); }
        catch (x) { err.textContent = x.message; e.target.disabled = false; e.target.textContent = "Save note"; }
      } }, "Save note")));
  return card(h("div", { style: "display:flex;justify-content:space-between;align-items:center;gap:10px" },
    h("h2", {}, "Care notes"), h("button", { class: "btn primary", onclick: () => { form.style.display = ""; form.querySelector("textarea").focus(); } }, "+ Add note")),
    h("p", { class: "sub", style: "margin:4px 0 8px" }, "A fall or a hospital visit noted here moves the resident up in the ward overview for three days."),
    form, list);
}

// care plan: goals relative to this resident's own usual, set by the physio or nurse
async function carePlanCard(rid) {
  const d = await api(`/api/care/residents/${rid}/plan`);
  const s = d.suggest || {}, st = s.steps || {}, wk = s.walks || {};
  const draft = { ...d.plan };
  const META = {
    steps_per_day: { title: "Steps a day", step: 100, start: st.suggested, hint: st.usual ? `usual ${fmt(st.usual)} · best 4 weeks ${fmt(st.best_4_weeks)} · this week ${fmt(st.this_week)} · suggested ${fmt(st.suggested)}` : "not enough worn days yet" },
    walks_per_day: { title: "Walks a day", step: 1, start: wk.suggested, hint: wk.usual !== null && wk.usual !== undefined ? `walks of 2 minutes or more: usual ${fmt(wk.usual, 1)} a day · suggested ${wk.suggested}` : "not enough worn days yet" },
    max_still_min: { title: "Longest still stretch", step: 15, start: 120, unit: "min at most", hint: "awake and still, e.g. sitting in a chair" },
  };
  const save = h("button", { class: "btn primary", disabled: true }, "Save plan");
  const fields = Object.entries(META).map(([k, m]) => {
    const [lo, hi] = d.limits[k];
    const out = h("output", {}, draft[k] !== undefined ? fmt(draft[k]) : "off");
    const prog = d.progress[k];
    const set = (v) => { if (v === null) delete draft[k]; else draft[k] = Math.max(lo, Math.min(hi, v)); out.textContent = draft[k] !== undefined ? fmt(draft[k]) : "off"; save.disabled = false; };
    return h("div", { class: "field" },
      h("label", {}, m.title, h("small", {}, m.hint), prog ? h("small", { class: "plan-prog" }, `met on ${prog.met} of ${prog.of} days this week`) : null),
      h("div", { class: "stepper" },
        h("button", { "aria-label": "Lower", onclick: () => set((draft[k] ?? m.start ?? lo) - (draft[k] === undefined ? 0 : m.step)) }, "−"), out,
        h("button", { "aria-label": "Higher", onclick: () => set((draft[k] ?? m.start ?? lo) + (draft[k] === undefined ? 0 : m.step)) }, "+"),
        h("button", { class: "chip small", onclick: () => set(null) }, "off")));
  });
  const meta = h("div", { class: "wrow" },
    h("label", {}, "Set by", h("input", { type: "text", maxlength: 40, value: d.plan.set_by || "", placeholder: "e.g. physio", oninput: (e) => { draft.set_by = e.target.value; save.disabled = false; } })),
    h("label", {}, "Review on", h("input", { type: "date", value: d.plan.review_on || "", oninput: (e) => { draft.review_on = e.target.value; save.disabled = false; } })));
  const note = h("input", { type: "text", maxlength: 300, value: d.plan.note || "", placeholder: "e.g. two short walks to the garden with a walker", oninput: (e) => { draft.note = e.target.value; save.disabled = false; } });
  const status = h("span", { class: "muted small" }, d.plan.set_on ? `last set on ${d.plan.set_on}` : "");
  save.onclick = async () => {
    try { await api(`/api/care/residents/${rid}/plan`, { method: "PUT", body: JSON.stringify(draft) }); status.textContent = "Saved"; save.disabled = true; }
    catch (x) { status.textContent = x.message; }
  };
  return card(h("h2", {}, "Care plan"),
    h("p", { class: "sub" }, "Suggested: 10% above their usual, never above their best four weeks."),
    ...fields, h("div", { class: "wform" }, meta, h("label", {}, "Plan note", note)),
    h("div", { class: "form-actions", style: "justify-content:flex-end;margin-top:10px" }, status, save));
}

async function openResident(rid, page = "week") {
  await api("/api/me/select", { method: "POST", body: JSON.stringify({ rid }) });
  await boot();
  location.hash = `#/${page}`;
}
async function viewCare(group) {
  const my = routeSeq;
  const data = await api(`/api/care/overview${group ? `?group=${encodeURIComponent(decodeURIComponent(group))}` : ""}`);
  const rows = data.residents;
  const n = (lv) => rows.filter((r) => r.level === lv).length;
  const out = [h("div", { class: "datenav", style: "justify-content:flex-start;gap:12px" },
    h("h1", { style: "text-align:left" }, data.group || "Ward", h("small", {}, data.as_of ? `${rows.length} residents · data up to ${longDate(data.as_of)}` : "no residents yet")))];
  if (data.groups.length > 1) {
    out.push(h("div", { class: "chips", style: "margin-bottom:12px" }, data.groups.map((g) =>
      h("button", { class: g === data.group ? "on" : "", onclick: () => (location.hash = `#/care/${encodeURIComponent(g)}`) }, g))));
  }
  if (!rows.length) {
    out.push(card(h("div", { class: "empty-state" }, h("h2", {}, "No residents in this group"), h("p", {}, "Import recordings in Settings, or create the demo ward with scripts/make_demo_ward.py."))));
    if (my === routeSeq) view.replaceChildren(...out);
    return;
  }
  out.push(handoverCard(group));
  out.push(h("div", { class: "triage" },
    h("div", { class: "tri lv-attention" }, h("b", {}, String(n("attention"))), h("span", {}, "need attention")),
    h("div", { class: "tri lv-watch" }, h("b", {}, String(n("watch"))), h("span", {}, "to keep an eye on")),
    h("div", { class: "tri lv-ok" }, h("b", {}, String(n("ok"))), h("span", {}, "as usual"))));
  out.push(card(h("h2", {}, "Mobility index, last 4 weeks"),
    h("p", { class: "sub" }, "Each row is a resident, each square a day. Teal is better than their own usual, purple is below it; outlined squares are days the index raised an alert. Tap a row to open that resident."),
    C.wardGrid(rows, (r) => openResident(r.id)),
    h("div", { class: "legend", html: `<span><i style="background:var(--purple)"></i>below usual</span><span><i style="background:var(--track)"></i>as usual</span><span><i style="background:var(--you)"></i>above usual</span><span><i style="border:1px dashed var(--line)"></i>no data</span>` })));
  rows.forEach((r) => {
    const lv = LEVEL[r.level];
    const change = r.index_change;
    const stepsPct = r.steps_7d !== null && r.usual_steps ? Math.round(100 * (r.steps_7d / r.usual_steps - 1)) : null;
    const c = h("button", { class: `resident ${lv.cls}`, onclick: () => openResident(r.id) },
      h("div", { class: "r-head" },
        h("div", {}, h("b", {}, r.name), h("span", { class: "pill" }, lv.label)),
        h("div", { class: "r-index" },
          h("span", { class: "r-num" }, r.index_now === null ? "–" : String(Math.round(r.index_now))),
          h("span", { class: "small muted" }, r.index_is_estimate ? "estimate" : change === null ? "index" : `${change >= 0 ? "▲" : "▼"} ${Math.abs(Math.round(change))} this week`))),
      h("div", { class: "r-body" },
        C.spark(r.series),
        h("ul", { class: "r-reasons" }, r.reasons.length ? r.reasons.map((t) => h("li", {}, t)) : [h("li", { class: "muted" }, "nothing unusual this week")])),
      r.latest_note ? h("div", { class: "r-note" },
        h("b", {}, `${DOW[dow(r.latest_note.date)]} ${toDate(r.latest_note.date).getUTCDate()} ${MONTHS[toDate(r.latest_note.date).getUTCMonth()].slice(0, 3)}`),
        r.latest_note.text.length > 80 ? `${r.latest_note.text.slice(0, 78).trimEnd()}…` : r.latest_note.text,
        ...(r.latest_note.tags || []).slice(0, 3).map((t) => h("span", { class: "chip small on" }, tagLabel(t)))) : null,
      Object.keys(r.plan_progress || {}).length ? h("div", { class: "r-plan" }, Object.entries(r.plan_progress).map(([k, p]) =>
        h("span", {}, `${{ steps_per_day: `≥ ${fmt(p.target)} steps`, walks_per_day: `${p.target}+ walks`, max_still_min: `still ≤ ${p.target} min` }[k]}: ${p.met}/${p.of} days`))) : null,
      h("div", { class: "r-stats" },
        h("span", {}, `${fmt(r.steps_7d)} steps/day${stepsPct === null ? "" : ` (${stepsPct >= 0 ? "+" : ""}${stepsPct}%)`}`),
        h("span", {}, `worn ${r.wear_days_7d}/7 days`),
        h("span", {}, r.regular_nights[1] ? `regular bedtime ${r.regular_nights[0]}/${r.regular_nights[1]}` : "no nights")));
    out.push(c);
  });
  const demo = rows.filter((r) => r.scenario_text);
  if (demo.length) {
    out.push(h("details", { class: "card small" }, h("summary", {}, "About this demo ward"),
      h("p", {}, "Each resident is a real NHANES participant's wrist recording (2011–14), resampled into 12 weeks with a care scenario added:"),
      h("ul", {}, demo.map((r) => h("li", {}, `${r.name}: ${r.scenario_text}`)))));
  }
  if (my === routeSeq) view.replaceChildren(...out);
  view.ontouchstart = view.ontouchend = null;
}


export { LEVEL, handoverCard, careNotesCard, carePlanCard, openResident, viewCare };
